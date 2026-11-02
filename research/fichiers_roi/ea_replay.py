"""Rejeu fidèle de DualQuant_Nuclear_HFT_XAUUSD.mq5 (Roi, 02/11/2026) sur barres M1.

Règles du code tel qu'écrit :
- décision au premier tick d'une nouvelle barre du timeframe TF, une seule position (panier) à la fois ;
- RSI(7) Wilder, EMA(200) sur clôtures ; achat si rsi[1] < 30 et rsi[0] >= 30 et close[1] > ema[0] ;
  vente symétrique (70). rsi[0] = RSI de la barre qui s'ouvre (clôture = son ouverture).
- variante « voulue » : croisement entre les deux dernières barres closes (rsi[2] -> rsi[1]).
- panier de 8 ordres de 0,01 lot ; sortie gérée à chaque tick (ici : chaque barre M1, ordre pessimiste :
  le stop est testé avant le plus haut) :
  stop panier 20 $ / 0,01 lot, objectif 15 $ puis suiveur 5 $ (par 0,01 lot), en $ du panier.
- OBI : le carnet MT5 de l'or n'a pas de vraies tailles (Dukascopy : taille constante) => non rejouable,
  le filtre est supposé passer (c'est aussi ce que fait l'EA quand le carnet est vide).
Coûts : achat à l'ask, sortie au bid (écart de la barre), commission aller-retour.
"""
from __future__ import annotations

import glob
import json
import sys

import numpy as np
import pandas as pd


def rsi_wilder(c, n=7):
    d = np.diff(c, prepend=c[0])
    g, l = np.clip(d, 0, None), np.clip(-d, 0, None)
    ag, al = np.empty_like(c), np.empty_like(c)
    ag[:n], al[:n] = np.nan, np.nan
    ag[n], al[n] = g[1:n + 1].mean(), l[1:n + 1].mean()
    for i in range(n + 1, len(c)):
        ag[i] = (ag[i - 1] * (n - 1) + g[i]) / n
        al[i] = (al[i - 1] * (n - 1) + l[i]) / n
    return ag, al


def rsi_from(ag, al):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(al == 0, 100.0, 100 - 100 / (1 + ag / al))


def ema(c, n=200):
    a = 2 / (n + 1)
    e = np.empty_like(c)
    e[0] = c[0]
    for i in range(1, len(c)):
        e[i] = a * c[i] + (1 - a) * e[i - 1]
    return e


def charger(actif):
    if actif == "XAU":
        fs = sorted(glob.glob("data/xau_m1/*/*.csv.gz"))
        d = pd.concat([pd.read_csv(f) for f in fs]).drop_duplicates("time").sort_values("time")
        d["sp"] = d["spread"] * 0.001         # 3 décimales : 1 point = 0,001 $
        d["t"] = d["time"]
        return d.reset_index(drop=True), dict(oz_par_lot=100, comm_rt=0.40)
    fs = sorted(glob.glob("data/btc/*.zip"))
    cols = ["t", "open", "high", "low", "close", "v", "ct", "q", "n", "tb", "tq", "ig"]
    d = pd.concat([pd.read_csv(f, header=None, names=cols) for f in fs])
    d["t"] = np.where(d["t"] > 1e14, d["t"] // 1_000_000, d["t"] // 1000)
    d = d.drop_duplicates("t").sort_values("t").reset_index(drop=True)
    d["sp"] = 53.0                              # écart BTCUSD Dukascopy mesuré (sonde du 30/10)
    return d, dict(oz_par_lot=1, comm_rt=6.0)   # 3 $/BTC/côté


def rejouer(d, spec, tf_min, variante, cout_fixe=None, inverse=False):
    t = d["t"].to_numpy()
    o, h, l, c = (d[k].to_numpy() for k in ("open", "high", "low", "close"))
    sp = d["sp"].to_numpy()
    bucket = t // (60 * tf_min)
    # barres du timeframe (agrégées sur bornes alignées)
    g = pd.DataFrame({"b": bucket, "o": o, "c": c}).groupby("b")
    bo, bc = g["o"].first().to_numpy(), g["c"].last().to_numpy()
    first_idx = g.apply(lambda x: x.index[0], include_groups=False).to_numpy()
    ag, al = rsi_wilder(bc)
    r_closed = rsi_from(ag, al)                       # RSI à la clôture de chaque barre TF
    # RSI de la barre qui s'ouvre, clôture provisoire = son ouverture
    gain0 = np.clip(bo[1:] - bc[:-1], 0, None)
    loss0 = np.clip(bc[:-1] - bo[1:], 0, None)
    r_open = np.full_like(bc, np.nan)
    r_open[1:] = rsi_from((ag[:-1] * 6 + gain0) / 7, (al[:-1] * 6 + loss0) / 7)
    e_closed = ema(bc)
    e_open = np.full_like(bc, np.nan)
    e_open[1:] = (2 / 201) * bo[1:] + (1 - 2 / 201) * e_closed[:-1]
    n_par_lot = 8 * 0.01 * spec["oz_par_lot"]         # quantité du panier (oz ou BTC) à 0,01 lot
    stop_d, cible_d, pas_d = 20 / n_par_lot, 15 / n_par_lot, 5 / n_par_lot
    trades = []
    k = 210
    nb = len(bc)
    while k < nb:
        if variante == "ecrit":
            r1, r0, ref, e = r_closed[k - 1], r_open[k], bc[k - 1], e_open[k]
        else:
            r1, r0, ref, e = r_closed[k - 2], r_closed[k - 1], bc[k - 1], e_closed[k - 1]
        s = 0
        if r1 < 30 <= r0 and ref > e:
            s = 1
        elif r1 > 70 >= r0 and ref < e:
            s = -1
        if not s:
            k += 1
            continue
        if inverse:
            s = -s
        i = first_idx[k]
        if i >= len(o) - 2:
            break
        cout = cout_fixe if cout_fixe is not None else sp[i] + spec["comm_rt"]
        entree = o[i]
        hw = -1e18
        j = i
        sortie = None
        while j < len(o) - 1:
            if j > i and t[j] - t[j - 1] > 4 * 3600:   # trou d'archive (week-end) : on sort à l'ouverture
                sortie = (o[j] - entree) * s - cout
                break
            adv = (l[j] if s == 1 else h[j]) - entree
            fav = (h[j] if s == 1 else l[j]) - entree
            pl_adv = adv * s - cout
            pl_fav = fav * s - cout
            if pl_adv <= -stop_d:
                sortie = -stop_d if (o[j] - entree) * s - cout > -stop_d else (o[j] - entree) * s - cout
                break
            if hw >= cible_d and pl_adv <= hw - pas_d:
                sortie = min(hw - pas_d, (o[j] - entree) * s - cout)   # ouverture sous le verrou : on sort à l'ouverture
                break
            hw = max(hw, pl_fav)
            j += 1
        if sortie is None:
            break
        trades.append((int(t[i]), s, float(sortie), float(cout), j - i))
        k = int(np.searchsorted(first_idx, j, side="right"))
    return trades


def resume(trades, n_par_lot):
    if not trades:
        return {"n": 0}
    df = pd.DataFrame(trades, columns=["t", "s", "pnl", "cout", "duree_m1"])
    df["an"] = pd.to_datetime(df["t"], unit="s").dt.year
    usd = df["pnl"] * n_par_lot
    par_an = (df.groupby("an")["pnl"].sum() * n_par_lot).round(0).to_dict()
    se = df["pnl"].std(ddof=1) / np.sqrt(len(df)) if len(df) > 1 else float("nan")
    return {"n": len(df), "gagnants": round(float((df.pnl > 0).mean()), 3),
            "moyenne_par_trade": round(float(df.pnl.mean()), 3), "t_stat": round(float(df.pnl.mean() / se), 2),
            "cout_moyen": round(float(df.cout.mean()), 3), "brut_moyen": round(float((df.pnl + df.cout).mean()), 3),
            "usd_total_panier_0.01": round(float(usd.sum()), 0), "usd_par_an": par_an,
            "annees_positives": f"{sum(v > 0 for v in par_an.values())}/{len(par_an)}",
            "duree_mediane_min": int(df.duree_m1.median())}


if __name__ == "__main__":
    actif = sys.argv[1]
    d, spec = charger(actif)
    n_par_lot = 8 * 0.01 * spec["oz_par_lot"]
    out = {"actif": actif, "barres_m1": len(d),
           "periode": [str(pd.to_datetime(d.t.iloc[0], unit="s").date()), str(pd.to_datetime(d.t.iloc[-1], unit="s").date())]}
    for tf in (1, 5, 15):
        for v in ("ecrit", "voulu"):
            out[f"M{tf}_{v}"] = resume(rejouer(d, spec, tf, v), n_par_lot)
            print(actif, tf, v, out[f"M{tf}_{v}"], flush=True)
    json.dump(out, open(f"resultat_{actif}.json", "w"), indent=1, ensure_ascii=False)
