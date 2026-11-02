"""Banc H-ARCHI_FICHIERS_ROI : régime ADF/OU -> VWAP RTH -> retour à la moyenne ou ORB 15 min.

Règles : docs/PREREG_ARCHI_FICHIERS_ROI.md (écrites avant calcul).
Usage : python archi_roi.py XAU|BTC
"""
from __future__ import annotations

import json
import sys
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import ea_replay

NY = ZoneInfo("America/New_York")
W = 60


def m5(d, actif):
    vol = d["tick_volume"] if actif == "XAU" else d["v"]
    x = pd.DataFrame({"t": d["t"] // 300 * 300, "o": d["open"], "h": d["high"], "l": d["low"],
                      "c": d["close"], "v": vol.astype(float), "sp": d["sp"]})
    g = x.groupby("t")
    b = pd.DataFrame({"o": g.o.first(), "h": g.h.max(), "l": g.l.min(), "c": g.c.last(),
                      "v": g.v.sum(), "sp": g.sp.first()}).reset_index()
    loc = pd.to_datetime(b.t, unit="s", utc=True).dt.tz_convert(NY)
    b["jour"] = loc.dt.date
    b["mn"] = loc.dt.hour * 60 + loc.dt.minute          # minute locale NY du début de barre
    return b


def preparer(b):
    rth = (b.mn >= 570) & (b.mn < 960)
    tp = (b.h + b.l + b.c) / 3
    pv = (tp * b.v).where(rth, 0.0)
    vv = b.v.where(rth, 0.0)
    cle = b.jour
    b["vwap"] = pv.groupby(cle).cumsum() / vv.groupby(cle).cumsum().replace(0, np.nan)
    b.loc[~rth, "vwap"] = np.nan
    S = b.c - b.vwap
    dS = S.diff()
    S1 = S.shift()
    # régression glissante dS = a + b S1 sur W barres (dans la séance)
    n = S1.rolling(W).count()
    sx, sy = S1.rolling(W).sum(), dS.rolling(W).sum()
    sxx, sxy = (S1 * S1).rolling(W).sum(), (S1 * dS).rolling(W).sum()
    vx = sxx - sx * sx / n
    beta = (sxy - sx * sy / n) / vx
    alpha = (sy - beta * sx) / n
    syy = (dS * dS).rolling(W).sum()
    sse = syy - 2 * alpha * sy - 2 * beta * sxy + n * alpha ** 2 + 2 * alpha * beta * sx + beta ** 2 * sxx
    se_b = np.sqrt((sse / (n - 2)).clip(lower=0) / vx)
    b["tb"] = beta / se_b
    b["hl"] = np.log(2) / (-beta)
    b["range"] = (b.tb < -2.86) & (b.hl > 0) & (b.hl <= 12)
    b["z"] = S / S.rolling(W).std()
    tr = np.maximum(b.h - b.l, np.maximum((b.h - b.c.shift()).abs(), (b.l - b.c.shift()).abs()))
    b["atr"] = tr.rolling(14).mean()
    b["rth"] = rth
    return b


def simuler(b, cout_fn, inverse=False, hasard=None):
    o, h, l, c = b.o.to_numpy(), b.h.to_numpy(), b.l.to_numpy(), b.c.to_numpy()
    mn, jour = b.mn.to_numpy(), b.jour.to_numpy()
    z, rg, atr, vw, rth = (b[k].to_numpy() for k in ("z", "range", "atr", "vwap", "rth"))
    t = b.t.to_numpy()
    trades = []
    i, N = W + 20, len(b) - 2
    or_h = or_l = None
    or_jour = None
    orb_fait = None
    while i < N:
        if jour[i] != or_jour:
            or_jour, or_h, or_l = jour[i], None, None
        if 570 <= mn[i] < 585:
            or_h = h[i] if or_h is None else max(or_h, h[i])
            or_l = l[i] if or_l is None else min(or_l, l[i])
        if not rth[i] or mn[i] >= 955 or np.isnan(atr[i]) or t[i + 1] - t[i] != 300:
            i += 1
            continue
        s, mode = 0, None
        if rg[i] and not np.isnan(z[i]) and abs(z[i]) >= 2:
            s, mode = (-1 if z[i] > 0 else 1), "mr"
        elif (not rg[i]) and or_h is not None and mn[i] >= 585 and orb_fait != jour[i]:
            if c[i] > or_h and c[i] > vw[i]:
                s, mode = 1, "orb"
            elif c[i] < or_l and c[i] < vw[i]:
                s, mode = -1, "orb"
        if not s:
            i += 1
            continue
        if mode == "orb":
            orb_fait = jour[i]
        if hasard is not None:
            s = 1 if hasard.random() < 0.5 else -1
        elif inverse:
            s = -s
        e = o[i + 1]
        if mode == "mr":
            stop = e - s * 1.5 * atr[i]
            cible, fin = None, i + 1 + 12
        else:
            bord = or_l if s == 1 else or_h
            stop = bord if abs(e - bord) <= 1.5 * atr[i] else e - s * 1.5 * atr[i]
            if (stop - e) * s >= 0:
                i += 1
                continue
            cible, fin = e + s * 2 * abs(e - stop), None
        j = i + 1
        sortie = None
        while j < len(b) - 1:
            if j > i + 1 and t[j] - t[j - 1] != 300:
                sortie = o[j]
                break
            if (l[j] <= stop) if s == 1 else (h[j] >= stop):
                sortie = o[j] if ((o[j] <= stop) if s == 1 else (o[j] >= stop)) else stop
                break
            if cible is not None and ((h[j] >= cible) if s == 1 else (l[j] <= cible)):
                sortie = cible
                break
            if mode == "mr" and not np.isnan(vw[j]) and ((c[j] >= vw[j]) if s == 1 else (c[j] <= vw[j])):
                sortie = c[j]
                break
            if (fin is not None and j >= fin) or mn[j] >= 955 or jour[j] != jour[i]:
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


def stats(df, coupure):
    if df.empty:
        return {"n": 0}
    df = df.assign(an=pd.to_datetime(df.t, unit="s").dt.year)
    def un(x):
        se = x.net.std(ddof=1) / np.sqrt(len(x)) if len(x) > 1 else np.nan
        return {"n": len(x), "net_moy": round(float(x.net.mean()), 4), "brut_moy": round(float(x.brut.mean()), 4),
                "t": round(float(x.net.mean() / se), 2) if se and se > 0 else None,
                "gagnants": round(float((x.net > 0).mean()), 3)}
    par_an = df.groupby("an").net.sum()
    return {"tout": un(df), "dev": un(df[df.an < coupure]), "test": un(df[df.an >= coupure]),
            "mr": un(df[df["mode"] == "mr"]) if (df["mode"] == "mr").any() else None,
            "orb": un(df[df["mode"] == "orb"]) if (df["mode"] == "orb").any() else None,
            "annees_positives": f"{int((par_an > 0).sum())}/{len(par_an)}",
            "net_par_an": {int(k): round(float(v), 2) for k, v in par_an.items()}}


if __name__ == "__main__":
    actif = sys.argv[1]
    d, spec = ea_replay.charger(actif)
    b = preparer(m5(d, actif))
    out = {"actif": actif, "barres_m5": len(b), "part_range_rth": round(float(b.range[b.rth].mean()), 3)}
    if actif == "XAU":
        couts = {"dukascopy": lambda e, sp: sp + 0.40}
        coupure = 2024
    else:
        couts = {"binance_taker_0.10pct": lambda e, sp: e * 0.0010,
                 "maker_0.04pct": lambda e, sp: e * 0.0004,
                 "mt5_dukascopy": lambda e, sp: 59.0}
        coupure = 2025
    for nom, fn in couts.items():
        out[nom] = {"regle": stats(simuler(b, fn), coupure),
                    "placebo_inverse": stats(simuler(b, fn, inverse=True), coupure),
                    "placebo_hasard": stats(simuler(b, fn, hasard=np.random.default_rng(20261102)), coupure)}
        print(nom, json.dumps(out[nom]["regle"], ensure_ascii=False), flush=True)
        print("  inverse", json.dumps(out[nom]["placebo_inverse"]["tout"]), flush=True)
    json.dump(out, open(f"archi_{actif}.json", "w"), indent=1, ensure_ascii=False, default=str)
