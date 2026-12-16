#!/usr/bin/env python3
"""
Трекер звичок — щоденні питання + тижневий/місячний звіт.

Звички:
  🚿 Холодний душ  — питання о 09:00
  🏃 Біг           — питання о 19:10
  💧 Вода          — питання о 20:00

Inline кнопки ✅ / ❌ в Telegram.
"""

from tzclock import local_offset, local_tz
import os, json, time, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT  = os.environ["TELEGRAM_CHAT_ID"]

_DIR        = os.path.dirname(os.path.abspath(__file__))
HABITS_FILE = os.path.join("/tmp", "habits_data.json")
SENT_FILE   = os.path.join("/tmp", "habits_sent.json")  # локальний кеш
_SENT_GH_KEY = "habits_sent.json"  # GitHub persistent storage

# ─── IN-MEMORY КЕШ (захист від дублів при рестарті) ──────────────────────────
# Завантажується ОДИН РАЗ при старті. Між ітераціями використовується пам'ять.
# При рестарті процесу — перечитує GitHub (1 запит), після чого знову в пам'яті.
_INMEM_SENT: dict | None = None  # None = ще не завантажено

# In-memory кеш для persist_state (timestamp нагадувань звичок/планера)
# Захист від race condition при паралельних викликах check_persistent_reminders
_INMEM_PERSIST_STATE: dict | None = None

# ─── КОНФІГ ЗВИЧОК ────────────────────────────────────────────────────────────

HABITS = [
    # shower handled dynamically by check_shower_reminder()
    {"id": "run",    "name": "Біг",              "emoji": "🏃", "hour": 19, "minute": 10},
    {"id": "water",  "name": "Вода (2л+)",       "emoji": "💧", "hour": 19, "minute": 10},
    {"id": "tea",    "name": "Трав'яний чай",    "emoji": "🍵", "hour": 19, "minute": 10},
    {"id": "sauna",  "name": "Сауна",             "emoji": "🧖", "hour": 19, "minute": 10},
    {"id": "spray",  "name": "Спрей для волосся","emoji": "💈", "hour": 19, "minute": 10},
    # 16.10 запит Олега: +3 нові звички
    {"id": "vitamins",  "name": "Вітаміни",             "emoji": "💊", "hour": 9,  "minute": 0},
    {"id": "invest",    "name": "Навчання інвестиціям", "emoji": "📈", "hour": 20, "minute": 30},
    {"id": "cardio_np", "name": "Кардіо без телефону",  "emoji": "🏋️", "hour": 19, "minute": 10},
    # 16.12 запит Олега: +2 звички, нагадування о 10:00
    {"id": "nuts",      "name": "Горіхи",               "emoji": "🥜", "hour": 10, "minute": 0},
    {"id": "honey",     "name": "Мед",                  "emoji": "🍯", "hour": 10, "minute": 0},
]

# Скільки хвилин після призначеного часу питання ще можна «догнати».
# Було вікно 1 хв: якщо о 19:10 тривав деплой/рестарт — питання пропадало до
# завтра без жодного сліду. Тепер, коли процес піднявся, питання приходить
# із запізненням (але не пізніше CATCHUP_UNTIL — вночі не будимо).
CATCHUP_MIN   = 90
CATCHUP_UNTIL = 22 * 60


def _in_window(trigger_min: int, cur_min: int) -> bool:
    """True якщо вже настав час trigger_min і ми ще в межах «догнати»."""
    return trigger_min <= cur_min <= max(trigger_min + 1, min(trigger_min + CATCHUP_MIN, CATCHUP_UNTIL))

# Повторні нагадування про непомічені звички (check_persistent_reminders)
REMIND_FIRST_MIN = 90        # перше повторення — через 90 хв після питання
REMIND_NEXT_MIN  = 180       # друге — ще через 3 год
REMIND_MAX       = 2         # більше — ніколи (далі лише підсумок о 21:30)
REMIND_UNTIL     = 21 * 60   # після 21:00 не нагадуємо — о 21:30 і так підсумок

SLEEP_HOUR   = 8
SLEEP_MINUTE = 0

# ─── ТИП ЗМІНИ З GOOGLE CALENDAR ─────────────────────────────────────────────

def _get_shift_type():
    """
    Повертає тип дня по Google Calendar:
      'early'   — рання зміна → душ о 05:00
      'night'   — нічна зміна (сьогодні, починається/триває) → душ о 16:30
      'weekend' — вихідний / немає змін / нічна зміна вже закінчилась (after_night)
                  → душ о 10:00

    20.10: делегує до context.get_shift_from_calendar() — тут раніше була
    ОКРЕМА копія з власним (вужчим) розпізнаванням слів і без обробки нічної
    зміни, що триває з учора. Один канонічний розпізнавач замість трьох
    різних копій (context.py / ai_kit.py / тут) з різними багами.
    """
    try:
        import sys
        sys.path.insert(0, _DIR)
        import context as _ctx
        info = _ctx.get_shift_from_calendar()
        today = info.get("today", "free")
        if today in ("early", "night"):
            return today
        return "weekend"
    except Exception as e:
        print(f"_get_shift_type error: {e}")
        return "weekend"


def check_shower_reminder():
    """
    Надсилає питання про холодний душ у правильний час:
      рання зміна → 05:00
      нічна зміна → 16:30
      вихідний    → 10:00
    Якщо не відповів — повтор через 1г.
    """
    now   = now_local()
    today = today_key()
    sent  = load_sent()

    # Вже відмітив сьогодні
    db = load_data()
    if db.get(today, {}).get("shower") is not None:
        return

    remind_key = f"{today}_shower_smart"
    if sent.get(remind_key):
        # Повтор через 1г якщо не відповів
        remind2_key = f"{today}_shower_smart2"
        if not sent.get(remind2_key):
            first_sent_time = sent.get(f"{today}_shower_smart_time", 0)
            cur_min = now.hour * 60 + now.minute
            if first_sent_time and cur_min >= first_sent_time + 60:
                if db.get(today, {}).get("shower") is None:
                    if not try_acquire_reminder_lock(remind2_key):
                        print(f"[habits] skip duplicate shower2 (lock exists)", flush=True)
                        sent[remind2_key] = True
                        return
                    # Зберігаємо ПЕРЕД надсиланням — захист від дублювання
                    sent[remind2_key] = True
                    save_sent(sent)
                    _send_shower_question(today)
        return

    shift   = _get_shift_type()
    cur_min = now.hour * 60 + now.minute

    if shift == "early":
        trigger = 5 * 60       # 05:00
    elif shift == "night":
        trigger = 16 * 60 + 30  # 16:30
    else:
        trigger = 10 * 60       # 10:00

    if _in_window(trigger, cur_min):  # з «доганянням» після рестарту
        if not try_acquire_reminder_lock(remind_key):
            print(f"[habits] skip duplicate shower reminder (lock exists)", flush=True)
            sent[remind_key] = True
            return
        # Зберігаємо ПЕРЕД надсиланням — щоб не дублювати при паралельному запуску
        sent[remind_key] = True
        sent[f"{today}_shower_smart_time"] = cur_min
        save_sent(sent)
        _send_shower_question(today)


def _send_shower_question(today):
    api("sendMessage", {
        "chat_id": TELEGRAM_CHAT,
        "text": (
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "🚿 <b>ХОЛОДНИЙ ДУШ</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "❄️ Холодна вода бадьорить, зміцнює імунітет\n"
            "та підвищує рівень енергії на весь день.\n\n"
            "<i>Зробив сьогодні?</i>"
        ),
        "parse_mode": "HTML",
        "reply_markup": {
            "inline_keyboard": [[
                {"text": "✅ Так", "callback_data": "habit_yes_shower"},
                {"text": "❌ Ні",  "callback_data": "habit_no_shower"},
            ]]
        }
    })
    print(f"Shower question sent for {today}")


# ─── HELPERS ──────────────────────────────────────────────────────────────────

def api(method, data=None):
    # quiet-guard: режим сну (/сон) — фонові сповіщення не шлемо до 04:00
    try:
        import quiet as _q_g2
        if _q_g2.blocked("msg"):
            print("[quiet] 🌙 сон: api пропущено", flush=True)
            return None
    except Exception:
        pass
    url     = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}"
    payload = json.dumps(data or {}).encode()
    req     = urllib.request.Request(url, data=payload,
              headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        print(f"API error {method}: {e}")
        return {}

def load_data():
    try:
        import sys as _sys; _sys.path.insert(0, _DIR)
        from storage import load_habits
        return load_habits()
    except Exception as e:
        print(f"load_data error: {e}")
        try:
            with open(HABITS_FILE) as f:
                return json.load(f)
        except:
            return {}

def save_data(data):
    try:
        import sys as _sys; _sys.path.insert(0, _DIR)
        from storage import save_habits
        ok = save_habits(data)
        if ok:
            print(f"✅ [habits] SAVED to GitHub")
        else:
            print(f"⚠️ [habits] GitHub save failed, saving to /tmp fallback")
            with open(HABITS_FILE, "w") as f:
                json.dump(data, f)
    except Exception as e:
        print(f"❌ [habits] save_data error: {e}")
        try:
            with open(HABITS_FILE, "w") as f:
                json.dump(data, f)
            print(f"✅ [habits] saved to /tmp fallback")
        except Exception as e2:
            print(f"❌ [habits] FAILED to save anywhere: {e2}")

def load_sent():
    """Завантажує стан з in-memory кешу. При першому виклику — GitHub → /tmp."""
    global _INMEM_SENT
    if _INMEM_SENT is not None:
        return _INMEM_SENT  # швидкий шлях — тільки пам'ять, без I/O
    # Перший виклик після старту — завантажуємо з GitHub
    try:
        import sys as _sys, os as _os
        _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
        from storage import _load_github
        data = _load_github(_SENT_GH_KEY)
        if data:
            with open(SENT_FILE, "w") as f:
                json.dump(data, f)
            _INMEM_SENT = data
            print(f"[habits] Loaded sent state from GitHub: {len(data)} keys")
            return _INMEM_SENT
    except Exception as _e:
        print(f"[habits] load_sent github error: {_e}")
    try:
        with open(SENT_FILE) as f:
            _INMEM_SENT = json.load(f)
            print(f"[habits] Loaded sent state from /tmp: {len(_INMEM_SENT)} keys")
            return _INMEM_SENT
    except:
        _INMEM_SENT = {}
        return _INMEM_SENT

def load_sent_fresh():
    """Читає стан ЗАВЖДИ з GitHub (ігнорує in-memory кеш).
    Використовується для weekly/monthly звітів — захист від race condition при rolling deploy."""
    try:
        import sys as _sys, os as _os
        _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
        from storage import _load_github
        data = _load_github(_SENT_GH_KEY)
        return data if data else {}
    except Exception as _e:
        print(f"[habits] load_sent_fresh error: {_e}")
        return load_sent()  # fallback на in-memory

def try_acquire_reminder_lock(key: str) -> bool:
    """Атомарний міжпроцесний lock для нагадувань.
    Повертає True якщо lock захоплено (цей процес перший).
    Повертає False якщо інший процес вже надсилав це нагадування сьогодні.
    Файл: /tmp/hs_{key} — існує до кінця дня (чиститься при перезапуску контейнера).
    """
    import os as _os
    lock_path = f"/tmp/hs_{key.replace('/', '_').replace(' ', '_')}"
    try:
        # O_CREAT | O_EXCL — атомарне створення, fails якщо файл вже існує
        fd = _os.open(lock_path, _os.O_CREAT | _os.O_EXCL | _os.O_WRONLY)
        _os.write(fd, str(_os.getpid()).encode())
        _os.close(fd)
        return True  # ми перші — можна надсилати
    except FileExistsError:
        return False  # інший процес вже надіслав
    except Exception as _e:
        print(f"[habits] lock error for {key}: {_e}")
        return True  # при помилці — дозволяємо (краще дубль ніж мовчання)

def save_sent(sent):
    """Зберігає стан — в пам'яті (миттєво) + /tmp (кеш) + GitHub (persist)."""
    global _INMEM_SENT
    _INMEM_SENT = sent  # миттєвий захист від дублів ще до I/O
    # Локально — кеш
    try:
        with open(SENT_FILE, "w") as f:
            json.dump(sent, f)
    except:
        pass
    # GitHub — синхронно щоб стан не губився при перезапуску
    try:
        import sys as _sys, os as _os
        _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
        from storage import _save_github
        _save_github(_SENT_GH_KEY, sent)
    except Exception as _e:
        print(f"[habits] save_sent github error: {_e}")

def now_local():
    return datetime.now(timezone.utc) + local_offset()

def today_key():
    """
    Дата для запису.
    Нічна зміна 18:00–06:00: якщо зараз 00:00–05:59 — вважаємо що ще "вчора"
    (нічна зміна ще не закінчилась), записуємо на попередній день.
    """
    now = now_local()
    if 0 <= now.hour < 6:
        # Могла бути нічна зміна — лишаємо дату вчора
        return (now - timedelta(days=1)).strftime("%Y-%m-%d")
    return now.strftime("%Y-%m-%d")

# ─── НАДСИЛАННЯ ПИТАННЯ ───────────────────────────────────────────────────────

HABIT_MESSAGES = {
    "shower": (
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "🚿 <b>ХОЛОДНИЙ ДУШ</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "❄️ Холодна вода бадьорить, зміцнює імунітет\n"
        "та підвищує рівень енергії на весь день.\n\n"
        "<i>Зробив сьогодні?</i>"
    ),
    "run": (
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "🏃 <b>ПРОБІЖКА</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "💨 Навіть 20 хвилин бігу — це заряд\n"
        "ендорфінів і здорове серце.\n\n"
        "<i>Бігав сьогодні?</i>"
    ),
    "water": (
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "💧 <b>ВОДА 2Л+</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "<i>Випив достатньо води сьогодні?</i>"
    ),
    "tea": (
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "🍵 <b>ТРАВ'ЯНИЙ ЧАЙ</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "<i>Пив трав'яний чай сьогодні?</i>"
    ),
    "sauna": (
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "🧖 <b>САУНА</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "<i>Був у сауні сьогодні?</i>"
    ),
    "spray": (
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "💈 <b>СПРЕЙ ДЛЯ ВОЛОССЯ</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "<i>Використав спрей сьогодні?</i>"
    ),
    "vitamins": (
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "💊 <b>ВІТАМІНИ</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "<i>Випив вітаміни сьогодні?</i>"
    ),
    "invest": (
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "📈 <b>НАВЧАННЯ ІНВЕСТИЦІЯМ</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "📚 Хоч 15-20 хвилин — стаття, відео,\n"
        "книга з інвестування чи аналізу ринку.\n\n"
        "<i>Приділив час навчанню сьогодні?</i>"
    ),
    "nuts": (
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "🥜 <b>ГОРІХИ</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "<i>З'їв горіхи сьогодні?</i>"
    ),
    "honey": (
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "🍯 <b>МЕД</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "<i>З'їв мед сьогодні?</i>"
    ),
    "cardio_np": (
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "🏋️ <b>КАРДІО БЕЗ ТЕЛЕФОНУ</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "📵 Телефон відкладено — повна концентрація\n"
        "на тренуванні, без скролінгу.\n\n"
        "<i>Зробив кардіо без телефону в руках сьогодні?</i>"
    ),
}

def send_question(habit):
    """Надсилає питання з inline кнопками ✅ ❌"""
    text = HABIT_MESSAGES.get(
        habit["id"],
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{habit['emoji']} <b>{habit['name'].upper()}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"<i>Ти це зробив сьогодні?</i>"
    )
    result = api("sendMessage", {
        "chat_id": TELEGRAM_CHAT,
        "text": text,
        "parse_mode": "HTML",
        "reply_markup": {
            "inline_keyboard": [[
                {"text": "✅ Так",  "callback_data": f"habit_yes_{habit['id']}"},
                {"text": "❌ Ні",   "callback_data": f"habit_no_{habit['id']}"},
            ]]
        }
    })
    print(f"Sent question: {habit['name']}")
    return result


def send_sleep_question():
    """Надсилає питання про сон з кнопками годин."""
    api("sendMessage", {
        "chat_id": TELEGRAM_CHAT,
        "text": "😴 <b>Сон</b>\nСкільки годин спав цієї ночі?",
        "parse_mode": "HTML",
        "reply_markup": {
            "inline_keyboard": [[
                {"text": "😩 ≤5г", "callback_data": "sleep_5"},
                {"text": "😐 6г",  "callback_data": "sleep_6"},
                {"text": "🙂 7г",  "callback_data": "sleep_7"},
                {"text": "😊 8г+", "callback_data": "sleep_8"},
            ]]
        }
    })
    print("Sent sleep question")


def _garmin_sleep_hours(day: str):
    """Якщо Garmin УЖЕ має точні дані сну за `day` (sleep_total_min у кеші
    qwatch_data.json — пише garmin_sync.py кожні 3 год) — повертає години
    (float, 1 знак). Інакше None (ще не прийшло — тоді й питаємо, бо
    реально невідомо).

    Запит Олега 12.10: 'правило... має бути до всіх сповіщень... не
    питати те, на що відповідь вже відома' — застосовуємо і до питання
    про сон, не лише про біг: Garmin з 09.10 ЄДИНЕ джерело даних
    здоров'я, тож питати вручну те, що вже прийшло звідти — дублювання
    і ризик суперечливих чисел (точне з годинника vs неточна оцінка на
    кнопці 5/6/7/8г)."""
    try:
        import storage as _st_sl
        qd = _st_sl.load("qwatch_data.json", default={}) or {}
        mins = (qd.get(day) or {}).get("sleep_total_min")
        if mins is None:
            return None
        return round(mins / 60.0, 1)
    except Exception as e:
        print(f"[habits] _garmin_sleep_hours error: {e}", flush=True)
        return None

# ─── ОБРОБКА ВІДПОВІДІ ────────────────────────────────────────────────────────

def handle_callback(callback_query):
    """Обробляє натискання кнопки."""
    data    = callback_query.get("data", "")
    msg_id  = callback_query["message"]["message_id"]
    chat_id = callback_query["message"]["chat"]["id"]
    cb_id   = callback_query["id"]

    if not data.startswith("habit_"):
        return

    parts  = data.split("_", 2)  # habit_yes_shower; id може містити "_" (cardio_np)
    if len(parts) < 3:
        return
    answer = parts[1]          # yes / no
    hab_id = parts[2]          # shower / run / water / cardio_np

    habit = next((h for h in HABITS if h["id"] == hab_id), None)
    if not habit:
        return

    today    = today_key()
    db       = load_data()
    day_data = db.setdefault(today, {})
    day_data[hab_id] = (answer == "yes")
    save_data(db)

    # Відповідь на кнопку
    if answer == "yes":
        reply = f"✅ Відмінно! <b>{habit['name']}</b> — зараховано 💪"
    else:
        reply = f"❌ <b>{habit['name']}</b> — не зараховано. Завтра краще!"

    # Редагуємо повідомлення (прибираємо кнопки)
    api("editMessageText", {
        "chat_id": chat_id,
        "message_id": msg_id,
        "text": reply,
        "parse_mode": "HTML"
    })

    # Підтверджуємо callback
    api("answerCallbackQuery", {"callback_query_id": cb_id})

# ─── ТИЖНЕВИЙ ЗВІТ ────────────────────────────────────────────────────────────

def weekly_report():
    db   = load_data()
    now  = now_local()
    days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6, -1, -1)]

    lines = ["📊 <b>ТИЖНЕВИЙ ЗВІТ ЗВИЧОК</b>\n"]
    for h in HABITS:
        done  = sum(1 for d in days if db.get(d, {}).get(h["id"]) is True)
        pct   = done / 7 * 100
        bar   = "🟩" * done + "⬜️" * (7 - done)
        medal = "🥇" if done == 7 else ("🥈" if done >= 5 else ("🥉" if done >= 3 else "😔"))
        lines.append(f"{h['emoji']} <b>{h['name']}</b>\n"
                     f"<code>{bar}</code>  {done}/7  {pct:.0f}%  {medal}")

    # Сон
    sleep_vals = [db.get(d, {}).get("sleep") for d in days if db.get(d, {}).get("sleep")]
    if sleep_vals:
        avg = sum(sleep_vals) / len(sleep_vals)
        sleep_icon = "😊" if avg >= 8 else ("🙂" if avg >= 7 else ("😐" if avg >= 6 else "😩"))
        lines.append(f"\n😴 <b>Сон</b>\nСередній: <b>{avg:.1f}г</b>  {sleep_icon}  (за {len(sleep_vals)} днів)")

    lines.append(f"\n<i>Тиждень {days[0]} – {days[-1]}</i>")
    api("sendMessage", {
        "chat_id": TELEGRAM_CHAT,
        "text": "\n".join(lines),
        "parse_mode": "HTML"
    })
    print("Weekly report sent.")

# ─── МІСЯЧНИЙ ЗВІТ ────────────────────────────────────────────────────────────

def monthly_report():
    db  = load_data()
    now = now_local()
    days_in_month = now.day
    days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days_in_month - 1, -1, -1)]

    lines = [f"📅 <b>МІСЯЧНИЙ ЗВІТ — {now.strftime('%B %Y')}</b>\n"]
    for h in HABITS:
        done  = sum(1 for d in days if db.get(d, {}).get(h["id"]) is True)
        pct   = done / days_in_month * 100
        bar_l = int(pct / 10)
        bar   = "🟩" * bar_l + "⬜️" * (10 - bar_l)
        medal = "🏆" if pct >= 90 else ("🥇" if pct >= 70 else ("🥈" if pct >= 50 else "💪"))
        lines.append(f"{h['emoji']} <b>{h['name']}</b>\n"
                     f"<code>{bar}</code>  {done}/{days_in_month}  {pct:.0f}%  {medal}")

    # Сон
    sleep_vals = [db.get(d, {}).get("sleep") for d in days if db.get(d, {}).get("sleep")]
    if sleep_vals:
        avg = sum(sleep_vals) / len(sleep_vals)
        best = max(sleep_vals)
        worst = min(sleep_vals)
        sleep_icon = "😊" if avg >= 8 else ("🙂" if avg >= 7 else ("😐" if avg >= 6 else "😩"))
        lines.append(f"\n😴 <b>Сон</b>\n"
                     f"Середній: <b>{avg:.1f}г</b>  {sleep_icon}\n"
                     f"Найкращий: {best}г  ·  Найгірший: {worst}г")

    lines.append(f"\n<i>Дані за {days_in_month} днів</i>")
    api("sendMessage", {
        "chat_id": TELEGRAM_CHAT,
        "text": "\n".join(lines),
        "parse_mode": "HTML"
    })
    print("Monthly report sent.")

# ─── ГОЛОВНИЙ ЦИКЛ ────────────────────────────────────────────────────────────

def run():
    print("=== Habits tracker started ===", flush=True)
    offset = 0

    while True:
        global _INMEM_SENT
        # НЕ скидаємо кеш — in-memory є джерелом правди після старту.
        # GitHub читаємо тільки один раз при старті через load_sent().
        # Це усуває race condition: зберіг→читав→ще не оновилось→дубль.
        now  = now_local()
        sent = load_sent()
        today = today_key()

        # Душ — динамічний час по Calendar
        check_shower_reminder()

        # Перевіряємо чи час надсилати питання про звички
        cur_min_abs = now.hour * 60 + now.minute
        # Актуальні відповіді за сьогодні — читаємо ОДИН раз на ітерацію, не
        # всередині try_acquire_reminder_lock, щоб не бити storage зайвий раз
        # на кожну звичку (запит Олега 12.10: "пам'ятати... чи я вже
        # відповідав" — stosuje się це і до відповіді, яку поставив НЕ сам
        # Олег кнопкою, а напр. Garmin автоматично (звичка 'run')).
        today_answers = load_data().get(today, {})
        for h in HABITS:
            if h.get("id") == "shower":
                continue  # shower handled by check_shower_reminder
            key = f"{today}_{h['id']}"
            if sent.get(key):
                continue
            # Баг 12.10: відповідь на цю звичку могла вже з'явитись НЕ через
            # кнопку (напр. Garmin сам підтвердив пробіжку) — тоді питати
            # вдруге безглуздо і дратує. Перевіряємо РЕАЛЬНУ відповідь, а не
            # лише "чи вже питали", так само як вже робить check_shower_reminder.
            if today_answers.get(h["id"]) is not None:
                sent[key] = True  # щоб більше не перевіряти цю звичку сьогодні
                continue
            h_trigger = h["hour"] * 60 + h["minute"]
            if _in_window(h_trigger, cur_min_abs):  # з «доганянням» після рестарту
                # Атомарний lock між процесами — захист від дублювання при redeploy
                if not try_acquire_reminder_lock(key):
                    print(f"[habits] skip duplicate reminder (lock exists): {key}", flush=True)
                    sent[key] = True  # оновлюємо in-memory щоб не перевіряти знову
                    continue
                # Зберігаємо ПЕРЕД надсиланням — захист від дублювання
                sent[key] = True
                save_sent(sent)
                send_question(h)

        # Питання про сон о 8:00 — ТІЛЬКИ якщо Garmin ще не приніс точні дані
        # сну за ніч (запит Олега 12.10: не питати те, відповідь на що вже
        # відома — тепер і для сну, не лише для бігу).
        sleep_key = f"{today}_sleep_q"
        if not sent.get(sleep_key) and _in_window(SLEEP_HOUR * 60 + SLEEP_MINUTE, cur_min_abs):
            if today_answers.get("sleep") is not None:
                sent[sleep_key] = True  # вже є відповідь (ручна чи автозаповнена раніше)
            else:
                g_sleep = _garmin_sleep_hours(today)
                if g_sleep is not None:
                    # Garmin вже синхронізував сон за цю ніч — автозаповнюємо,
                    # не питаємо (точніше за ручну кнопку 5/6/7/8г).
                    db_sl = load_data()
                    db_sl.setdefault(today, {})["sleep"] = g_sleep
                    save_data(db_sl)
                    sent[sleep_key] = True
                    save_sent(sent)
                    print(f"[habits] сон автозаповнено з Garmin: {g_sleep}г за {today}", flush=True)
                elif try_acquire_reminder_lock(sleep_key):
                    # Зберігаємо ПЕРЕД надсиланням — захист від дублювання
                    sent[sleep_key] = True
                    save_sent(sent)
                    send_sleep_question()
                else:
                    print(f"[habits] skip duplicate sleep_q (lock exists)", flush=True)
                    sent[sleep_key] = True

        # Нагадування про біг — о 17:30 якщо ще не відмітив
        run_key_done = f"{today}_run"
        run_remind_key = f"{today}_run_remind"
        if (not sent.get(run_remind_key) and
                _in_window(17 * 60 + 30, cur_min_abs) and
                load_data().get(today, {}).get("run") is not True):
            if try_acquire_reminder_lock(run_remind_key):
                # Зберігаємо ПЕРЕД надсиланням
                sent[run_remind_key] = True
                save_sent(sent)
                api("sendMessage", {
                    "chat_id": TELEGRAM_CHAT,
                    "text": "🏃 <b>Ще не бігав сьогодні!</b>\nЗалишилось кілька годин — саме час 💪",
                    "parse_mode": "HTML"
                })
            else:
                print(f"[habits] skip duplicate run_remind (lock exists)", flush=True)
                sent[run_remind_key] = True

        # Нагадування перед нічною зміною — о 16:00 (за 2г до 18:00)
        # ТІЛЬКИ якщо сьогодні нічна зміна
        night_pre_key = f"{today}_night_pre"
        _today_shift = _get_shift_type()
        if (not sent.get(night_pre_key) and now.hour == 16 and now.minute == 0
                and _today_shift == "night"):
            if try_acquire_reminder_lock(night_pre_key):
                sent[night_pre_key] = True  # save ПЕРЕД send
                save_sent(sent)
                api("sendMessage", {
                    "chat_id": TELEGRAM_CHAT,
                    "text": (
                        "🌙 <b>Підготовка до нічної зміни</b>\n\n"
                        "🚿 Прийми холодний душ\n"
                        "💧 Випий воду зараз\n"
                        "🍵 Завари чай з собою\n"
                        "😴 Поспи 1-2 години якщо є час"
                    ),
                    "parse_mode": "HTML"
                })
            else:
                print(f"[habits] skip duplicate night_pre (lock exists)", flush=True)
                sent[night_pre_key] = True

        # Нагадування після нічної зміни — ВИДАЛЕНО з habits.py
        # Тепер надсилається ТІЛЬКИ через monitor.py check_smart_notifications() post_night (06:15)
        # щоб уникнути дублів

        # Нагадування про невиконані звички — о 21:30
        undone_key = f"{today}_undone_remind"
        if _in_window(21 * 60 + 30, cur_min_abs) and not load_sent_fresh().get(undone_key):
            if try_acquire_reminder_lock(undone_key):
                db_today = load_data().get(today, {})
                all_habits = [{"id": "shower", "name": "Холодний душ", "emoji": "🚿"}] + HABITS  # spray вже в HABITS
                missed = [h for h in all_habits if db_today.get(h["id"]) is not True]
                if missed:
                    lines = "\n".join(f"{h['emoji']} {h['name']}" for h in missed)
                    sent[undone_key] = True
                    save_sent(sent)
                    api("sendMessage", {
                        "chat_id": TELEGRAM_CHAT,
                        "text": f"⚠️ <b>Ще не відмічено сьогодні:</b>\n\n{lines}\n\nЩе є час виконати!",
                        "parse_mode": "HTML"
                    })
            else:
                print(f"[habits] skip duplicate undone_remind (lock exists)", flush=True)
                sent[undone_key] = True



        # Тижневий звіт ваги — щонеділі о 20:35
        weight_weekly_key = f"weight_weekly_{today}"
        if (now.weekday() == 6 and now.hour == 20 and now.minute == 35
                and not load_sent_fresh().get(weight_weekly_key)):
            sent[weight_weekly_key] = True  # save ПЕРЕД send
            save_sent(sent)
            try:
                from weight import format_weekly_weight_report
                api("sendMessage", {
                    "chat_id": TELEGRAM_CHAT,
                    "text": format_weekly_weight_report(),
                    "parse_mode": "HTML"
                })
            except Exception as e:
                print(f"Weight weekly report error: {e}")

        # Недільний підсумок о 18:45 — повний звіт тижня
        if now.weekday() == 6 and now.hour == 18 and now.minute == 45:
            sunday_key = f"sunday_summary_{today}"
            if not load_sent_fresh().get(sunday_key):
                sent[sunday_key] = True  # save ПЕРЕД send
                save_sent(sent)
                try:
                    import sys, os as _os
                    sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
                    from weekly_report import send_weekly_report
                    send_weekly_report()
                except Exception as e:
                    print(f"Sunday summary error: {e}")

        # Тижневий звіт — щонеділі о 20:30
        if now.weekday() == 6 and now.hour == 20 and now.minute == 30:
            wkey = f"weekly_{today}"
            if not load_sent_fresh().get(wkey):
                sent[wkey] = True  # save ПЕРЕД send
                save_sent(sent)
                try:
                    weekly_report()
                except Exception as e:
                    print(f"Weekly report error: {e}")

        # Місячний звіт — останній день місяця о 21:00
        next_day = (now + timedelta(days=1))
        if next_day.month != now.month and now.hour == 21 and now.minute == 0:
            mkey = f"monthly_{now.strftime('%Y-%m')}"
            if not load_sent_fresh().get(mkey):
                sent[mkey] = True  # save ПЕРЕД send
                save_sent(sent)
                try:
                    monthly_report()
                except Exception as e:
                    print(f"Monthly report error: {e}")

        time.sleep(60)  # перевіряємо кожні 60 секунд (було 30)


if __name__ == "__main__":
    run()


# ─── PERSISTENT REMINDERS ────────────────────────────────────────────────────
# Нагадує про невиконані звички/planner/календар кожну годину поки не натиснуто

_PERSIST_GH_KEY = "habits_persist_remind.json"

def _load_persist_state() -> dict:
    global _INMEM_PERSIST_STATE
    if _INMEM_PERSIST_STATE is not None:
        return _INMEM_PERSIST_STATE  # in-memory — без GitHub запиту
    try:
        import sys as _sys; _sys.path.insert(0, _DIR)
        from storage import load as _st_load
        d = _st_load(_PERSIST_GH_KEY)
        _INMEM_PERSIST_STATE = d if d else {}
        return _INMEM_PERSIST_STATE
    except:
        _INMEM_PERSIST_STATE = {}
        return _INMEM_PERSIST_STATE

def _save_persist_state(data: dict):
    global _INMEM_PERSIST_STATE
    _INMEM_PERSIST_STATE = data  # оновлюємо in-memory ПЕРЕД GitHub
    try:
        import sys as _sys; _sys.path.insert(0, _DIR)
        from storage import save as _st_save
        _st_save(_PERSIST_GH_KEY, data)
    except Exception as e:
        print(f"[persist] save error: {e}")


def check_persistent_reminders():
    """
    Повторно нагадує про невиконані (звички — 90/180 хв, макс. 2 рази):
    - звички (немає ✅/❌ в habits_data)
    - planner завдання (є в planner state)
    - події календаря сьогодні (не відмічені як done)
    Стоп о 23:59. Нагадує тільки якщо перше питання вже було надіслано.
    """
    now = now_local()
    if now.hour >= 24:
        return  # safety (не буває, але на всяк)

    today = today_key()
    state = _load_persist_state()
    sent  = load_sent()
    db    = load_data()
    today_habits = db.get(today, {})

    changed = False

    # ── 1. ЗВИЧКИ ─────────────────────────────────────────────────────────────
    # 16.12 (запит Олега): якщо не відповів — нагадати ще раз, але НЕ щогодини до
    # опівночі, як було. Тепер: перше повторення через REMIND_FIRST_MIN (90 хв)
    # після питання, друге ще через REMIND_NEXT_MIN (180 хв), далі — тільки
    # підсумок о 21:30. Усі звички, одним повідомленням, не після REMIND_UNTIL.
    now_ts = int(now.timestamp())
    cur_min = now.hour * 60 + now.minute
    due = []
    # чистимо лічильники минулих днів, щоб файл не ріс
    for k_old in [k for k in state if k.startswith("persist_") and today not in k]:
        state.pop(k_old, None)
        changed = True
    if cur_min <= REMIND_UNTIL:
        names = {"shower": "🚿 Холодний душ"}
        for h in HABITS:
            names[h["id"]] = f"{h['emoji']} {h['name']}"
        for hid, name in names.items():
            val = today_habits.get(hid)
            if val is True or val is False:
                continue  # вже відмітив
            if not sent.get(f"{today}_{hid}"):
                continue  # перше питання ще не надсилалось
            t0_key = f"persist_habit_{today}_{hid}_t0"
            n_key = f"persist_habit_{today}_{hid}_n"
            ts_key = f"persist_habit_{today}_{hid}_ts"
            if not state.get(t0_key):
                # перший раз бачимо питання без відповіді — відлік від цього моменту
                state[t0_key] = now_ts
                state[ts_key] = now_ts
                changed = True
                continue
            n = state.get(n_key, 0)
            if n >= REMIND_MAX:
                continue
            wait = REMIND_FIRST_MIN if n == 0 else REMIND_NEXT_MIN
            if now_ts - state.get(ts_key, now_ts) < wait * 60:
                continue
            due.append((hid, name))

    if due:
        quiet_on = False
        try:
            import quiet as _q
            quiet_on = _q.blocked("msg")
        except Exception:
            pass
        if not quiet_on:
            rows = []
            for hid, name in due:
                rows.append([
                    {"text": f"✅ {name}", "callback_data": f"habit_yes_{hid}"},
                    {"text": "❌ Ні", "callback_data": f"habit_no_{hid}"},
                ])
            lines = "\n".join(f"• {name}" for _, name in due)
            api("sendMessage", {
                "chat_id": TELEGRAM_CHAT,
                "text": f"⏰ <b>Ти пропустив відмітити:</b>\n\n{lines}\n\n<i>Зробив чи ні?</i>",
                "parse_mode": "HTML",
                "reply_markup": {"inline_keyboard": rows},
            })
            for hid, _ in due:
                state[f"persist_habit_{today}_{hid}_n"] = state.get(f"persist_habit_{today}_{hid}_n", 0) + 1
                state[f"persist_habit_{today}_{hid}_ts"] = now_ts
            changed = True
            print(f"[persist] habit re-reminder sent: {[h for h, _ in due]}")

    # ── 2. PLANNER ЗАВДАННЯ ───────────────────────────────────────────────────
    try:
        import sys as _sys, json as _json, os as _os
        _sys.path.insert(0, _DIR)
        from storage import load as _st_load
        planner_data = _st_load("planner_tasks.json") or {}
        tasks = planner_data.get("tasks", [])
        today_str = now.strftime("%Y-%m-%d")
        pending = [t for t in tasks if not t.get("done") and t.get("date", "") == today_str]

        if pending:
            remind_ts_key = f"persist_planner_{today}_ts"
            last_ts = state.get(remind_ts_key, 0)
            now_ts = int(now.timestamp())
            if now_ts - last_ts >= 3600:
                lines = "\n".join(f"• {t.get('title', '?')}" for t in pending[:5])
                keyboard = {"inline_keyboard": [[
                    {"text": "📋 Відкрити список", "callback_data": "planner_view_today"},
                ]]}
                api("sendMessage", {
                    "chat_id": TELEGRAM_CHAT,
                    "text": f"🔔 <b>Невиконані завдання на сьогодні:</b>\n\n{lines}\n\n<i>Відмічай коли зробиш!</i>",
                    "parse_mode": "HTML",
                    "reply_markup": keyboard,
                })
                state[remind_ts_key] = now_ts
                changed = True
                print(f"[persist] planner reminder sent: {len(pending)} tasks")
    except Exception as e:
        print(f"[persist] planner check error: {e}")

    # ── 3. ПОДІЇ КАЛЕНДАРЯ ────────────────────────────────────────────────────
    try:
        import sys as _sys
        _sys.path.insert(0, _DIR)
        from storage import load as _st_load
        # 13.11: ВИМКНЕНО. Щогодини слав увесь список подій «доби» (в т.ч. майбутні
        # й за UTC-добою — «Все зроблено?» о 22:30, 23:30, 01:31) і дублював
        # calendar_watch, який вже питає по кожній події окремо («Як пройшло?»).
        if True:
            raise StopIteration("calendar nag disabled: covered by calendar_watch")
        event_done = set(_st_load("monitor_event_done.json") or [])

        from monitor import _get_google_token, _fetch_events_all_calendars
        import os as _os
        creds_json = _os.environ.get("GOOGLE_CALENDAR_CREDENTIALS", "")
        if creds_json:
            import json as _json
            creds_data = _json.loads(creds_json)
            token = _get_google_token(creds_data, "https://www.googleapis.com/auth/calendar.readonly")
            headers = {"Authorization": f"Bearer {token}"}
            from datetime import timezone as _tz, timedelta as _td
            now_utc = __import__('datetime').datetime.now(_tz.utc)
            today_start = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
            today_end   = today_start + _td(hours=24)
            events = _fetch_events_all_calendars(headers, today_start, today_end)

            pending_cal = []
            for ev in events:
                eid = ev.get("id", "")
                summary = ev.get("summary", "")
                if eid and eid not in event_done:
                    pending_cal.append(summary)

            if pending_cal:
                remind_ts_key = f"persist_calendar_{today}_ts"
                last_ts = state.get(remind_ts_key, 0)
                now_ts_c = int(now.timestamp())
                if now_ts_c - last_ts >= 3600:
                    lines = "\n".join(f"📌 {e}" for e in pending_cal[:5])
                    keyboard = {"inline_keyboard": [[
                        {"text": "✅ Виконано", "callback_data": "cal_all_done_today"},
                    ]]}
                    api("sendMessage", {
                        "chat_id": TELEGRAM_CHAT,
                        "text": f"🔔 <b>Події з календаря сьогодні:</b>\n\n{lines}\n\n<i>Все зроблено?</i>",
                        "parse_mode": "HTML",
                        "reply_markup": keyboard,
                    })
                    state[remind_ts_key] = now_ts_c
                    changed = True
                    print(f"[persist] calendar reminder sent: {len(pending_cal)} events")
    except StopIteration:
        pass
    except Exception as e:
        print(f"[persist] calendar check error: {e}")

    if changed:
        _save_persist_state(state)
