"""Read-only adapter for MEXC Futures *public* market data (spec §7, §23 Phase 3).

Only unauthenticated GET endpoints are used: contract detail, klines and funding history.
No key, no order, no account call exists in this module. Every response is validated
(``success``/``code``, array lengths, finiteness, timestamp order) and failures raise a
classified ``DataError``; transient network errors are retried with exponential backoff.

Kline semantics observed on 2026-10-16 (``docs/research/DATA_SOURCES.md``): ``time`` is the bar
open time in seconds; ``open`` equals the previous close (continuous series) while
``realOpen/realHigh/realLow/realClose`` are traded prices; ``vol`` is in contracts and
``amount`` in USDT. 1-minute history only reaches about 30 days back.
"""

from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pandas as pd

from dualquant.common.errors import DataError

BASE_URL = "https://contract.mexc.com/api/v1/contract"
INTERVAL_SECONDS = {"Min1": 60, "Min5": 300, "Min15": 900, "Min30": 1800, "Min60": 3600}
MAX_BARS_PER_REQUEST = 2000
KLINE_FIELDS = (
    "time",
    "open",
    "close",
    "high",
    "low",
    "vol",
    "amount",
    "realOpen",
    "realClose",
    "realHigh",
    "realLow",
)
Fetch = Callable[[str, float], bytes]


def _urllib_fetch(url: str, timeout: float) -> bytes:
    if not url.startswith(BASE_URL + "/"):
        raise DataError("MEXC_URL", f"refusing non-MEXC URL {url}")
    req = urllib.request.Request(  # noqa: S310 (https scheme enforced above)
        url, headers={"User-Agent": "dualquant-research/0.1", "Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (https scheme enforced above)
        body: bytes = resp.read()
        return body


class MexcPublicClient:
    def __init__(
        self,
        *,
        fetch: Fetch = _urllib_fetch,
        timeout: float = 20.0,
        retries: int = 4,
        min_interval_s: float = 0.25,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if retries < 0 or timeout <= 0 or min_interval_s < 0:
            raise ValueError("retries >= 0, timeout > 0, min_interval_s >= 0 required")
        self._fetch, self._timeout, self._retries = fetch, timeout, retries
        self._min_interval, self._sleep, self._clock = min_interval_s, sleep, clock
        self._last_call: float | None = None
        self.requests = 0

    def _throttle(self) -> None:
        if self._last_call is not None:
            wait = self._min_interval - (self._clock() - self._last_call)
            if wait > 0:
                self._sleep(wait)
        self._last_call = self._clock()

    def get(self, path: str, params: dict[str, Any]) -> Any:
        url = f"{BASE_URL}/{path}?{urllib.parse.urlencode(params)}" if params else f"{BASE_URL}/{path}"
        last_error: Exception | None = None
        for attempt in range(self._retries + 1):
            if attempt:
                self._sleep(2.0**attempt)  # 2, 4, 8, 16 s
            self._throttle()
            self.requests += 1
            try:
                raw = self._fetch(url, self._timeout)
            except urllib.error.HTTPError as exc:
                if exc.code == 429 or exc.code >= 500:
                    last_error = exc
                    continue
                raise DataError("MEXC_HTTP", f"{exc.code} for {url}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                last_error = exc
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise DataError("MEXC_SCHEMA", f"non-JSON response for {url}") from exc
            if (
                not isinstance(payload, dict)
                or payload.get("success") is not True
                or payload.get("code") != 0
            ):
                raise DataError("MEXC_API", f"error payload for {url}: {str(payload)[:200]}")
            return payload.get("data")
        raise DataError("MEXC_UNREACHABLE", f"{url} failed after {self._retries + 1} attempts: {last_error}")

    # -- endpoints -------------------------------------------------------------------------------
    def contract_detail(self, symbol: str) -> dict[str, Any]:
        data = self.get("detail", {"symbol": symbol})
        if not isinstance(data, dict) or data.get("symbol") != symbol:
            raise DataError("MEXC_SCHEMA", f"contract detail for {symbol} missing or mismatched")
        return data

    def klines(self, symbol: str, interval: str, start_s: int, end_s: int) -> pd.DataFrame:
        """Bars with open time in [start_s, end_s), paginated, validated, de-duplicated."""
        step = INTERVAL_SECONDS.get(interval)
        if step is None:
            raise ValueError(f"unsupported interval {interval}")
        if start_s % step or end_s % step or end_s <= start_s:
            raise ValueError("start/end must be aligned to the interval and ordered")
        chunks = []
        cursor = start_s
        while cursor < end_s:
            stop = min(end_s, cursor + MAX_BARS_PER_REQUEST * step)
            # MEXC's end bound is inclusive: ask for the last open time strictly inside the window
            data = self.get(f"kline/{symbol}", {"interval": interval, "start": cursor, "end": stop - step})
            chunks.append(_kline_frame(data, symbol))
            cursor = stop
        frame = pd.concat(chunks) if chunks else _kline_frame({k: [] for k in KLINE_FIELDS}, symbol)
        frame = frame[~frame.index.duplicated(keep="first")].sort_index()
        lo, hi = pd.Timestamp(start_s, unit="s", tz="UTC"), pd.Timestamp(end_s, unit="s", tz="UTC")
        frame = frame[(frame.index >= lo) & (frame.index < hi)]
        if len(frame) and (frame.index.asi8 // 10**9 % step != 0).any():  # type: ignore[attr-defined]
            raise DataError("MEXC_SCHEMA", "bar open times not aligned to the interval")
        frame.attrs.update(
            {
                "synthetic": False,
                "provider": "MEXC",
                "source": f"{BASE_URL}/kline/{symbol}",
                "symbol": symbol,
                "interval": interval,
            }
        )
        return frame

    def top_of_book(self, symbol: str) -> tuple[float, float, int]:
        """Best bid, best ask and venue timestamp (ms) from the public depth endpoint."""
        data = self.get(f"depth/{symbol}", {"limit": 1})
        try:
            bid, ask, ts = float(data["bids"][0][0]), float(data["asks"][0][0]), int(data["timestamp"])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise DataError("MEXC_SCHEMA", f"depth payload for {symbol} malformed") from exc
        if not (math.isfinite(bid) and math.isfinite(ask)) or not 0 < bid < ask:
            raise DataError("MEXC_SCHEMA", f"crossed or invalid book for {symbol}: {bid} / {ask}")
        return bid, ask, ts

    def funding_history(self, symbol: str, *, page_size: int = 100, max_pages: int = 1000) -> pd.DataFrame:
        rows: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            data = self.get(
                "funding_rate/history", {"symbol": symbol, "page_num": page, "page_size": page_size}
            )
            if not isinstance(data, dict) or not isinstance(data.get("resultList"), list):
                raise DataError("MEXC_SCHEMA", "funding history page malformed")
            rows += data["resultList"]
            if page >= int(data.get("totalPage", 0)):
                break
        else:
            raise DataError("MEXC_PAGINATION", f"funding history exceeds {max_pages} pages")
        return _funding_frame(rows, symbol)

    def latest_funding(self, symbol: str, *, page_size: int = 10) -> pd.DataFrame:
        """Most recent settlements only (the endpoint lists newest first): for live sessions."""
        data = self.get("funding_rate/history", {"symbol": symbol, "page_num": 1, "page_size": page_size})
        if not isinstance(data, dict) or not isinstance(data.get("resultList"), list):
            raise DataError("MEXC_SCHEMA", "funding history page malformed")
        return _funding_frame(data["resultList"], symbol)


def _funding_frame(rows: list[dict[str, Any]], symbol: str) -> pd.DataFrame:
    if any(r.get("symbol") != symbol for r in rows):
        raise DataError("MEXC_SCHEMA", "funding row for another symbol")
    try:
        rates = [float(r["fundingRate"]) for r in rows]
        cycles = [int(r["collectCycle"]) for r in rows]
        settle = [int(r["settleTime"]) for r in rows]
    except (KeyError, TypeError, ValueError) as exc:
        raise DataError("MEXC_SCHEMA", "funding row misses fields") from exc
    if not all(math.isfinite(x) and abs(x) < 0.05 for x in rates):  # >= 5 % per period is not credible
        raise DataError("MEXC_SCHEMA", "non-finite or implausible funding rate")
    frame = pd.DataFrame(
        {"funding_rate": rates, "cycle_hours": cycles},
        index=pd.to_datetime(settle, unit="ms", utc=True).rename("settle_time"),
    )
    frame = frame[~frame.index.duplicated(keep="first")].sort_index()
    frame.attrs.update({"synthetic": False, "provider": "MEXC", "symbol": symbol})
    return frame


def _kline_frame(data: Any, symbol: str) -> pd.DataFrame:
    if not isinstance(data, dict) or any(k not in data for k in KLINE_FIELDS):
        raise DataError("MEXC_SCHEMA", f"kline payload for {symbol} misses fields")
    n = len(data["time"])
    if any(len(data[k]) != n for k in KLINE_FIELDS):
        raise DataError("MEXC_SCHEMA", f"kline arrays for {symbol} have different lengths")
    values = {k: [float(v) for v in data[k]] for k in KLINE_FIELDS}
    if not all(math.isfinite(v) for k in KLINE_FIELDS for v in values[k]):
        raise DataError("MEXC_SCHEMA", f"non-finite kline value for {symbol}")
    index = pd.to_datetime([int(t) for t in data["time"]], unit="s", utc=True).rename("bar_open_time")
    return pd.DataFrame(
        {
            "open": values["realOpen"],
            "high": values["realHigh"],
            "low": values["realLow"],
            "close": values["realClose"],
            "volume": values["vol"],
            "amount_quote": values["amount"],
            "open_continuous": values["open"],
        },
        index=index,
    )


def funding_series(
    frame: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp
) -> tuple[tuple[int, Decimal], ...]:
    """Observed settlements in [start, end] as (ns, rate); fails closed on a missing 8 h cycle."""
    part = frame[(frame.index >= start) & (frame.index <= end)]
    expected = pd.date_range(start.ceil("8h"), end.floor("8h"), freq="8h", tz="UTC")
    missing = expected.difference(pd.DatetimeIndex(part.index))
    if len(missing):
        raise DataError("FUNDING_GAP", f"{len(missing)} funding settlements missing, first {missing[0]}")
    stamps = pd.DatetimeIndex(part.index).as_unit("ns").asi8  # type: ignore[attr-defined]
    return tuple((int(t), Decimal(str(r))) for t, r in zip(stamps, part["funding_rate"], strict=True))
