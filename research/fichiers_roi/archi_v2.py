"""Banc H-ARCHI_V2_USAGE_STANDARD (addendum 2 du pré-enregistrement).

Or : séance COMEX 08:20-13:30 NY ; BTC : 09:30-16:00 NY. Type de journée décidé avant l'ouverture
(ADF de la séance précédente + RV21 vs IV). TENDANCE -> ORB 5 min Zarattini ; RANGE -> retour au VWAP.
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

import archi_roi as A
import ea_replay
import vrp_regime as V

SEANCE = {"XAU": (500, 810), "BTC": (570, 960)}      # minutes locales NY : début, fin


def adf_t(s):
    s = np.asarray(s, float)
    s = s[~np.isnan(s)]
    if len(s) < 20:
        return np.nan
    x, y = s[:-1], np.diff(s)
    xm = x - x.mean()
    b = (xm * (y - y.mean())).sum() / (xm * xm).sum()
    a = y.mean() - b * x.mean()
    e = y - a - b * x
    se = np.sqrt((e @ e) / (len(y) - 2) / (xm * xm).sum())
    return b / se


def preparer(b, actif):
    deb, fin = SEANCE[actif]
    b["seance"] = (b.mn >= deb) & (b.mn < fin)
    tp = (b.h + b.l + b.c) / 3
    pv, vv = (tp * b.v).where(b.seance, 0.0), b.v.where(b.seance, 0.0)
    b["vwap"] = pv.groupby(b.jour).cumsum() / vv.groupby(b.jour).cumsum().replace(0, np.nan)
    b.loc[~b.seance, "vwap"] = np.nan
    S = b.c - b.vwap
    b["z24"] = S / S.rolling(24).std()
    tr = np.maximum(b.h - b.l, np.maximum((b.h - b.c.shift()).abs(), (b.l - b.c.shift()).abs()))
    b["atr"] = tr.rolling(14).mean()
    r = np.log(b.c).diff().where(b.t.diff() == 300)
    b["r2"] = r ** 2
    b["iv"], _ = V.iv_serie(b, actif)
    # par jour : ADF de la séance, somme des r² (jour entier), IV à l'ouverture de la séance
    jours = []
    for j, g in b.groupby("jour", sort=True):
        gs = g[g.seance]
        jours.append({"jour": j, "adf": adf_t((gs.c - gs.vwap).to_numpy()) if len(gs) else np.nan,
                      "r2": g.r2.sum(), "n": len(g),
                      "iv_ouv": gs.iv.iloc[0] if len(gs) else np.nan})
    J = pd.DataFrame(jours)
    J = J[J.n >= (200 if actif == "XAU" else 250)].reset_index(drop=True)   # séances complètes seulement
    an = 252 if actif == "XAU" else 365
    J["rv21"] = np.sqrt(J.r2.rolling(21).sum().shift(1) * an / 21)          # 21 jours complets AVANT
    J["adf_veille"] = J.adf.shift(1)
    J["range"] = (J.adf_veille < -2.86) & (J.rv21 < J.iv_ouv)
    J["ok"] = J.rv21.notna() & J.adf_veille.notna() & J.iv_ouv.notna()
    return b, J.set_index("jour")


def simuler(b, J, actif, cout_fn, inverse=False, hasard=None):
    deb, fin = SEANCE[actif]
    o, h, l, c = (b[k].to_numpy() for k in ("o", "h", "l", "c"))
    mn, jour, t = b.mn.to_numpy(), b.jour.to_numpy(), b.t.to_numpy()
    z, atr, vw = b.z24.to_numpy(), b.atr.to_numpy(), b.vwap.to_numpy()
    rng = J["range"].to_dict()
    okd = J["ok"].to_dict()
    trades, i, N = [], 30, len(b) - 2
    orb_fait = None
    while i < N:
        d = jour[i]
        if not okd.get(d, False) or not (deb <= mn[i] < fin - 5) or t[i + 1] - t[i] != 300:
            i += 1
            continue
        s, mode, stop, cible = 0, None, None, None
        if not rng[d]:
            if mn[i] == deb and orb_fait != d:
                orb_fait = d
                s = 1 if c[i] > o[i] else (-1 if c[i] < o[i] else 0)
                if s:
                    mode = "orb"
        elif not np.isnan(z[i]) and not np.isnan(atr[i]) and abs(z[i]) >= 2:
            s, mode = (-1 if z[i] > 0 else 1), "mr"
        if not s:
            i += 1
            continue
        sens_regle = s
        if hasard is not None:
            s = 1 if hasard.random() < 0.5 else -1
        elif inverse:
            s = -s
        e = o[i + 1]
        if mode == "orb":
            ext = l[i] if sens_regle == 1 else h[i]          # extrême opposé de la 1ère barre
            if s != sens_regle:                               # placebo : stop symétrique à même distance
                ext = e + (e - ext)
            stop = ext
            if (stop - e) * s >= 0:
                i += 1
                continue
            cible, limite = e + s * 10 * abs(e - stop), None
        else:
            stop, limite = e - s * 1.5 * atr[i], i + 1 + 12
        j, sortie = i + 1, None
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
            if (limite is not None and j >= limite) or mn[j] >= fin - 5 or jour[j] != d:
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
    b, J = preparer(A.m5(d, actif), actif)
    out = {"actif": actif, "jours": int(J.ok.sum()), "part_jours_range": round(float(J.loc[J.ok, "range"].mean()), 3)}
    print("jours", out, flush=True)
    if actif == "XAU":
        couts, coupure = {"dukascopy": lambda e, sp: sp + 0.40}, 2024
    else:
        couts = {"binance_taker_0.10pct": lambda e, sp: e * 0.0010, "maker_0.04pct": lambda e, sp: e * 0.0004,
                 "mt5_dukascopy": lambda e, sp: 59.0}
        coupure = 2025
    for nom, fn in couts.items():
        out[nom] = {"regle": A.stats(simuler(b, J, actif, fn), coupure),
                    "placebo_inverse": A.stats(simuler(b, J, actif, fn, inverse=True), coupure),
                    "placebo_hasard": A.stats(simuler(b, J, actif, fn, hasard=np.random.default_rng(20261102)), coupure)}
        print(nom, json.dumps(out[nom]["regle"], ensure_ascii=False), flush=True)
        print("  inverse", json.dumps(out[nom]["placebo_inverse"]["tout"]), "hasard",
              json.dumps(out[nom]["placebo_hasard"]["tout"]), flush=True)
    json.dump(out, open(f"archi_v2_{actif}.json", "w"), indent=1, ensure_ascii=False, default=str)
