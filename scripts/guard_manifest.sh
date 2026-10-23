#!/usr/bin/env sh
# Regenerate config/guarded_files.sha256. Run only for a reviewed change to a guarded file,
# and commit the manifest in the same pull request as that change.
set -eu
cd "$(dirname "$0")/.."
{
  echo "# SHA-256 of files research code may not alter (spec §12.3). Regenerate: scripts/guard_manifest.sh"
  sha256sum \
    config/risk_limits.yaml \
    src/dualquant/config/models.py \
    src/dualquant/risk/risk_engine.py \
    src/dualquant/risk/native.py \
    native/dq_core/src/risk.rs \
    native/dq_core/src/mm.rs \
    src/dualquant/risk/mm_guard.py \
    src/dualquant/engines/order_gate.py \
    src/dualquant/research/registry.py \
    src/dualquant/research/ablation.py \
    src/dualquant/research/guards.py \
    research/protocols/PAPER-V1.yaml \
    tests/unit/test_risk_engine.py \
    tests/causal_time/test_causal_guard.py \
    tests/isolation/test_engine_isolation.py \
    tests/isolation/test_engine_runs_isolation.py
} > config/guarded_files.sha256
