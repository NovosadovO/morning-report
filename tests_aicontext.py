"""AI-контекст: пошта, пам'ять чату, бюджет allctx, день тижня."""
import os, sys
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
sys.path.insert(0, ".")
from datetime import datetime, date
FAIL = []
def ok(c, m):
    print(("  OK  " if c else "  FAIL ") + m)
    if not c: FAIL.append(m)

import mailctx, allctx, truth, recall, context

# --- mailctx.render
now = datetime(2026, 12, 16, 21, 0)
data = {"unread": 3, "checked": now, "items": [
    {"sender": "Jana <j@x.com>", "subject": "Dotaz", "dt": datetime(2026, 11, 24, 10, 0), "starred": True},
    {"sender": "Bank", "subject": "Платіж", "dt": datetime(2026, 12, 16, 9, 5), "starred": False}]}
r = mailctx.render(data, now)
ok("21:00" in r and "24.11 10:00" in r, "дата/час перевірки і листа")
ok("⭐" in r and "22 дн." in r, "зірка і скільки днів висить")
ok("0 дн" not in r and "Платіж" in r, "свіжий лист без 'висить'")
ok("немає" in mailctx.render({"items": [], "checked": now}, now), "порожньо -> чесно")

# --- failed fetch
def boom(): raise RuntimeError("imap down")
mailctx._fetch = boom; mailctx._CACHE.update({"at": 0, "ok": False, "data": None})
b = mailctx.block()
ok("не вдалося" in b and "нічого не стверджуй" in b, "збій IMAP -> чесний текст")
ok("не вдалося" in context._get_recent_emails_context(), "context делегує в mailctx")
mailctx._fetch = lambda: data; mailctx._CACHE.update({"at": 0, "ok": False, "data": None})
c = context._get_recent_emails_context()
ok("Dotaz" in c and "недоступна" not in c, "context бачить листи (раніше було 'недоступна')")

# --- recall.block keeps newest
items = [{"t": "msg", "ts": "2026-12-%02dT10:00:00" % (1 + i // 8), "text": "повідомлення номер %d " % i + "текст " * 20} for i in range(100)]
recall.load = lambda: items
txt = recall.block(max_chars=1200)
ok(len(txt) <= 1300, "recall вкладається в бюджет (%d)" % len(txt))
ok("номер 99" in txt and "номер 60 " not in txt, "recall тримає НОВІ повідомлення")

# --- fit_rows
rows = ["A: " + "a" * 2500, "B: " + "b" * 2500, "C: " + "c" * 2500, "D: короткий", "E: " + "e" * 300]
out = allctx.fit_rows(rows, 4000)
tot = sum(len(x) for x in out) + 2 * (len(out) - 1)
ok(tot <= 4000, "fit_rows у бюджеті (%d)" % tot)
ok(out[3] == "D: короткий" and len(out[4]) >= 260, "хвостові джерела вціліли")
ok(all(len(o) >= min(len(r), allctx.MIN_ROW) - 1 for o, r in zip(out, rows)), "мінімум рядка")

# --- weekday
wi = truth._weekday_issues
t = date(2026, 11, 10)
ok(len(wi("зустріч у п'ятницю 21.11", t)) == 1, "п'ятниця 21.11 -> помилка")
ok(not wi("зустріч у суботу 21.11", t), "субота 21.11 OK")
ok(not wi("Сб 21.11 10:00", t), "Сб 21.11 OK")
ok(not wi("середнє 12.5 за тиждень", t), "середнє 12.5 не чіпаємо")
ok(not wi("в середу 18.11.2026", t), "середа 18.11.2026 OK")
ok(len(wi("21.11 (пт)", t)) == 1, "дата перед днем")

# --- calendar
import calendar_watch as CW
ok(hasattr(CW, "_WD"), "calendar_watch має _WD")

print("FAILED:" if FAIL else "ALL OK", FAIL)
sys.exit(1 if FAIL else 0)
