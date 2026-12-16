#!/usr/bin/env python3
"""Тести звичок: горіхи/мед о 10:00, id з "_" (cardio_np), доганяння після рестарту."""
import os, sys
from datetime import datetime, timedelta
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
FAILS = []
def ok(c, n):
    print(("  ok  " if c else "  FAIL ") + n)
    if not c: FAILS.append(n)

import habits as H
ids = {h["id"]: h for h in H.HABITS}
ok("nuts" in ids and "honey" in ids, "горіхи і мед додані")
ok(all((ids[i]["hour"], ids[i]["minute"]) == (10, 0) for i in ("nuts", "honey")), "час 10:00")
ok("ГОРІХИ" in H.HABIT_MESSAGES["nuts"] and "МЕД" in H.HABIT_MESSAGES["honey"], "тексти питань")
ok(all(h["id"] in H.HABIT_MESSAGES for h in H.HABITS), "у кожної звички є власний текст питання")

print("1. вікно")
ok(H._in_window(600, 600) and H._in_window(600, 660) and not H._in_window(600, 599), "10:00 → 10:00 і далі, не раніше")
ok(not H._in_window(600, 600 + 91), "не пізніше 90 хв")
ok(not H._in_window(21*60+30, 22*60+1), "пізно ввечері не доганяє")

print("2. callback з id із підкресленням")
DB = {}
H.load_data = lambda: DB
H.save_data = lambda d: None
API = []
H.api = lambda m, d=None: API.append((m, d))
for hid in ("cardio_np", "nuts", "honey"):
    DB.clear()
    H.handle_callback({"data": f"habit_yes_{hid}", "id": "1", "message": {"message_id": 5, "chat": {"id": 1}}})
    ok(DB.get(H.today_key(), {}).get(hid) is True, f"habits.handle_callback: {hid} збережено")

import bot
bot.api = lambda *a, **k: None
store = {}
import habits as HB
for hid in ("cardio_np", "honey"):
    store.clear()
    HB.load_data = lambda: store
    HB.save_data = lambda d: None
    r = bot.handle_habit_callback({"data": f"habit_no_{hid}", "id": "1", "message": {"message_id": 5, "chat": {"id": 1}}})
    ok(r is True and store.get(HB.today_key(), {}).get(hid) is False, f"bot.handle_habit_callback: {hid} збережено")

print("3. цикл: о 10:00 приходять горіхи і мед; після рестарту о 10:20 теж")
class Stop(Exception): pass
def run_at(hh, mm, sent):
    SENT = []
    fake = datetime(2026, 12, 16, hh, mm)
    H.now_local = lambda: fake
    H.today_key = lambda: "2026-12-16"
    H.load_sent = lambda: sent
    H.load_sent_fresh = lambda: {}
    H.save_sent = lambda s: None
    H.try_acquire_reminder_lock = lambda k: True
    H.check_shower_reminder = lambda: None
    H._get_shift_type = lambda: "weekend"
    H.load_data = lambda: {}
    H.send_question = lambda h: SENT.append(h["id"])
    H.api = lambda m, d=None: None
    H._garmin_sleep_hours = lambda d: 7.0
    H.time.sleep = lambda s: (_ for _ in ()).throw(Stop())
    try: H.run()
    except Stop: pass
    return SENT
ok(set(run_at(10, 0, {})) >= {"nuts", "honey"}, "10:00")
s = {"2026-12-16_nuts": True}
r = run_at(10, 20, s)
ok("honey" in r and "nuts" not in r, "10:20 після рестарту: мед догнано, горіхи не дублюються")
ok(run_at(10, 0, {"2026-12-16_nuts": True, "2026-12-16_honey": True, "2026-12-16_vitamins": True}) == [], "вже надіслано — тиша")
ok("run" in run_at(19, 40, {}), "19:40 після рестарту: біг догнано")
ok(run_at(23, 0, {}) == [], "23:00 — нічого")

print("FAILS:", len(FAILS))
sys.exit(1 if FAILS else 0)
