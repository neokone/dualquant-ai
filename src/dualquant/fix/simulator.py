"""In-process FIX 4.4 acceptor that simulates a gold/FX liquidity provider (tests, paper).

It speaks the same wire format as a real counterparty over a ``MemoryTransport`` and can be
told to misbehave: drop outgoing messages (sequence gap), go silent (heartbeat loss), reject
orders, or send garbage. Market orders fill at ``price``; limit orders rest until ``cross`` (a
trade price) or ``cross_quotes`` (the market's best bid and ask) reaches them, and then fill at
their own limit price, as a resting order does. Nothing here can reach a network.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from dualquant.fix.codec import FixMessage, FixParser, MsgType, Tag, encode
from dualquant.fix.session import Transport, _fix_time


@dataclass(slots=True)
class SimOrder:
    cl_ord_id: str
    order_id: str
    side: str
    qty: Decimal
    ord_type: str
    price: Decimal | None
    cum_qty: Decimal = Decimal(0)
    status: str = "0"  # 0 new, 2 filled, 4 canceled, 8 rejected


class FixAcceptorSim:
    def __init__(
        self,
        transport: Transport,
        *,
        comp_id: str = "LP",
        client_id: str = "DUALQUANT",
        clock_ns: Callable[[], int],
        price: Decimal = Decimal("2400.00"),
        keep_received: bool = True,
    ) -> None:
        self.transport, self.comp_id, self.client_id = transport, comp_id, client_id
        self.clock_ns, self.price = clock_ns, price
        self.next_out, self.next_in = 1, 1
        self._parser = FixParser()
        self._sent: dict[int, tuple[str, list[tuple[int, str]]]] = {}
        self.orders: dict[str, SimOrder] = {}
        # resting (status "0") orders only, in placement order: crossing every
        # order ever placed made a replay quadratic in the number of quotes
        self._resting: dict[str, SimOrder] = {}
        self.received: list[FixMessage] = []  # every inbound message, for tests (keep_received)
        self.keep_received = keep_received
        self.logged_on = False
        self.drop_next = 0  # outgoing messages to swallow (their numbers are still used)
        self.silent = False  # stop answering anything (heartbeat loss)
        self.reject_orders = False
        self._order_seq = 0
        self._exec_seq = 0

    # -- wire -----------------------------------------------------------------------------------
    def _send(self, msg_type: str, fields: list[tuple[int, str]], *, seq: int | None = None) -> None:
        resend = seq is not None
        if seq is None:
            seq = self.next_out
            self.next_out += 1
            self._sent[seq] = (msg_type, fields)
        header = [
            (Tag.SENDER_COMP_ID, self.comp_id),
            (Tag.TARGET_COMP_ID, self.client_id),
            (Tag.MSG_SEQ_NUM, str(seq)),
            (Tag.SENDING_TIME, _fix_time(self.clock_ns())),
        ]
        if self.drop_next and not resend:
            self.drop_next -= 1
            return
        self.transport.send(encode(msg_type, [*header, *fields]))

    def send_raw(self, data: bytes) -> None:
        self.transport.send(data)

    def pump(self) -> None:
        """Process everything the client sent so far."""
        data = self.transport.recv()
        for msg in self._parser.feed(data):
            if self.keep_received:
                self.received.append(msg)
            if self.silent:
                continue
            self._handle(msg)

    # -- protocol -------------------------------------------------------------------------------
    def _handle(self, msg: FixMessage) -> None:
        if msg.msg_type == MsgType.SEQUENCE_RESET:
            self.next_in = msg.get_int(Tag.NEW_SEQ_NO)
            return
        if msg.get(Tag.POSS_DUP_FLAG) == "Y" and msg.seq < self.next_in:
            return
        self.next_in = msg.seq + 1
        kind = msg.msg_type
        if kind == MsgType.LOGON:
            if msg.get(Tag.RESET_SEQ_NUM_FLAG) == "Y":
                self.next_out, self._sent = 1, {}
            self.logged_on = True
            self._send(
                MsgType.LOGON, [(Tag.ENCRYPT_METHOD, "0"), (Tag.HEART_BT_INT, msg.require(Tag.HEART_BT_INT))]
            )
        elif kind == MsgType.TEST_REQUEST:
            self._send(MsgType.HEARTBEAT, [(Tag.TEST_REQ_ID, msg.require(Tag.TEST_REQ_ID))])
        elif kind == MsgType.RESEND_REQUEST:
            begin, end = msg.get_int(Tag.BEGIN_SEQ_NO), msg.get_int(Tag.END_SEQ_NO)
            last = self.next_out - 1
            for seq in range(begin, (last if end == 0 else min(end, last)) + 1):
                msg_type, fields = self._sent[seq]
                if msg_type in (MsgType.EXECUTION_REPORT, MsgType.ORDER_CANCEL_REJECT):
                    self._send(msg_type, [(Tag.POSS_DUP_FLAG, "Y"), *fields], seq=seq)
                else:
                    gap = [(Tag.POSS_DUP_FLAG, "Y"), (Tag.GAP_FILL_FLAG, "Y"), (Tag.NEW_SEQ_NO, str(seq + 1))]
                    self._send(MsgType.SEQUENCE_RESET, gap, seq=seq)
        elif kind == MsgType.LOGOUT:
            self._send(MsgType.LOGOUT, [(Tag.TEXT, "bye")])
            self.logged_on = False
        elif kind == MsgType.NEW_ORDER_SINGLE:
            self._new_order(msg)
        elif kind == MsgType.ORDER_CANCEL_REQUEST:
            self._cancel(msg)

    def _report(
        self,
        order: SimOrder,
        exec_type: str,
        last_qty: Decimal = Decimal(0),
        text: str = "",
        last_px: Decimal | None = None,
    ) -> None:
        px = self.price if last_px is None else last_px
        self._exec_seq += 1
        fields = [
            (Tag.ORDER_ID, order.order_id),
            (Tag.CL_ORD_ID, order.cl_ord_id),
            (Tag.EXEC_ID, f"E{self._exec_seq}"),
            (Tag.EXEC_TYPE, exec_type),
            (Tag.ORD_STATUS, order.status),
            (Tag.SYMBOL, "XAU/USD"),
            (Tag.SIDE, order.side),
            (Tag.ORDER_QTY, str(order.qty)),
            (Tag.LEAVES_QTY, str(order.qty - order.cum_qty if order.status in "0" else Decimal(0))),
            (Tag.CUM_QTY, str(order.cum_qty)),
            (Tag.AVG_PX, str(px if order.cum_qty else Decimal(0))),
        ]
        if last_qty:
            fields += [(Tag.LAST_QTY, str(last_qty)), (Tag.LAST_PX, str(px))]
        if text:
            fields.append((Tag.TEXT, text))
        self._send(MsgType.EXECUTION_REPORT, fields)

    def _new_order(self, msg: FixMessage) -> None:
        self._order_seq += 1
        price = msg.get(Tag.PRICE)
        order = SimOrder(
            msg.require(Tag.CL_ORD_ID),
            f"O{self._order_seq}",
            msg.require(Tag.SIDE),
            Decimal(msg.require(Tag.ORDER_QTY)),
            msg.require(Tag.ORD_TYPE),
            None if price is None else Decimal(price),
        )
        self.orders[order.cl_ord_id] = order
        if self.reject_orders:
            order.status = "8"
            self._report(order, "8", text="simulated venue rejection")
            return
        self._report(order, "0")
        if order.ord_type == "1":
            self._fill(order)
        else:
            self._resting[order.cl_ord_id] = order

    def _fill(self, order: SimOrder) -> None:
        qty = order.qty - order.cum_qty
        order.cum_qty, order.status = order.qty, "2"
        self._resting.pop(order.cl_ord_id, None)
        # a market order takes the current price; a resting limit order trades at its own limit
        self._report(order, "F", qty, last_px=order.price if order.ord_type == "2" else None)

    def cross(self, price: Decimal) -> None:
        """The market trades at ``price``: resting limit orders it reaches fill."""
        self.cross_quotes(price, price)

    def cross_quotes(self, bid: Decimal, ask: Decimal) -> int:
        """The market quotes ``bid``/``ask``: a resting buy fills once someone offers at or below
        it, a resting sell once someone bids at or above it (trade-through, no queue credit)."""
        self.price = (bid + ask) / 2
        filled = 0
        for order in list(self._resting.values()):
            if order.status != "0" or order.price is None:
                continue
            if (order.side == "1" and ask <= order.price) or (order.side == "2" and bid >= order.price):
                self._fill(order)
                filled += 1
        return filled

    def _cancel(self, msg: FixMessage) -> None:
        orig = msg.require(Tag.ORIG_CL_ORD_ID)
        order = self.orders.get(orig)
        if order is None or order.status != "0":
            self._send(
                MsgType.ORDER_CANCEL_REJECT,
                [
                    (Tag.ORDER_ID, order.order_id if order else "NONE"),
                    (Tag.CL_ORD_ID, msg.require(Tag.CL_ORD_ID)),
                    (Tag.ORIG_CL_ORD_ID, orig),
                    (Tag.ORD_STATUS, order.status if order else "8"),
                    (Tag.CXL_REJ_RESPONSE_TO, "1"),
                    (Tag.TEXT, "too late to cancel" if order else "unknown order"),
                ],
            )
            return
        order.status = "4"
        self._resting.pop(order.cl_ord_id, None)
        self._report(order, "4")
