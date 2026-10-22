"""Clock integrity guard (HFT document §5: PTP / IEEE 1588 time synchronisation).

Every decision timestamp in the audit trail is only as good as the local clock. Two
independent measurements are combined:

- **kernel discipline** (``adjtimex``): whether NTP/PTP is steering the clock and its
  maximum error bound; ``/sys/class/ptp`` lists PTP hardware clocks when the NIC has one;
- **venue cross-check**: local receive time minus the venue's own timestamp on each book. It
  includes one-way network latency, so it is an upper bound of the true offset.

A venue skew beyond ``max_clock_error_ns`` trips the kill switch (PLATFORM: every timestamp is
suspect). A kernel that reports a synchronised clock with a larger error bound trips too. A
kernel without any discipline (some virtual machines: the host keeps time) trips only when
``require_kernel_sync`` is set, which a production host with PTP must set; otherwise it is
reported once and the venue cross-check carries the guard.
"""

from __future__ import annotations

import ctypes
import ctypes.util
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from dualquant.risk.kill_switch import KillSwitch, Scope

STA_UNSYNC = 0x0040
TIME_ERROR = 5


class _Timex(ctypes.Structure):
    _fields_ = [  # struct timex layout on Linux x86-64 and arm64
        ("modes", ctypes.c_uint),
        ("offset", ctypes.c_long),
        ("freq", ctypes.c_long),
        ("maxerror", ctypes.c_long),
        ("esterror", ctypes.c_long),
        ("status", ctypes.c_int),
        ("constant", ctypes.c_long),
        ("precision", ctypes.c_long),
        ("tolerance", ctypes.c_long),
        ("time_sec", ctypes.c_long),
        ("time_usec", ctypes.c_long),
        ("tick", ctypes.c_long),
        ("ppsfreq", ctypes.c_long),
        ("jitter", ctypes.c_long),
        ("shift", ctypes.c_int),
        ("stabil", ctypes.c_long),
        ("jitcnt", ctypes.c_long),
        ("calcnt", ctypes.c_long),
        ("errcnt", ctypes.c_long),
        ("stbcnt", ctypes.c_long),
        ("tai", ctypes.c_int),
        ("_reserved", ctypes.c_int * 11),
    ]


@dataclass(frozen=True, slots=True)
class KernelClock:
    available: bool
    synchronized: bool
    max_error_ns: int | None
    est_error_ns: int | None
    ptp_devices: tuple[str, ...]


def read_kernel_clock(ptp_root: Path = Path("/sys/class/ptp")) -> KernelClock:
    """Read-only query (``modes = 0`` changes nothing)."""
    ptp = tuple(sorted(p.name for p in ptp_root.glob("ptp*"))) if ptp_root.exists() else ()
    name = ctypes.util.find_library("c")
    if name is None:
        return KernelClock(False, False, None, None, ptp)
    try:
        libc = ctypes.CDLL(name, use_errno=True)
        tx = _Timex()
        state = libc.adjtimex(ctypes.byref(tx))
    except (OSError, AttributeError):
        return KernelClock(False, False, None, None, ptp)
    if state < 0:
        return KernelClock(False, False, None, None, ptp)
    synced = state != TIME_ERROR and not tx.status & STA_UNSYNC
    return KernelClock(True, synced, tx.maxerror * 1000, tx.esterror * 1000, ptp)


class ClockGuard:
    def __init__(
        self,
        switch: KillSwitch,
        max_clock_error_ns: int,
        *,
        require_kernel_sync: bool = False,
        kernel: KernelClock | None = None,
        window: int = 5,
    ) -> None:
        if max_clock_error_ns <= 0:
            raise ValueError("max_clock_error_ns must be positive")
        self.switch, self.max_error_ns, self.require_kernel_sync = (
            switch,
            max_clock_error_ns,
            require_kernel_sync,
        )
        self._live_kernel = kernel is None  # re-read on every check unless a reading is injected
        self.kernel = kernel if kernel is not None else read_kernel_clock()
        self._skews: deque[int] = deque(maxlen=window)

    def check_kernel(self, now_ns: int) -> str | None:
        """Trip reason from the kernel clock state, or None (call at start and periodically)."""
        if self._live_kernel:
            self.kernel = read_kernel_clock()
        k = self.kernel
        reason = None
        if k.synchronized and k.max_error_ns is not None and k.max_error_ns > self.max_error_ns:
            reason = f"CLOCK_ERROR_BOUND: kernel max error {k.max_error_ns / 1e6:.1f} ms"
        elif self.require_kernel_sync and not k.synchronized:
            reason = "CLOCK_UNSYNCED: no NTP/PTP discipline on this host"
        if reason is not None:
            self.switch.trip(Scope.PLATFORM, "*", reason, now_ns)
        return reason

    def check_venue(self, local_receive_ns: int, venue_ns: int) -> str | None:
        """Trip when local receive time and the venue's timestamp disagree beyond the bound.

        Network latency only ever delays receipt, so a local clock *behind* the venue beyond
        the bound trips at once, while a clock ahead must stay beyond it for every one of the
        last ``window`` samples (the minimum filters a single slow packet, as NTP does)."""
        skew = local_receive_ns - venue_ns
        self._skews.append(skew)
        if skew < -self.max_error_ns:
            reason = f"CLOCK_SKEW: local clock {-skew / 1e6:.0f} ms behind the venue"
        elif len(self._skews) == self._skews.maxlen and min(self._skews) > self.max_error_ns:
            reason = f"CLOCK_SKEW: local clock at least {min(self._skews) / 1e6:.0f} ms ahead of the venue"
        else:
            return None
        self.switch.trip(Scope.PLATFORM, "*", reason, local_receive_ns)
        return reason
