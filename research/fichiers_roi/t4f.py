"""Banc H-T4F_SWEEP_MSS_FVG (addendum 3) sur l'or M1."""
import json
import numpy as np, pandas as pd
import archi_roi as A, ea_replay

d, spec = ea_replay.charger("XAU")
t = d.t.to_numpy(); o, h, l, c = (d[k].to_numpy() for k in ("open", "high", "low", "close")); sp = d.sp.to_numpy()
hr = (t // 3600) % 24
# swings M15
b = pd.DataFrame({"b": t // 900, "h": h, "l": l}).groupby("b").agg(h=("h", "max"), l=("l", "min")).reset_index()
bh, bl, bb = b.h.to_numpy(), b.l.to_numpy(), b.b.to_numpy()
sh = np.full(len(b), np.nan); sl = np.full(len(b), np.nan)
for k in range(2, len(b) - 2):
    if bh[k] > max(bh[k-2], bh[k-1], bh[k+1], bh[k+2]): sh[k + 2] = bh[k]      # connu 2 barres après
    if bl[k] < min(bl[k-2], bl[k-1], bl[k+1], bl[k+2]): sl[k + 2] = bl[k]
sh = pd.Series(sh).ffill().to_numpy(); sl = pd.Series(sl).ffill().to_numpy()
# niveau connu à la minute i = swing de la barre M15 précédente close
idx15 = np.searchsorted(bb, t // 900) - 1
SH = np.where(idx15 >= 0, sh[np.clip(idx15, 0, None)], np.nan); SL = np.where(idx15 >= 0, sl[np.clip(idx15, 0, None)], np.nan)

def run(mode=None, rng=None):
    tr = []; i = 20; N = len(t) - 200
    while i < N:
        if not (7 <= hr[i] < 20) or np.isnan(SH[i]):
            i += 1; continue
        s = 0
        if h[i] > SH[i] and c[i] < SH[i]: s = -1
        elif l[i] < SL[i] and c[i] > SL[i]: s = 1
        if not s or t[i] - t[i - 10] != 600:
            i += 1; continue
        ext = h[i] if s == -1 else l[i]
        ref = l[i-10:i].min() if s == -1 else h[i-10:i].max()
        mss = None; fvg = None
        for k in range(i + 1, i + 31):
            if t[k] - t[k-1] != 60: break
            ext = max(ext, h[k]) if s == -1 else min(ext, l[k])
            if fvg is None and k - 2 >= i:
                if s == -1 and h[k] < l[k-2]: fvg = (h[k] + l[k-2]) / 2
                if s == 1 and l[k] > h[k-2]: fvg = (l[k] + h[k-2]) / 2
            if (c[k] < ref) if s == -1 else (c[k] > ref):
                mss = k; break
        if mss is None or fvg is None:
            i += 1; continue
        stop = ext + (0.01 if s == -1 else -0.01)
        risque = abs(stop - fvg)
        if risque <= 0:
            i = mss + 1; continue
        # attente du remplissage limite
        e_i = None
        for k in range(mss + 1, mss + 31):
            if (h[k] >= fvg) if s == -1 else (l[k] <= fvg):
                e_i = k; break
        if e_i is None:
            i = mss + 1; continue
        ds = s
        if rng is not None: ds = 1 if rng.random() < .5 else -1
        elif mode == "inv": ds = -s
        e = fvg if ds == s else fvg
        st = e - ds * risque; cb = e + ds * 2 * risque
        sortie = None; j = e_i
        # barre d'entrée : stop testé d'abord (pessimiste)
        while j < len(t) - 1 and j < e_i + 120:
            if j > e_i and t[j] - t[j-1] != 60: sortie = o[j]; break
            if (l[j] <= st) if ds == 1 else (h[j] >= st): sortie = st if j == e_i or ((o[j] > st) if ds == 1 else (o[j] < st)) else o[j]; break
            if j > e_i and ((h[j] >= cb) if ds == 1 else (l[j] <= cb)): sortie = cb; break
            j += 1
        if sortie is None: sortie = c[j]
        brut = (sortie - e) * ds; cout = sp[e_i] + 0.40
        tr.append((int(t[e_i]), "t4f", ds, brut, cout, brut - cout))
        i = j + 1
    return pd.DataFrame(tr, columns=["t", "mode", "s", "brut", "cout", "net"])

out = {"regle": A.stats(run(), 2024), "placebo_inverse": A.stats(run("inv"), 2024),
       "placebo_hasard": A.stats(run(rng=np.random.default_rng(20261102)), 2024)}
for k, v in out.items(): print(k, json.dumps(v["tout"]), v["annees_positives"], json.dumps(v["dev"]), json.dumps(v["test"]))
json.dump(out, open("t4f_XAU.json", "w"), indent=1, default=str)
