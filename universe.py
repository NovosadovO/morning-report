"""
universe.py — ЄДИНИЙ список активів для звітів, сповіщень і алертів по інвестиціях.

Запит Олега (16.12.2026): звіти й алерти НЕ прив'язані до однієї четвірки
BTC/ETH/AVAX/ONDO, а покривають:
  • крипто ТОП-20 за капіталізацією (динамічно, llama_prices.get_top20_id_map),
  • акції ТОП-10 (США, за ринковою капіталізацією, оновлюється раз на 24г),
  • ETF (криптоспотові + широкі індексні/золото/облігації).
Його власні монети (AVAX, ONDO) лишаються в списку, навіть якщо випали з топ-20.

Жодного AI: тільки числа. Усе обгорнуте в try/except із статичним fallback.
"""
import time

# ─── Власні монети Олега: завжди в покритті, навіть поза топ-20 ───────────────
PERSONAL_COINS = {"AVAX": "avalanche-2", "ONDO": "ondo-finance"}

# ─── Кандидати в ТОП-10 акцій (мега-капи США). Ранжуємо за market cap ────────
STOCK_CANDIDATES = [
    "NVDA", "AAPL", "MSFT", "GOOGL", "AMZN", "META", "AVGO", "TSLA", "BRK-B",
    "LLY", "WMT", "JPM", "V", "ORCL", "MA", "XOM", "NFLX", "COST", "JNJ", "PLTR",
]
# Статичний fallback, якщо ранжування недоступне
STOCKS_FALLBACK = ["NVDA", "AAPL", "MSFT", "GOOGL", "AMZN", "META", "AVGO", "TSLA", "BRK-B", "JPM"]
STOCKS_N = 10
STOCKS_TTL_SEC = 24 * 3600
STOCKS_CACHE_FILE = "universe_stocks.json"

# ─── ETF: криптоспотові + широкі. (назва, тікер, емодзі) ─────────────────────
ETFS = [
    ("IBIT", "IBIT",    "🟠"),   # BlackRock Bitcoin
    ("ETHA", "ETHA",    "🔷"),   # BlackRock Ethereum
    ("GAVA", "GAVA",    "🟣"),   # Grayscale Avalanche
    ("VAVA", "VAVA.DE", "🏔️"),   # VanEck Avalanche
    ("SPY",  "SPY",     "📊"),
    ("QQQ",  "QQQ",     "💻"),
    ("VTI",  "VTI",     "🧺"),
    ("IWM",  "IWM",     "🏭"),
    ("GLD",  "GLD",     "🥇"),
    ("TLT",  "TLT",     "🏛️"),
]

INDICES = [
    ("S&P500", "^GSPC", "📈"),
    ("NASDAQ", "^IXIC", "📉"),
    ("DOW",    "^DJI",  "🏦"),
]

STOCK_ICONS = {
    "NVDA": "🟩", "AAPL": "🍎", "MSFT": "🪟", "GOOGL": "🔍", "AMZN": "📦",
    "META": "👁️", "AVGO": "📡", "TSLA": "⚡", "BRK-B": "💼", "JPM": "🏛️",
    "LLY": "💊", "WMT": "🛒", "V": "💳", "ORCL": "🗄️", "MA": "💳",
    "XOM": "🛢️", "NFLX": "🎬", "COST": "🏬", "JNJ": "🧴", "PLTR": "🛰️",
}


# ─── Крипто ──────────────────────────────────────────────────────────────────

def crypto() -> dict:
    """{"BTC": "bitcoin", ...} — топ-20 + власні монети Олега (якщо не в топі)."""
    base = {}
    try:
        import llama_prices
        base = dict(llama_prices.get_top20_id_map() or {})
    except Exception as e:
        print(f"[universe] top20 error: {e}")
    if not base:
        try:
            import monitor
            base = dict(monitor._STATIC_COINS_FALLBACK)
        except Exception:
            base = {"BTC": "bitcoin", "ETH": "ethereum"}
    for sym, cid in PERSONAL_COINS.items():
        base.setdefault(sym, cid)
    return base


# ─── Акції ───────────────────────────────────────────────────────────────────

def _market_caps(symbols) -> dict:
    caps = {}
    try:
        import yfinance as yf
    except Exception:
        return caps
    for s in symbols:
        try:
            mc = yf.Ticker(s).fast_info["market_cap"]
            if mc:
                caps[s] = float(mc)
        except Exception:
            pass
    return caps


_MEM = {"ts": 0.0, "symbols": None}


def stocks() -> list:
    """ТОП-10 акцій за капіталізацією: список тікерів. Кеш 24г, fallback статичний."""
    if _MEM["symbols"] and (time.time() - _MEM["ts"]) < STOCKS_TTL_SEC:
        return list(_MEM["symbols"])
    res = _stocks_uncached()
    if res and res != STOCKS_FALLBACK:
        _MEM["ts"], _MEM["symbols"] = time.time(), list(res)
    return res


def _stocks_uncached() -> list:
    store = None
    try:
        import storage as store
        cached = store.load(STOCKS_CACHE_FILE, default=None)
    except Exception:
        cached = None
    now = time.time()
    if isinstance(cached, dict):
        lst = cached.get("symbols")
        if isinstance(lst, list) and len(lst) >= STOCKS_N and (now - (cached.get("ts") or 0)) < STOCKS_TTL_SEC:
            return lst[:STOCKS_N]
    try:
        caps = _market_caps(STOCK_CANDIDATES)
        if len(caps) >= STOCKS_N:
            ranked = [s for s, _ in sorted(caps.items(), key=lambda kv: -kv[1])][:STOCKS_N]
            try:
                if store:
                    store.save(STOCKS_CACHE_FILE, {"ts": now, "symbols": ranked})
            except Exception:
                pass
            return ranked
    except Exception as e:
        print(f"[universe] stocks rank error: {e}")
    # старий кеш (навіть протермінований) краще за статику
    if isinstance(cached, dict) and isinstance(cached.get("symbols"), list) and len(cached["symbols"]) >= STOCKS_N:
        return cached["symbols"][:STOCKS_N]
    return list(STOCKS_FALLBACK)


def stock_rows() -> list:
    """[(назва, тікер, емодзі)] для топ-10 акцій."""
    return [(s, s, STOCK_ICONS.get(s, "🔹")) for s in stocks()]


def etf_rows() -> list:
    return list(ETFS)


def index_rows() -> list:
    return list(INDICES)


def alert_tickers() -> list:
    """[(назва, тікер)] для алертів: індекси + топ-10 акцій + ETF."""
    out, seen = [], set()
    for name, sym, _ in index_rows() + stock_rows() + etf_rows():
        if sym not in seen:
            seen.add(sym)
            out.append((name, sym))
    return out


# ─── Котирування (батчем) ────────────────────────────────────────────────────

def _series(df, sym, n_syms):
    """Витягує колонку Close для тікера з yf.download (multi- або single-ticker)."""
    try:
        if n_syms == 1:
            col = df["Close"]
            if hasattr(col, "columns"):
                col = col.iloc[:, 0]
        else:
            col = df[sym]["Close"]
        return [float(x) for x in col.dropna().tolist()]
    except Exception:
        return []


def _download(symbols, **kw):
    import yfinance as yf
    return yf.download(list(symbols), group_by="ticker", progress=False,
                       auto_adjust=False, threads=True, **kw)


def day_quotes(symbols) -> dict:
    """{sym: (price, pct_vs_prev_close)} одним запитом. Порожньо — якщо недоступно."""
    symbols = list(dict.fromkeys(symbols))
    out = {}
    if not symbols:
        return out
    try:
        df = _download(symbols, period="5d", interval="1d")
        for s in symbols:
            ser = _series(df, s, len(symbols))
            if len(ser) >= 2 and ser[-2]:
                out[s] = (ser[-1], (ser[-1] - ser[-2]) / ser[-2] * 100)
            elif len(ser) == 1:
                out[s] = (ser[-1], None)
    except Exception as e:
        print(f"[universe] day_quotes error: {e}")
    return out


def last_prices(symbols) -> dict:
    """{sym: остання ціна} за 5-хв свічками (для алертів). Батч, потім по одному."""
    symbols = list(dict.fromkeys(symbols))
    out = {}
    if not symbols:
        return out
    try:
        df = _download(symbols, period="1d", interval="5m")
        for s in symbols:
            ser = _series(df, s, len(symbols))
            if ser:
                out[s] = ser[-1]
    except Exception as e:
        print(f"[universe] last_prices batch error: {e}")
    missing = [s for s in symbols if s not in out]
    if missing and len(missing) <= 8:
        try:
            import yfinance as yf
            for s in missing:
                try:
                    h = yf.Ticker(s).history(period="1d", interval="5m")
                    if len(h) > 0:
                        out[s] = float(h["Close"].iloc[-1])
                except Exception:
                    pass
        except Exception:
            pass
    return out
