from __future__ import annotations

from pathlib import Path

from dualquant.config.models import DualQuantConfig
from dualquant.risk.clock_guard import ClockGuard, KernelClock, read_kernel_clock
from dualquant.risk.kill_switch import KillSwitch, PositionPolicy, Scope

MS = 1_000_000
SYNCED = KernelClock(True, True, 5 * MS, 1 * MS, ("ptp0",))
UNSYNCED = KernelClock(True, False, 16_000 * MS, 16_000 * MS, ())


def guard(kernel: KernelClock = SYNCED, *, require: bool = False) -> ClockGuard:
    return ClockGuard(
        KillSwitch(PositionPolicy.KEEP_PROTECTIVE_STOPS),
        1000 * MS,
        require_kernel_sync=require,
        kernel=kernel,
    )


def test_protected_clock_limits(config: DualQuantConfig) -> None:
    p = config.risk_platform
    assert p.max_clock_error_ns == 1000 * MS and p.require_kernel_sync is False


def test_kernel_states() -> None:
    assert guard().check_kernel(1) is None
    assert guard(UNSYNCED).check_kernel(1) is None  # VM without discipline: venue check carries it
    g = guard(UNSYNCED, require=True)
    assert g.check_kernel(1) is not None and g.switch.blocking([]) is not None
    loose = guard(KernelClock(True, True, 1500 * MS, 900 * MS, ()))
    reason = loose.check_kernel(1)
    assert reason is not None and reason.startswith("CLOCK_ERROR_BOUND")
    trip = loose.switch.blocking([(Scope.ENGINE, "ENGINE_A_CRYPTO")])
    assert trip is not None and trip.scope is Scope.PLATFORM


def test_one_slow_packet_does_not_trip_but_a_persistent_offset_does() -> None:
    g = guard()
    venue = 10_000 * MS
    for lag in (300, 2500, 400, 350, 320):  # one packet 2.5 s late
        assert g.check_venue(venue + lag * MS, venue) is None
    for _ in range(4):
        assert g.check_venue(venue + 1200 * MS, venue) is None  # window still holds 350 / 320
    assert g.check_venue(venue + 1200 * MS, venue) is not None  # five samples all > 1 s


def test_a_clock_behind_the_venue_trips_at_once() -> None:
    g = guard()
    reason = g.check_venue(10_000 * MS, 11_500 * MS)
    assert reason is not None and "behind" in reason


def test_reading_this_host_never_raises(tmp_path: Path) -> None:
    k = read_kernel_clock(tmp_path)  # no PTP device directory here
    assert k.ptp_devices == () and (k.available or not k.synchronized)
