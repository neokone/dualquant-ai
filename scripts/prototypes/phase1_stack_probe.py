"""Prototype Phase 1 : vérifie l'installation et un aller-retour minimal des briques candidates.

Données 100 % synthétiques (marche aléatoire, seed 0) : test logiciel uniquement,
aucune valeur de performance de marché.
Usage : python scripts/prototypes/phase1_stack_probe.py
"""

import importlib.metadata as md
import tempfile
import time

import numpy as np
import pandas as pd

PACKAGES = [
    "nautilus_trader",
    "arcticdb",
    "duckdb",
    "pandas",
    "numpy",
    "pydantic",
    "statsmodels",
    "scikit-learn",
    "hmmlearn",
    "langgraph",
]


def main() -> int:
    for name in PACKAGES:
        print(f"{name}=={md.version(name)}")

    import arcticdb as adb

    root = tempfile.mkdtemp(prefix="dq_probe_")
    lib = adb.Arctic(f"lmdb://{root}").get_library("probe", create_if_missing=True)
    idx = pd.date_range("2024-01-01", periods=1_000_000, freq="s", tz="UTC")
    frame = pd.DataFrame({"px": np.random.default_rng(0).normal(size=len(idx)).cumsum()}, index=idx)
    t0 = time.perf_counter()
    lib.write("SYNTH", frame)
    t1 = time.perf_counter()
    part = lib.read("SYNTH", date_range=(idx[1000], idx[2000])).data
    t2 = time.perf_counter()
    assert len(part) == 1001 and part.index.tz is not None
    print(f"arcticdb lmdb: write 1e6 rows {t1 - t0:.3f}s, range read {t2 - t1:.4f}s")

    import duckdb
    from nautilus_trader.backtest.engine import BacktestEngine  # noqa: F401

    assert duckdb.sql("select 42").fetchone() == (42,)
    print("nautilus_trader import ok, duckdb ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
