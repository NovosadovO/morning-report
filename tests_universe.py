"""Крипто ТОП-20 + акції ТОП-10 + ETF у алертах і звітах (запит Олега 16.12.2026)."""
import os, sys, time
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
import types
FAILS = 0
def check(name, cond):
    global FAILS
    print(("OK   " if cond else "FAIL ") + name)
    if not cond: FAILS += 1

import storage, llama_prices, universe, monitor

MEM = {}
storage.load = lambda f, default=None: MEM.get(f, default if default is not None else {})
storage.save = lambda f, d: MEM.__setitem__(f, d) or True

TOP20 = {s: s.lower() + "-id" for s in
         ["BTC","ETH","XRP","BNB","SOL","DOGE","TRX","ADA","LINK","HYPE","XLM","BCH","LTC","AVAX2","SUI","HBAR","SHIB","TON","DOT","UNI"]}
TOP20["BTC"] = "bitcoin"; TOP20["ETH"] = "ethereum"
llama_prices.get_top20_id_map = lambda force_refresh=False: dict(TOP20)

# ── universe.crypto: топ-20 + власні монети ──
c = universe.crypto()
check("crypto: 20 з топу + AVAX/ONDO власні", len(c) == 22 and "AVAX" in c and "ONDO" in c and "SOL" in c)
llama_prices.get_top20_id_map = lambda force_refresh=False: (_ for _ in ()).throw(RuntimeError("down"))
check("crypto: fallback при помилці", "BTC" in universe.crypto() and "AVAX" in universe.crypto())
llama_prices.get_top20_id_map = lambda force_refresh=False: dict(TOP20)

# ── stocks: ранжування за market cap + кеш + fallback ──
caps = {s: 1000 - i for i, s in enumerate(universe.STOCK_CANDIDATES)}
caps["PLTR"] = 5000; caps["NFLX"] = 4000   # мають потрапити в топ
universe._market_caps = lambda syms: dict(caps)
universe._MEM.update(ts=0.0, symbols=None)
top = universe.stocks()
check("stocks: 10 штук", len(top) == 10)
check("stocks: ранжування за капіталізацією", top[0] == "PLTR" and top[1] == "NFLX")
check("stocks: кеш записано", MEM.get(universe.STOCKS_CACHE_FILE, {}).get("symbols") == top)
universe._market_caps = lambda syms: (_ for _ in ()).throw(RuntimeError("no net"))
MEM.clear(); universe._MEM.update(ts=0.0, symbols=None)
check("stocks: fallback без мережі", universe.stocks() == universe.STOCKS_FALLBACK)
universe._market_caps = lambda syms: dict(caps)
MEM.clear(); universe._MEM.update(ts=0.0, symbols=None)

tick = universe.alert_tickers()
syms = [s for _, s in tick]
check("alert_tickers: індекси + 10 акцій + ETF, без дублів", len(syms) == len(set(syms)) and "^GSPC" in syms and "IBIT" in syms and "PLTR" in syms and len(syms) >= 23)

# ── крипто-алерт: не-ядрова монета (SOL) ──
sent = []
monitor.send_telegram = lambda m, *a, **k: sent.append(m) or True
monitor.local_offset = lambda: __import__("datetime").timedelta(hours=1)
now = int(time.time())
prices_now = {}
def fake_simple(id_map, symbols=None, periods=()):
    return {cid: {"usd": prices_now[sym]} for sym, cid in id_map.items() if sym in prices_now}
llama_prices.to_simple_price_shape = fake_simple
prices_now.update({s: 100.0 for s in universe.crypto()})
# історія ~60 хв тому
MEM["crypto_price_snapshots.json"] = {cid: [[now - 3600, 100.0]] for cid in universe.crypto().values()}
prices_now["SOL"] = 106.0     # +6%
prices_now["XRP"] = 94.0      # -6%
prices_now["DOGE"] = 102.0    # +2% — без алерту
prices_now["ONDO"] = 107.0    # власна
monitor.check_crypto_price_alert()
check("crypto alert: 1 повідомлення", len(sent) == 1)
m = sent[0] if sent else ""
check("crypto alert: SOL, XRP, ONDO є; DOGE нема", "SOL" in m and "XRP" in m and "ONDO" in m and "DOGE" not in m)
check("crypto alert: найбільший рух (ONDO +7%) першим", m.index("ONDO") < m.index("SOL") and m.index("ONDO") < m.index("XRP"))
sent.clear()
monitor.check_crypto_price_alert()
check("crypto alert: той самий час — без дубля", len(sent) == 0)

# ── акції/ETF алерт ──
import datetime as _dt
class FakeDT(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return _dt.datetime(2026, 12, 16, 16, 0, tzinfo=_dt.timezone.utc)  # середа 16:00 UTC
monitor.datetime = FakeDT
MEM.clear()
tickers = monitor.ETF_ALERT_TICKERS()
now = int(time.time())
MEM["etf_price_snapshots.json"] = {name: [[now - 3600, 100.0]] for name, _ in tickers}
cur = {sym: 100.0 for _, sym in tickers}
cur["PLTR"] = 104.0; cur["IBIT"] = 95.0; cur["GLD"] = 100.5; cur["^GSPC"] = 100.4
universe.last_prices = lambda syms: {s: cur[s] for s in syms if s in cur}
sent.clear()
monitor.check_etf_price_alert()
check("etf alert: 1 повідомлення", len(sent) == 1)
m = sent[0] if sent else ""
check("etf alert: топ-акція PLTR та ETF IBIT є, GLD/S&P нема", "PLTR" in m and "IBIT" in m and "GLD" not in m and "S&amp;P" not in m)
sent.clear()
monitor.check_etf_price_alert()
check("etf alert: без дубля", len(sent) == 0)

# ── звіти: _fetch_etf_rows бере всі, _get_etf_prices містить акції і ETF ──
universe.day_quotes = lambda syms: {s: (50.0, 1.5) for s in syms}
txt = monitor._get_etf_prices()
check("report: ETF-блок має PLTR, SPY, IBIT, S&amp;P500", all(k in txt for k in ("PLTR", "SPY", "IBIT", "S&amp;P500")))
check("report: 13+ рядків", txt.count("\n") >= 22)
check("report: full додає COIN", "COIN" in monitor._get_etf_prices(full=True))

# ── _format_prices_visual / get_prices показують усі монети ──
lines = "\n".join(f"🟢 <b>{s}</b>  <code>$1.00</code>  <i>+1.00% за 24г</i>" for s in universe.crypto())
out = monitor._format_prices_visual(lines, "") or ""
check("visual: усі 22 монети, не лише 4", all(f"<b>{s}</b>" in out for s in universe.crypto()) and out.count("<b>") >= 22)

# ── графік: BTC, ETH + найбільші рухи ──
cut = time.time() - 30 * 86400
hist = {"bitcoin": [[cut + 1, 100], [cut + 2, 101]], "ethereum": [[cut + 1, 100], [cut + 2, 101]],
        "sol-id": [[cut + 1, 100], [cut + 2, 150]], "xrp-id": [[cut + 1, 100], [cut + 2, 60]],
        "doge-id": [[cut + 1, 100], [cut + 2, 101]]}
pick = [s for s, _ in monitor._pick_chart_coins(hist, cut)]
check("chart: BTC, ETH, SOL, XRP", pick == ["BTC", "ETH", "SOL", "XRP"])
check("chart: без історії — 4 панелі", len(monitor._pick_chart_coins({}, cut)) == 4)
monitor._LAST_CHART_SYMS = pick
check("chart: підпис містить SOL", "SOL" in monitor._crypto_chart_caption(30))

print("FAILS:", FAILS)
sys.exit(1 if FAILS else 0)
