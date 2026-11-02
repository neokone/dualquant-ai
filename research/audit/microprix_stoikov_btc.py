"""H-MICROPRIX_STOIKOV_BTC_OKX (docs/research/PREREG_MICROPRIX_STOIKOV_BTC.md).

Run: python -I research/audit/microprix_stoikov_btc.py okx|binance <session_dir>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from dualquant.data import top_of_book as tob
from dualquant.research import microprice_stoikov as mp

TICK, STEP_NS = 0.1, 100_000_000
H = {"1s": 10, "5s": 50, "30s": 300}


def grille(q: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    ok = np.isfinite(q["bid"])
    t = q["t"][ok]
    grid = np.arange(t[0] - t[0] % STEP_NS + STEP_NS, t[-1], STEP_NS)
    i = np.searchsorted(t, grid, side="right") - 1
    return {k: q[k][ok][i] for k in ("bid", "ask", "bid_qty", "ask_qty")} | {"t": grid}


def evaluer(m: mp.MicroPriceModel, g: dict[str, np.ndarray], imb: np.ndarray, tick: float) -> dict:
    mid = (g["bid"] + g["ask"]) / 2
    spr = (g["ask"] - g["bid"]) / tick
    w = (g["bid"] * g["ask_qty"] + g["ask"] * g["bid_qty"]) / (g["bid_qty"] + g["ask_qty"])
    adj = m.adjustment(imb, spr) * tick
    out = {
        "part_etats_couverts": round(float(np.isfinite(adj).mean()), 4),
        "abs_g_moyen_usdt": round(float(np.nanmean(np.abs(adj))), 5),
        "demi_ecart_moyen_usdt": round(float(np.mean(g["ask"] - g["bid"]) / 2), 5),
    }
    for nom, h in H.items():
        fut = mid[h:]
        ok = np.isfinite(adj[:-h])
        e = {"mid": fut - mid[:-h], "mid_pondere": fut - w[:-h], "stoikov": fut - (mid[:-h] + adj[:-h])}
        out[nom] = {k: float(np.mean(v[ok] ** 2)) for k, v in e.items()}
        out[nom]["stoikov_bat_les_deux"] = out[nom]["stoikov"] < min(out[nom]["mid"], out[nom]["mid_pondere"])
    return out


def main() -> int:
    venue, d = sys.argv[1], Path(sys.argv[2])
    if venue == "okx":
        q = tob.okx_quotes(d / "frames.bin", "BTC-USDT").arrays()
    else:
        q = tob.binance_quotes(d / "frames.bin", "BTCUSDT").arrays()
    tick = TICK if venue == "okx" else 0.01
    g = grille(q)
    n = len(g["t"])
    cut = int(n * 0.6)
    dev = {k: v[:cut] for k, v in g.items()}
    test = {k: v[cut:] for k, v in g.items()}
    m = mp.fit(dev["bid"], dev["ask"], dev["bid_qty"], dev["ask_qty"], tick, n_spread=1)
    imb_test = test["bid_qty"] / (test["bid_qty"] + test["ask_qty"])
    rng = np.random.default_rng(20261102)
    perm = rng.permutation(cut)
    mp_placebo = mp.fit(dev["bid"], dev["ask"], dev["bid_qty"][perm], dev["ask_qty"][perm], tick, n_spread=1)
    out = {
        "pas": n,
        "debut_ns": int(g["t"][0]),
        "fin_ns": int(g["t"][-1]),
        "lieu": venue,
        "part_mouvements_gardes": round(m.kept_move_share, 4),
        "g_ticks_ecart1": np.round(m.g, 4).tolist(),
        "obs_par_etat": m.counts.astype(int).tolist(),
        "test": evaluer(m, test, imb_test, tick),
        "placebo_imbalance_permutee": evaluer(mp_placebo, test, imb_test, tick),
        "cout_taker_okx_0.10pct_usdt": round(float(np.mean(test["ask"]) * 0.001), 2),
    }
    print(json.dumps(out, indent=1))
    Path(f"research/audit/microprix_stoikov_btc_{venue}.json").write_text(json.dumps(out, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
