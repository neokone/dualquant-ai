from __future__ import annotations

from pathlib import Path

from dualquant.ops.host_check import Status, check_host, current_affinity, parse_cpu_list, pin_to


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


TUNED = {
    "proc/cmdline": "BOOT_IMAGE=/vmlinuz isolcpus=managed_irq,domain,2-15 nohz_full=2-15 rcu_nocbs=2-15 "
    "intel_idle.max_cstate=0 transparent_hugepage=never hugepages=1024",
    "sys/devices/system/cpu/online": "0-15",
    "sys/devices/system/cpu/smt/active": "0",
    "sys/devices/system/cpu/cpu0/cpufreq/scaling_governor": "performance",
    "sys/devices/system/cpu/cpu1/cpufreq/scaling_governor": "performance",
    "sys/kernel/mm/transparent_hugepage/enabled": "always madvise [never]",
    "proc/meminfo": "MemTotal: 1 kB\nHugePages_Total:    1024\n",
    "proc/sys/vm/swappiness": "0",
    "sys/class/ptp/ptp0/clock_name": "ena-ptp",
}


def test_cpu_lists() -> None:
    assert parse_cpu_list("managed_irq,domain,2-5,8,10-11") == {2, 3, 4, 5, 8, 10, 11}
    assert parse_cpu_list("") == set()


def test_a_tuned_host_passes_everything(tmp_path: Path) -> None:
    checks = check_host(_tree(tmp_path, TUNED))
    assert {c.status for c in checks} == {Status.PASS}, [c for c in checks if c.status is not Status.PASS]


def test_each_missing_setting_fails_and_absent_files_are_unknown(tmp_path: Path) -> None:
    files = {
        **TUNED,
        "proc/cmdline": "BOOT_IMAGE=/vmlinuz isolcpus=2-15 nohz_full=2-7",
        "sys/devices/system/cpu/cpu1/cpufreq/scaling_governor": "powersave",
        "sys/kernel/mm/transparent_hugepage/enabled": "[always] madvise never",
        "proc/sys/vm/swappiness": "60",
    }
    del files["sys/devices/system/cpu/smt/active"]
    by_name = {c.name: c.status for c in check_host(_tree(tmp_path, files))}
    assert by_name["isolated cores (isolcpus)"] is Status.PASS
    assert by_name["nohz_full covers the isolated cores"] is Status.FAIL  # 8-15 left ticking
    assert by_name["rcu_nocbs covers the isolated cores"] is Status.FAIL
    assert by_name["deep C-states disabled"] is Status.FAIL
    assert by_name["CPU governor performance"] is Status.FAIL
    assert by_name["transparent huge pages off"] is Status.FAIL
    assert by_name["swapping minimised"] is Status.FAIL
    assert by_name["hyper-threading (SMT) off"] is Status.UNKNOWN  # never reported as PASS


def test_pinning_round_trip() -> None:
    before = current_affinity()
    assert before
    one = {min(before)}
    try:
        assert pin_to(one) == one
    finally:
        pin_to(before)
