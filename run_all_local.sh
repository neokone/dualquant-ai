#!/bin/bash
# local replay of the 18 pre-registered H-MM_XAU_DUKASCOPY jobs (GitHub Actions minutes exhausted).
# Resumable: a job whose result file exists is skipped; each result is copied to the shared folder.
PY=/root/.cache/pypoetry/virtualenvs/dualquant-Iii9LKSP-py3.13/bin/python
D=ticks/Dukascopy-Bank-SA_Dukascopy-demo-mt5-1
SHARE=/mnt/project-files/research/xau_dukascopy_mm
mkdir -p "$SHARE" logs
for f in "$SHARE"/xau_mt5_*ms_*.json; do [ -e "$f" ] && cp -n "$f" research/experiments/; done
for w in 2026-08-22 2026-08-29 2026-09-05 2026-09-12 2026-09-19 2026-09-26 2026-10-03 2026-10-10 2026-10-17; do
  for l in 0.1 50; do
    [ -e "research/experiments/xau_mt5_${l}ms_${w}.json" ] || echo "$w $l"
  done
done | xargs -P 3 -n 2 sh -c 'PYTHONPATH=src DQ_REQUIRE_NATIVE=1 '"$PY"' scripts/run_xau_ecn.py --mt5 '"$D"' --latency-ms $1 --week-from $0 > logs/$0_$1.log 2>&1; rc=$?; cp research/experiments/xau_mt5_$1ms_$0.json '"$SHARE"'/ 2>/dev/null; echo "$0 $1 exit $rc" >> logs/all.log'
