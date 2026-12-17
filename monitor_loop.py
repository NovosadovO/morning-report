#!/usr/bin/env python3
"""
Головний процес. Запускає:
- bot.py               — Telegram bot polling
- monitor.py           — основний звіт кожні 3г
- report2.py           — дайджест кожні 3г (зсув 1.5г)
- report_defi.py       — DeFi & RWA звіт о 07:00 і 19:00
- report_social.py     — соц пост (крипто/акції/DeFi) раз на 3 дні о 10:00
- check_new_emails()   — миттєві сповіщення про листи кожні 5хв
- check_weather_alert()— погодні алерти кожні 30хв
- check_crypto_news()  — крипто новини кожні 4г
- check_calendar_reminders() — нагадування за 30хв до подій кожні 5хв
"""

from tzclock import local_offset, local_tz
import time
import subprocess
import sys
import threading
import signal
import os
try:
    import aigate as _aigate; _aigate.install()  # ворота правди для всіх Gemini-відповідей
except Exception as _e:
    print('[aigate] не ввімкнено:', _e)

from datetime import datetime, timezone, timedelta

# Єдиний фільтр проактивних повідомлень (дублі по змісту, вже закриті питання)
try:
    import outbox as _outbox
    _outbox.install()
except Exception as _e_ob:
    print(f"[outbox] install skipped: {_e_ob}", flush=True)

# Graceful shutdown при SIGTERM (Railway деплой)
def _handle_sigterm(signum, frame):
    print("=== SIGTERM received — shutting down ===", flush=True)
    sys.exit(0)

signal.signal(signal.SIGTERM, _handle_sigterm)
signal.signal(signal.SIGINT, _handle_sigterm)


# ─── BOOT: запуск у правильному Python ────────────────────────────────────────
# Railway перейшов на білдер railpack: він ставить залежності у /app/.venv,
# а старт-команда піднімала СИСТЕМНИЙ python (/mise/installs/...), де немає
# нічого — ні requests, ні kerykeion, ні matplotlib. Через це вмирали астро,
# графіки здоров'я, Strava і Google API. Якщо ми не в тому інтерпретаторі —
# перезапускаємо себе венвовим python (один раз, прапор _VENV_REEXEC).
def _ensure_venv():
    """
    Railway перейшов на білдер railpack: залежності ставляться у
    /app/.venv/lib/python3.11/site-packages, а процес піднімається СИСТЕМНИМ
    python (/mise/installs/...), який того venv не бачить. Через це в проді
    зникли kerykeion (астро), matplotlib (графіки здоров'я), requests, Google API.

    Fix: додаємо site-packages венва прямо в sys.path. Версія Python однакова
    (3.11), тому пакети сумісні. Працює навіть якщо в венві немає bin/python.
    """
    import glob as _glob
    import importlib.util as _ilu
    if _ilu.find_spec("requests") is not None and _ilu.find_spec("matplotlib") is not None:
        return
    added = []
    for pat in ("/app/.venv/lib/python3.*/site-packages",
                "/opt/venv/lib/python3.*/site-packages",
                "/root/.local/lib/python3.*/site-packages"):
        for d in sorted(_glob.glob(pat)):
            if d not in sys.path and os.path.isdir(d):
                sys.path.insert(0, d)
                added.append(d)
    if added:
        import importlib as _il
        _il.invalidate_caches()
        print(f"[boot] додано в sys.path: {', '.join(added)}", flush=True)
    else:
        print("[boot] site-packages венва не знайдено — працюю на фолбеках", flush=True)


try:
    _ensure_venv()
except Exception as _e_boot:
    print(f"[boot] error: {_e_boot}", flush=True)


# ─── ДІАГНОСТИКА РАНТАЙМУ ─────────────────────────────────────────────────────
# Причина: у проді пропадали requests і kerykeion, хоч у requirements.txt вони є.
# Один рядок у логах показує, ЯКИЙ інтерпретатор і що в ньому реально стоїть.
def _runtime_diag():
    import glob as _glob
    # Де взагалі лежать пакети в цьому образі — шукаємо site-packages з requests
    try:
        pats = ["/app/.venv/lib/python*/site-packages", "/opt/venv/lib/python*/site-packages",
                "/usr/lib/python3*/site-packages", "/usr/local/lib/python3*/site-packages",
                "/root/.local/lib/python3*/site-packages", "/app/*/lib/python*/site-packages",
                "/mise/installs/python/*/lib/python*/site-packages"]
        found = []
        for pat in pats:
            for d in _glob.glob(pat):
                try:
                    names = os.listdir(d)
                except Exception:
                    continue
                mark = [n for n in ("requests", "kerykeion", "matplotlib") if n in names]
                found.append(f"{d} [{len(names)} пакетів{', ' + '/'.join(mark) if mark else ''}]")
        print(f"[diag] site-packages: {' | '.join(found) or 'не знайдено'}", flush=True)
        print(f"[diag] /app: {sorted(os.listdir('/app'))[:25]}", flush=True)
    except Exception as _e_sp:
        print(f"[diag] scan error: {_e_sp}", flush=True)
    import importlib.util as _ilu
    mods = ("requests", "kerykeion", "matplotlib", "numpy", "yfinance",
            "googleapiclient", "cryptography", "pypdf", "docx")
    have = [m for m in mods if _ilu.find_spec(m) is not None]
    miss = [m for m in mods if m not in have]
    print(f"[diag] python={sys.executable} {sys.version.split()[0]}", flush=True)
    print(f"[diag] є: {', '.join(have) or '—'}", flush=True)
    print(f"[diag] НЕМА: {', '.join(miss) or '—'}", flush=True)

try:
    _runtime_diag()
except Exception as _e_diag:
    print(f"[diag] error: {_e_diag}", flush=True)


def run_bot():
    """Запускає bot main() inline (не subprocess) — гарантовано один процес."""
    print("=== Starting bot listener ===", flush=True)
    while True:
        try:
            import importlib
            import bot as _bot_module
            importlib.reload(_bot_module)  # перечитуємо модуль при рестарті
            _bot_module.main()
        except Exception as e:
            print(f"Bot crashed: {e}", flush=True)
        print("Bot exited, restarting in 30s...", flush=True)
        time.sleep(30)


_MONITOR_MODULE   = None
_MONITOR_LOCK     = threading.Lock()
_ASSISTANT_MODULE = None
_ASSISTANT_LOCK   = threading.Lock()

def _load_assistant():
    """Singleton — завантажує assistant.py лише раз щоб _STATE_CACHE жив між викликами."""
    global _ASSISTANT_MODULE
    if _ASSISTANT_MODULE is not None:
        return _ASSISTANT_MODULE
    with _ASSISTANT_LOCK:
        if _ASSISTANT_MODULE is not None:
            return _ASSISTANT_MODULE
        import importlib.util, os
        spec = importlib.util.spec_from_file_location(
            "assistant", os.path.join(os.path.dirname(__file__), "assistant.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _ASSISTANT_MODULE = mod
        print("=== assistant.py loaded as singleton ===", flush=True)
        return mod

def _load_monitor():
    """Singleton — завантажує monitor.py лише раз щоб всі потоки ділили той самий storage._CACHE."""
    global _MONITOR_MODULE
    if _MONITOR_MODULE is not None:
        return _MONITOR_MODULE
    with _MONITOR_LOCK:
        if _MONITOR_MODULE is not None:
            return _MONITOR_MODULE
        import importlib.util, os
        spec = importlib.util.spec_from_file_location(
            "monitor", os.path.join(os.path.dirname(__file__), "monitor.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _MONITOR_MODULE = mod
        print("=== monitor.py loaded as singleton ===", flush=True)
        return mod


def run_email_watcher():
    """Нові листи — кожні 5 хвилин.

    ВИМКНЕНО (нижче не запускається): bot.py вже має власний
    _email_checker_loop() (кожні 2 хв, стартує в main()). Обидва цикли
    викликали check_new_emails() на ОКРЕМИХ інстансах модуля monitor.py
    (тут через importlib.util singleton, у bot.py — через звичайний import),
    кожен зі своїм in-memory dedup-кешем (_EMAIL_SENT_INMEM). Якщо обидва
    цикли перевіряли пошту близько одночасно — обидва могли встигнути
    прочитати старий sent_ids ДО того як інший запише новий → дублікат
    AI-аналізу + кнопки відповіді на той самий лист. Лишаємо тільки один
    (bot.py, частіший — 2 хв).
    """
    print("=== Email watcher (5min) — DISABLED, handled by bot.py _email_checker_loop instead ===", flush=True)
    time.sleep(30)
    while True:
        try:
            _load_monitor().check_new_emails()
        except Exception as e:
            print(f"Email watcher error: {e}", flush=True)
        time.sleep(300)


def run_weather_watcher():
    """Погодні алерти — кожні 30 хвилин."""
    print("=== Starting weather watcher (every 30min) ===", flush=True)
    time.sleep(60)
    while True:
        try:
            _load_monitor().check_weather_alert()
        except Exception as e:
            print(f"Weather watcher error: {e}", flush=True)
        time.sleep(1800)


def run_news_watcher():
    """Крипто новини — щодня о 19:30."""
    print("=== Starting crypto news watcher (daily 19:30) ===", flush=True)
    time.sleep(90)
    while True:
        now_local = datetime.now(timezone.utc) + local_offset()
        h, m = now_local.hour, now_local.minute
        if h == 19 and 30 <= m < 35:
            print(f"[Crypto news] Running at {now_local.strftime('%H:%M')}...", flush=True)
            try:
                _load_monitor().check_crypto_news()
            except Exception as e:
                print(f"News watcher error: {e}", flush=True)
            time.sleep(360)  # щоб не запустити двічі
        else:
            time.sleep(60)


def run_report2_loop():
    """Дайджест (новини світу, трафік, курси, AQI) — кожні 3г зі зсувом 1.5г."""
    print("=== Starting report2 loop (every 3h, offset 1.5h) ===", flush=True)
    time.sleep(5400)  # зсув 1.5г
    while True:
        now = datetime.now(timezone.utc)
        print(f"\n[{now.strftime('%Y-%m-%d %H:%M')} UTC] Running report2...", flush=True)
        try:
            subprocess.run([sys.executable, "report2.py"], timeout=120)
        except Exception as e:
            print(f"Report2 error: {e}", flush=True)
        time.sleep(10800)


def run_defi_report_loop():
    """DeFi & RWA звіт — о 07:00 і 19:00 місцевого часу (UTC+2).
    DeFi дайджест (24h зміни) — о 18:15."""
    print("=== Starting DeFi report loop (07:00 + 18:15 digest + 19:00) ===", flush=True)
    while True:
        now_local = datetime.now(timezone.utc) + local_offset()
        h, m = now_local.hour, now_local.minute

        # Повний звіт о 07:00 і 19:00
        if h in (10, 19) and m < 3:
            print(f"[DeFi report] Running at {now_local.strftime('%H:%M')}...", flush=True)
            try:
                subprocess.run([sys.executable, "report_defi.py"], timeout=300)
            except Exception as e:
                print(f"DeFi report error: {e}", flush=True)
            time.sleep(300)

        # 24h дайджест о 18:15
        elif h == 18 and 15 <= m < 20:
            print(f"[DeFi digest] Running 24h digest at {now_local.strftime('%H:%M')}...", flush=True)
            try:
                import sys as _sys, os as _os
                _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
                from report_defi import send_defi_digest
                send_defi_digest()
            except Exception as e:
                print(f"DeFi digest error: {e}", flush=True)
            time.sleep(360)  # не запускати знову у те ж вікно

        else:
            time.sleep(60)


def _hg(name: str) -> bool:
    """Один окремий AI-блок на годину. Помилка воріт не блокує роботу."""
    try:
        import hourgate as _hgm
        return bool(_hgm.allow(name))
    except Exception as _e_hg:
        print(f"[hourgate] skip {name}: {_e_hg}", flush=True)
        return True


def run_monitor_loop():
    """
    Основний звіт — перевіряє кожну хвилину чи ми точно на :00.
    Запускає monitor.py лише ОДИН РАЗ на годину — дублів немає.

    АНТИДУБЛЬ: після запуску спимо 180с (3 хв) — виходимо за вікно m < 3.
    """
    print("=== Starting monitor loop v2026-06-16 (check every 1min, only at :00, sleep 180s after run) ===", flush=True)
    while True:
        now = datetime.now(timezone.utc)
        now_local = now + local_offset()
        m = now_local.minute
        # Запускаємо ТІЛЬКИ на першій хвилині години (:00)
        # Вікно звужено до m == 0 щоб виключити дублі при m=1,2
        if m in (0, 15, 30, 45):
            print(f"\n[{now.strftime('%Y-%m-%d %H:%M')} UTC] Running monitor INLINE (local {now_local.strftime('%H:%M')})...", flush=True)
            try:
                # INLINE замість subprocess: логи AI-блоків видно в реальному часі,
                # без timeout/capture_output (які різали AI у автозвіті).
                # Той самий шлях що й ручний /звіт, який працює коректно.
                _mon = _load_monitor()
                _mon._FORCE_REPORT = False  # авто-режим: slot dedup активний
                _mon.main()
                print(f"[monitor] inline run done", flush=True)
            except Exception as e:
                import traceback
                print(f"Monitor error: {e}\n{traceback.format_exc()}", flush=True)
            # АНТИДУБЛЬ: спимо 3 хв щоб ГАРАНТОВАНО вийти за вікно m==0
            print(f"[monitor] sleeping 300s after run (anti-dup guard)", flush=True)
            time.sleep(300)
        else:
            time.sleep(60)


# ─── ЗАПУСК ───────────────────────────────────────────────────────────────────

def run_calendar_reminder_watcher():
    """Нагадування за 30хв до подій — кожні 5 хвилин."""
    print("=== Starting planner trigger watcher (every 5min) ===", flush=True)
    print("[calendar] старі нагадування (1 год) вимкнено — працює calendar_watch", flush=True)
    time.sleep(45)
    while True:
        # check_calendar_reminders() ВИМКНЕНО: дублювало calendar_watch.tick()
        # (t2h / t30 / after + кнопки). Єдине джерело нагадувань — calendar_watch.
        try:
            import sys, os as _os
            sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
            import planner as _planner
            _planner.check_planner_triggers()
        except Exception as e:
            print(f"Planner trigger error: {e}", flush=True)
        time.sleep(300)


def run_social_post_loop():
    """Соціальний пост (крипто/акції/DeFi) — раз на 3 дні о 10:00 місцевого часу."""
    print("=== Starting social post loop (every 3 days at 10:00) ===", flush=True)
    time.sleep(120)  # затримка старту
    while True:
        now_local = datetime.now(timezone.utc) + local_offset()
        h, m = now_local.hour, now_local.minute
        if h == 10 and m < 5:
            print(f"[Social post] Checking at {now_local.strftime('%H:%M')}...", flush=True)
            try:
                subprocess.run([sys.executable, "report_social.py"], timeout=120)
            except Exception as e:
                print(f"Social post error: {e}", flush=True)
            time.sleep(360)  # щоб не запустити двічі у те саме вікно
        else:
            time.sleep(60)


def run_traffic_watcher():
    """Трафік — перевіряє події в календарі кожні 5 хв."""
    print("=== Starting traffic watcher (every 5min) ===", flush=True)
    time.sleep(60)
    while True:
        try:
            import sys, os
            sys.path.insert(0, os.path.dirname(__file__))
            from traffic import check_calendar_traffic
            check_calendar_traffic()
        except Exception as e:
            print(f"Traffic watcher error: {e}", flush=True)
        time.sleep(300)


def run_habits_loop():
    """Трекер звичок — щоденні питання + тижневий/місячний звіт.
    Запускається як in-process модуль (не subprocess) щоб зберігати
    in-memory стан між ітераціями і не дублювати повідомлення.
    habits.run() має власний while True — просто запускаємо і ловимо краш.
    """
    print("=== Starting habits tracker (in-process) ===", flush=True)
    import importlib.util, os as _os
    while True:
        try:
            # Завантажуємо заново тільки після краша — _INMEM_SENT скидається
            spec = importlib.util.spec_from_file_location(
                "habits", _os.path.join(_os.path.dirname(__file__), "habits.py"))
            _habits_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(_habits_mod)
            _habits_mod.run()  # блокує вічно — власний while True
        except Exception as e:
            print(f"Habits crashed: {e}, restarting in 30s...", flush=True)
            time.sleep(30)


def run_shift_reminder_watcher():
    """ВИМКНЕНО — дублює check_calendar_reminders (1г) і check_smart_notifications (1.5г).
    Залишено як no-op щоб не ламати Thread запуск нижче (але thread не стартує — закоментований)."""
    return


def run_morning_brief_watcher():
    """DEPRECATED — замінено на check_morning_context. Нічого не робить."""
    print("=== morning_brief_watcher DISABLED (replaced by morning_context) ===", flush=True)


def run_crypto_alert_watcher():
    """Крипто алерт >5% — кожні 15 хвилин."""
    print("=== Starting crypto price alert watcher (every 15min) ===", flush=True)
    time.sleep(80)
    while True:
        try:
            _load_monitor().check_crypto_price_alert()
        except Exception as e:
            print(f"Crypto alert watcher error: {e}", flush=True)
        time.sleep(900)


def run_etf_alert_watcher():
    """ETF/S&P500 алерт >3% — кожні 15 хвилин (тільки в торгові години NYSE)."""
    print("=== Starting ETF price alert watcher (every 15min) ===", flush=True)
    time.sleep(100)
    while True:
        try:
            _load_monitor().check_etf_price_alert()
        except Exception as e:
            print(f"ETF alert watcher error: {e}", flush=True)
        time.sleep(900)


def run_water_reminder_watcher():
    """Нагадування пити воду — перевірка кожні 5 хв."""
    print("=== Starting water reminder watcher ===", flush=True)
    time.sleep(90)
    while True:
        try:
            _load_monitor().check_water_reminder()
        except Exception as e:
            print(f"Water reminder watcher error: {e}", flush=True)
        time.sleep(300)


def run_weekly_plan_watcher():
    """Щопонеділка план тижня і статистика звичок — перевірка кожну хвилину."""
    print("=== Starting weekly plan watcher ===", flush=True)
    time.sleep(100)
    while True:
        try:
            m = _load_monitor()
            m.check_weekly_plan()
            m.check_weekly_habit_stats()
        except Exception as e:
            print(f"Weekly plan watcher error: {e}", flush=True)
        try:
            from habit_streaks import check_streak_risk
            check_streak_risk()
        except Exception as e:
            print(f"Habit streak risk check error: {e}", flush=True)
        try:
            _load_monitor().check_unread_digest()
        except Exception as e:
            print(f"Unread digest check error: {e}", flush=True)
        time.sleep(60)


def run_weight_reminder_watcher():
    """Нагадування зважитись — перевірка кожну хвилину."""
    print("=== Starting weight reminder watcher ===", flush=True)
    time.sleep(80)
    while True:
        try:
            _load_monitor().check_weight_reminder()
        except Exception as e:
            print(f"Weight reminder watcher error: {e}", flush=True)
        time.sleep(60)


def run_traffic_shift_watcher():
    """Трафік перед зміною — о 05:00 і 17:00."""
    print("=== Starting traffic shift watcher ===", flush=True)
    time.sleep(75)
    while True:
        try:
            _load_monitor().check_traffic_before_shift()
        except Exception as e:
            print(f"Traffic shift watcher error: {e}", flush=True)
        time.sleep(60)


def run_day_summary_watcher():
    """Підсумок дня о 19:00 — перевірка кожну хвилину."""
    print("=== Starting day summary watcher (19:00) ===", flush=True)
    time.sleep(65)
    while True:
        try:
            _load_monitor().check_day_summary()
        except Exception as e:
            print(f"Day summary watcher error: {e}", flush=True)
        time.sleep(60)


def run_event_done_watcher():
    """Питає 'Виконано?' після закінчення події — кожні 5 хвилин."""
    print("=== Starting event done watcher (every 5min) ===", flush=True)
    time.sleep(55)
    while True:
        try:
            _load_monitor().check_event_done()
        except Exception as e:
            print(f"Event done watcher error: {e}", flush=True)
        time.sleep(300)


threading.Thread(target=run_bot,                      daemon=True).start()
# threading.Thread(target=run_email_watcher, daemon=True).start()  # DISABLED — duplicate of bot.py _email_checker_loop, was causing occasional duplicate email notifications
threading.Thread(target=run_weather_watcher,          daemon=True).start()
threading.Thread(target=run_news_watcher,             daemon=True).start()
threading.Thread(target=run_report2_loop,             daemon=True).start()
threading.Thread(target=run_defi_report_loop,         daemon=True).start()
threading.Thread(target=run_calendar_reminder_watcher, daemon=True).start()
threading.Thread(target=run_social_post_loop,         daemon=True).start()
threading.Thread(target=run_traffic_watcher,          daemon=True).start()
threading.Thread(target=run_habits_loop,              daemon=True).start()
# run_shift_reminder_watcher — замінено на check_calendar_reminders (1г)
threading.Thread(target=run_morning_brief_watcher,    daemon=True).start()
threading.Thread(target=run_crypto_alert_watcher,     daemon=True).start()
threading.Thread(target=run_etf_alert_watcher,        daemon=True).start()
threading.Thread(target=run_weekly_plan_watcher,      daemon=True).start()
threading.Thread(target=run_weight_reminder_watcher,  daemon=True).start()
threading.Thread(target=run_traffic_shift_watcher,    daemon=True).start()
threading.Thread(target=run_day_summary_watcher,      daemon=True).start()
threading.Thread(target=run_event_done_watcher,       daemon=True).start()


def run_reminders_watcher():
    """Нагадування з data/reminders.json — кожну хвилину. Підтримка repeat: daily."""
    import urllib.request, urllib.parse, base64, json, os

    # In-process dedup — ніколи не надсилати один id двічі в одну хвилину
    _sent_this_process: set = set()  # зберігається поки процес живий
    from datetime import datetime, timezone, timedelta
    GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
    TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN","")
    TELEGRAM_CHAT  = os.environ.get("TELEGRAM_CHAT_ID","")

    def tg_send_with_buttons(text, reminder_id):
        # quiet-guard: режим сну (/сон) — жодних сповіщень і нагадувань до 04:00
        try:
            import quiet as _q_g
            if _q_g.blocked("msg"):
                print("[quiet] 🌙 сон: tg_send_with_buttons придушено", flush=True)
                return False
        except Exception:
            pass
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        safe_id = reminder_id.replace("/","_").replace("@","_")[:50]

        keyboard = [[
            {"text": "✅ Зробив", "callback_data": f"reminder_yes_{safe_id}"},
            {"text": "❌ Не зробив", "callback_data": f"reminder_no_{safe_id}"},
        ]]

        data = json.dumps({
            "chat_id": TELEGRAM_CHAT,
            "text": text,
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": keyboard}
        }).encode()
        req = urllib.request.Request(url, data=data, headers={"Content-Type":"application/json"})
        try:
            urllib.request.urlopen(req, timeout=10)
        except Exception as e:
            print(f"tg_send error: {e}")
            return False
        # Повторне нагадування, якщо не відповість (90 хв / 180 хв, макс. 2 рази)
        try:
            import rereminder as _rr
            _rr.track("reminder", safe_id, text, keyboard)
        except Exception as _e_rr:
            print(f"rereminder track error: {_e_rr}", flush=True)
        return True

    def gh_get():
        url = "https://api.github.com/repos/NovosadovO/morning-report/contents/data/reminders.json"
        req = urllib.request.Request(url, headers={
            "Authorization": f"token {GITHUB_TOKEN}",
            "User-Agent": "morning-report-bot"
        })
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                d = json.loads(r.read())
                content = base64.b64decode(d["content"]).decode()
                return json.loads(content), d["sha"]
        except: return [], None

    def gh_save(data, sha):
        url = "https://api.github.com/repos/NovosadovO/morning-report/contents/data/reminders.json"
        content = base64.b64encode(json.dumps(data, indent=2, ensure_ascii=False).encode()).decode()
        body = json.dumps({"message": "update reminders", "content": content, "sha": sha}).encode()
        req = urllib.request.Request(url, data=body, headers={
            "Authorization": f"token {GITHUB_TOKEN}",
            "Content-Type": "application/json",
            "User-Agent": "morning-report-bot"
        }, method="PUT")
        try: urllib.request.urlopen(req, timeout=10)
        except: pass

    print("=== Starting reminders watcher (every 1min, supports repeat:daily) ===", flush=True)
    while True:
        try:
            reminders, sha = gh_get()
            now_local = (datetime.now(timezone.utc) + local_offset()).strftime("%Y-%m-%dT%H:%M")
            changed = False
            # Застарілі ручні нагадування (Apple Health / QWatch) — видалені за
            # запитом Олега 15.11: усі дані здоров'я тільки з Garmin Connect.
            _obsolete = {"health_data_daily"}
            if any(r.get("id") in _obsolete for r in reminders):
                reminders = [r for r in reminders if r.get("id") not in _obsolete]
                changed = True
            for r in reminders:
                rid = r.get("id", "")
                if r.get("sent"):
                    continue

                r_dt_utc = r.get("datetime_utc", "")
                # Конвертуємо час нагадування з UTC в локальний для порівняння
                r_dt_local = r_dt_utc[:16]
                try:
                    _rdt = datetime.fromisoformat(r_dt_utc)
                    r_dt_local = (_rdt + local_offset(_rdt)).strftime("%Y-%m-%dT%H:%M")
                except Exception:
                    pass

                if r_dt_local > now_local:
                    continue  # ще не час

                # In-process dedup: ключ = id + хвилина запуску (для repeat:daily — id+дата)
                if r.get("repeat") == "daily":
                    dedup_key = f"{rid}__{now_local[:10]}"  # раз на день
                else:
                    dedup_key = rid  # одноразове — ніколи більше

                if dedup_key in _sent_this_process:
                    # Якщо gh_save не спрацювала — примусово позначаємо
                    if not r.get("repeat"):
                        r["sent"] = True
                        changed = True
                    continue

                _sent_this_process.add(dedup_key)
                tg_send_with_buttons(r["text"], rid)
                print(f"Reminder sent: {rid}", flush=True)
                changed = True

                if r.get("repeat") == "daily":
                    # Зсуваємо на наступний день
                    old_dt = datetime.fromisoformat(r_dt_utc)
                    r["datetime_utc"] = (old_dt + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")
                    print(f"  repeat:daily → next: {r['datetime_utc']}", flush=True)
                else:
                    r["sent"] = True

            if changed and sha:
                gh_save(reminders, sha)
        except Exception as e:
            print(f"Reminders watcher error: {e}", flush=True)
        try:
            import rereminder as _rr_t
            _rr_t.tick()
        except Exception as e:
            print(f"rereminder tick error: {e}", flush=True)
        time.sleep(60)


threading.Thread(target=run_reminders_watcher, daemon=True).start()


def run_health_alert_watcher():
    """Health алерти (HRV/стрес/кроки) — кожні 15 хв після того як дані занесені."""
    print("=== Starting health alert watcher (every 15min) ===", flush=True)
    time.sleep(110)
    while True:
        try:
            _load_monitor().check_health_alert()
        except Exception as e:
            print(f"Health alert watcher error: {e}", flush=True)
        time.sleep(900)


threading.Thread(target=run_health_alert_watcher, daemon=True).start()


def run_health_remind_watcher():
    """Нагадування внести health дані о 22:00 якщо не занесено."""
    print("=== Starting health remind watcher (22:00) ===", flush=True)
    time.sleep(115)
    while True:
        try:
            _load_monitor().check_health_data_reminder()
        except Exception as e:
            print(f"Health remind watcher error: {e}", flush=True)
        time.sleep(60)


threading.Thread(target=run_health_remind_watcher, daemon=True).start()


def run_garmin_sync_watcher():
    """Пряме підтягування з Garmin Connect (кроки/сон/пульс/HRV/Body Battery/
    стрес/SpO2/VO2max/вага/пробіжки) — ЄДИНЕ джерело даних здоров'я (запит
    Олега, 08.10, 09.10, 12.10 — "всі дані від гармін... і біг... все").
    Кожні 3 години: живий запит (fetch_live, тягне й пробіжки через
    sync_running_activities) + одразу надсилає Олегу блок даних з
    AI-рекомендаціями (healthai.garmin_periodic_notify).
    Частіше немає смислу й зайве навантаження на Garmin API (ризик rate-limit)."""
    print("=== Starting Garmin Connect sync watcher (every 3h) ===", flush=True)
    time.sleep(150)
    while True:
        try:
            import healthai
            healthai.garmin_periodic_notify()
        except Exception as e:
            print(f"[garmin_sync] watcher error: {e}", flush=True)
        time.sleep(10800)


threading.Thread(target=run_garmin_sync_watcher, daemon=True).start()


def run_astro_watcher():
    """ВИМКНЕНО — астро вбудовано в годинний звіт. Залишено лише алерти (run_astro_alert_watcher)."""
    return
    print("=== Starting astro watcher (morning + afternoon + evening) ===", flush=True)
    import os, sys
    sys.path.insert(0, os.path.dirname(__file__))

    def _astro_gh_sent(slot_key):
        """Check if astro was already sent (slot_key = date_morning / date_evening). Returns bool."""
        try:
            from storage import _load_github
            data = _load_github("astro_sent.json") or {}
            return bool(data.get(slot_key))
        except Exception as e:
            print(f"[astro] dedup check error: {e}", flush=True)
            return False

    def _astro_gh_mark(slot_key):
        """Mark astro as sent in GitHub."""
        try:
            from storage import _load_github, _save_github
            data = _load_github("astro_sent.json") or {}
            data[slot_key] = True
            _save_github("astro_sent.json", data)
        except Exception as e:
            print(f"[astro] dedup save error: {e}", flush=True)
    time.sleep(120)

    def _send_astro(label):
        # quiet-guard: режим сну (/сон) — жодних сповіщень і нагадувань до 04:00
        try:
            import quiet as _q_g
            if _q_g.blocked("msg"):
                print("[quiet] 🌙 сон: _send_astro придушено", flush=True)
                return False
        except Exception:
            pass
        import importlib, urllib.request, urllib.parse, json as _json, os as _os, tempfile
        import astro as _astro_mod, astro_chart as _chart_mod
        importlib.reload(_astro_mod)
        importlib.reload(_chart_mod)
        token = _os.environ.get("TELEGRAM_TOKEN", "")
        chat  = _os.environ.get("TELEGRAM_CHAT_ID", "")

        # 1. Generate chart image
        chart_path = None
        try:
            chart_path = _chart_mod.generate_natal_chart()
        except Exception as e:
            print(f"Chart generation failed: {e}", flush=True)

        # 2. Send chart image (sendPhoto) if available
        if chart_path and _os.path.exists(chart_path):
            try:
                boundary = "----TelegramBoundary"
                with open(chart_path, "rb") as f:
                    img_data = f.read()
                body = (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="chat_id"\r\n\r\n{chat}\r\n'
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="photo"; filename="astro_chart.png"\r\n'
                    f"Content-Type: image/png\r\n\r\n"
                ).encode() + img_data + f"\r\n--{boundary}--\r\n".encode()
                photo_url = f"https://api.telegram.org/bot{token}/sendPhoto"
                req2 = urllib.request.Request(
                    photo_url, data=body,
                    headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
                )
                urllib.request.urlopen(req2, timeout=30)
                print(f"Astro chart image sent [{label}]", flush=True)
            except Exception as e:
                print(f"Chart send failed: {e}", flush=True)
            finally:
                try: _os.unlink(chart_path)
                except: pass

        # 3. Send text report as separate message
        report = _astro_mod.get_astro_report()
        # Split if > 4000 chars (Telegram limit)
        chunks = [report[i:i+4000] for i in range(0, len(report), 4000)]
        msg_url = f"https://api.telegram.org/bot{token}/sendMessage"
        for chunk in chunks:
            payload = _json.dumps({"chat_id": chat, "text": chunk, "parse_mode": "HTML"}).encode()
            req3 = urllib.request.Request(msg_url, data=payload, headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req3, timeout=15)
        print(f"Astro report text sent [{label}]", flush=True)

    while True:
        try:
            now_local = datetime.now(timezone.utc) + local_offset()
            today = now_local.strftime("%Y-%m-%d")
            h, m = now_local.hour, now_local.minute

            # ── Ранковий ──
            morning_key = f"{today}_morning"
            if not _astro_gh_sent(morning_key):
                try:
                    from monitor import _get_today_shift_type
                    shift = _get_today_shift_type()
                except Exception:
                    shift = "weekend"
                send_hour = 8 if shift == "early" else 11
                # Вікно: від send_hour до 12:59
                if h >= send_hour and h < 13:
                    _send_astro(f"morning shift={shift} h={h}")
                    _astro_gh_mark(morning_key)
                    time.sleep(360)
                    continue

            # ── Обідній о 13:00 ──
            afternoon_key = f"{today}_afternoon"
            if not _astro_gh_sent(afternoon_key):
                # Вікно 13:00–16:59
                if h >= 13 and h < 17:
                    _send_astro(f"afternoon h={h}")
                    _astro_gh_mark(afternoon_key)
                    time.sleep(360)
                    continue

            # ── Вечірній о 20:00 ──
            evening_key = f"{today}_evening"
            if not _astro_gh_sent(evening_key):
                # Вікно 20:00–23:59
                if h >= 20:
                    _send_astro(f"evening h={h}")
                    _astro_gh_mark(evening_key)
                    time.sleep(360)
                    continue

        except Exception as e:
            print(f"Astro watcher error: {e}", flush=True)
        time.sleep(60)


threading.Thread(target=run_astro_watcher, daemon=True).start()  # no-op — вимкнено


def run_astro_alert_watcher():
    """
    Кожні 30 хв перевіряє нові астро-події:
    - планета змінила знак або натальний дім
    - з'явився новий аспект між транзитними планетами
    Надсилає короткий алерт у Telegram тільки якщо є щось нове.
    """
    # quiet-guard: режим сну (/сон) — фонові сповіщення не шлемо до 04:00
    try:
        import quiet as _q_g2
        if _q_g2.blocked("msg"):
            print("[quiet] 🌙 сон: run_astro_alert_watcher пропущено", flush=True)
            return
    except Exception:
        pass
    print("=== Starting astro alert watcher (every 30 min) ===", flush=True)
    import os as _os, sys as _sys, importlib, json as _json, urllib.request as _url

    _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
    time.sleep(180)  # чекаємо 3 хв після старту

    token = _os.environ.get("TELEGRAM_TOKEN", "")
    chat  = _os.environ.get("TELEGRAM_CHAT_ID", "")

    while True:
        try:
            import astro as _astro_mod
            importlib.reload(_astro_mod)
            alerts = _astro_mod.get_astro_alerts()

            if alerts and token and chat:
                header = "🔮 <b>АСТРО-АЛЕРТ</b>\n━━━━━━━━━━━━━━━━━━━━\n"
                text = header + "\n\n".join(alerts)
                # AI-розбір самої події: що це означає саме для Олега
                # (зміна, локація, реакції — усе підмішує _gem_post усередині).
                # 08.10.2026 (запит Олега, "астро прийшло двічі"): цей AI-розбір
                # і AI-розбір у годинному звіті рахувались НЕЗАЛЕЖНО — обидва
                # шляхи могли смикнути Gemini в межах кількох хвилин одне від
                # одного, і Олег бачив 2 повних астро-АІ-розбори поспіль.
                # Тепер обидва шляхи ділять ОДИН hourgate("astro_ai", 12) —
                # хто перший встиг за 12-годинне вікно, той і дав AI-текст,
                # другий шле тільки факти без розбору.
                try:
                    import hourgate as _hg_aa
                    _astro_ai_slot_free = _hg_aa.allow_every("astro_ai", 12)
                except Exception as _e_hg_aa:
                    print(f"[astro_alert] hourgate error: {_e_hg_aa}", flush=True)
                    _astro_ai_slot_free = True
                if not _astro_ai_slot_free:
                    print("[astro_alert] AI-розбір пропущено — вже був "
                          "в межах 12г (2х/день), шлю тільки факти", flush=True)
                else:
                    try:
                        import monitor as _m_ai
                        _key_ai = _os.environ.get("GEMINI_API_KEY", "")
                        if _key_ai:
                            _ai = _m_ai._get_astro_ai_analysis(
                                text, _key_ai, shift_hint="астро-алерт")
                            if _ai and len(_ai) > 80:
                                text += "\n\n🧠 <b>ЩО ЦЕ ОЗНАЧАЄ</b>\n" + _ai
                                print(f"[astro_alert] AI-розбір додано "
                                      f"({len(_ai)} симв.)", flush=True)
                            else:
                                print("[astro_alert] AI порожній — шлю без розбору",
                                      flush=True)
                    except Exception as _e_ai:
                        print(f"[astro_alert] AI error: {_e_ai}", flush=True)
                chunks = [text[i:i+4000] for i in range(0, len(text), 4000)]
                msg_url = f"https://api.telegram.org/bot{token}/sendMessage"
                for chunk in chunks:
                    payload = _json.dumps({
                        "chat_id": chat, "text": chunk, "parse_mode": "HTML"
                    }).encode()
                    req = _url.Request(msg_url, data=payload, headers={"Content-Type": "application/json"})
                    _url.urlopen(req, timeout=15)
                print(f"[astro_alert] sent {len(alerts)} alerts", flush=True)
            else:
                print("[astro_alert] no new events", flush=True)

        except Exception as e:
            print(f"[astro_alert] error: {e}", flush=True)

        time.sleep(1800)  # 30 хвилин


threading.Thread(target=run_astro_alert_watcher, daemon=True).start()


def run_extra_watchers():
    """Додаткові проактивні функції — перевірка кожні 3 хвилини."""
    print("=== Starting extra watchers (crypto weekly, net worth, invest digest, fasting, pre-shift weather, learning streak) ===", flush=True)
    time.sleep(120)
    while True:
        try:
            m = _load_monitor()
            m.check_crypto_weekly_summary()
            m.check_net_worth_reminder()
            m.check_investment_news_digest()
            m.check_fasting_reminder()
            m.check_pre_shift_weather()
            m.check_learning_streak()
        except Exception as e:
            print(f"Extra watchers error: {e}", flush=True)
        time.sleep(300)


threading.Thread(target=run_extra_watchers, daemon=True).start()


def run_smart_notifications_watcher():
    """Розумні контекст-залежні нотифікації — кожну хвилину."""
    print("=== Starting smart notifications watcher ===", flush=True)
    time.sleep(95)
    while True:
        try:
            _load_monitor().check_smart_notifications()
        except Exception as e:
            print(f"Smart notif watcher error: {e}", flush=True)
        time.sleep(60)


threading.Thread(target=run_smart_notifications_watcher, daemon=True).start()

def run_morning_context_watcher():
    """Ранковий контекст (AI + погода + календар) — кожну хвилину."""
    print("=== Starting morning context watcher ===", flush=True)
    time.sleep(130)
    while True:
        try:
            _load_monitor().check_morning_context()
        except Exception as e:
            print(f"Morning context watcher error: {e}", flush=True)
        time.sleep(60)


def run_run_coach_watcher():
    """Тренер бігу — нагадування до тренування кожну хвилину."""
    print("=== Starting run coach watcher ===", flush=True)
    time.sleep(135)
    while True:
        try:
            _load_monitor().check_run_coach()
        except Exception as e:
            print(f"Run coach watcher error: {e}", flush=True)
        time.sleep(60)


def run_nutrition_watcher():
    """Нагадування харчування — кожну хвилину."""
    print("=== Starting nutrition reminder watcher ===", flush=True)
    time.sleep(140)
    while True:
        try:
            _load_monitor().check_nutrition_reminder()
        except Exception as e:
            print(f"Nutrition watcher error: {e}", flush=True)
        time.sleep(60)


def run_sleep_quality_watcher():
    """Якість сну — питає вранці о 08:00 кожну хвилину."""
    print("=== Starting sleep quality watcher ===", flush=True)
    time.sleep(145)
    while True:
        try:
            _load_monitor().check_sleep_quality()
        except Exception as e:
            print(f"Sleep quality watcher error: {e}", flush=True)
        time.sleep(60)


def run_crypto_morning_watcher():
    """Крипто-ранок — AI огляд портфелю о 08:30 кожну хвилину."""
    print("=== Starting crypto morning watcher ===", flush=True)
    time.sleep(150)
    while True:
        try:
            _load_monitor().check_crypto_morning()
        except Exception as e:
            print(f"Crypto morning watcher error: {e}", flush=True)
        time.sleep(60)


def run_week_goals_watcher():
    """Цілі тижня — щопонеділка і щоп'ятниці кожну хвилину."""
    print("=== Starting week goals watcher ===", flush=True)
    time.sleep(155)
    while True:
        try:
            _load_monitor().check_week_goals()
        except Exception as e:
            print(f"Week goals watcher error: {e}", flush=True)
        time.sleep(60)


def run_calendar_live_watcher():
    """Живий календар — сповіщення за 15хв і при старті події кожні 5 хв."""
    # ВИМКНЕНО: check_calendar_live() (15 хв + "починається зараз") дублювало
    # calendar_watch.tick(). Єдине джерело календарних нагадувань — calendar_watch.
    print("=== calendar live watcher DISABLED (calendar_watch active) ===", flush=True)
    return


threading.Thread(target=run_morning_context_watcher,  daemon=True).start()
threading.Thread(target=run_run_coach_watcher,         daemon=True).start()
threading.Thread(target=run_nutrition_watcher,         daemon=True).start()
threading.Thread(target=run_sleep_quality_watcher,     daemon=True).start()
threading.Thread(target=run_crypto_morning_watcher,    daemon=True).start()
threading.Thread(target=run_week_goals_watcher,        daemon=True).start()
threading.Thread(target=run_calendar_live_watcher,     daemon=True).start()


def run_mood_watcher():
    """Вечірнє питання про настрій — о 21:30."""
    print("=== Starting mood evening watcher ===", flush=True)
    time.sleep(165)
    while True:
        try:
            _load_monitor().check_mood_evening()
        except Exception as e:
            print(f"Mood watcher error: {e}", flush=True)
        time.sleep(60)


def run_step_goal_watcher():
    """Прогрес кроків — о 18:00 у вільний день."""
    print("=== Starting step goal watcher ===", flush=True)
    time.sleep(170)
    while True:
        try:
            _load_monitor().check_step_goal()
        except Exception as e:
            print(f"Step goal watcher error: {e}", flush=True)
        time.sleep(60)


def run_friday_recap_watcher():
    """П'ятничний підсумок тижня — о 20:00."""
    print("=== Starting friday recap watcher ===", flush=True)
    time.sleep(175)
    while True:
        try:
            _load_monitor().check_friday_recap()
        except Exception as e:
            print(f"Friday recap watcher error: {e}", flush=True)
        time.sleep(60)


def run_weight_trend_watcher():
    """Алерт якщо вага росте 3+ дні — о 10:00."""
    print("=== Starting weight trend watcher ===", flush=True)
    time.sleep(180)
    while True:
        try:
            _load_monitor().check_weight_trend_alert()
        except Exception as e:
            print(f"Weight trend watcher error: {e}", flush=True)
        time.sleep(60)


threading.Thread(target=run_mood_watcher,         daemon=True).start()
threading.Thread(target=run_step_goal_watcher,    daemon=True).start()
threading.Thread(target=run_friday_recap_watcher, daemon=True).start()
threading.Thread(target=run_weight_trend_watcher, daemon=True).start()


def run_planet_ingress_watcher():
    """Транзит планет — зміна знаку або натального дому. Перевірка кожні 30 хв."""
    print("=== Starting planet ingress watcher (every 30min) ===", flush=True)
    time.sleep(200)
    while True:
        try:
            _load_monitor().check_planet_ingress()
        except Exception as e:
            print(f"Planet ingress watcher error: {e}", flush=True)
        time.sleep(1800)


# ВИМКНЕНО (08.10.2026, запит Олега: "бот пише одні і ті самі повідомлення").
# check_planet_ingress() рахує ТЕ САМЕ (зміна знаку/дому планети), що й
# astro.get_astro_alerts() у run_astro_alert_watcher нижче — обидва
# незалежно детектили один і той самий транзит і слали 2 окремих алерти
# про одну подію. astro_alert_watcher лишається єдиним джерелом + має AI-розбір.
# threading.Thread(target=run_planet_ingress_watcher, daemon=True).start()


def run_transit_aspects_watcher():
    """Транзитні аспекти до натальних планет — перевірка кожні 30 хвилин."""
    print("=== Starting transit aspects watcher (every 30min) ===", flush=True)
    time.sleep(300)  # затримка при старті щоб не перевантажувати
    while True:
        try:
            _load_monitor().check_transit_aspects()
        except Exception as e:
            print(f"Transit aspects watcher error: {e}", flush=True)
        time.sleep(1800)

# ВИМКНЕНО (08.10.2026, той самий дублікат, що й planet_ingress — див. коментар
# вище). check_transit_aspects() рахує ТЕ САМЕ (нові аспекти між транзитними
# планетами), що astro.get_astro_alerts() в run_astro_alert_watcher.
# threading.Thread(target=run_transit_aspects_watcher, daemon=True).start()


def run_proactive_watcher():
    """Проактивні повідомлення від бота — кожні 30 хвилин.
    Модуль завантажується ОДИН РАЗ щоб _SENT_INMEM не скидався між викликами.
    """
    print("=== Starting proactive watcher (every 30min) ===", flush=True)
    time.sleep(210)  # чекаємо 3.5 хв після старту
    import importlib.util, os as _os
    # Завантажуємо один раз — in-memory стан зберігається
    spec = importlib.util.spec_from_file_location(
        "proactive", _os.path.join(_os.path.dirname(__file__), "proactive.py"))
    _proactive_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(_proactive_mod)
    while True:
        try:
            _proactive_mod.check_proactive()
        except Exception as e:
            print(f"Proactive watcher error: {e}", flush=True)
        try:
            _proactive_mod.check_ai_observations()
        except Exception as e:
            print(f"AI observations watcher error: {e}", flush=True)
        time.sleep(1800)  # 30 хвилин


threading.Thread(target=run_proactive_watcher, daemon=True).start()


# StepsApp watcher видалено (запит Олега, 09.10) — дані здоров'я тільки
# з Garmin Connect (run_garmin_sync_watcher вище, кожні 3 год).

# QWatch watcher видалено (запит Олега, 09.10) — ручний paste QWatch-тексту
# більше не підтримується, дані тільки з Garmin Connect.


# ─── Assistant watcher (10хв/1г нагадування + вечір завтра + пропозиції) ─────
def run_assistant_watcher():
    """assistant.py: нагадування за 10хв/1г, вечірній огляд завтра, пропозиції.
    Використовує singleton щоб _STATE_CACHE зберігався між викликами — немає дублів."""
    print("=== Starting assistant watcher ===", flush=True)
    time.sleep(70)  # затримка щоб уникнути старту разом з іншими
    while True:
        try:
            mod = _load_assistant()  # singleton — кеш не скидається кожну хвилину
            mod.check_calendar_10min()
            mod.check_calendar_1h()
            mod.check_calendar_day_ahead()
            mod.propose_calendar_events()
            mod.check_calendar_3days()
            mod.check_calendar_1day()
            mod.check_morning_after_night()
            mod.check_email_digest()
            mod.check_sleep_reminder()
            mod.check_salary_reminder()
            mod.check_user_silent()
            mod.check_birthdays()
            mod.check_old_unread_emails()
            if hasattr(mod, 'check_important_emails_followup'):
                mod.check_important_emails_followup()
            if hasattr(mod, 'check_email_deadlines'):
                mod.check_email_deadlines()
            # Реєстр справ: страховка/підписка/бронювання закінчується ≤14 днів
            # → попереджаємо ЗАРАНІ, з датами (lifecycle.py, дедуп усередині).
            try:
                import lifecycle as _lc_w
                _lc_w.check_expiring()
            except Exception as _e_lcw:
                print(f"[lifecycle] watcher error: {_e_lcw}", flush=True)
            # Лист → календар САМ: дати з листів одразу стають подіями,
            # Олег дізнається постфактум і може прибрати кнопкою.
            try:
                import mailcal as _mc_w
                _mc_w.run()
            except Exception as _e_mcw:
                print(f"[mailcal] watcher error: {_e_mcw}", flush=True)
            # Листи ЛЮДЕЙ з питанням, на які Олег не відповів (24.11: Jana).
            try:
                import mailreply as _mr_w
                _mr_w.run()
            except Exception as _e_mrw:
                print(f"[mailreply] watcher error: {_e_mrw}", flush=True)
            # Самоприбирання реєстрів раз на добу (мертві записи).
            try:
                import tidy as _td_w
                _td_w.run()
            except Exception as _e_tdw:
                print(f"[tidy] watcher error: {_e_tdw}", flush=True)
            # Наглядач над наглядачами: раз на годину перевіряє КОЖЕН датчик
            # живим запитом і каже Олегу, коли бот осліп. Плюс щоденна
            # гарантія «нічого не пропущено» ввечері.
            # Питання з доречними кнопками: минулі події, прострочене,
            # порожній день. Відповіді пам'ятаються — повторів немає.
            try:
                import askme as _am_w
                _am_w.sweep()
            except Exception as _e_amw:
                print(f"[askme] sweep error: {_e_amw}", flush=True)
            try:
                import watchdog as _wd_w
                _wd_w.run()
                _wd_w.digest()
            except Exception as _e_wdw:
                print(f"[watchdog] watcher error: {_e_wdw}", flush=True)
            # Чого Олег НЕ зробив: листи без відповіді, прострочені
            # нагадування, обіцянки з його ж листів. Бот сам створює подію
            # з обіцянки, записує петлю і питає прямо, з кнопками.
            try:
                import openloop as _ol_w
                _ol_w.run()
            except Exception as _e_olw:
                print(f"[openloop] watcher error: {_e_olw}", flush=True)
            # Гроші однією лінією: факти списань із пошти → реєстр,
            # великі майбутні платежі → календар, стрибок витрат → питання.
            try:
                import money as _mn_w
                _mn_w.run()
            except Exception as _e_mnw:
                print(f"[money] watcher error: {_e_mnw}", flush=True)
            # Тренди здоров'я: вага/сон/кроки 7 днів проти попередніх 7,
            # зв'язок зі змінами, застаріла вага → подія + пряме питання.
            try:
                import healthtrend as _ht_w
                _ht_w.run()
            except Exception as _e_htw:
                print(f"[htrend] watcher error: {_e_htw}", flush=True)
            # AI-ІНІЦІАТОР: бот сам дивиться на календар+пошту+усі реєстри і
            # САМ створює нотатку / нагадування / подію / питання.
            # Плюс міні-звіт 21:30 «що я зробив сам за день».
            # Здоров'я під AI: коуч 08:15, трекер 21:15, тижневий розбір нд 19:30,
            # плюс ініціатива — сам пише про аномалії у вазі/сні/кроках/пульсі.
            try:
                import healthai as _hai_w
                _hai_done = _hai_w.tick()
                if _hai_done:
                    print(f"[healthai] {_hai_done}", flush=True)
            except Exception as _e_hai:
                print(f"[healthai] watcher error: {_e_hai}", flush=True)
            # Astro-журнал спостережень: раз на день питає Олега, чи збіглось
            # учорашнє астро-спостереження, і накопичує його ВЛАСНУ статистику
            # (запит Олега 20.10).
            try:
                import astro_journal as _aj_w
                if _aj_w.ask_tick():
                    print("[astro_journal] запитав про минуле спостереження", flush=True)
            except Exception as _e_aj_w:
                print(f"[astro_journal] watcher error: {_e_aj_w}", flush=True)
            # AI-КОУЧ 2.0: ранковий план 07:00, вечірній розбір + оцінка 0-100
            # о 21:20, аналіз сну (ср 14:40), тижневий нд 19:30, місячний 1-го
            # о 10:00 — усе з графіками.
            # ВІДКРИТІСТЬ: ТОП-20 крипти динамічно, рухи по всьому ринку,
            # трендове, новини з 4 джерел і тема поза звичними інтересами.
            try:
                import openmind as _om_w
                _om_done = _om_w.tick() if _hg("openmind") else ""
                if _om_done:
                    print(f"[openmind] {_om_done}", flush=True)
            except Exception as _e_om:
                print(f"[openmind] watcher error: {_e_om}", flush=True)
            # hcoach БЕЗ погодинних воріт (запит Олега 21.09) — модуль уже має
            # власний дедуп по дню/слоту всередині tick(), тож зайве загальне
            # обмеження 1/год лише затримувало реакцію (напр. одразу після
            # надісланих даних). Реагує тепер миттєво, коли сам вирішить, що
            # треба.
            try:
                import hcoach as _hc_w
                _hc_done = _hc_w.tick()
                if _hc_done:
                    print(f"[hcoach] {_hc_done}", flush=True)
            except Exception as _e_hc:
                print(f"[hcoach] watcher error: {_e_hc}", flush=True)
            # Garmin-розбір: метрика з найбільшим РЕАЛЬНИМ відхиленням від норми,
            # графік 21 день + питання з відповідними кнопками. Не частіше 1/20 год.
            # now_local тут НЕ було визначено (NameError ковтався except-ом) — через це
            # garmin_insight / run_insight / market_insight жодного разу не запускались.
            try:
                from zoneinfo import ZoneInfo as _ZI
                now_local = datetime.now(_ZI("Europe/Bratislava"))     # Кошице
            except Exception:
                now_local = datetime.now(timezone.utc) + timedelta(hours=1)
            try:
                import garmin_insight as _gi_w
                if 10 <= now_local.hour < 21:
                    import watch_health as _wh
                    _wh.track("garmin_insight", _gi_w.run)
                else:
                    import watch_health as _wh
                    _wh.record("garmin_insight", "skipped", "поза вікном 10–21 год")
            except Exception as _e_gi:
                print(f"[garmin_insight] watcher error: {_e_gi}", flush=True)
            # Тренер бігу (Garmin): розбір нової пробіжки + готовність перед бігом.
            try:
                import run_insight as _ri_w
                import watch_health as _wh
                if 7 <= now_local.hour < 22:
                    _wh.track("run_insight", _ri_w.run)
                else:
                    _wh.record("run_insight", "skipped", "поза вікном 7–22 год")
            except Exception as _e_ri:
                print(f"[run_insight] watcher error: {_e_ri}", flush=True)
            # Тижневе Garmin-зведення: неділя з 18:00 (або понеділок до 13:00 як наздоган).
            try:
                import garmin_weekly as _gw_w
                import watch_health as _wh
                _wh.track("garmin_weekly", _gw_w.run)
            except Exception as _e_gw:
                print(f"[garmin_weekly] watcher error: {_e_gw}", flush=True)
            # Звіти Garmin день/місяць/рік (тренди, зміни, рекомендації): мало й по одному разу.
            try:
                import healthreport as _hrp_w
                import watch_health as _wh
                _wh.track("healthreport", _hrp_w.run)
            except Exception as _e_hrp:
                print(f"[healthreport] watcher error: {_e_hrp}", flush=True)
            # Астро-звіти: місяць (1–3 числа) і рік (1–3 січня), раз на період.
            try:
                import astroreport as _ar_w
                import watch_health as _wh
                _wh.track("astroreport", _ar_w.run)
            except Exception as _e_arw:
                print(f"[astroreport] watcher error: {_e_arw}", flush=True)
            try:
                import market_insight as _mi_w
                import watch_health as _wh
                if 8 <= now_local.hour < 22:
                    _wh.track("market_insight", _mi_w.run)
                else:
                    _wh.record("market_insight", "skipped", "поза вікном 8–22 год")
            except Exception as _e_mi:
                print(f"[market_insight] watcher error: {_e_mi}", flush=True)
            try:
                import selfact as _sa_w
                _sa_w.run()
            except Exception as _e_saw:
                print(f"[selfact] watcher error: {_e_saw}", flush=True)
            # ФОРСАЙТ: бот дивиться ВПЕРЕД і пропонує сам — поїздка (місто,
            # погода там, речі, що відвідати, що зробити до вильоту), блок
            # нічних змін зведений з незакритими справами, листи (важливі
            # спершу). Сам нічого не пише — питає кнопками. Раз на 150 хв.
            try:
                import foresight as _fs_w
                _fs_done = _fs_w.tick()
                if _fs_done:
                    print(f"[foresight] {_fs_done}", flush=True)
            except Exception as _e_fs:
                print(f"[foresight] watcher error: {_e_fs}", flush=True)
            # Розумна тиша: Олег прокинувся → віддаємо відкладене одним
            # дайджестом. flush() сам перевіряє, що сон уже скінчився.
            try:
                import autoquiet as _aq_w
                if not _aq_w.sleeping() and _aq_w.pending():
                    _aq_w.flush()
            except Exception as _e_aqw:
                print(f"[autoquiet] watcher error: {_e_aqw}", flush=True)
            if hasattr(mod, 'check_motivation_7am'):
                mod.check_motivation_7am()
        except Exception as e:
            print(f"Assistant watcher error: {e}", flush=True)
        time.sleep(60)

threading.Thread(target=run_assistant_watcher, daemon=True).start()
print("=== Assistant watcher thread started ===", flush=True)


# ─── Webhook сервер в окремому thread ────────────────────────────────────────
def run_webhook_server():
    """Запускає health_webhook.py HTTP сервер в окремому thread."""
    try:
        import importlib.util, os as _os
        spec = importlib.util.spec_from_file_location(
            "health_webhook", _os.path.join(_os.path.dirname(__file__), "health_webhook.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.run_server()
    except Exception as e:
        print(f"Webhook server error: {e}", flush=True)

threading.Thread(target=run_webhook_server, daemon=True).start()
print("=== Webhook server thread started ===", flush=True)


def run_persistent_reminders_watcher():
    """Persistent нагадування — звички/planner/календар кожну годину поки не відмічено.
    ВАЖЛИВО: використовуємо sys.modules singleton щоб НЕ скидати _INMEM_SENT при кожному виклику.
    Якщо перезавантажувати habits через exec_module — _INMEM_SENT скидається і виникають дублі."""
    print("=== Starting persistent reminders watcher (every 15min check) ===", flush=True)
    import importlib.util, sys as _sys, os as _os
    # Завантажуємо habits один раз і тримаємо в sys.modules
    _habits_path = _os.path.join(_os.path.dirname(__file__), "habits.py")
    spec = importlib.util.spec_from_file_location("habits_persist", _habits_path)
    _habits_persist_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(_habits_persist_mod)
    _sys.modules["habits_persist"] = _habits_persist_mod
    print("=== habits_persist module loaded (singleton) ===", flush=True)
    time.sleep(120)
    while True:
        try:
            _habits_persist_mod.check_persistent_reminders()
        except Exception as e:
            print(f"Persistent reminders watcher error: {e}", flush=True)
        time.sleep(900)  # перевіряємо кожні 15 хв, але шлемо раз на годину (логіка всередині)


threading.Thread(target=run_persistent_reminders_watcher, daemon=True).start()
print("=== Persistent reminders watcher thread started ===", flush=True)


def run_shopping_watcher():
    """Нагадування про список покупок о 12:45 і 19:15 — кожну хвилину."""
    print("=== Starting shopping reminder watcher (12:45 + 19:15) ===", flush=True)
    time.sleep(190)
    while True:
        try:
            _load_monitor().check_shopping_reminder()
        except Exception as e:
            print(f"Shopping watcher error: {e}", flush=True)
        time.sleep(60)


threading.Thread(target=run_shopping_watcher, daemon=True).start()
print("=== Shopping reminder watcher thread started ===", flush=True)


def run_strava_watcher():
    """Авто-сповіщення після нового тренування Strava — кожні 10 хв."""
    print("=== Starting Strava activity watcher (every 10min) ===", flush=True)
    time.sleep(90)
    while True:
        try:
            _load_monitor().check_strava_new_activity()
        except Exception as e:
            print(f"Strava watcher error: {e}", flush=True)
        time.sleep(600)

threading.Thread(target=run_strava_watcher, daemon=True).start()
print("=== Strava watcher thread started ===", flush=True)


def run_strava_charts_loop():
    """
    Графіки бігу 2 рази на день:
    - 07:30 UTC+2 — місячний графік
    - 21:00 UTC+2 — тижневий прогрес
    Weekly report — неділя 20:00 UTC+2
    Monthly report — 1-ше число 09:00 UTC+2
    """
    print("=== Starting Strava charts loop ===", flush=True)
    _sent_morning  = None
    _sent_evening  = None
    _sent_weekly   = None
    _sent_monthly  = None

    while True:
        try:
            now = datetime.now(timezone.utc) + local_offset()
            h, m = now.hour, now.minute
            day_str = now.strftime("%Y-%m-%d")
            week_str = now.strftime("%Y-W%W")
            month_str = now.strftime("%Y-%m")

            mon = _load_monitor()

            # Ранковий графік — 07:30
            if h == 7 and 30 <= m < 35 and _sent_morning != day_str:
                _sent_morning = day_str
                print(f"[strava_charts] morning chart {day_str}", flush=True)
                try:
                    mon.send_strava_chart_daily()
                except Exception as e:
                    print(f"[strava_charts] morning error: {e}", flush=True)

            # Вечірній графік — 21:00
            if h == 21 and 0 <= m < 5 and _sent_evening != day_str:
                _sent_evening = day_str
                print(f"[strava_charts] evening chart {day_str}", flush=True)
                try:
                    mon.send_strava_chart_daily()
                except Exception as e:
                    print(f"[strava_charts] evening error: {e}", flush=True)

            # Тижневий звіт Strava — неділя о 20:00
            if now.weekday() == 6 and h == 20 and 0 <= m < 5 and _sent_weekly != week_str:
                _sent_weekly = week_str
                print(f"[strava_charts] weekly report {week_str}", flush=True)
                try:
                    mon.check_strava_weekly_report()
                except Exception as e:
                    print(f"[strava_charts] weekly error: {e}", flush=True)

            # ── AI Тижневий Коуч — неділя о 20:30 ──
            if now.weekday() == 6 and h == 20 and 30 <= m < 35:
                coach_key = f"coach_{week_str}"
                # Перевіряємо in-memory щоб не запускати кілька разів за 5 хв
                if not getattr(run_strava_charts_loop, '_sent_coach', None) or \
                   getattr(run_strava_charts_loop, '_sent_coach', None) != coach_key:
                    run_strava_charts_loop._sent_coach = coach_key
                    print(f"[WeeklyCoach] Triggering weekly AI coach {week_str}", flush=True)
                    try:
                        import threading as _wct
                        import sys as _wcs
                        _wcs.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                        from weekly_coach import run_weekly_coach
                        _wct.Thread(target=run_weekly_coach, daemon=True).start()
                    except Exception as e:
                        print(f"[WeeklyCoach] trigger error: {e}", flush=True)

            # Місячний звіт — 1-ше число о 09:00
            if now.day == 1 and h == 9 and 0 <= m < 5 and _sent_monthly != month_str:
                _sent_monthly = month_str
                print(f"[strava_charts] monthly report {month_str}", flush=True)
                try:
                    mon.check_strava_monthly_report()
                except Exception as e:
                    print(f"[strava_charts] monthly error: {e}", flush=True)

            # ── AI Місячний Коуч — 1-ше число о 20:30 ──
            if now.day == 1 and h == 20 and 30 <= m < 35:
                coach_month_key = f"mcoach_{month_str}"
                if not getattr(run_strava_charts_loop, '_sent_mcoach', None) or \
                   getattr(run_strava_charts_loop, '_sent_mcoach', None) != coach_month_key:
                    run_strava_charts_loop._sent_mcoach = coach_month_key
                    print(f"[MonthlyCoach] Triggering monthly AI coach {month_str}", flush=True)
                    try:
                        import threading as _mct
                        import sys as _mcs
                        _mcs.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                        from monthly_coach import run_monthly_coach
                        _mct.Thread(target=run_monthly_coach, daemon=True).start()
                    except Exception as e:
                        print(f"[MonthlyCoach] trigger error: {e}", flush=True)

        except Exception as e:
            print(f"[strava_charts_loop] error: {e}", flush=True)
        time.sleep(60)


threading.Thread(target=run_strava_charts_loop, daemon=True).start()
print("=== Strava charts loop started ===", flush=True)


def run_stress_alert_watcher():
    """Стрес-алерт о 11:00 — комбінація сигналів."""
    print("=== Starting stress alert watcher ===", flush=True)
    time.sleep(110)
    while True:
        try:
            _load_monitor().check_stress_alert()
        except Exception as e:
            print(f"Stress alert watcher error: {e}", flush=True)
        time.sleep(60)

threading.Thread(target=run_stress_alert_watcher, daemon=True).start()
print("=== Stress alert watcher thread started ===", flush=True)


def run_monthly_summary_watcher():
    """Місячний підсумок — 1-го числа о 09:00."""
    print("=== Starting monthly summary watcher ===", flush=True)
    time.sleep(115)
    while True:
        try:
            _load_monitor().check_monthly_summary()
        except Exception as e:
            print(f"Monthly summary watcher error: {e}", flush=True)
        time.sleep(60)

threading.Thread(target=run_monthly_summary_watcher, daemon=True).start()
print("=== Monthly summary watcher thread started ===", flush=True)


def run_currency_watcher():
    """Курс валют — алерт при різкому русі EUR/USD."""
    print("=== Starting currency alert watcher (hourly) ===", flush=True)
    time.sleep(120)
    while True:
        try:
            _load_monitor().check_currency_alert()
        except Exception as e:
            print(f"Currency watcher error: {e}", flush=True)
        time.sleep(3600)

threading.Thread(target=run_currency_watcher, daemon=True).start()
print("=== Currency watcher thread started ===", flush=True)


def run_self_diagnostics_watcher():
    """Самодіагностика бота — перевіряє чи Gemini/email-checker не зламані,
    пише Олегу зрозумілим текстом (не трейсбек) якщо так. Кожні 15 хв."""
    print("=== Starting self-diagnostics watcher (every 15min) ===", flush=True)
    time.sleep(180)
    while True:
        try:
            import self_diagnostics as _sd
            _sd.check_self_health()
        except Exception as e:
            print(f"Self-diagnostics watcher error: {e}", flush=True)
        time.sleep(900)

threading.Thread(target=run_self_diagnostics_watcher, daemon=True).start()
print("=== Self-diagnostics watcher thread started ===", flush=True)


def run_behavior_patterns_watcher():
    """Активне відстеження патернів поведінки (напр. хронічні затримки з
    відповідями конкретним людям) — перевірка раз на день."""
    print("=== Starting behavior patterns watcher (daily) ===", flush=True)
    time.sleep(240)
    while True:
        try:
            import behavior_patterns as _bp
            _bp.analyze_patterns()
        except Exception as e:
            print(f"Behavior patterns watcher error: {e}", flush=True)
        time.sleep(86400)

threading.Thread(target=run_behavior_patterns_watcher, daemon=True).start()
print("=== Behavior patterns watcher thread started ===", flush=True)


def run_ai_weekly_accuracy_watcher():
    """Щотижневий AI-звіт про власну точність/корисність — неділя ввечері."""
    print("=== Starting AI weekly accuracy watcher (Sunday) ===", flush=True)
    time.sleep(300)
    while True:
        try:
            _load_monitor().check_ai_weekly_accuracy()
        except Exception as e:
            print(f"AI weekly accuracy watcher error: {e}", flush=True)
        time.sleep(3600)

threading.Thread(target=run_ai_weekly_accuracy_watcher, daemon=True).start()
print("=== AI weekly accuracy watcher thread started ===", flush=True)


def run_yearly_summary_watcher():
    """Річний звіт активності — 1 січня."""
    print("=== Starting yearly summary watcher (Jan 1) ===", flush=True)
    time.sleep(360)
    while True:
        try:
            _load_monitor().check_yearly_summary()
        except Exception as e:
            print(f"Yearly summary watcher error: {e}", flush=True)
        time.sleep(3600)

threading.Thread(target=run_yearly_summary_watcher, daemon=True).start()
print("=== Yearly summary watcher thread started ===", flush=True)


def run_evening_charts_watcher():
    """ВИМКНЕНО: замінено на run_report_card_watcher (один великий PNG-звіт)."""
    return  # вимкнено — всі дані тепер в report_card


def _run_evening_charts_watcher_DISABLED():
    """Надсилає всі три графіки щовечора о 20:00 (UTC+2). ВИМКНЕНО."""
    import os, json, urllib.request
    from datetime import datetime, timezone, timedelta
    print("=== Starting evening charts watcher (20:00 UTC+2) ===", flush=True)
    time.sleep(200)

    SENT_KEY_FILE = "evening_charts_sent.json"

    def _already_sent(date_str):
        try:
            from storage import _load_github
            d = _load_github(SENT_KEY_FILE) or {}
            return bool(d.get(date_str))
        except Exception:
            return False

    def _mark_sent(date_str):
        try:
            from storage import _load_github, _save_github
            d = _load_github(SENT_KEY_FILE) or {}
            d[date_str] = True
            _save_github(SENT_KEY_FILE, d)
        except Exception as e:
            print(f"[evening_charts] mark_sent error: {e}")

    def _send_photo(photo_bytes, caption):
        # quiet-guard: режим сну (/сон) — жодних сповіщень і нагадувань до 04:00
        try:
            import quiet as _q_g
            if _q_g.blocked("msg"):
                print("[quiet] 🌙 сон: _send_photo придушено", flush=True)
                return False
        except Exception:
            pass
        token = os.environ.get("TELEGRAM_TOKEN", "")
        chat  = os.environ.get("TELEGRAM_CHAT_ID", "")
        if not token or not chat:
            return
        import io as _io
        try:
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{token}/sendPhoto",
            )
            import http.client, urllib.parse
            boundary = "----FormBoundary"
            body_parts = []
            body_parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat}".encode())
            body_parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n{caption}".encode())
            body_parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"parse_mode\"\r\n\r\nHTML".encode())
            body_parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"chart.png\"\r\nContent-Type: image/png\r\n\r\n".encode()
                + photo_bytes
            )
            body_parts.append(f"--{boundary}--".encode())
            body = b"\r\n".join(body_parts)
            try:
                import requests as _req
            except ImportError:  # рантайм Railway без requests
                import httpreq as _req
            _req.post(
                f"https://api.telegram.org/bot{token}/sendPhoto",
                data={"chat_id": chat, "caption": caption, "parse_mode": "HTML"},
                files={"photo": ("chart.png", _io.BytesIO(photo_bytes), "image/png")},
                timeout=30,
            )
        except Exception as e:
            print(f"[evening_charts] send_photo error: {e}")

    while True:
        try:
            now_local = datetime.now(timezone.utc) + local_offset()
            h, m = now_local.hour, now_local.minute
            date_str = now_local.strftime("%Y-%m-%d")

            if h == 20 and 0 <= m < 5 and not _already_sent(date_str):
                _mark_sent(date_str)
                print(f"[evening_charts] sending charts for {date_str}", flush=True)

                mon = _load_monitor()

                # 1. Крипто
                try:
                    chart = mon.generate_crypto_trend_chart(30)
                    if chart:
                        _send_photo(chart, mon._crypto_chart_caption(30))
                        time.sleep(1)
                except Exception as e:
                    print(f"[evening_charts] crypto error: {e}")

                # 2. Вага
                try:
                    chart = mon.generate_weight_trend_chart(30)
                    if chart:
                        _send_photo(chart, "⚖️ Тренд ваги — останні 30 вимірювань")
                        time.sleep(1)
                except Exception as e:
                    print(f"[evening_charts] weight error: {e}")

                # 3. Звички
                try:
                    chart = mon.generate_habits_chart(30)
                    if chart:
                        _send_photo(chart, "📊 Звички за 30 днів")
                        time.sleep(1)
                except Exception as e:
                    print(f"[evening_charts] habits error: {e}")

                print(f"[evening_charts] done for {date_str}", flush=True)

        except Exception as e:
            print(f"Evening charts watcher error: {e}", flush=True)
        time.sleep(60)


threading.Thread(target=run_evening_charts_watcher, daemon=True).start()
print("=== Evening charts watcher thread started (20:00 UTC+2) ===", flush=True)


def run_report_card_watcher():
    """Надсилає 3-фото album о 09:00 (ранковий) і 20:05 (вечірній) UTC+2 + астро-текст після альбому."""
    import os, io, json
    print("=== Starting report card watcher (09:00 + 20:05 UTC+2) ===", flush=True)
    time.sleep(120)  # дати боту стартувати
    # In-memory dedup (захист від дублів якщо watcher перезапускається)
    sent = {"morning": None, "evening": None}
    # Persistent dedup через файл (захист між деплоями)
    _SENT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "report_card_sent.json")

    def _load_sent_persistent():
        try:
            import durable
            return durable.load("report_card_sent.json", _SENT_FILE)
        except Exception:
            return {}

    def _save_sent_persistent(data):
        try:
            import durable
            durable.save("report_card_sent.json", data, _SENT_FILE, keep=60)
        except Exception as _e:
            print(f"[report_card] dedup save error: {_e}", flush=True)

    def _send_album(photos, caption):
        """Надсилає список байтів як Telegram media group."""
        # quiet-guard: режим сну (/сон) — жодних сповіщень і нагадувань до 04:00
        try:
            import quiet as _q_g
            if _q_g.blocked("msg"):
                print("[quiet] 🌙 сон: _send_album придушено", flush=True)
                return False
        except Exception:
            pass
        token = os.environ.get("TELEGRAM_TOKEN", "")
        chat  = os.environ.get("TELEGRAM_CHAT_ID", "")
        if not token or not chat:
            return
        try:
            try:
                import requests as _req
            except ImportError:  # рантайм Railway без requests
                import httpreq as _req
            media = []
            files = {}
            for i, p in enumerate(photos):
                key = f"photo{i}"
                media.append({
                    "type": "photo",
                    "media": f"attach://{key}",
                    "caption": caption if i == 0 else "",
                    "parse_mode": "HTML",
                })
                files[key] = (f"report{i}.png", io.BytesIO(p), "image/png")
            resp = _req.post(
                f"https://api.telegram.org/bot{token}/sendMediaGroup",
                data={"chat_id": chat, "media": json.dumps(media)},
                files=files,
                timeout=60,
            )
            print(f"[report_card] album sent ({len(photos)} photos): {caption} → {resp.status_code}", flush=True)
        except Exception as e:
            print(f"[report_card] send_album error: {e}", flush=True)

    def _send_astro_text():
        """ВИМКНЕНО — астро вбудовано в годинний звіт."""
        pass

    while True:
        try:
            now_local = datetime.now(timezone.utc) + local_offset()
            h, m = now_local.hour, now_local.minute
            ds = now_local.strftime("%Y-%m-%d")

            # Ранковий звіт о 09:00
            _p_sent = _load_sent_persistent()
            if h == 9 and 0 <= m < 5 and sent["morning"] != ds and _p_sent.get("morning") != ds:
                sent["morning"] = ds
                _p_sent["morning"] = ds
                _save_sent_persistent(_p_sent)
                print(f"[report_card] generating morning album for {ds}", flush=True)
                try:
                    import sys as _sys, os as _os
                    _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
                    from report_card import generate_report_album
                    photos = generate_report_album("morning")
                    if photos:
                        _send_album(photos, "☀️ <b>Ранковий звіт</b>")
                        # астро надсилається окремо через run_astro_watcher
                except Exception as e:
                    print(f"[report_card] morning error: {e}", flush=True)

            # Вечірній звіт о 20:05 (після графіків о 20:00)
            _p_sent = _load_sent_persistent()
            if h == 20 and 5 <= m < 10 and sent["evening"] != ds and _p_sent.get("evening") != ds:
                sent["evening"] = ds
                _p_sent["evening"] = ds
                _save_sent_persistent(_p_sent)
                print(f"[report_card] generating evening album for {ds}", flush=True)
                try:
                    import sys as _sys, os as _os
                    _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
                    from report_card import generate_report_album
                    photos = generate_report_album("evening")
                    if photos:
                        _send_album(photos, "🌙 <b>Вечірній звіт</b>")
                        # астро надсилається окремо через run_astro_watcher
                except Exception as e:
                    print(f"[report_card] evening error: {e}", flush=True)

        except Exception as e:
            print(f"[report_card] watcher error: {e}", flush=True)
        time.sleep(60)


threading.Thread(target=run_report_card_watcher, daemon=True).start()
print("=== Report card watcher thread started (09:00 + 20:05 UTC+2) ===", flush=True)


def run_invest_coach_watcher():
    """🎓 Інвест-коуч — урок щодня о 9:00."""
    print("=== Starting invest coach watcher ===", flush=True)
    time.sleep(200)
    while True:
        try:
            _load_monitor().check_invest_coach()
        except Exception as e:
            print(f"Invest coach watcher error: {e}", flush=True)
        time.sleep(60)


def run_diary_watcher():
    """📔 AI щоденник — о 21:00 щодня + аналіз щонеділі о 20:00."""
    print("=== Starting diary watcher ===", flush=True)
    time.sleep(205)
    while True:
        try:
            _load_monitor().check_diary_evening()
        except Exception as e:
            print(f"Diary watcher error: {e}", flush=True)
        time.sleep(60)


def run_health_tracker_watcher():
    """💪 Тижневий health трекер — щонеділі о 19:00."""
    print("=== Starting health tracker watcher ===", flush=True)
    time.sleep(210)
    while True:
        try:
            _load_monitor().check_health_weekly_tracker()
        except Exception as e:
            print(f"Health tracker watcher error: {e}", flush=True)
        time.sleep(60)


threading.Thread(target=run_invest_coach_watcher,   daemon=True).start()
threading.Thread(target=run_diary_watcher,           daemon=True).start()
threading.Thread(target=run_health_tracker_watcher,  daemon=True).start()
print("=== Invest coach + Diary + Health tracker watchers started ===", flush=True)

# Основний монітор в головному потоці
run_monitor_loop()
