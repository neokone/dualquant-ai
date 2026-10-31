"""Quotes of the zero-fee MEXC taker tests (H-XRP_ZEROFEE_TAKER_LEAD_MEXC,
H-USDC_ZEROFEE_TAKER_LEAD_MEXC) from the Tokyo recordings, on the receipt clock.

For each venue (MEXC, Binance, OKX Spot) every session under ``data/external/<venue>/`` is read
in time order (``dualquant.data.top_of_book``) and concatenated. A NaN row is put at every
recorded disconnection and at the end of every session, so a quote never survives a hole in
the feed (the replay reads NaN as "no quote"). Output (ignored by git):
``data/external/tokyo_tob/<SYMBOL>/<venue>.npz`` (``t`` ns, ``bid``, ``bid_qty``, ``ask``, ``ask_qty``);
the SHA-256 of each session's frames and the parse counts go to
``research/data_manifests/tokyo_tob_<SYMBOL>.json``.

Run: poetry run python -I scripts/convert_tokyo_tob.py XRP USDT
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data import top_of_book as tob  # noqa: E402


def venues(base: str, quote: str) -> dict[str, Callable[[Path], tob.Quotes]]:
    sym = base + quote
    return {
        "mexc_spot": lambda d: tob.mexc_quotes(d / "frames.bin", d / "snapshots.jsonl", sym),
        "binance_spot": lambda d: tob.binance_quotes(d / "frames.bin", sym),
        "okx_spot": lambda d: tob.okx_quotes(d / "frames.bin", f"{base}-{quote}"),
    }


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def holes(session: Path, quotes: tob.Quotes) -> list[int]:
    """Times after which the last quote is no longer valid: disconnections, end of session."""
    out = []
    events = session / "events.jsonl"
    if events.exists():
        for line in events.read_text(encoding="utf-8").splitlines():
            if line.strip() and json.loads(line)["kind"] == "disconnected":
                out.append(int(json.loads(line)["ns"]))
    if quotes.t:
        out.append(max(quotes.t) + 1)
    return out


def main() -> int:
    base, quote = sys.argv[1].upper(), sys.argv[2].upper()
    out_dir = ROOT / "data/external/tokyo_tob" / (base + quote)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, object] = {}
    for venue, read in venues(base, quote).items():
        parts, sessions = [], []
        for d in sorted((ROOT / "data/external" / venue).iterdir()):
            if not (d / "frames.bin").exists() or d.name.endswith("-local"):
                continue  # "-local": recorded outside the Tokyo server, on another clock
            q = read(d)
            if not q.t:
                continue  # session recorded before the symbol was added
            a = q.arrays()
            cut = np.asarray(holes(d, q), dtype=np.int64)
            nan = np.full(len(cut), np.nan)
            parts.append({"t": cut, "bid": nan, "bid_qty": nan, "ask": nan, "ask_qty": nan})
            parts.append(a)
            sessions.append(
                {
                    "session": d.name,
                    "frames_sha256": sha256(d / "frames.bin"),
                    "quotes": int(np.isfinite(a["bid"]).sum()),
                    "dropped": q.dropped,
                    "backwards": q.backwards,
                    "unsynced_marks": q.unsynced_marks,
                    "holes": len(cut),
                    "first_ns": int(a["t"][0]),
                    "last_ns": int(a["t"][-1]),
                }
            )
            print(venue, sessions[-1], flush=True)
        z = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
        order = np.argsort(z["t"], kind="stable")
        np.savez_compressed(out_dir / f"{venue}.npz", **{k: v[order] for k, v in z.items()})
        manifest[venue] = sessions
    path = ROOT / f"research/data_manifests/tokyo_tob_{base}{quote}.json"
    path.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
