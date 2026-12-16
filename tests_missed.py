import os, sys, time
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
sys.path.insert(0, ".")
from datetime import datetime, timedelta
FAIL = []
def ok(c, m):
    print(("  OK  " if c else "  FAIL ") + m)
    if not c: FAIL.append(m)
import missed, mailctx, durable, openloop, calendar_watch as CW, ai_kit as K
MEM = {}
durable.load = lambda n, local_path=None: dict(MEM.get(n, {}))
durable.save = lambda n, d, local_path=None, keep=400: MEM.__setitem__(n, d) or True
now = mailctx._now_local()
mailctx.block = lambda: ""
mailctx._CACHE.update({"ok": True, "data": {"checked": now, "unread": 3, "items": [
    {"sender": "Jana <j@x.com>", "subject": "Dotaz", "dt": now - timedelta(days=5), "starred": False},
    {"sender": "Bank", "subject": "Свіжий", "dt": now - timedelta(hours=2), "starred": False},
    {"sender": "Boss", "subject": "Терміново", "dt": now - timedelta(hours=1), "starred": True}]}})
K.load = lambda *a, **k: {}
CW._raw_events = lambda **k: [{"title": "Лікар", "start": now + timedelta(minutes=40), "end": now + timedelta(minutes=100),
                               "routine": False, "shift": False, "allday": False},
                              {"title": "Зміна", "start": now + timedelta(minutes=30), "end": now + timedelta(hours=9),
                               "routine": False, "shift": True, "allday": False}]
its = missed.items()
txt = " ".join(i["text"] for i in its)
ok("Лікар" in txt and "Зміна" not in txt, "подія скоро є, зміна ні")
ok("Dotaz" in txt and "Свіжий" not in txt and "Терміново" in txt, "пошта: старий і зірка так, свіжий ні")
t0 = 1_800_000_000
f = missed.footer("як справи сьогодні?", now_ts=t0)
ok("До речі" in f and f.count("\n") <= 4, "дописка є, <=2 пункти")
ok(missed.footer("а що по грошах?", now_ts=t0 + 600) == "", "в межах 3 год - тиша")
f2 = missed.footer("а що по грошах?", now_ts=t0 + 4 * 3600)
ok("Лікар" not in f2 and "До речі" in f2, "через 4 год: подія не повторюється, решта так")
ok(missed.footer("ок", now_ts=t0 + 99 * 3600) == "", "ack - тиша")
fa = missed.footer("що я пропустив?", now_ts=t0 + 5 * 3600)
ok("Ти міг пропустити" in fa and "Dotaz" in fa, "явний запит показує все")
MEM.clear(); n = 0
for i in range(6):
    if "Dotaz" in missed.footer("розкажи щось", now_ts=t0 + i * 30 * 3600): n += 1
ok(n <= 3, "один пункт максимум 3 рази (%d)" % n)
mailctx._CACHE.update({"ok": False, "data": None}); MEM.clear()
f3 = missed.footer("розкажи щось", now_ts=t0)
ok("Dotaz" not in f3, "пошта впала - нічого не вигадуємо")
print("FAILED:" if FAIL else "ALL OK", FAIL); sys.exit(1 if FAIL else 0)
