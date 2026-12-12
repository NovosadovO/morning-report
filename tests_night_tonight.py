"""01.12: нічна СЬОГОДНІ ввечері ≠ «щойно з нічної» (скріншот Олега)."""
import os, sys, types
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
from datetime import datetime, timedelta
import nowctx, context
F = []
def chk(n, c):
    print(("ok   " if c else "FAIL ") + n)
    if not c: F.append(n)

def run(h, start_day_offset, today_kind="night", manual=None):
    base = datetime(2026, 12, 1, h, 30)
    nowctx.now = lambda: base
    st = (base + timedelta(days=start_day_offset)).replace(hour=18, minute=0)
    context.get_shift_from_calendar = lambda: {"today": today_kind, "tomorrow": "free", "today_start": st}
    context._get_token = lambda: "t"
    nowctx._manual_fresh = lambda: None
    nowctx.manual_shift = lambda: manual
    w = nowctx.where()
    return w, nowctx.shift_line()

for h in (3, 6, 7, 9, 12):
    w, sl = run(h, 0)
    chk(f"{h}:30 нічна сьогодні ввечері: не after_night/work", w["state"] == "home")
    chk(f"{h}:30 phase before", w["phase"] == "before")
    chk(f"{h}:30 shift_line без 'вже закінчилась'", "вже закінчилась" not in sl and "ТРИВАЄ" not in sl)
w, sl = run(19, 0); chk("19:30 нічна триває", w["state"] == "work" and w["phase"] == "in_progress")
w, sl = run(3, -1); chk("03:30 нічна почалась вчора — на роботі", w["state"] == "work" and w["phase"] == "in_progress")
w, sl = run(8, -1, "after_night"); chk("08:30 after_night вчора — after_night", w["state"] == "after_night")
w, sl = run(7, 0, manual="night"); chk("07:30 ручне 'сьогодні нічна' — вдома, ще не було", w["state"] == "home" and w["phase"] == "before")
w, sl = run(20, 0, manual="night"); chk("20:30 ручне нічна — на роботі", w["state"] == "work")
print("FAILS:", F or "none"); sys.exit(1 if F else 0)
