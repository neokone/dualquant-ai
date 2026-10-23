"""Python binding of the Rust hot path (``native/dq_core``): level-1 risk check, market-making
inventory guard (``dualquant.risk.mm_guard``) and SPSC ring.

The library is built with ``cargo build --release --manifest-path native/dq_core/Cargo.toml``
and loaded through ctypes (C ABI, no Python headers needed). ``DQ_NATIVE_LIB`` overrides its
path. Nothing here is required by the rest of the code: without the library,
``native_available()`` is False and only callers that ask for the native path fail.

``DualRiskEngine`` runs the Python reference check and the native one on every order and
accepts only when both accept with the same exact amounts. Any divergence refuses the order
(``RISK_CHECK_ERROR``, detail ``NATIVE_DIVERGENCE``) and is counted: two implementations that
disagree mean a defect, and the safe answer to a defect is no trade.

Order fields must be exact at 10^-8 (prices on their tick, quantities on their step, fees);
otherwise the native check cannot run and the order is refused. Account amounts (equity, peak,
gross notional) are rounded in the strict direction, so rounding can only make the native
check refuse more, never accept more.
"""

from __future__ import annotations

import ctypes
import os
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path

from dualquant.common.errors import ConfigurationError
from dualquant.common.events import EngineId, Side
from dualquant.common.results import Outcome, Result
from dualquant.config.models import RiskLimits
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskApproval, RiskEngine, RiskReason

ABI_VERSION = 2
SCALE = 10**8
_QUANTUM = Decimal(1).scaleb(-8)
_I64_MAX = 2**63 - 1
_ENGINE_CODE = {EngineId.ENGINE_A_CRYPTO: 1, EngineId.ENGINE_B_GOLD: 2}
_SIDE_CODE = {Side.NONE: 0, Side.BUY: 1, Side.SELL: 2}

# reason codes of native/dq_core/src/risk.rs, in that order
REASONS: tuple[RiskReason | None, ...] = (
    None,
    RiskReason.HALTED,
    RiskReason.ENGINE_MISMATCH,
    RiskReason.INVALID_ORDER,
    RiskReason.NON_POSITIVE_EQUITY,
    RiskReason.STALE_DATA,
    RiskReason.NO_REFERENCE_PRICE,
    RiskReason.PRICE_COLLAR,
    RiskReason.DAILY_LOSS,
    RiskReason.DRAWDOWN,
    RiskReason.CONSECUTIVE_LOSSES,
    RiskReason.MAX_POSITIONS,
    RiskReason.NO_EXIT_SCENARIO,
    RiskReason.NOTIONAL,
    RiskReason.LEVERAGE,
    RiskReason.POSITION_RISK,
    RiskReason.CHECK_ERROR,
)


class Unrepresentable(ValueError):
    """A value that the fixed-point native check cannot hold exactly."""


class _Limits(ctypes.Structure):
    _fields_ = [
        ("max_risk_per_position", ctypes.c_int64),
        ("max_daily_loss", ctypes.c_int64),
        ("max_drawdown", ctypes.c_int64),
        ("max_leverage", ctypes.c_int64),
        ("max_open_positions", ctypes.c_uint32),
        ("max_consecutive_losses", ctypes.c_uint32),
        ("max_notional_usd", ctypes.c_int64),
        ("max_data_staleness_ns", ctypes.c_int64),
        ("max_price_deviation", ctypes.c_int64),
    ]


class _Order(ctypes.Structure):
    _fields_ = [
        ("engine", ctypes.c_uint32),
        ("side", ctypes.c_uint32),
        ("quantity", ctypes.c_int64),
        ("entry_price", ctypes.c_int64),
        ("stop_price", ctypes.c_int64),
        ("fee_rate", ctypes.c_int64),
        ("reference_price", ctypes.c_int64),
        ("has_stop", ctypes.c_uint8),
        ("has_reference", ctypes.c_uint8),
        ("reduces_exposure", ctypes.c_uint8),
    ]


class _Account(ctypes.Structure):
    _fields_ = [
        ("engine", ctypes.c_uint32),
        ("open_positions", ctypes.c_uint32),
        ("consecutive_losses", ctypes.c_uint32),
        ("equity", ctypes.c_int64),
        ("start_of_day_equity", ctypes.c_int64),
        ("peak_equity", ctypes.c_int64),
        ("gross_notional", ctypes.c_int64),
        ("last_data_available_ns", ctypes.c_int64),
    ]


class _Verdict(ctypes.Structure):
    _fields_ = [
        ("reason", ctypes.c_uint32),
        ("notional_hi", ctypes.c_int64),
        ("notional_lo", ctypes.c_uint64),
        ("planned_loss_hi", ctypes.c_int64),
        ("planned_loss_lo", ctypes.c_uint64),
    ]


def default_library_path() -> Path:
    env = os.environ.get("DQ_NATIVE_LIB")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3] / "native/dq_core/target/release/libdq_core.so"


_lib: ctypes.CDLL | None = None


def load(path: Path | None = None) -> ctypes.CDLL:
    global _lib  # noqa: PLW0603 (one process-wide handle to a shared library)
    if _lib is not None and path is None:
        return _lib
    target = path or default_library_path()
    if not target.is_file():
        raise ConfigurationError("NATIVE_NOT_BUILT", f"{target} missing: run cargo build --release")
    lib = ctypes.CDLL(str(target))
    lib.dq_abi_version.restype = ctypes.c_uint32
    if lib.dq_abi_version() != ABI_VERSION:
        raise ConfigurationError(
            "NATIVE_ABI_MISMATCH", f"library ABI {lib.dq_abi_version()} != {ABI_VERSION}"
        )
    lib.dq_last_error.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
    lib.dq_last_error.restype = ctypes.c_size_t
    lib.dq_risk_new.argtypes = [ctypes.c_uint32, ctypes.POINTER(_Limits)]
    lib.dq_risk_new.restype = ctypes.c_void_p
    lib.dq_risk_free.argtypes = [ctypes.c_void_p]
    lib.dq_risk_halt.argtypes = [ctypes.c_void_p]
    lib.dq_risk_check.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_Order),
        ctypes.POINTER(_Account),
        ctypes.c_int64,
        ctypes.POINTER(_Verdict),
    ]
    lib.dq_risk_check.restype = ctypes.c_uint32
    lib.dq_ring_create.argtypes = [ctypes.c_char_p, ctypes.c_uint64, ctypes.c_uint64]
    lib.dq_ring_create.restype = ctypes.c_int32
    lib.dq_ring_open.argtypes = [ctypes.c_char_p, ctypes.c_uint32]
    lib.dq_ring_open.restype = ctypes.c_void_p
    lib.dq_ring_free.argtypes = [ctypes.c_void_p]
    lib.dq_ring_push.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
    lib.dq_ring_push.restype = ctypes.c_int32
    lib.dq_ring_pop.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
    lib.dq_ring_pop.restype = ctypes.c_int64
    i64 = ctypes.c_int64
    lib.dq_mm_guard.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.dq_mm_guard.restype = ctypes.c_uint32
    lib.dq_mm_check.argtypes = [ctypes.c_void_p, ctypes.c_void_p, i64, i64, i64, i64]
    lib.dq_mm_check.restype = ctypes.c_uint32
    if path is None:
        _lib = lib
    return lib


def native_available() -> bool:
    try:
        load()
    except (ConfigurationError, OSError):
        return False
    return True


def last_error(lib: ctypes.CDLL) -> str:
    buf = ctypes.create_string_buffer(512)
    lib.dq_last_error(buf, len(buf))
    return buf.value.decode("utf-8", "replace")


def to_fixed(value: Decimal, rounding: str | None = None) -> int:
    """Exact fixed-point value at 10^-8; ``rounding`` allows a strict-direction rounding."""
    if not value.is_finite():
        raise Unrepresentable(f"non-finite {value}")
    scaled = value.scaleb(8)
    if scaled != scaled.to_integral_value():
        if rounding is None:
            raise Unrepresentable(f"{value} has more than 8 decimals")
        scaled = scaled.to_integral_value(rounding)
    out = int(scaled)
    if abs(out) > _I64_MAX:
        raise Unrepresentable(f"{value} out of range")
    return out


def _join(hi: int, lo: int) -> int:
    return (hi << 64) | lo


class NativeRiskCore:
    """One engine's native checker; limits are copied in at construction."""

    def __init__(self, engine_id: EngineId, limits: RiskLimits, *, library: Path | None = None) -> None:
        self._lib = load(library)
        self.engine_id = engine_id
        self.limits_fingerprint = limits.fingerprint()
        c = _Limits(
            to_fixed(limits.max_risk_per_position),
            to_fixed(limits.max_daily_loss),
            to_fixed(limits.max_drawdown),
            to_fixed(limits.max_leverage),
            limits.max_open_positions,
            limits.max_consecutive_losses,
            to_fixed(limits.max_notional_usd),
            limits.max_data_staleness_ns,
            to_fixed(limits.max_price_deviation),
        )
        handle = self._lib.dq_risk_new(_ENGINE_CODE[engine_id], ctypes.byref(c))
        if not handle:
            raise ConfigurationError("NATIVE_LIMITS_REFUSED", last_error(self._lib))
        self._handle: int | None = handle
        self._order, self._account, self._verdict = _Order(), _Account(), _Verdict()  # reused

    def close(self) -> None:
        if getattr(self, "_handle", None):  # also when __init__ failed
            self._lib.dq_risk_free(self._handle)
            self._handle = None

    def __del__(self) -> None:
        self.close()

    def halt(self) -> None:
        if self._handle:
            self._lib.dq_risk_halt(self._handle)

    def check(
        self, order: OrderIntent, account: AccountState, now_ns: int
    ) -> tuple[RiskReason | None, Decimal, Decimal]:
        """(reason or None if accepted, notional, planned loss); raises ``Unrepresentable``."""
        if not self._handle:
            return RiskReason.CHECK_ERROR, Decimal(0), Decimal(0)
        o, a, v = self._order, self._account, self._verdict
        o.engine = _ENGINE_CODE[order.engine_id]
        o.side = _SIDE_CODE[order.side]
        o.quantity = to_fixed(order.quantity)
        o.entry_price = to_fixed(order.entry_price)
        o.fee_rate = to_fixed(order.fee_rate)
        stop, ref = order.stop_price, order.reference_price
        o.has_stop = stop is not None and stop.is_finite()
        o.stop_price = to_fixed(stop) if stop is not None and stop.is_finite() else 0
        o.has_reference = ref is not None and ref.is_finite()
        o.reference_price = to_fixed(ref) if ref is not None and ref.is_finite() else 0
        o.reduces_exposure = order.reduces_exposure
        a.engine = _ENGINE_CODE[account.engine_id]
        a.open_positions = account.open_positions
        a.consecutive_losses = account.consecutive_losses
        a.equity = to_fixed(account.equity, ROUND_FLOOR)
        a.start_of_day_equity = to_fixed(account.start_of_day_equity, ROUND_CEILING)
        a.peak_equity = to_fixed(account.peak_equity, ROUND_CEILING)
        a.gross_notional = to_fixed(account.gross_notional, ROUND_CEILING)
        a.last_data_available_ns = account.last_data_available_ns
        code = self._lib.dq_risk_check(
            self._handle, ctypes.byref(o), ctypes.byref(a), now_ns, ctypes.byref(v)
        )
        reason = REASONS[code] if code < len(REASONS) else RiskReason.CHECK_ERROR
        notional = Decimal(_join(v.notional_hi, v.notional_lo)).scaleb(-16)
        planned = Decimal(_join(v.planned_loss_hi, v.planned_loss_lo)).scaleb(-24)
        return reason, notional, planned


class DualRiskEngine(RiskEngine):
    """Python reference and native check on every order; accept only on exact agreement."""

    def __init__(self, engine_id: EngineId, limits: RiskLimits, *, library: Path | None = None) -> None:
        super().__init__(engine_id, limits)
        self.native = NativeRiskCore(engine_id, limits, library=library)
        self.divergences = 0
        self.last_divergence: str | None = None

    def halt(self) -> None:
        super().halt()
        self.native.halt()

    def check(self, order: OrderIntent, account: AccountState, now_ns: int) -> Result[RiskApproval]:  # noqa: PLR0911
        reference = super().check(order, account, now_ns)
        try:
            reason, notional, planned = self.native.check(order, account, now_ns)
        except Unrepresentable as exc:
            if not reference.ok:
                return reference  # already refused (e.g. a non-finite field)
            return Result.failure(
                Outcome.ORDER_REFUSED, RiskReason.CHECK_ERROR, f"NATIVE_UNREPRESENTABLE: {exc}"
            )
        except Exception as exc:  # fail closed on any binding defect
            return Result.failure(Outcome.ORDER_REFUSED, RiskReason.CHECK_ERROR, f"NATIVE_ERROR: {exc}")
        if reference.ok and reason is None and reference.value is not None:
            if reference.value.notional == notional and reference.value.planned_loss == planned:
                return reference
            py = reference.value
            detail = f"amounts python {py.notional}/{py.planned_loss} native {notional}/{planned}"
        elif not reference.ok and reason is not None and reference.reason_code == reason:
            return reference
        else:
            detail = f"python {reference.reason_code or 'ACCEPTED'} native {reason or 'ACCEPTED'}"
        self.divergences += 1
        self.last_divergence = detail
        if not reference.ok and reason is not None:
            return reference  # both refuse, for different reasons: keep the reference reason
        return Result.failure(Outcome.ORDER_REFUSED, RiskReason.CHECK_ERROR, f"NATIVE_DIVERGENCE: {detail}")


class ShmRing:
    """One end of a shared-memory SPSC ring (``native/dq_core/src/spsc.rs``)."""

    PRODUCER, CONSUMER = 0, 1

    def __init__(self, path: Path, role: int, *, library: Path | None = None) -> None:
        self._lib = load(library)
        handle = self._lib.dq_ring_open(str(path).encode(), role)
        if not handle:
            raise ConfigurationError("RING_OPEN_FAILED", last_error(self._lib))
        self._handle: int | None = handle
        self._buf = ctypes.create_string_buffer(1 << 20)  # preallocated receive buffer

    @staticmethod
    def create(path: Path, capacity: int, max_message: int, *, library: Path | None = None) -> None:
        lib = load(library)
        if lib.dq_ring_create(str(path).encode(), capacity, max_message) != 0:
            raise ConfigurationError("RING_CREATE_FAILED", last_error(lib))

    def push(self, data: bytes) -> bool:
        """False when full; raises on a message larger than the ring allows."""
        if not self._handle:
            raise ConfigurationError("RING_CLOSED", "ring closed")
        rc = self._lib.dq_ring_push(self._handle, data, len(data))
        if rc < 0:
            raise ConfigurationError("RING_PUSH_FAILED", last_error(self._lib))
        return bool(rc == 1)

    def pop(self) -> bytes | None:
        """Next message, or None when empty; a corrupt slot raises (the consumer must stop)."""
        if not self._handle:
            raise ConfigurationError("RING_CLOSED", "ring closed")
        n = self._lib.dq_ring_pop(self._handle, self._buf, len(self._buf))
        if n == -1:
            return None
        if n < 0:
            raise ConfigurationError("RING_CORRUPT" if n == -3 else "RING_POP_FAILED", f"code {n}")
        return ctypes.string_at(self._buf, n)

    def close(self) -> None:
        if getattr(self, "_handle", None):  # also when __init__ failed
            self._lib.dq_ring_free(self._handle)
            self._handle = None

    def __del__(self) -> None:
        self.close()
