"""
garmin_sync.py — ЄДИНЕ джерело даних здоров'я бота (запит Олега, 08.10 і 09.10).

З 09.10 всі інші джерела (Apple Health ZIP/export, Health Auto Export,
StepsApp, OCR фото, QWatch Pro текст/команди) ВИДАЛЕНІ з коду — Олег прямо
попросив "дані... тільки із Garmin Connect, всі інші джерела видали".
Цей модуль — ЄДИНИЙ писач у канонічний qwatch_data.json (через qwsync.save):
steps, sleep, resting HR, HRV (hrvSummary), Body Battery, стрес
(avgStressLevel), SpO2, VO2max, вага (weigh-ins, якщо Олег її й там вносить —
пріоритет Garmin над ручним /вага, див. healthai._weight_series).

Два шляхи отримання даних (обидва через fetch_live — живий запит, не кеш):
  1. Фоновий синк — run_garmin_sync_watcher() у monitor_loop.py, раз на
     SYNC_EVERY_MIN (180 хв = 3 год). Викликає healthai.garmin_periodic_notify(),
     яка через fetch_live() бере свіжі дані, зберігає і ОДРАЗУ надсилає Олегу
     блок + короткі AI-рекомендації (запит Олега, 09.10 — "оновлює кожні 3 год
     і надсилає з AI рекомендаціями").
  2. Жива команда — /гармін у bot.py, викликає fetch_live() напряму, без AI
     (швидка відповідь, тільки блок даних) — не чекає 3-годинний цикл.

Офіційного Garmin Health API для одного користувача немає (програма
розробника Garmin зараз закрита для нових заявок) — використовуємо
неофіційну бібліотеку `garminconnect` (на базі `garth`), яка логіниться
звичайним email+паролем Олега (GARMIN_EMAIL/GARMIN_PASSWORD).

Сесія (OAuth-токени) кешується через storage.py (garmin_session.json,
той самий механізм синку з GitHub, що й усі інші *.json бота) — щоб
НЕ логінитись паролем щоразу (повторні логіни ризикують rate-limit/
блокуванням на боці Garmin). Пароль використовується лише коли кеш
відсутній або протух.

З 12.10 (запит Олега: "всі дані від гармін брав бот та аі. Всі і біг
сон все!") цей модуль ТАКОЖ автопідтягує пробіжки/ходу з Garmin Connect
(sync_running_activities → running.save_from_garmin) при кожному
fetch_live — тобто і в 3-годинному фоновому синку, і при /гармін.
Це ДОПОВНЕННЯ до ручного AI-текстового вводу в running.py, не заміна:
якщо Олег сам написав про пробіжку в Telegram, Garmin-дублікат з того
ж вікна часу пропускається (дедуп у running.save_from_garmin), щоб
кілометраж не рахувався двічі в тижневих/місячних звітах.
"""
from tzclock import local_offset, local_tz
import os
from datetime import date

TAG = "garmin_sync"

# як часто реально тягнути (watcher у monitor_loop.py викликає з таким кроком) —
# дані оновлюються протягом дня, але немає смислу бити Garmin API частіше.
# З 09.10 (запит Олега) — раз на 3 години, і кожен такий синк тепер ЖИВИЙ
# (fetch_live) і одразу надсилається Олегу з AI-рекомендаціями, а не тихо
# в кеш (див. healthai.garmin_periodic_notify, викликає run_garmin_sync_watcher).
SYNC_EVERY_MIN = 180


# ── Моніторинг самого з'єднання з Garmin (запит Олега 12.10, пункт 2) ──
# Токен/сесія іноді протухає — раніше це тихо падало в лог кожні 3 години,
# і Олег міг днями не знати, що дані перестали йти. Тепер: 2+ невдалих
# спроби підряд → одне попередження (кулдаун 6 год, щоб не спамити).
_CONSEC_FAILS = [0]
_LAST_FAIL_ALERT = [0.0]
_LAST_ERROR = [""]          # текст останньої помилки логіну (для алерта)
_LOGIN_BACKOFF = {"fails": 0, "until": 0.0}
_ACTIVE = {"client": None, "json": None}   # клієнт + токени на момент логіну
# пауза після невдалого ЛОГІНУ ПАРОЛЕМ: не довбемо Garmin (це лише гірше —
# rate-limit/блок IP). 15 хв → 1 год → 3 год → 6 год.
_BACKOFF_STEPS = [15 * 60, 3600, 3 * 3600, 6 * 3600]


def _short_err(e) -> str:
    msg = f"{type(e).__name__}: {e}"
    return msg.replace("\n", " ")[:300]


def _note_client_result(ok: bool):
    import time as _time
    if ok:
        _CONSEC_FAILS[0] = 0
        _LAST_ERROR[0] = ""
        return
    _CONSEC_FAILS[0] += 1
    if _CONSEC_FAILS[0] < 2:
        return
    if _time.time() - _LAST_FAIL_ALERT[0] < 6 * 3600:
        return
    _LAST_FAIL_ALERT[0] = _time.time()
    try:
        import json as _json, urllib.request as _ur
        token = os.environ.get("TELEGRAM_TOKEN", "")
        chat = os.environ.get("TELEGRAM_CHAT_ID", "") or os.environ.get("TELEGRAM_CHAT", "")
        if not token or not chat:
            return
        err = _LAST_ERROR[0] or "причина невідома"
        text = (f"🔴 <b>Garmin Connect відвалився</b>\n\n"
                f"{_CONSEC_FAILS[0]} невдалих спроб підряд — дані здоров'я і "
                f"пробіжки не оновлюються.\n"
                f"Остання помилка: <code>{err}</code>\n\n"
                f"Зазвичай це протухла сесія. Лікування: запусти на своєму "
                f"компʼютері garmin_login_local.py і встав результат у змінну "
                f"GARMIN_TOKENS на Railway.")
        body = _json.dumps({"chat_id": chat, "text": text, "parse_mode": "HTML"}).encode()
        req = _ur.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                           data=body, headers={"Content-Type": "application/json"})
        _ur.urlopen(req, timeout=15)
    except Exception as e:
        print(f"[{TAG}] fail-alert send error: {e}", flush=True)


def _persist_active():
    """Після роботи з API бібліотека могла оновити токени — зберегти їх."""
    c = _ACTIVE.get("client")
    if c is not None:
        _persist_session(c, _ACTIVE.get("json"))
        try:
            _ACTIVE["json"] = c.client.dumps()
        except Exception:
            pass


def _get_client():
    client = _get_client_inner()
    _note_client_result(client is not None)
    return client


def _persist_session(client, old_json):
    """Зберегти токени в кеш, якщо вони змінились (напр. після авто-refresh).
    Раніше зберігалось лише після логіну паролем — refresh-токен ротується,
    тож після рестарту/редеплою старий кеш був мертвий."""
    try:
        dumped = client.client.dumps()
    except Exception as e:
        print(f"[{TAG}] не зміг зняти токени (не критично): {e}", flush=True)
        return
    if not dumped or dumped == old_json:
        return
    try:
        import storage
        storage.save("garmin_session.json", {"tokenstore": dumped})
        print(f"[{TAG}] сесія оновлена в кеші", flush=True)
    except Exception as e:
        print(f"[{TAG}] не зберіг сесію (не критично): {e}", flush=True)


def _get_client_inner():
    import time as _time
    try:
        import garminconnect
    except Exception as e:
        print(f"[{TAG}] бібліотека garminconnect не встановлена: {e}", flush=True)
        return None

    import storage
    email = os.environ.get("GARMIN_EMAIL", "").strip()
    password = os.environ.get("GARMIN_PASSWORD", "").strip()
    env_tokens = os.environ.get("GARMIN_TOKENS", "").strip()

    cache = storage.load("garmin_session.json", default={}) or {}
    token_json = cache.get("tokenstore") if isinstance(cache, dict) else None

    # 1) кеш, 2) GARMIN_TOKENS з env, 3) пароль. Токени не потребують пароля.
    errs = []
    for label, tj in (("кеш", token_json), ("GARMIN_TOKENS", env_tokens)):
        if not tj:
            continue
        try:
            client = garminconnect.Garmin()
            client.login(tokenstore=tj)
            _persist_session(client, token_json)
            _ACTIVE.update(client=client, json=token_json)
            _LOGIN_BACKOFF.update(fails=0, until=0.0)
            return client
        except Exception as e:
            errs.append(f"{label}: {_short_err(e)}")
            print(f"[{TAG}] {label}-сесія не підійшла ({e})", flush=True)

    if not email or not password:
        _LAST_ERROR[0] = "; ".join(errs) or "GARMIN_EMAIL/GARMIN_PASSWORD не задані"
        print(f"[{TAG}] немає робочих токенів і GARMIN_EMAIL/GARMIN_PASSWORD — пропускаю", flush=True)
        return None

    now = _time.time()
    if now < _LOGIN_BACKOFF["until"]:
        mins = int((_LOGIN_BACKOFF["until"] - now) / 60) + 1
        print(f"[{TAG}] логін паролем на паузі ще ~{mins} хв (після невдач)", flush=True)
        if not _LAST_ERROR[0]:
            _LAST_ERROR[0] = "; ".join(errs) or "логін на паузі після невдач"
        return None

    try:
        client = garminconnect.Garmin(email, password)
        client.login()
    except Exception as e:
        print(f"[{TAG}] логін провалився: {e}", flush=True)
        errs.append(f"пароль: {_short_err(e)}")
        _LAST_ERROR[0] = "; ".join(errs)
        n = _LOGIN_BACKOFF["fails"]
        _LOGIN_BACKOFF["fails"] = n + 1
        _LOGIN_BACKOFF["until"] = now + _BACKOFF_STEPS[min(n, len(_BACKOFF_STEPS) - 1)]
        return None

    _LOGIN_BACKOFF.update(fails=0, until=0.0)
    _persist_session(client, token_json)
    _ACTIVE.update(client=client, json=token_json)
    return client


def _parse_garmin_ts(v):
    """Garmin віддає час або як ISO-рядок GMT ('2026-12-16T13:30:12.0'), або як мс-епоху.
    Повертає naive datetime в UTC або None."""
    from datetime import datetime, timezone
    try:
        if v is None or v == "":
            return None
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().isdigit()):
            x = float(v)
            if x > 1e11:
                x /= 1000.0
            return datetime.fromtimestamp(x, timezone.utc).replace(tzinfo=None)
        s = str(v).strip().replace("Z", "")[:19].replace(" ", "T")
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


def device_sync_local(client, stats: dict = None):
    """РЕАЛЬНИЙ момент, коли годинник востаннє віддав дані в Garmin Connect (місцевий час,
    'YYYY-MM-DD HH:MM'), або None, якщо Garmin його не повідомив. Кроки/стрес/Body Battery
    у хмарі актуальні лише до цього моменту — раніше бот цього не знав і подавав
    3-годинні кроки як поточні (16.12: у хмарі 13 710, на годиннику 17 942)."""
    cands = []
    for k in ("lastSyncTimestampGMT", "wellnessEndTimeGmt"):
        t = _parse_garmin_ts((stats or {}).get(k))
        if t:
            cands.append(t)
    try:
        d = client.get_device_last_used() or {}
        t = _parse_garmin_ts(d.get("lastUsedDeviceUploadTime"))
        if t:
            cands.append(t)
    except Exception as e:
        print(f"[{TAG}] device_last_used error: {e}", flush=True)
    if not cands:
        return None
    best = max(cands)
    from datetime import datetime, timezone, timedelta
    if best > datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5):
        return None  # з майбутнього — не довіряємо
    return (best + local_offset(best)).strftime("%Y-%m-%d %H:%M")


def _fetch_today(client, day: str) -> dict:
    payload = {"date": day}
    stats = {}

    try:
        stats = client.get_stats(day) or {}
        if stats.get("totalSteps") is not None:
            payload["steps"] = stats["totalSteps"]
        if stats.get("restingHeartRate") is not None:
            payload["hr_avg"] = stats["restingHeartRate"]
        # денний мін/макс пульс (Garmin: minHeartRate/maxHeartRate у get_stats)
        if stats.get("minHeartRate") is not None:
            payload["hr_min"] = stats["minHeartRate"]
        if stats.get("maxHeartRate") is not None:
            payload["hr_max"] = stats["maxHeartRate"]
    except Exception as e:
        print(f"[{TAG}] stats error: {e}", flush=True)

    try:
        hrv = client.get_hrv_data(day) or {}
        summary = hrv.get("hrvSummary") or {}
        if summary.get("lastNightAvg") is not None:
            payload["hrv"] = summary["lastNightAvg"]
    except Exception as e:
        print(f"[{TAG}] hrv error: {e}", flush=True)

    try:
        bb = client.get_body_battery(day) or []
        if bb and isinstance(bb, list):
            arr = (bb[0] or {}).get("bodyBatteryValuesArray") or []
            # останнє реальне (не -1/-2 заглушка) значення за день
            vals = [v[1] for v in arr if isinstance(v, list) and len(v) > 1 and v[1] is not None and v[1] >= 0]
            if vals:
                payload["body_battery"] = vals[-1]
    except Exception as e:
        print(f"[{TAG}] body_battery error: {e}", flush=True)

    try:
        st = client.get_stress_data(day) or {}
        if st.get("avgStressLevel") is not None and st["avgStressLevel"] >= 0:
            payload["stress"] = st["avgStressLevel"]
    except Exception as e:
        print(f"[{TAG}] stress error: {e}", flush=True)

    try:
        sp = client.get_spo2_data(day) or {}
        if sp.get("averageSpO2") is not None:
            payload["spo2"] = sp["averageSpO2"]
    except Exception as e:
        print(f"[{TAG}] spo2 error: {e}", flush=True)

    try:
        mm = client.get_max_metrics(day) or []
        if mm and isinstance(mm, list):
            gen = (mm[0] or {}).get("generic") or {}
            vo2 = gen.get("vo2MaxPreciseValue") or gen.get("vo2MaxValue")
            if vo2:
                payload["vo2max"] = vo2
    except Exception as e:
        print(f"[{TAG}] max_metrics error: {e}", flush=True)

    try:
        sl = client.get_sleep_data(day) or {}
        dto = sl.get("dailySleepDTO") or {}
        secs = dto.get("sleepTimeSeconds")
        if secs:
            payload["sleep_total_min"] = round(secs / 60)
        deep_s  = dto.get("deepSleepSeconds")
        rem_s   = dto.get("remSleepSeconds")
        light_s = dto.get("lightSleepSeconds")
        awake_s = dto.get("awakeSleepSeconds")
        if deep_s is not None:
            payload["sleep_deep_min"] = round(deep_s / 60)
        if rem_s is not None:
            payload["sleep_rem_min"] = round(rem_s / 60)
        if light_s is not None:
            payload["sleep_light_min"] = round(light_s / 60)
        if awake_s is not None:
            payload["sleep_awake_min"] = round(awake_s / 60)
    except Exception as e:
        print(f"[{TAG}] sleep error: {e}", flush=True)

    try:
        wi = client.get_daily_weigh_ins(day) or {}
        avg = wi.get("totalAverage") or {}
        grams = avg.get("weight")
        if not grams:
            entries = wi.get("dateWeightList") or []
            if entries:
                grams = (entries[-1] or {}).get("weight")
        if grams:
            payload["weight_kg"] = round(grams / 1000.0, 1)
    except Exception as e:
        print(f"[{TAG}] weight error: {e}", flush=True)

    try:
        ds = device_sync_local(client, stats)
        if ds:
            payload["device_sync_at"] = ds
    except Exception as e:
        print(f"[{TAG}] device_sync error: {e}", flush=True)

    return payload


# ── поля, які реально вміє бачити Garmin (для /гармін — показуємо ВСІ,
# навіть якщо порожні, щоб Олег бачив що саме не прийшло) ──
FIELDS = [
    ("steps",           "👟 Кроки",          ""),
    ("hr_avg",          "❤️ Пульс спокою",   " уд/хв"),
    ("hr_min",          "❤️ Пульс мін (за день)", " уд/хв"),
    ("hr_max",          "❤️ Пульс макс (за день)", " уд/хв"),
    ("sleep_total_min", "😴 Сон",            "_mins"),
    ("hrv",             "💓 HRV (за ніч)",   " мс"),
    ("body_battery",    "🔋 Body Battery",   ""),
    ("stress",          "😤 Стрес",          ""),
    ("spo2",            "🫁 SpO2 (за ніч)",  "%"),
    ("vo2max",          "🫀 VO2max",         ""),
    ("weight_kg",       "⚖️ Вага",           " кг"),
]


# ── Пробіжки/хода напряму з Garmin Connect (запит Олега 12.10: "всі дані
# від гармін... і біг... все") — ДОПОВНЮЄ, не замінює ручний AI-текстовий
# ввід у running.py. Якщо Олег не написав про пробіжку сам, годинник її
# однаково підхопить; якщо написав — дублікат не рахується (running.py
# дедуплікує за часом старту). ──
_RUN_TYPE_MAP = {
    "running":           "Run",
    "track_running":     "Run",
    "treadmill_running": "Run",
    "indoor_running":    "Run",
    "street_running":    "Run",
    "obstacle_run":      "Run",
    "trail_running":     "TrailRun",
    "ultra_run":         "TrailRun",
    "virtual_run":       "VirtualRun",
    "walking":           "Walk",
    "casual_walking":    "Walk",
    "speed_walking":     "Walk",
    # Велосипед (запит Олега 12.10, пункт 5 — "можу додати, якщо актуально")
    # — зберігається, щоб не загубити дані, але НЕ потрапляє в бігові
    # тижневі/місячні звіти (running.get_runs фільтрує лише Run/TrailRun/
    # VirtualRun) і не ставить галочку звички "Біг".
    "cycling":           "Ride",
    "road_biking":       "Ride",
    "mountain_biking":   "Ride",
    "gravel_cycling":    "Ride",
    "indoor_cycling":    "Ride",
    "virtual_ride":      "Ride",
    "e_biking":          "Ride",
}

# Типи, що рахуються як "біг" для автопозначення звички "🏃 Біг" — НЕ хода
# і не велосипед, щоб звичка відображала саме біг, як і задумано в habits.py.
_RUN_HABIT_TYPES = ("Run", "TrailRun", "VirtualRun")


_EXTRA_KEYS = (
    # поле у нашому записі -> ключі Garmin (перший непорожній)
    ("max_hr", ("maxHR", "maxHr")),
    ("aerobic_te", ("aerobicTrainingEffect",)),
    ("anaerobic_te", ("anaerobicTrainingEffect",)),
    ("average_cadence", ("averageRunningCadenceInStepsPerMinute", "avgDoubleCadence")),
    ("calories", ("calories",)),
    ("training_load", ("activityTrainingLoad",)),
    ("vo2max", ("vO2MaxValue",)),
    ("average_speed", ("averageSpeed", "avgSpeed")),
    ("stride_m", ("avgStrideLength",)),
    ("ground_contact_ms", ("avgGroundContactTime",)),
    ("vert_osc_cm", ("avgVerticalOscillation",)),
    ("avg_power", ("avgPower",)),
)


def _extras(a: dict) -> dict:
    """Додаткові метрики активності (для run_insight). Лише наявні й числові."""
    out = {}
    for field, keys in _EXTRA_KEYS:
        for k in keys:
            v = a.get(k)
            if isinstance(v, (int, float)) and v:
                out[field] = round(float(v), 3)
                break
    return out


def _fetch_run_activities(client, day: str, back_days: int = 0) -> list:
    """Пробіжки/хода за `day` (і до `back_days` днів назад — щоб не губити
    пропущені синки) з останніх активностей Garmin (беремо останні 20)."""
    out = []
    try:
        from datetime import date as _d, timedelta as _td
        _d0 = _d.fromisoformat(day)
        days_ok = {(_d0 - _td(days=i)).isoformat() for i in range(back_days + 1)}
    except Exception:
        days_ok = {day}
    try:
        acts = client.get_activities(0, 20) or []
    except Exception as e:
        print(f"[{TAG}] get_activities error: {e}", flush=True)
        return out
    if not isinstance(acts, list):
        return out
    for a in acts:
        try:
            start = a.get("startTimeLocal") or ""
            if start[:10] not in days_ok:
                continue
            type_key = ((a.get("activityType") or {}).get("typeKey") or "").lower()
            mapped = _RUN_TYPE_MAP.get(type_key)
            if not mapped:
                continue
            out.append({
                "activity_id": a.get("activityId"),
                "type": mapped,
                "distance": a.get("distance"),
                "moving_time": a.get("movingDuration") or a.get("duration") or a.get("elapsedDuration"),
                "start_date_local": start.replace(" ", "T"),
                "average_heartrate": a.get("averageHR"),
                "total_elevation_gain": a.get("elevationGain"),
                "name": a.get("activityName") or mapped,
                **_extras(a),
            })
        except Exception as e:
            print(f"[{TAG}] activity parse error: {e}", flush=True)
    return out


def sync_running_activities(day: str = None, client=None) -> list:
    """Автопідтягує пробіжки/ходу з Garmin Connect у running_data.json
    (через running.save_from_garmin — там дедуп проти ручних записів).
    Повертає список щойно ЗБЕРЕЖЕНИХ (нових) активностей."""
    day = day or date.today().isoformat()
    if client is None:
        client = _get_client()
    if client is None:
        return []
    acts = _fetch_run_activities(client, day, back_days=3)
    if not acts:
        return []
    try:
        import sys as _sys; _sys.path.insert(0, os.path.dirname(__file__))
        import running as _running
    except Exception as e:
        print(f"[{TAG}] running import error: {e}", flush=True)
        return []
    saved = []
    for a in acts:
        try:
            if _running.save_from_garmin(a):
                saved.append(a)
        except Exception as e:
            print(f"[{TAG}] save_from_garmin error: {e}", flush=True)
    if saved:
        print(f"[{TAG}] автопідтягнуто {len(saved)} пробіжок/ходи за {day}", flush=True)
    # Перевіряємо на `acts` (усі пробіжки за `day`, щойно отримані з Garmin),
    # НЕ на `saved` (лише нові цього разу) — виправлення бага 12.10: якщо
    # активність уже була збережена РАНІШЕ (напр. до того, як цей автомарк
    # з'явився в коді), вона завжди піде в дедуп і НІКОЛИ не попаде в `saved`
    # знову → звичка лишалась незаповненою назавжди. Так кожен 3-годинний
    # синк сам "доганяє" і ставить галочку, якщо вона ще не стоїть.
    if any(a.get("type") in _RUN_HABIT_TYPES and
           str(a.get("start_date_local", ""))[:10] == day for a in acts):
        _auto_mark_run_habit(day)
    return saved


def _auto_mark_run_habit(day: str):
    """Якщо Garmin сам побачив біг за `day` — ставимо галочку звички 🏃 Біг,
    щоб Олегу не треба було тиснути кнопку вручну (запит Олега 12.10, пункт
    1). НЕ перезаписуємо, якщо він уже сам явно відповів True/False на цю
    звичку за цей день — лише заповнюємо, коли там None (ще не відповідав)."""
    try:
        import sys as _sys; _sys.path.insert(0, os.path.dirname(__file__))
        import habits as _habits
        db = _habits.load_data()
        day_data = db.setdefault(day, {})
        if day_data.get("run") is None:
            day_data["run"] = True
            _habits.save_data(db)
            print(f"[{TAG}] звичка 'Біг' автопозначена ✅ за {day} (з Garmin)", flush=True)
    except Exception as e:
        print(f"[{TAG}] auto_mark_run_habit error: {e}", flush=True)


def format_run_lines(saved: list) -> str:
    """Короткий текстовий блок щойно автопідтягнутих пробіжок — для картки
    /гармін і для 3-годинного AI-сповіщення."""
    if not saved:
        return ""
    lines = ["🏃 <b>Нове з Garmin (авто, без ручного вводу)</b>"]
    for a in saved:
        dist_km = round((a.get("distance") or 0) / 1000.0, 2)
        secs = a.get("moving_time") or 0
        mm = int(secs // 60)
        label = {"Run": "Біг", "TrailRun": "Трейл", "VirtualRun": "Віртуальний біг",
                 "Walk": "Хода", "Ride": "Велосипед"}.get(a.get("type"), a.get("type"))
        lines.append(f"  • {label}: <b>{dist_km} км</b> за {mm} хв  ({a.get('name') or ''})".rstrip())
    return "\n".join(lines)


def _last_vo2(day: str):
    """(дата, значення) останнього VO2max у кеші до `day` включно, не старше 30 днів."""
    try:
        import storage
        from datetime import date
        db = storage.load("qwatch_data.json", default={}) or {}
        d0 = date.fromisoformat(day)
        for d in sorted((k for k in db if isinstance(db.get(k), dict) and k <= day), reverse=True):
            v = db[d].get("vo2max")
            if v is not None and (d0 - date.fromisoformat(d)).days <= 30:
                return d, v
    except Exception:
        pass
    return None


def format_block(payload: dict, day: str, live: bool) -> str:
    """Текстовий блок усіх полів Garmin — навіть відсутні показуються як
    'немає даних' (Олег просив ВСІ дані, щоб було видно прогалини)."""
    from datetime import datetime, timezone, timedelta
    now = (datetime.now(timezone.utc) + local_offset()).strftime("%d.%m.%Y %H:%M")
    tag = "⚡ живий запит до Garmin саме зараз" if live else "з кешу (фоновий синк кожні 3г)"
    lines = [f"⌚ <b>Garmin Connect — {day}</b>", f"<i>{tag}, {now}</i>"]
    try:
        import garmin_fresh
        t = payload.get("device_sync_at")
        lines.append("<i>" + garmin_fresh.sync_line({day: {"device_sync_at": t}} if t else {}) + "</i>")
    except Exception:
        pass
    lines.append("")
    for key, label, unit in FIELDS:
        v = payload.get(key)
        if v is None and key == "vo2max":
            # Garmin перераховує VO2max лише після відповідного забігу — показуємо
            # останнє відоме значення З ДАТОЮ, не як сьогоднішнє
            last = _last_vo2(day)
            if last:
                lines.append(f"{label}: <b>{last[1]}</b> <i>(станом на {last[0][8:10]}.{last[0][5:7]}, Garmin перераховує лише після забігу)</i>")
                continue
        if v is None:
            lines.append(f"{label}: <i>немає даних</i>")
            continue
        if unit == "_mins":
            h, m = divmod(int(v), 60)
            lines.append(f"{label}: <b>{h}г {m:02d}хв</b>")
        else:
            lines.append(f"{label}: <b>{v}{unit}</b>")
    return "\n".join(lines)


def _local_day() -> str:
    """Поточний день за часом Кошице (узгоджено з qwsync._today). Раніше було
    date.today() за UTC: у першу-другу годину після півночі тягнувся ВЧОРАШНІЙ день."""
    try:
        import qwsync
        return qwsync._today()
    except Exception:
        return date.today().isoformat()


BACKFILL_CORE = ("steps", "hrv", "sleep_total_min")
BACKFILL_FILE = "garmin_backfill_tried.json"


def backfill(client, today: str = None, days: int = 14, max_days: int = 3) -> list:
    """13.11: у звіті не було даних за 09–11.11 — синк писав лише «сьогодні», тож
    день, який пропустили (збій входу, рестарт), лишався порожнім назавжди.
    Тепер добираємо дні за останні `days` з відсутніми кроками/HRV/сном, а вчорашній
    день — перерахунок після півночі (кроки/сон/HRV остаточні). Кожен день не більше
    3 спроб (годинник могли не вдягати) і не частіше разу на 12 год."""
    from datetime import datetime, timedelta
    import time as _t
    try:
        import storage, qwsync
        today = today or _local_day()
        db = storage.load("qwatch_data.json", default={}) or {}
        tried = storage.load(BACKFILL_FILE, default={}) or {}
        t0 = datetime.strptime(today, "%Y-%m-%d")
        now = datetime.utcnow()
        todo = []
        for i in range(1, days + 1):
            d = (t0 - timedelta(days=i)).strftime("%Y-%m-%d")
            rec = db.get(d) if isinstance(db.get(d), dict) else None
            need = rec is None or any(rec.get(k) is None for k in BACKFILL_CORE)
            if i == 1 and rec and str(rec.get("saved_at", ""))[:10] == d:
                need = True          # збережено до півночі — дані дня ще неповні
            if not need:
                continue
            tr = tried.get(d) or {}
            if tr.get("n", 0) >= 3:
                continue
            try:
                if (now - datetime.fromisoformat(tr["ts"])).total_seconds() < 12 * 3600:
                    continue
            except Exception:
                pass
            todo.append(d)
        done = []
        for d in todo[:max_days]:
            payload = _fetch_today(client, d)
            tried[d] = {"ts": now.isoformat(timespec="seconds"),
                        "n": (tried.get(d) or {}).get("n", 0) + 1}
            if len([k for k in payload if k != "date"]) > 0:
                qwsync.save(payload, notify=False)
                done.append(d)
            _t.sleep(1)
        if todo:
            storage.save(BACKFILL_FILE, tried)
        if done:
            print(f"[{TAG}] добрано пропущені дні: {', '.join(done)}", flush=True)
        return done
    except Exception as e:
        print(f"[{TAG}] backfill error: {e}", flush=True)
        return []


def _full_update(client, day: str, force: bool = False):
    """Розширені метрики Garmin (вода, готовність, навантаження…) -> garmin_extra.json."""
    try:
        import garmin_full
        garmin_full.update(client, day, force=force)
    except Exception as e:
        print(f"[{TAG}] garmin_full error: {e}", flush=True)


def refresh_extra(force: bool = True) -> list:
    """Лише розширені метрики (без запису в qwatch_data/пробіжок). -> список дат."""
    try:
        client = _get_client()
        if client is None:
            return []
        import garmin_full
        return garmin_full.update(client, _local_day(), force=force)
    except Exception as e:
        print(f"[{TAG}] refresh_extra error: {e}", flush=True)
        return []
    finally:
        _persist_active()


def fetch_live(day: str = None, do_backfill: bool = True) -> dict:
    try:
        return _fetch_live_impl(day, do_backfill)
    finally:
        _persist_active()


def _fetch_live_impl(day: str = None, do_backfill: bool = True) -> dict:
    """Живий запит до Garmin Connect (не кеш) — для команди /гармін.
    Повертає {'ok', 'record', 'text'} або {'ok': False, 'error': ...}."""
    day = day or _local_day()
    client = _get_client()
    if client is None:
        return {"ok": False, "error": "Немає підключення до Garmin Connect "
                 "(перевір GARMIN_EMAIL/GARMIN_PASSWORD або бібліотеку garminconnect)"}

    payload = _fetch_today(client, day)
    try:
        import qwsync
        res = qwsync.save(payload, notify=False)
        record = res.get("record") or payload
    except Exception as e:
        print(f"[{TAG}] live save error: {e}", flush=True)
        record = payload

    text = format_block(record, day, live=True)

    bf = backfill(client, day) if do_backfill else []
    _full_update(client, day, force=True)

    new_runs = []
    try:
        new_runs = sync_running_activities(day, client=client)
        run_lines = format_run_lines(new_runs)
        if run_lines:
            text += "\n\n" + run_lines
    except Exception as e:
        print(f"[{TAG}] sync_running_activities error: {e}", flush=True)

    return {"ok": True, "record": record, "text": text, "new_runs": new_runs, "backfilled": bf}


def _weights_from_resp(resp) -> dict:
    """{день: кг} з відповіді Garmin get_weigh_ins (range). Лише реальні записи Garmin."""
    out = {}
    if not isinstance(resp, dict):
        return out

    def put(day, grams):
        try:
            day = str(day)[:10]
            kg = round(float(grams) / 1000.0, 1)
            if len(day) == 10 and 35 <= kg <= 250:
                out[day] = kg
        except Exception:
            pass

    for s_ in resp.get("dailyWeightSummaries") or []:
        lw = (s_ or {}).get("latestWeight") or {}
        g = lw.get("weight")
        if not g:
            allm = (s_ or {}).get("allWeightMetrics") or []
            if allm:
                g = (allm[-1] or {}).get("weight")
        put((s_ or {}).get("summaryDate") or lw.get("calendarDate"), g)
    for e in resp.get("dateWeightList") or []:
        put((e or {}).get("calendarDate"), (e or {}).get("weight"))
    return out


def sync_weights(client, today: str = None, days: int = 30) -> list:
    """Вага — ТІЛЬКИ Garmin Connect. Раніше вага бралась лише за «сьогодні» (dayview),
    тож запис, доданий із запізненням чи за іншу дату, не потрапляв ніколи і бот
    казав «вага від 10.12». Тепер щосинку один запит за ДІАПАЗОН (days днів) —
    підбираємо будь-які записи Garmin, яких ще нема або які змінились.
    Повертає список днів, що оновлено."""
    from datetime import datetime, timedelta
    done = []
    try:
        import storage, qwsync
        today = today or _local_day()
        t1 = datetime.strptime(today, "%Y-%m-%d")
        start = (t1 - timedelta(days=days)).strftime("%Y-%m-%d")
        resp = client.get_weigh_ins(start, today)
        found = _weights_from_resp(resp)
        db = storage.load("qwatch_data.json", default={}) or {}
        for d, kg in sorted(found.items()):
            rec = db.get(d) if isinstance(db.get(d), dict) else {}
            old = rec.get("weight_kg")
            if old is not None and abs(float(old) - kg) < 0.05:
                continue
            qwsync.save({"date": d, "weight_kg": kg}, notify=False)
            done.append(d)
        last = max(found) if found else None
        print(f"[{TAG}] вага Garmin: записів за {days} дн. = {len(found)}, останній = {last}"
              + (f"; оновлено {', '.join(done)}" if done else ""), flush=True)
    except Exception as e:
        print(f"[{TAG}] sync_weights error: {e}", flush=True)
    return done


def sync_once() -> bool:
    try:
        return _sync_once_impl()
    finally:
        _persist_active()


def _sync_once_impl() -> bool:
    """Один прохід (фоновий, кожні SYNC_EVERY_MIN хв): тягне сьогоднішні дані
    з Garmin Connect, мерджить у qwatch_data.json. Повертає True якщо хоч
    щось нове збережено."""
    client = _get_client()
    if client is None:
        return False

    today = _local_day()
    payload = _fetch_today(client, today)
    fields = [k for k in payload if k != "date"]
    if not fields:
        print(f"[{TAG}] нічого не отримав за {today}", flush=True)
        return False

    try:
        import qwsync
        res = qwsync.save(payload, notify=False)
        backfill(client, today)
        _full_update(client, today)
        sync_weights(client, today)
        if res.get("ok"):
            print(f"[{TAG}] збережено {today}: {', '.join(fields)}", flush=True)
        else:
            print(f"[{TAG}] save не ok: {res}", flush=True)
        return bool(res.get("ok"))
    except Exception as e:
        print(f"[{TAG}] save error: {e}", flush=True)
        return False


if __name__ == "__main__":
    print(sync_once())
