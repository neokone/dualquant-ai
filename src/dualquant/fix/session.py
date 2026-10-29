"""FIX 4.4 initiator session: logon, heartbeats, sequence numbers, gap recovery, logout.

The session layer follows the FIX Session Protocol (FIXT/FIX 4.4 admin messages):

- outgoing ``MsgSeqNum`` and the next expected incoming one are persisted (atomic write and
  fsync) before a message leaves or is acted upon, so a restart resumes the same numbers;
- an incoming gap triggers one ``ResendRequest``; later messages wait until the gap is filled,
  so the application always sees messages in order and exactly once;
- a number lower than expected without ``PossDupFlag=Y`` is fatal (logout, disconnect);
- ``ResendRequest`` from the counterparty is answered with stored application messages
  (``PossDupFlag=Y``, ``OrigSendingTime``) and ``SequenceReset-GapFill`` over admin messages;
- silence: a ``TestRequest`` after 1.2 heartbeat intervals, then disconnect one interval later.

The session never retries a logon on its own and never decides about orders: it reports state
changes, and the order gateway trips the kill switch when the session is lost.
"""

from __future__ import annotations

import json
import os
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

import pandas as pd

from dualquant.common.errors import SystemFailure
from dualquant.fix.codec import FixFormatError, FixMessage, FixParser, MsgType, Tag, encode


class Transport(Protocol):
    simulated: bool  # True only for in-process counterparties (no real network path exists)

    def send(self, data: bytes) -> None: ...

    def recv(self) -> bytes:
        """Bytes available now (b"" if none); raises ConnectionError once the peer is gone."""
        ...


class MemoryTransport:
    """One end of an in-process byte pipe (tests and the simulated acceptor)."""

    simulated = True

    def __init__(self, inbox: deque[bytes], outbox: deque[bytes]) -> None:
        self._in, self._out, self.closed = inbox, outbox, False

    @classmethod
    def pair(cls) -> tuple[MemoryTransport, MemoryTransport]:
        a, b = deque[bytes](), deque[bytes]()
        return cls(a, b), cls(b, a)

    def send(self, data: bytes) -> None:
        if self.closed:
            raise ConnectionError("transport closed")
        self._out.append(data)

    def recv(self) -> bytes:
        if self.closed:
            raise ConnectionError("transport closed")
        chunks = []
        while self._in:
            chunks.append(self._in.popleft())
        return b"".join(chunks)

    def close(self) -> None:
        self.closed = True


class SessionState(StrEnum):
    DISCONNECTED = "DISCONNECTED"
    LOGON_SENT = "LOGON_SENT"
    ACTIVE = "ACTIVE"
    LOGOUT_SENT = "LOGOUT_SENT"


class SeqStore:
    """Sequence numbers and sent application messages, durable across restarts."""

    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self._seq_path = directory / "seqnums.json"
        self._msg_path = directory / "outgoing.jsonl"
        self.next_out, self.next_in = 1, 1
        if self._seq_path.exists():
            data = json.loads(self._seq_path.read_text(encoding="utf-8"))
            self.next_out, self.next_in = int(data["next_out"]), int(data["next_in"])
        # byte offset of each stored message in outgoing.jsonl: a resend reads it back from the
        # file, so memory holds one int per message instead of the whole message
        self._offsets: dict[int, int] = {}
        if self._msg_path.exists():
            with self._msg_path.open("rb") as fh:
                offset = 0
                for line in fh:
                    if line.strip():
                        self._offsets[int(json.loads(line)["seq"])] = offset
                    offset += len(line)

    def _write_seq(self) -> None:
        tmp = self._seq_path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump({"next_out": self.next_out, "next_in": self.next_in}, fh)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(self._seq_path)

    def take_out(self) -> int:
        seq = self.next_out
        self.next_out += 1
        self._write_seq()
        return seq

    def set_in(self, next_in: int) -> None:
        self.next_in = next_in
        self._write_seq()

    def store(self, seq: int, msg_type: str, fields: list[tuple[int, str]], sent_at: str) -> None:
        row = {"seq": seq, "type": msg_type, "fields": [list(f) for f in fields], "sent_at": sent_at}
        with self._msg_path.open("ab") as fh:
            offset = fh.tell()
            fh.write((json.dumps(row) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        self._offsets[seq] = offset

    def sent(self, seq: int) -> tuple[str, list[tuple[int, str]], str] | None:
        offset = self._offsets.get(seq)
        if offset is None:
            return None
        with self._msg_path.open("rb") as fh:
            fh.seek(offset)
            row = json.loads(fh.readline())
        if int(row["seq"]) != seq:
            raise RuntimeError(f"outgoing store corrupted: offset {offset} holds seq {row['seq']}, not {seq}")
        return str(row["type"]), [(int(t), str(v)) for t, v in row["fields"]], str(row["sent_at"])

    def reset(self) -> None:
        self.next_out, self.next_in, self._offsets = 1, 1, {}
        self._write_seq()
        self._msg_path.unlink(missing_ok=True)


@dataclass(frozen=True, slots=True)
class SessionEvent:
    state: SessionState
    reason: str


def _fix_time(ns: int) -> str:
    return pd.Timestamp(ns, tz="UTC").strftime("%Y%m%d-%H:%M:%S.%f")[:-3]


class FixSession:
    def __init__(
        self,
        sender: str,
        target: str,
        transport: Transport,
        store: SeqStore,
        *,
        clock_ns: Callable[[], int],
        heartbeat_s: int = 30,
        on_app: Callable[[FixMessage], None] | None = None,
        on_state: Callable[[SessionEvent], None] | None = None,
    ) -> None:
        if not sender or not target or heartbeat_s <= 0:
            raise ValueError("sender, target and a positive heartbeat are required")
        self.sender, self.target, self.transport, self.store = sender, target, transport, store
        self.clock_ns, self.heartbeat_ns = clock_ns, heartbeat_s * 1_000_000_000
        self.on_app, self.on_state = on_app, on_state
        self.state = SessionState.DISCONNECTED
        self._parser = FixParser()
        self._pending: dict[int, FixMessage] = {}  # received ahead of a gap
        self._resend_requested_until: int | None = None
        self._test_id: str | None = None
        self._test_sent_ns = 0
        self._last_sent_ns = self._last_recv_ns = 0

    # -- state ---------------------------------------------------------------------------------
    def _set_state(self, state: SessionState, reason: str) -> None:
        self.state = state
        if self.on_state is not None:
            self.on_state(SessionEvent(state, reason))

    def _disconnect(self, reason: str) -> None:
        close = getattr(self.transport, "close", None)
        if callable(close):
            close()
        self._set_state(SessionState.DISCONNECTED, reason)

    @property
    def down(self) -> bool:
        return self.state is SessionState.DISCONNECTED

    # -- sending -------------------------------------------------------------------------------
    def _send(self, msg_type: str, fields: list[tuple[int, str]], *, seq: int | None = None) -> int:
        now = self.clock_ns()
        resend = seq is not None
        seq = self.store.take_out() if seq is None else seq
        sent_at = _fix_time(now)
        header = [
            (Tag.SENDER_COMP_ID, self.sender),
            (Tag.TARGET_COMP_ID, self.target),
            (Tag.MSG_SEQ_NUM, str(seq)),
            (Tag.SENDING_TIME, sent_at),
        ]
        if not resend and msg_type not in (MsgType.SEQUENCE_RESET,) and msg_type in _APP_STORED:
            self.store.store(seq, msg_type, fields, sent_at)
        self.transport.send(encode(msg_type, [*header, *fields]))
        self._last_sent_ns = now
        return seq

    def send_app(self, msg_type: str, fields: list[tuple[int, str]]) -> int:
        if self.state is not SessionState.ACTIVE:
            raise SystemFailure("FIX_NOT_ACTIVE", f"cannot send {msg_type} in state {self.state}")
        return self._send(msg_type, fields)

    def logon(self, *, reset_seq: bool = False) -> None:
        if self.state is not SessionState.DISCONNECTED:
            raise SystemFailure("FIX_STATE", f"logon from state {self.state}")
        if reset_seq:
            self.store.reset()
        fields = [(Tag.ENCRYPT_METHOD, "0"), (Tag.HEART_BT_INT, str(self.heartbeat_ns // 1_000_000_000))]
        if reset_seq:
            fields.append((Tag.RESET_SEQ_NUM_FLAG, "Y"))
        self._last_recv_ns = self.clock_ns()
        self._send(MsgType.LOGON, fields)
        self._set_state(SessionState.LOGON_SENT, "logon sent")

    def logout(self, text: str = "operator logout") -> None:
        if self.state is SessionState.ACTIVE:
            self._send(MsgType.LOGOUT, [(Tag.TEXT, text)])
            self._set_state(SessionState.LOGOUT_SENT, text)

    # -- receiving -----------------------------------------------------------------------------
    def poll(self) -> None:
        """Read what arrived, process it in order, and run the heartbeat timers."""
        if self.state is SessionState.DISCONNECTED:
            return
        try:
            data = self.transport.recv()
        except ConnectionError as exc:
            self._disconnect(f"TRANSPORT_LOST: {exc}")
            return
        if data:
            self._last_recv_ns = self.clock_ns()
            try:
                for msg in self._parser.feed(data):
                    self._receive(msg)
                    if self.down:
                        return
            except FixFormatError as exc:
                self._disconnect(f"GARBLED: {exc.message}")
                return
        self._timers()

    def _timers(self) -> None:
        if self.state not in (SessionState.ACTIVE, SessionState.LOGON_SENT):
            return
        now = self.clock_ns()
        if self.state is SessionState.LOGON_SENT:
            if now - self._last_recv_ns > self.heartbeat_ns:
                self._disconnect("LOGON_TIMEOUT: no Logon reply")
            return
        if self._test_id is not None and now - self._test_sent_ns > self.heartbeat_ns:
            self._disconnect("HEARTBEAT_LOST: no reply to TestRequest")
            return
        if self._test_id is None and now - self._last_recv_ns > self.heartbeat_ns * 6 // 5:
            self._test_id = f"TEST-{now}"
            self._test_sent_ns = now
            self._send(MsgType.TEST_REQUEST, [(Tag.TEST_REQ_ID, self._test_id)])
            return
        if now - self._last_sent_ns >= self.heartbeat_ns:
            self._send(MsgType.HEARTBEAT, [])

    def _receive(self, msg: FixMessage) -> None:
        if msg.get(Tag.SENDER_COMP_ID) != self.target or msg.get(Tag.TARGET_COMP_ID) != self.sender:
            self._fatal(msg, "CompID mismatch")
            return
        seq = msg.seq
        expected = self.store.next_in
        if msg.msg_type == MsgType.SEQUENCE_RESET and msg.get(Tag.GAP_FILL_FLAG) != "Y":
            self._apply_reset(msg)  # reset mode: sequence number of the message is ignored
            return
        if seq < expected:
            if msg.get(Tag.POSS_DUP_FLAG) == "Y":
                return  # duplicate of something already processed
            self._fatal(msg, f"MsgSeqNum too low: {seq} < {expected}")
            return
        if seq > expected:
            self._ahead(msg, expected)
            return
        self._process_in_order(msg)

    def _ahead(self, msg: FixMessage, expected: int) -> None:
        """A message beyond a gap: hold it and ask once for what is missing."""
        if msg.msg_type == MsgType.LOGOUT:
            self._handle(msg)
            return
        if msg.msg_type == MsgType.LOGON and self.state is SessionState.LOGON_SENT:
            # the counterparty sent messages we missed while down: log on, then recover them
            self._set_state(SessionState.ACTIVE, "logon accepted, recovering a gap")
        else:
            self._pending[msg.seq] = msg
        if self._resend_requested_until is None:
            self._resend_requested_until = msg.seq
            self._send(MsgType.RESEND_REQUEST, [(Tag.BEGIN_SEQ_NO, str(expected)), (Tag.END_SEQ_NO, "0")])

    def _process_in_order(self, msg: FixMessage) -> None:
        self._handle(msg)
        while not self.down:
            nxt = self._pending.pop(self.store.next_in, None)
            if nxt is None:
                break
            self._handle(nxt)
        if self._resend_requested_until is not None and self.store.next_in > self._resend_requested_until:
            self._resend_requested_until = None
        # anything still pending is older than the filled range: drop what is now behind
        for stale in [s for s in self._pending if s < self.store.next_in]:
            del self._pending[stale]

    def _handle(self, msg: FixMessage) -> None:
        kind = msg.msg_type
        if kind == MsgType.SEQUENCE_RESET:  # gap fill
            new_seq = msg.get_int(Tag.NEW_SEQ_NO)
            if new_seq <= msg.seq:
                self._fatal(msg, f"GapFill NewSeqNo {new_seq} not ahead of {msg.seq}")
                return
            self.store.set_in(new_seq)
            return
        self.store.set_in(msg.seq + 1)
        if kind == MsgType.LOGON:
            if self.state is not SessionState.LOGON_SENT:
                self._fatal(msg, "unexpected Logon")
                return
            self._set_state(SessionState.ACTIVE, "logon accepted")
        elif kind == MsgType.HEARTBEAT:
            if self._test_id is not None and msg.get(Tag.TEST_REQ_ID) == self._test_id:
                self._test_id = None
        elif kind == MsgType.TEST_REQUEST:
            self._send(MsgType.HEARTBEAT, [(Tag.TEST_REQ_ID, msg.require(Tag.TEST_REQ_ID))])
        elif kind == MsgType.RESEND_REQUEST:
            self._resend(msg.get_int(Tag.BEGIN_SEQ_NO), msg.get_int(Tag.END_SEQ_NO))
        elif kind == MsgType.LOGOUT:
            if self.state is not SessionState.LOGOUT_SENT:
                self._send(MsgType.LOGOUT, [(Tag.TEXT, "logout acknowledged")])
            self._disconnect(f"LOGOUT: {msg.get(Tag.TEXT, '')}")
        elif self.state is not SessionState.ACTIVE:
            self._fatal(msg, f"application message {kind} before logon")
        elif self.on_app is not None:
            self.on_app(msg)  # Reject (3) included: it refers to one of our messages

    def _apply_reset(self, msg: FixMessage) -> None:
        new_seq = msg.get_int(Tag.NEW_SEQ_NO)
        if new_seq < self.store.next_in:
            self._fatal(msg, f"SequenceReset to {new_seq} below expected {self.store.next_in}")
            return
        self.store.set_in(new_seq)
        self._process_in_order_pending()

    def _process_in_order_pending(self) -> None:
        nxt = self._pending.pop(self.store.next_in, None)
        if nxt is not None:
            self._process_in_order(nxt)

    def _resend(self, begin: int, end: int) -> None:
        last = self.store.next_out - 1
        end = last if end == 0 or end > last else end
        seq = begin
        while seq <= end:
            stored = self.store.sent(seq)
            if stored is None:  # admin message or unknown: gap fill up to the next stored one
                nxt = seq + 1
                while nxt <= end and self.store.sent(nxt) is None:
                    nxt += 1
                self._send(
                    MsgType.SEQUENCE_RESET,
                    [(Tag.POSS_DUP_FLAG, "Y"), (Tag.GAP_FILL_FLAG, "Y"), (Tag.NEW_SEQ_NO, str(nxt))],
                    seq=seq,
                )
                seq = nxt
                continue
            msg_type, fields, sent_at = stored
            self._send(
                msg_type, [(Tag.POSS_DUP_FLAG, "Y"), (Tag.ORIG_SENDING_TIME, sent_at), *fields], seq=seq
            )
            seq += 1

    def _fatal(self, msg: FixMessage, reason: str) -> None:
        if self.state in (SessionState.ACTIVE, SessionState.LOGON_SENT):
            try:
                self._send(MsgType.LOGOUT, [(Tag.TEXT, reason)])
            except ConnectionError:
                pass
        self._disconnect(f"SESSION_ERROR: {reason} (msg {msg.msg_type})")


# application messages kept for resends; admin messages are gap-filled instead
_APP_STORED = frozenset({MsgType.NEW_ORDER_SINGLE, MsgType.ORDER_CANCEL_REQUEST})
