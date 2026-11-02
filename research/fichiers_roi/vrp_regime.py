"""Banc H-VRP_REGIME (addendum du pré-enregistrement) : vol réalisée vs implicite -> momentum ou retour VWAP."""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

import archi_roi as A
import ea_replay


def iv_serie(b, actif):
    if actif == "XAU":
        g = pd.read_csv("data/gvz.csv")
        g.columns = ["date", "iv"]
        g["iv"] = pd.to_numeric(g["iv"], errors="coerce")
        g = g.dropna()
        # clôture du jour US précédent : disponible à partir du jour suivant
        g["dispo"] = (pd.to_datetime(g["date"]) + pd.Timedelta(days=1)).dt.tz_localize("America/New_York")
        cle = g["dispo"].astype("int64") // 10**9
        idx = np.searchsorted(cle.to_numpy(), b.t.to_numpy(), side="right") - 1
        iv = np.where(idx >= 0, g["iv"].to_numpy()[np.clip(idx, 0, None)], np.nan)
        return iv / 100, 252 * 276
    dv = pd.DataFrame(json.load(open("data/dvol.json")), columns=["ts", "o", "h", "l", "c"]).drop_duplicates("ts")
    dv = dv.sort_values("ts")
    dispo = (dv.ts.to_numpy() // 1000) + 3600       # clôture de l'heure : connue à la fin de l'heure
    idx = np.searchsorted(dispo, b.t.to_numpy(), side="right") - 1
    iv = np.where(idx >= 0, dv.c.to_numpy()[np.clip(idx, 0, None)], np.nan)
    return iv / 100, 365 * 288


def simuler(b, cout_fn, inverse=False, hasard=None):
    o, h, l, c = (b[k].to_numpy() for k in ("o", "h", "l", "c"))
    mn, jour, t = b.mn.to_numpy(), b.jour.to_numpy(), b.t.to_numpy()
    rv, iv, z, atr, vw, rth = (b[k].to_numpy() for k in ("rv", "iv", "z24", "atr", "vwap", "rth"))
    trades, i, N = [], 30, len(b) - 2
    while i < N:
        if not rth[i] or mn[i] >= 955 or np.isnan(atr[i]) or np.isnan(rv[i]) or np.isnan(iv[i]) \
                or t[i + 1] - t[i] != 300 or t[i] - t[i - 12] != 3600:
            i += 1
            continue
        s, mode = 0, None
        if rv[i] > iv[i]:
            s, mode = int(np.sign(c[i] - c[i - 12])), "mom"
        elif not np.isnan(z[i]) and abs(z[i]) >= 2:
            s, mode = (-1 if z[i] > 0 else 1), "mr"
        if not s:
            i += 1
            continue
        if hasard is not None:
            s = 1 if hasard.random() < 0.5 else -1
        elif inverse:
            s = -s
        e = o[i + 1]
        stop = e - s * 1.5 * atr[i]
        fin = i + 1 + 12
        j, sortie = i + 1, None
        while j < len(b) - 1:
            if j > i + 1 and t[j] - t[j - 1] != 300:
                sortie = o[j]
                break
            if (l[j] <= stop) if s == 1 else (h[j] >= stop):
                sortie = o[j] if ((o[j] <= stop) if s == 1 else (o[j] >= stop)) else stop
                break
            if mode == "mr" and not np.isnan(vw[j]) and ((c[j] >= vw[j]) if s == 1 else (c[j] <= vw[j])):
                sortie = c[j]
                break
            if j >= fin or mn[j] >= 955 or jour[j] != jour[i]:
                sortie = c[j]
                break
            j += 1
        if sortie is None:
            break
        brut = (sortie - e) * s
        cout = cout_fn(e, b.sp.iat[i + 1])
        trades.append((int(t[i + 1]), mode, s, brut, cout, brut - cout))
        i = j + 1
    return pd.DataFrame(trades, columns=["t", "mode", "s", "brut", "cout", "net"])


if __name__ == "__main__":
    actif = sys.argv[1]
    d, spec = ea_replay.charger(actif)
    b = A.preparer(A.m5(d, actif))
    b["iv"], npa = iv_serie(b, actif)
    r = np.log(b.c).diff()
    r = r.where(b.t.diff() == 300)
    b["rv"] = np.sqrt((r ** 2).rolling(12).sum() * npa / 12)
    S = b.c - b.vwap
    b["z24"] = S / S.rolling(24).std()
    out = {"actif": actif, "part_rv_sup_iv_rth": round(float((b.rv > b.iv)[b.rth].mean()), 3)}
    if actif == "XAU":
        couts, coupure = {"dukascopy": lambda e, sp: sp + 0.40}, 2024
    else:
        couts = {"binance_taker_0.10pct": lambda e, sp: e * 0.0010, "maker_0.04pct": lambda e, sp: e * 0.0004,
                 "mt5_dukascopy": lambda e, sp: 59.0}
        coupure = 2025
    for nom, fn in couts.items():
        out[nom] = {"regle": A.stats(simuler(b, fn), coupure),
                    "placebo_inverse": A.stats(simuler(b, fn, inverse=True), coupure),
                    "placebo_hasard": A.stats(simuler(b, fn, hasard=np.random.default_rng(20261102)), coupure)}
        print(nom, json.dumps(out[nom]["regle"], ensure_ascii=False), flush=True)
        print("  inverse", json.dumps(out[nom]["placebo_inverse"]["tout"]), flush=True)
    print("part RV>IV", out["part_rv_sup_iv_rth"])
    json.dump(out, open(f"vrp_{actif}.json", "w"), indent=1, ensure_ascii=False, default=str)
