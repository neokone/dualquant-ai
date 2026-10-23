"""FIX 4.4 tag=value codec with strict framing (HFT document §6.1: Forex and gold spot).

Only what a session and an order gateway need, validated on every message:

- ``8=FIX.4.4`` first, ``9=BodyLength`` second and exact, ``35=MsgType`` third;
- ``10=CheckSum`` last, three digits, the byte sum modulo 256 of everything before it;
- tags are positive integers, values are non-empty and contain no SOH, a tag appears once
  (no repeating groups are used by this gateway, so a duplicate is a malformed message).

``FixParser`` frames messages out of a byte stream that may split or join them arbitrarily and
raises ``FixFormatError`` on the first byte that cannot belong to a valid message: a session
must then disconnect, never guess.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from dualquant.common.errors import DataError

SOH = b"\x01"
BEGIN_STRING = "FIX.4.4"
_PREFIX = f"8={BEGIN_STRING}".encode() + SOH
MAX_BODY = 1 << 16  # a far larger message is a framing error, not a message


class FixFormatError(DataError):
    def __init__(self, message: str) -> None:
        super().__init__("FIX_FORMAT", message)


# standard tags used by the session and the order gateway
class Tag:
    BEGIN_STRING = 8
    BODY_LENGTH = 9
    CHECKSUM = 10
    MSG_TYPE = 35
    MSG_SEQ_NUM = 34
    SENDER_COMP_ID = 49
    TARGET_COMP_ID = 56
    SENDING_TIME = 52
    ORIG_SENDING_TIME = 122
    POSS_DUP_FLAG = 43
    ENCRYPT_METHOD = 98
    HEART_BT_INT = 108
    RESET_SEQ_NUM_FLAG = 141
    TEST_REQ_ID = 112
    BEGIN_SEQ_NO = 7
    END_SEQ_NO = 16
    NEW_SEQ_NO = 36
    GAP_FILL_FLAG = 123
    REF_SEQ_NUM = 45
    TEXT = 58
    CL_ORD_ID = 11
    ORIG_CL_ORD_ID = 41
    ORDER_ID = 37
    EXEC_ID = 17
    EXEC_TYPE = 150
    ORD_STATUS = 39
    SYMBOL = 55
    SIDE = 54
    ORDER_QTY = 38
    ORD_TYPE = 40
    EXEC_INST = 18
    PRICE = 44
    TIME_IN_FORCE = 59
    TRANSACT_TIME = 60
    LAST_QTY = 32
    LAST_PX = 31
    LEAVES_QTY = 151
    CUM_QTY = 14
    AVG_PX = 6
    ORD_REJ_REASON = 103
    CXL_REJ_RESPONSE_TO = 434


class MsgType:
    HEARTBEAT = "0"
    TEST_REQUEST = "1"
    RESEND_REQUEST = "2"
    REJECT = "3"
    SEQUENCE_RESET = "4"
    LOGOUT = "5"
    LOGON = "A"
    NEW_ORDER_SINGLE = "D"
    ORDER_CANCEL_REQUEST = "F"
    EXECUTION_REPORT = "8"
    ORDER_CANCEL_REJECT = "9"


ADMIN = frozenset({"0", "1", "2", "3", "4", "5", "A"})
_HEADER = (Tag.BEGIN_STRING, Tag.BODY_LENGTH, Tag.MSG_TYPE)


@dataclass(frozen=True, slots=True)
class FixMessage:
    msg_type: str
    fields: tuple[tuple[int, str], ...] = field(default=())  # body after 35, in order

    def get(self, tag: int, default: str | None = None) -> str | None:
        for t, v in self.fields:
            if t == tag:
                return v
        return default

    def require(self, tag: int) -> str:
        value = self.get(tag)
        if value is None:
            raise FixFormatError(f"{self.msg_type}: required tag {tag} missing")
        return value

    def get_int(self, tag: int) -> int:
        value = self.require(tag)
        if not value.isdigit():
            raise FixFormatError(f"tag {tag} is not a non-negative integer: {value!r}")
        return int(value)

    @property
    def seq(self) -> int:
        return self.get_int(Tag.MSG_SEQ_NUM)

    @property
    def is_admin(self) -> bool:
        return self.msg_type in ADMIN


def _checksum(data: bytes) -> str:
    return f"{sum(data) % 256:03d}"


def _field(tag: int, value: str) -> bytes:
    if tag <= 0:
        raise FixFormatError(f"invalid tag {tag}")
    raw = value.encode("ascii")
    if not raw or SOH in raw:
        raise FixFormatError(f"tag {tag}: empty value or SOH inside")
    return f"{tag}=".encode() + raw + SOH


def encode(msg_type: str, fields: Iterable[tuple[int, str]]) -> bytes:
    """Serialise one message; ``fields`` excludes 8, 9, 35 and 10, which are computed here."""
    body = _field(Tag.MSG_TYPE, msg_type)
    seen = {Tag.MSG_TYPE}
    for tag, value in fields:
        if tag in seen or tag in (Tag.BEGIN_STRING, Tag.BODY_LENGTH, Tag.CHECKSUM):
            raise FixFormatError(f"tag {tag} given twice or reserved")
        seen.add(tag)
        body += _field(tag, value)
    head = _PREFIX + _field(Tag.BODY_LENGTH, str(len(body)))
    return head + body + _field(Tag.CHECKSUM, _checksum(head + body))


def _parse_fields(raw: bytes) -> list[tuple[int, str]]:
    out = []
    for part in raw.split(SOH)[:-1]:
        tag, sep, value = part.partition(b"=")
        if not sep or not tag.isdigit() or not value or int(tag) <= 0:
            raise FixFormatError(f"malformed field {part[:40]!r}")
        out.append((int(tag), value.decode("ascii", errors="strict")))
    return out


def decode(frame: bytes) -> FixMessage:
    """Validate and decode exactly one complete message."""
    if not frame.startswith(_PREFIX) or not frame.endswith(SOH):
        raise FixFormatError("message must start with 8=FIX.4.4 and end with SOH")
    try:
        fields = _parse_fields(frame)
    except UnicodeDecodeError as exc:
        raise FixFormatError("non-ASCII value") from exc
    if len(fields) < 4 or tuple(t for t, _ in fields[:3]) != _HEADER or fields[-1][0] != Tag.CHECKSUM:
        raise FixFormatError("header must be 8, 9, 35 and the trailer 10")
    trailer = len(frame) - len(_field(Tag.CHECKSUM, fields[-1][1]))
    head_len = len(_PREFIX) + len(_field(Tag.BODY_LENGTH, fields[1][1]))
    if not fields[1][1].isdigit() or int(fields[1][1]) != trailer - head_len:
        raise FixFormatError(f"BodyLength {fields[1][1]} != {trailer - head_len}")
    if fields[-1][1] != _checksum(frame[:trailer]):
        raise FixFormatError(f"CheckSum {fields[-1][1]} != {_checksum(frame[:trailer])}")
    body = fields[3:-1]
    tags = [t for t, _ in body]
    if len(set(tags)) != len(tags) or set(tags) & {8, 9, 10, 35}:
        raise FixFormatError("duplicate or misplaced tag")
    return FixMessage(fields[2][1], tuple(body))


class FixParser:
    """Incremental framing: feed bytes as they arrive, iterate complete validated messages."""

    def __init__(self) -> None:
        self._buf = b""

    def feed(self, data: bytes) -> Iterator[FixMessage]:
        self._buf += data
        while True:
            if len(self._buf) < len(_PREFIX):
                if not _PREFIX.startswith(self._buf):
                    raise FixFormatError("stream does not start with 8=FIX.4.4")
                return
            if not self._buf.startswith(_PREFIX):
                raise FixFormatError("stream does not start with 8=FIX.4.4")
            end_len = self._buf.find(SOH, len(_PREFIX))
            if end_len < 0:
                if len(self._buf) > len(_PREFIX) + 12:
                    raise FixFormatError("BodyLength field too long")
                return
            length_field = self._buf[len(_PREFIX) : end_len]
            if not length_field.startswith(b"9=") or not length_field[2:].isdigit():
                raise FixFormatError("second field must be BodyLength")
            length = int(length_field[2:])
            if length > MAX_BODY:
                raise FixFormatError(f"BodyLength {length} exceeds {MAX_BODY}")
            total = end_len + 1 + length + 7  # body, then "10=NNN" + SOH
            if len(self._buf) < total:
                return
            frame, self._buf = self._buf[:total], self._buf[total:]
            yield decode(frame)
