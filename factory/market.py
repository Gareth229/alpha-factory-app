"""World exchanges for the background tape: local time, open/closed by regular hours (no holidays), and the
latest level and daily move of each exchange's benchmark index (Yahoo Finance, usually delayed ~15 minutes)."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

# (code, city, IANA zone, open, close, fallback UTC offset in hours). Regular hours only: no holidays, no lunch breaks.
EXCHANGES = [
    ("XNYS", "New York", "America/New_York", "09:30", "16:00", -5),
    ("XNAS", "Nasdaq", "America/New_York", "09:30", "16:00", -5),
    ("XTSE", "Toronto", "America/Toronto", "09:30", "16:00", -5),
    ("BVMF", "São Paulo", "America/Sao_Paulo", "10:00", "17:00", -3),
    ("XLON", "London", "Europe/London", "08:00", "16:30", 0),
    ("XETR", "Frankfurt", "Europe/Berlin", "09:00", "17:30", 1),
    ("XPAR", "Paris", "Europe/Paris", "09:00", "17:30", 1),
    ("XSWX", "Zurich", "Europe/Zurich", "09:00", "17:30", 1),
    ("XJSE", "Johannesburg", "Africa/Johannesburg", "09:00", "17:00", 2),
    ("XNAI", "Nairobi", "Africa/Nairobi", "09:00", "15:00", 3),
    ("XSAU", "Riyadh", "Asia/Riyadh", "10:00", "15:00", 3),
    ("XNSE", "Mumbai", "Asia/Kolkata", "09:15", "15:30", 5.5),
    ("XSHG", "Shanghai", "Asia/Shanghai", "09:30", "15:00", 8),
    ("XHKG", "Hong Kong", "Asia/Hong_Kong", "09:30", "16:00", 8),
    ("XTAI", "Taipei", "Asia/Taipei", "09:00", "13:30", 8),
    ("XKRX", "Seoul", "Asia/Seoul", "09:00", "15:30", 9),
    ("XTKS", "Tokyo", "Asia/Tokyo", "09:00", "15:30", 9),
    ("XASX", "Sydney", "Australia/Sydney", "10:00", "16:00", 10),
]


def _local_now(zone: str, fallback_hours: float, now_utc: datetime) -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return now_utc.astimezone(ZoneInfo(zone))
    except Exception:  # noqa: BLE001  (Windows without the tzdata package: fixed offset, no daylight saving)
        return now_utc.astimezone(timezone(timedelta(hours=fallback_hours)))


def exchange_status(now_utc: datetime | None = None) -> list[dict]:
    now_utc = now_utc or datetime.now(timezone.utc)
    out = []
    for code, city, zone, o, c, fb in EXCHANGES:
        t = _local_now(zone, fb, now_utc)
        hm = t.strftime("%H:%M")
        is_open = t.weekday() < 5 and o <= hm < c
        out.append({"code": code, "city": city, "local": hm, "open": is_open, "hours": f"{o}–{c}"})
    return out


# ----------------------------------------------------------------------------------------------- live index data
# One benchmark index per exchange (Yahoo Finance symbols). Nairobi's NSE 20 isn't on Yahoo, so it shows time only.
INDEXES = {
    "XNYS": ("^GSPC", "S&P 500"), "XNAS": ("^IXIC", "Nasdaq Comp"), "XTSE": ("^GSPTSE", "TSX"),
    "BVMF": ("^BVSP", "Ibovespa"), "XLON": ("^FTSE", "FTSE 100"), "XETR": ("^GDAXI", "DAX"),
    "XPAR": ("^FCHI", "CAC 40"), "XSWX": ("^SSMI", "SMI"), "XJSE": ("^J203.JO", "JSE All Share"),
    "XSAU": ("^TASI.SR", "TASI"), "XNSE": ("^NSEI", "Nifty 50"), "XSHG": ("000001.SS", "SSE Comp"),
    "XHKG": ("^HSI", "Hang Seng"), "XTAI": ("^TWII", "TAIEX"), "XKRX": ("^KS11", "KOSPI"),
    "XTKS": ("^N225", "Nikkei 225"), "XASX": ("^AXJO", "ASX 200"),
}
CHART_CODES = ("XNYS", "XTKS", "XLON")     # drawn as one-year lines behind the pages
CANDLE_CODE = "XNYS"                       # last 90 sessions drawn as candles
KV_KEY = "market_quotes"
REFRESH_SECONDS = 300
_HOSTS = ("https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com")
_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) StreamlitAlphaFactory/3"}


def parse_chart(js: dict) -> dict | None:
    """Price, previous close, daily change and daily OHLC from a Yahoo v8 chart response."""
    try:
        res = js["chart"]["result"][0]
    except (KeyError, IndexError, TypeError):
        return None
    meta = res.get("meta") or {}
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    ts = res.get("timestamp") or []
    rows = [(t, o, h, lo, c) for t, o, h, lo, c in zip(ts, q.get("open") or [], q.get("high") or [],
                                                        q.get("low") or [], q.get("close") or []) if c is not None]
    price = meta.get("regularMarketPrice") or (rows[-1][4] if rows else None)
    if price is None:
        return None
    prev = None
    if rows:
        last_day = datetime.fromtimestamp(rows[-1][0], timezone.utc).date()
        mkt_day = datetime.fromtimestamp(meta.get("regularMarketTime") or rows[-1][0], timezone.utc).date()
        # if the last bar is today's (partial) session, compare with the bar before it
        prev = rows[-2][4] if len(rows) >= 2 and last_day == mkt_day else rows[-1][4]
    change = (price / prev - 1) if prev else None
    return {"price": float(price), "prev": prev, "change": change, "currency": meta.get("currency", ""),
            "time": meta.get("regularMarketTime"), "ohlc": [r[1:] for r in rows]}


def fetch_symbol(symbol: str, rng: str = "5d", timeout: float = 8.0) -> dict | None:
    import requests
    for host in _HOSTS:
        try:
            r = requests.get(f"{host}/v8/finance/chart/{symbol}", params={"range": rng, "interval": "1d"},
                             headers=_HEADERS, timeout=timeout)
        except requests.RequestException:
            continue
        if r.ok:
            try:
                return parse_chart(r.json())
            except ValueError:
                return None
    return None


def refresh(path=None) -> dict:
    from . import store
    quotes, series, candles = {}, {}, []
    for code, (sym, name) in INDEXES.items():
        long = code in CHART_CODES
        d = fetch_symbol(sym, "1y" if long else "5d")
        if not d:
            continue
        quotes[code] = {"symbol": sym, "name": name, "price": d["price"], "change": d["change"], "time": d["time"]}
        if long:
            series[name] = [round(r[3], 2) for r in d["ohlc"] if r[3] is not None]
        if code == CANDLE_CODE:
            candles = [r for r in d["ohlc"][-90:] if None not in r]
    data = {"fetched": time.time(), "quotes": quotes, "series": series, "candles": candles}
    if quotes:  # keep the last good copy if this round failed (offline, rate limit)
        store.kv_set(KV_KEY, data, path=path)
    return data


def cached(path=None) -> dict:
    from . import store
    return store.kv_get(KV_KEY, {}, path=path) or {}


_started = threading.Event()


def ensure_background(path=None, every: int = REFRESH_SECONDS) -> None:
    """Refresh index quotes every few minutes in a daemon thread (once per app process)."""
    if _started.is_set():
        return
    _started.set()

    def loop():
        while True:
            try:
                refresh(path)
            except Exception:  # noqa: BLE001  (decoration only: never crash the app)
                pass
            time.sleep(every)

    threading.Thread(target=loop, name="market-quotes", daemon=True).start()


def tape_rows(now_utc: datetime | None = None, data: dict | None = None) -> list[dict]:
    """Exchange status merged with the latest index quote (None when there is no quote)."""
    quotes = (data or {}).get("quotes") or {}
    return [{**e, "quote": quotes.get(e["code"])} for e in exchange_status(now_utc)]
