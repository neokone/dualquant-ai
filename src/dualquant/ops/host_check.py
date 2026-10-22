"""Read-only verification of a low-latency execution host (HFT document §5.3).

Checks what ``deploy/host/tune_host.sh`` configures, from ``/proc`` and ``/sys`` only (nothing
is changed): isolated cores, SMT off, deep C-states disabled, ``performance`` governor,
transparent huge pages off and explicit huge pages reserved, swap behaviour, and a
disciplined clock with a PTP hardware clock. Every probe takes the filesystem root as a
parameter, so it is tested against a fabricated tree.

Each check is PASS, FAIL or UNKNOWN (the file does not exist on this kernel or in a virtual
machine that hides it). UNKNOWN is never reported as PASS.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class Status(StrEnum):
    PASS = "PASS"  # noqa: S105 (a check verdict, not a password)
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    status: Status
    observed: str
    expected: str


def _read(root: Path, rel: str) -> str | None:
    try:
        return (root / rel).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def parse_cpu_list(text: str) -> set[int]:
    """Kernel CPU list syntax: ``2-5,8,10-11``; flags such as ``managed_irq,`` are skipped."""
    cpus: set[int] = set()
    for raw in text.split(","):
        part = raw.strip()
        if not part or not part[0].isdigit():
            continue
        lo, _, hi = part.partition("-")
        cpus.update(range(int(lo), int(hi or lo) + 1))
    return cpus


def _cmdline(root: Path) -> dict[str, str]:
    raw = _read(root, "proc/cmdline") or ""
    out = {}
    for token in raw.split():
        key, _, value = token.partition("=")
        out[key] = value
    return out


def check_host(root: Path = Path("/"), *, min_isolated: int = 2) -> list[Check]:
    checks: list[Check] = []
    cmd = _cmdline(root)
    present = _read(root, "proc/cmdline") is not None

    iso = parse_cpu_list(cmd.get("isolcpus", ""))
    n_cpu = len(parse_cpu_list(_read(root, "sys/devices/system/cpu/online") or ""))
    checks.append(
        Check(
            "isolated cores (isolcpus)",
            Status.UNKNOWN if not present else (Status.PASS if len(iso) >= min_isolated else Status.FAIL),
            f"{sorted(iso) or 'none'} of {n_cpu or '?'} online",
            f">= {min_isolated} cores, housekeeping cores left free",
        )
    )
    for key in ("nohz_full", "rcu_nocbs"):
        cores = parse_cpu_list(cmd.get(key, ""))
        ok = bool(iso) and iso <= cores
        checks.append(
            Check(
                f"{key} covers the isolated cores",
                Status.UNKNOWN if not present else (Status.PASS if ok else Status.FAIL),
                cmd.get(key, "absent"),
                "superset of isolcpus",
            )
        )

    smt = _read(root, "sys/devices/system/cpu/smt/active")
    checks.append(
        Check(
            "hyper-threading (SMT) off",
            Status.UNKNOWN if smt is None else (Status.PASS if smt == "0" else Status.FAIL),
            "unknown" if smt is None else f"active={smt}",
            "active=0",
        )
    )

    cstate = cmd.get("intel_idle.max_cstate") or cmd.get("processor.max_cstate")
    checks.append(
        Check(
            "deep C-states disabled",
            Status.UNKNOWN if not present else (Status.PASS if cstate in ("0", "1") else Status.FAIL),
            cstate or "absent",
            "intel_idle.max_cstate=0 or processor.max_cstate<=1",
        )
    )

    governors = {
        _read(root, f"sys/devices/system/cpu/{d.name}/cpufreq/scaling_governor")
        for d in (root / "sys/devices/system/cpu").glob("cpu[0-9]*")
    } - {None}
    checks.append(
        Check(
            "CPU governor performance",
            Status.UNKNOWN
            if not governors
            else (Status.PASS if governors == {"performance"} else Status.FAIL),
            ",".join(sorted(g for g in governors if g)) or "no cpufreq",
            "performance on every core",
        )
    )

    thp = _read(root, "sys/kernel/mm/transparent_hugepage/enabled")
    selected = None if thp is None else thp[thp.find("[") + 1 : thp.find("]")]
    checks.append(
        Check(
            "transparent huge pages off",
            Status.UNKNOWN if selected is None else (Status.PASS if selected == "never" else Status.FAIL),
            selected or "unknown",
            "never",
        )
    )

    meminfo = _read(root, "proc/meminfo") or ""
    huge = next(
        (int(line.split()[1]) for line in meminfo.splitlines() if line.startswith("HugePages_Total:")), None
    )
    checks.append(
        Check(
            "explicit huge pages reserved",
            Status.UNKNOWN if huge is None else (Status.PASS if huge > 0 else Status.FAIL),
            "unknown" if huge is None else str(huge),
            "> 0 (2 MB or 1 GB pages)",
        )
    )

    swappiness = _read(root, "proc/sys/vm/swappiness")
    checks.append(
        Check(
            "swapping minimised",
            Status.UNKNOWN
            if swappiness is None
            else (Status.PASS if swappiness.isdigit() and int(swappiness) <= 1 else Status.FAIL),
            swappiness or "unknown",
            "vm.swappiness <= 1",
        )
    )

    ptp = (
        sorted(p.name for p in (root / "sys/class/ptp").glob("ptp*"))
        if (root / "sys/class/ptp").exists()
        else []
    )
    checks.append(
        Check(
            "PTP hardware clock present",
            Status.PASS if ptp else (Status.UNKNOWN if not (root / "sys/class").exists() else Status.FAIL),
            ",".join(ptp) or "none",
            "at least one /sys/class/ptp device (NIC hardware timestamping)",
        )
    )
    return checks


def current_affinity() -> set[int] | None:
    try:
        return set(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return None


def pin_to(cpus: set[int]) -> set[int]:
    """Pin this process to ``cpus`` (an isolated core for the trading loop); returns the result."""
    if not cpus:
        raise ValueError("no CPU given")
    os.sched_setaffinity(0, cpus)
    return set(os.sched_getaffinity(0))
