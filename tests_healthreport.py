#!/usr/bin/env python3
"""tests_healthreport.py — звіти Garmin день/місяць/рік (на моках, без мережі)."""
import os
import sys
from datetime import date, datetime, timedelta

os.environ.setdefault("TELEGRAM_TOKEN", "x")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import healthreport as H  # noqa: E402
import ai_kit as K  # noqa: E402

FAILS = []


def check(name, cond, info=""):
    print(("ok  " if cond else "FAIL"), name, ("" if cond else info))
    if not cond:
        FAILS.append(name)


TODAY = date(2026, 11, 29)


def synth(days=70, sleep=7.5, hrv0=60, hrv1=42, hr0=46, hr1=52, steps0=9000, steps1=14000):
    h = {}
    for i in range(days):
        d = TODAY - timedelta(days=days - 1 - i)
        f = i / (days - 1)
        h[d.strftime("%Y-%m-%d")] = {
            "sleep_hours": sleep + (0.2 if i % 2 else -0.2),
            "hrv": hrv0 + (hrv1 - hrv0) * f + (2 if i % 3 == 0 else -1),
            "hr_avg": hr0 + (hr1 - hr0) * f + (1 if i % 2 else 0),
            "steps": steps0 + (steps1 - steps0) * f + (300 if i % 2 else -300),
            "saved_at": (d + timedelta(days=1)).strftime("%Y-%m-%d") + " 02:00",
        }
    return h


def run(period, health, acts=None, today=TODAY):
    return H.make(period, health=health, acts=acts or [], with_ai=False, today=today)


# 1. регресія
s, r = H._linreg([(i, 2 * i + 1) for i in range(10)])
check("linreg slope=2", abs(s - 2) < 1e-9 and abs(r - 1) < 1e-9, (s, r))
check("linreg flat", H._linreg([(i, 5.0) for i in range(10)]) == (0.0, 0.0))

# 2. місяць: HRV падає, пульс росте, кроки ростуть
rep = run("month", synth())
a = rep["a"]
rows = {r["field"]: r for r in a["rows"]}
check("month: HRV негативний", rows["hrv"]["state"] in ("bad", "mixed"), rows["hrv"]["state"])
check("month: тренд HRV вниз", rows["hrv"]["trend"]["dir"] == -1, rows["hrv"]["trend"])
check("month: пульс спокою гірше", rows["hr_avg"]["trend"]["dir"] == 1 and rows["hr_avg"]["state"] != "good")
check("month: кроки краще", rows["steps"]["state"] == "good", rows["steps"]["state"])
check("month: сон без змін", rows["sleep_hours"]["state"] == "flat", rows["sleep_hours"]["state"])
check("month: правило недовідновлення", any("недовідновлення" in t for _, t in a["recs"]), a["recs"])
check("month: є найкращий/найгірший день", rows["hrv"].get("best") and rows["hrv"].get("worst"))
check("month: метрик без даних нема в rows", "weight_kg" not in rows and "stress" not in rows)
check("month: пропущені перераховані", "Стрес" in a["skipped"] and "Вага" in a["skipped"], a["skipped"])
check("month: текст без вигаданого", "Вага:" not in rep["text"].replace("Без даних", ""), rep["text"])
check("month: графік PNG", rep["png"][:4] == b"\x89PNG", rep["png"][:8])
check("month: довжина < 4000", len(rep["text"]) < 4000)

# 3. нема даних
rep = run("month", {})
check("порожньо: чесне повідомлення", "нічого немає" in rep["text"] and not rep["png"], rep["text"])

# 4. день: порівняння з нормою, сьогодні неповні кроки не рахуються
h = synth(40, hrv0=55, hrv1=55, hr0=48, hr1=48)
t = TODAY.strftime("%Y-%m-%d")
h[t] = {"sleep_hours": 4.5, "hrv": 30, "hr_avg": 58, "steps": 300, "saved_at": t + " 08:00"}
rep = run("day", h)
rows = {r["field"]: r for r in rep["a"]["rows"]}
check("день: HRV нижче норми = bad", rows["hrv"]["state"] == "bad", rows["hrv"]["state"])
check("день: пульс вищий = bad", rows["hr_avg"]["state"] == "bad")
check("день: сон 4.5 = bad", rows["sleep_hours"]["state"] == "bad", rows["sleep_hours"]["state"])
check("день: сьогоднішні кроки не рахуються", "steps" not in rows)
check("день: рекомендація про легкий день", any("легк" in x for _, x in rep["a"]["recs"]), rep["a"]["recs"])
check("день: без 'замало даних'", "замало" not in rep["text"])

# 5. свіжість: найсвіжіший запис старий — є застереження
h = synth(40)
old = {k: v for k, v in h.items() if k <= (TODAY - timedelta(days=5)).strftime("%Y-%m-%d")}
rep = run("month", old)
check("застарілі дані: застереження", any("Найсвіжіші дані" in n for n in rep["a"]["notes"]), rep["a"]["notes"])

# 6. рік: чесна примітка про історію + зсув виміру
h = synth(190, hr0=80, hr1=48)
for k in h:
    if k < "2026-10-08":
        h[k]["hr_avg"] = 80
rep = run("year", h)
check("рік: примітка про довжину історії", any("лише" in n and "дн." in n for n in rep["a"]["notes"]), rep["a"]["notes"])
check("рік: примітка про зсув виміру", any("08.10" in n for n in rep["a"]["notes"]), rep["a"]["notes"])
hr = {r["field"]: r for r in rep["a"]["rows"]}["hr_avg"]
check("рік: пульс до 08.10 відрізано", min(hr["cur_vals"]) >= "2026-10-08", min(hr["cur_vals"]))

# 7. біг
acts = [{"type": "Run", "distance": 8000, "moving_time": 2900, "start_date_local": (TODAY - timedelta(days=i)).strftime("%Y-%m-%dT07:00:00"),
         "average_heartrate": 150, "training_load": 100} for i in (2, 9, 20)]
acts.append({"type": "Walk", "distance": 3000, "moving_time": 2000, "start_date_local": TODAY.strftime("%Y-%m-%dT07:00:00")})
rep = run("month", synth(), acts=acts)
check("біг: 3 пробіжки, прогулянка не рахується", rep["a"]["runs"]["cur"]["n"] == 3, rep["a"]["runs"]["cur"])
check("біг: у тексті", "3 пробіжок" in rep["text"] and "24 км" in rep["text"], rep["text"])
rep = run("month", synth(), acts=[])
check("біг: нема пробіжок — рекомендація", any("жодної пробіжки" in x for _, x in rep["a"]["recs"]))

# 8. AI: збій -> лишається правилова частина; успіх -> є висновок; число не з даних зрізається
orig = K.gemini_json
K.gemini_json = lambda *a, **k: {}
rep = H.make("month", health=synth(), acts=[], with_ai=True, today=TODAY)
check("AI збій: рекомендації правилами", "Рекомендації" in rep["text"] and "🧠" not in rep["text"])
K.gemini_json = lambda *a, **k: {"summary": "HRV просів, пульс спокою ріс.", "actions": ["Лягай раніше цього тижня."]}
import truth  # noqa: E402
orig_v = truth.verify
truth.verify = lambda p, ans, tag="x": ans
rep = H.make("month", health=synth(), acts=[], with_ai=True, today=TODAY)
check("AI успіх: висновок і дії", "🧠 HRV просів" in rep["text"] and "Що робити" in rep["text"] and "Лягай раніше" in rep["text"], rep["text"])
truth.verify = orig_v
K.gemini_json = orig

# 9. розклад
st = {}
n = lambda y, m, d, hh: datetime(y, m, d, hh, 0)
check("due: 1 число 10:00 -> місяць", H.due(n(2026, 12, 1, 10), st)[0] == "month")
check("due: 1 січня -> рік", H.due(n(2027, 1, 1, 11), st)[0] == "year")
check("due: 15 число 10:00 -> день", H.due(n(2026, 12, 15, 10), st)[0] == "day")
check("due: 08:00 -> нічого", H.due(n(2026, 12, 15, 8), st)[0] is None)
check("due: вже було -> нічого", H.due(n(2026, 12, 15, 10), {"day": "2026-12-15"})[0] is None)
check("due: день вимкнено", H.due(n(2026, 12, 15, 10), {"daily_auto": False})[0] is None)
check("due: місяць уже було, 2 число -> день", H.due(n(2026, 12, 2, 10), {"month": "2026-12"})[0] == "day")

# 10. run(): одна відправка, dedup, чекає на сон, тиша
SENT, PHOTOS, STATE = [], [], {}
K.send_card = lambda text, kb=None, tag="x", chat_id=None: (SENT.append((text, kb)) or True)
import garmin_weekly as GW  # noqa: E402
GW._send_photo = lambda png, cap: (PHOTOS.append(cap) or True)
H._state = lambda: dict(STATE)
H._save = lambda st: STATE.update(st)
H._today = lambda: TODAY
H._local_now = lambda: datetime(2026, 11, 29, 10, 0)
K.topic_mark = lambda *a, **k: None
import quiet  # noqa: E402
quiet.blocked = lambda *a, **k: False
import garmin_fresh  # noqa: E402
garmin_fresh.ensure_fresh = lambda *a, **k: True
h = synth()
h[TODAY.strftime("%Y-%m-%d")] = {"sleep_hours": 7.0, "hrv": 50, "hr_avg": 49, "saved_at": TODAY.strftime("%Y-%m-%d") + " 08:00"}
H._health = lambda: h
H.build_ai = lambda a: {}
check("run: день надіслано", H.run() is True and len(SENT) == 1, SENT)
check("run: день без фото (один месидж)", not PHOTOS)
check("run: кнопки періодів і графіка", any("hrp_chart_day" in str(x) for x in SENT[0][1]) and any("hrp_month" in str(x) for x in SENT[0][1]))
check("run: dedup", H.run() is False and len(SENT) == 1)
STATE.clear()
del h[TODAY.strftime("%Y-%m-%d")]
check("run: нема сну/HRV за сьогодні -> чекає", H.run() is False and len(SENT) == 1)
h[TODAY.strftime("%Y-%m-%d")] = {"sleep_hours": 7.0, "hrv": 50, "hr_avg": 49, "saved_at": TODAY.strftime("%Y-%m-%d") + " 08:00"}
quiet.blocked = lambda *a, **k: True
check("run: тиша -> не шле", H.run() is False and len(SENT) == 1)
quiet.blocked = lambda *a, **k: False
H._local_now = lambda: datetime(2026, 12, 1, 10, 0)
H._today = lambda: date(2026, 12, 1)
H._health = lambda: {k: v for k, v in h.items()}
check("run: місяць, дані 2 дні тому — ще ок, шле з фото", H.run() is True and len(PHOTOS) == 1 and "місяць" in PHOTOS[0], (PHOTOS, SENT[-1:]))
check("run: стан місяця збережено", STATE.get("month") == "2026-12", STATE)
H._local_now = lambda: datetime(2026, 12, 3, 22, 0)
H._today = lambda: date(2026, 12, 3)
STATE.clear()
H._local_now = lambda: datetime(2027, 1, 2, 10, 0)
H._today = lambda: date(2027, 1, 2)
check("run: застарілі дані (4 дні) -> рік не шлю", H.run() is False, STATE)

# 11. callback
H._today = lambda: TODAY
r = H.handle("hrp_chart_month")
check("handle: графік", r["ok"] is True and len(PHOTOS) >= 2, r)
check("handle: невідома дія", H.handle("hrp_zzz")["ok"] is False)
n0 = len(SENT)
r = H.handle("hrp_month")
check("handle: звіт місяця", r["ok"] is True and len(SENT) == n0 + 1, r)

# 12. перемикач авто
STATE.clear()
H.set_daily_auto(False)
check("авто-день вимикається", H.auto_daily_on() is False)
H.set_daily_auto(True)
check("авто-день вмикається", H.auto_daily_on() is True)

print("FAILS:", FAILS or "none")
sys.exit(1 if FAILS else 0)
