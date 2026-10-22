#!/usr/bin/env bash
# Low-latency host tuning for a DualQuant execution server (HFT document §5.3).
#
# Target: a dedicated bare-metal Linux host (OCI BM.Standard3.64 / AWS c6in.metal or similar)
# with GRUB and systemd. NEVER run it on a shared machine, a laptop or a container: it
# reserves cores, disables power saving and reboots are needed for the kernel parameters.
#
# Default is a dry run that prints every change. --apply performs them (root required).
# Verify afterwards, after the reboot, with: poetry run python -I scripts/check_host.py --strict
#
# Usage: deploy/host/tune_host.sh [--apply] [--isolate 2-15] [--hugepages-2m 1024]
set -euo pipefail

APPLY=0
ISOLATE=""
HUGEPAGES=1024  # 2 MB pages = 2 GB

while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) APPLY=1 ;;
    --isolate) ISOLATE="$2"; shift ;;
    --hugepages-2m) HUGEPAGES="$2"; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

NCPU=$(nproc --all)
if [[ "$NCPU" -lt 4 ]]; then
  echo "refused: $NCPU CPUs; at least 4 are needed to keep housekeeping cores free" >&2
  exit 1
fi
if [[ -z "$ISOLATE" ]]; then
  # keep CPUs 0-1 for the kernel, interrupts and housekeeping; isolate the rest
  ISOLATE="2-$((NCPU - 1))"
fi
if ! [[ "$ISOLATE" =~ ^[0-9]+(-[0-9]+)?(,[0-9]+(-[0-9]+)?)*$ ]]; then
  echo "refused: --isolate must be a CPU list such as 2-15 or 2,4-7" >&2
  exit 2
fi
if [[ -f /.dockerenv ]] || grep -qa container= /proc/1/environ 2>/dev/null; then
  echo "refused: this looks like a container; tune the host itself" >&2
  exit 1
fi

run() {
  if [[ "$APPLY" -eq 1 ]]; then
    echo "+ $*"
    "$@"
  else
    echo "[dry-run] $*"
  fi
}

write() {  # write <file> <content>
  if [[ "$APPLY" -eq 1 ]]; then
    echo "+ write $1"
    printf '%s\n' "$2" > "$1"
  else
    echo "[dry-run] write $1:"
    printf '    %s\n' "$2"
  fi
}

if [[ "$APPLY" -eq 1 && "$EUID" -ne 0 ]]; then
  echo "refused: --apply needs root" >&2
  exit 1
fi

KERNEL_ARGS="isolcpus=managed_irq,domain,${ISOLATE} nohz_full=${ISOLATE} rcu_nocbs=${ISOLATE} \
irqaffinity=0-1 intel_idle.max_cstate=0 processor.max_cstate=1 idle=poll \
transparent_hugepage=never hugepagesz=2M hugepages=${HUGEPAGES} nosmt mitigations=auto \
skew_tick=1 tsc=reliable nowatchdog nmi_watchdog=0"

echo "== kernel command line (takes effect after a reboot)"
write /etc/default/grub.d/90-dualquant.cfg "GRUB_CMDLINE_LINUX_DEFAULT=\"\${GRUB_CMDLINE_LINUX_DEFAULT} ${KERNEL_ARGS}\""
if command -v update-grub >/dev/null 2>&1; then
  run update-grub
elif command -v grub2-mkconfig >/dev/null 2>&1; then
  run grub2-mkconfig -o /boot/grub2/grub.cfg
else
  echo "warning: no update-grub or grub2-mkconfig found; regenerate the GRUB config by hand" >&2
fi

echo "== runtime settings (immediate, and persisted)"
write /etc/sysctl.d/90-dualquant.conf "vm.swappiness = 0
vm.stat_interval = 120
kernel.numa_balancing = 0
net.core.busy_poll = 50
net.core.busy_read = 50
net.core.netdev_max_backlog = 250000
net.ipv4.tcp_low_latency = 1"
run sysctl --system

if command -v cpupower >/dev/null 2>&1; then
  run cpupower frequency-set -g performance
else
  for gov in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    [[ -e "$gov" ]] && write "$gov" performance
  done
fi

echo "== interrupts stay on the housekeeping cores"
if systemctl list-unit-files irqbalance.service >/dev/null 2>&1; then
  run systemctl disable --now irqbalance
fi

echo "== clock: chrony disciplined by PTP when the NIC has a hardware clock"
if compgen -G "/sys/class/ptp/ptp*" >/dev/null; then
  CHRONY_DIR=/etc/chrony/conf.d
  [[ -d /etc/chrony.d ]] && CHRONY_DIR=/etc/chrony.d
  write "$CHRONY_DIR/90-dualquant.conf" "refclock PHC /dev/ptp0 poll 0 dpoll -2 offset 0 prefer
makestep 0.1 3
rtcsync"
else
  echo "note: no PTP hardware clock; chrony keeps NTP (set require_kernel_sync only with PTP)"
fi
if systemctl list-unit-files chronyd.service >/dev/null 2>&1; then
  run systemctl enable --now chronyd
else
  run systemctl enable --now chrony
fi

echo
if [[ "$APPLY" -eq 1 ]]; then
  echo "done. Reboot, then run: poetry run python -I scripts/check_host.py --strict"
  echo "Pin the trading loop to an isolated core: scripts/run_paper.py --cpu <core>"
else
  echo "dry run only; nothing was changed. Re-run with --apply as root on the target host."
fi
