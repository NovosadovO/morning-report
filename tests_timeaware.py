"""Бот розуміється в часі: знає «зараз», на що Олег уже відповів (питання+відповідь),
не будить старими картками, не питає про закриту подію."""
import os, sys, copy, json
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from datetime import datetime, timedelta
import ai_kit as K

FAILS = []
def ok(c, n):
    print(("  ok  " if c else "  FAIL ") + n)
    if not c: FAILS.append(n)

MEM = {}
K.load = lambda f, default=None: copy.deepcopy(MEM.get(f, default))
K.save = lambda f, d: MEM.__setitem__(f, copy.deepcopy(d))
def _uk(f, k, v): MEM.setdefault(f, {})[k] = copy.deepcopy(v); return True
K.update_key = _uk
K.remove_key = lambda f, k: MEM.get(f, {}).pop(k, None)
K.rate_ok = lambda *a, **k: True
K.rate_mark = lambda *a, **k: None
sent_cards = []
K.send_card = lambda text, kb=None, tag="": (sent_cards.append(text) or True)
K.log = lambda *a, **k: None

today = K.today_str()
nowl = K.now().replace(tzinfo=None)

# ── 1. recall: питання + відповідь + «зараз»
print("1. recall")
import recall as R
R.K.load = K.load; R.K.save = K.save
R.log_button("evdone_yes_x", "✅ Виконано", ctx="📅 Пробіжка 10 км\nПланувалась до 19:00 — виконано?",
             asked=(nowl - timedelta(hours=1)).isoformat())
blk = R.answered_block()
ok("ЗАРАЗ" in blk, "є ‘ЗАРАЗ’")
ok("Пробіжка 10 км" in blk and "Виконано" in blk, "питання і відповідь разом")
ok("не питай" in blk.lower(), "правило не питати знову")
ok(R.log_button("x", "лише мітка") is None, "старий виклик без ctx працює")

# ── 2. aigate інжектить
print("2. aigate")
import aigate
body = json.dumps({"contents": [{"parts": [{"text": "Напиши коротке повідомлення про день"}]}]}).encode()
aigate_out = json.loads(aigate.prepare(body).decode())["contents"][0]["parts"][0]["text"]
ok("ЧАС І ВІДПОВІДІ ОЛЕГА" in aigate_out and "Пробіжка 10 км" in aigate_out, "промпт має час і відповіді")
ok(aigate.prepare(aigate.prepare(body)) == aigate.prepare(body), "подвійного інжекту немає")

# ── 3. people_memory
print("3. people_memory")
import people_memory as pm
def card(**kw):
    c = {"name": "P", "relation": "робота", "ping_in_days": 0, "my_promises": [],
         "open_question": "q", "next_step": "", "last_in": today, "last_out": "", "updated": today}
    c.update(kw); return c
d_old = (nowl - timedelta(days=129)).strftime("%Y-%m-%d")
d_upd_old = (nowl - timedelta(days=100)).strftime("%Y-%m-%d")
MEM["people.json"] = {
    "fresh@x.sk": card(),
    "stale@x.sk": card(updated=d_upd_old, last_in=d_old),
    "silent@x.sk": card(last_in=d_old),
}
em = [e for _, e, _ in pm.needs_attention()]
ok(em == ["fresh@x.sk"], "стару/мовчазну картку не піднімає: " + str(em))
pm._store = type("S", (), {"put": lambda s, p: "1", "get": lambda s, i: {"email": "fresh@x.sk", "name": "P"}, "drop": lambda s, i: None})()
ok(pm.offer(force=True) is True, "свіжа картка йде")
ok(pm.needs_attention() == [] or "fresh@x.sk" not in [e for _, e, _ in pm.needs_attention()], "кулдаун: вдруге не пропонує")
MEM["people.json"]["fresh@x.sk"]["last_in"] = (nowl + timedelta(days=0)).strftime("%Y-%m-%d")
MEM["people_offered.json"]["fresh@x.sk"]["last_in"] = "2000-01-01"
MEM["people.json"]["fresh@x.sk"]["pinged_at"] = ""
ok("fresh@x.sk" in [e for _, e, _ in pm.needs_attention()], "новий лист від людини — знову можна")
MEM["people.json"]["fresh@x.sk"]["last_out"] = "2026-08-18"
pm._mark_pinged("fresh@x.sk")
ok(MEM["people.json"]["fresh@x.sk"]["last_out"] == "2026-08-18", "skip/remind не псує last_out")
pm._mark_pinged("fresh@x.sk", sent=True)
ok(MEM["people.json"]["fresh@x.sk"]["last_out"] == today, "реально надіслано — last_out оновлено")
sent_cards.clear()
MEM["people.json"] = {"a@x.sk": card(next_step="відповіді немає вже 18 днів", last_in=today)}
MEM.pop("people_offered.json", None)
pm.offer(force=True)
ok(sent_cards and "18 днів" not in sent_cards[0], "заморожене «вже 18 днів» не показуємо")

# ── 4. evstate + calendar_watch
print("4. evstate / calendar_watch")
import evstate, calendar_watch as cw
start = nowl.replace(hour=18, minute=0, second=0, microsecond=0)
ev = {"id": "e1", "title": "🏃 Пробіжка 10 км", "start": start, "end": start + timedelta(hours=1)}
import running
running.get_runs = lambda days=3: []
ok(cw._quiet_for(ev, "t30") is False, "без статусу — нагадуємо")
running.get_runs = lambda days=3: [{"date": start + timedelta(minutes=3), "dist_km": 10}]
ok(cw._quiet_for(ev, "after") is True, "Garmin записав біг — ‘after’ не питаємо")
ok(evstate.status("Пробіжка 10 км", start) == "done", "статус done записано")
ok(cw._quiet_for(ev, "t2h") is True, "після done пре-нагадування тихі")
running.get_runs = lambda days=3: []
ev2 = {"id": "e2", "title": "Зустріч з Яною", "start": start, "end": start + timedelta(hours=1)}
ok(cw._quiet_for(ev2, "after") is False, "звичайна подія — питаємо")
evstate.mark_asked("Зустріч з Яною", "monitor", start)
ok(cw._quiet_for(ev2, "after") is True, "monitor уже питав — calendar_watch не дублює")
ev3 = {"id": "e3", "title": "Лікар", "start": start, "end": start + timedelta(hours=1)}
evstate.mark("Лікар", "remembered", "calendar_watch", start)
ok(cw._quiet_for(ev3, "t30") is True, "щойно «Пам'ятаю» — t30 зайве")
ok(cw._quiet_for(ev3, "after") is False, "але ‘after’ ще актуальне")
evstate.mark("Лікар", "missed", "evdone", start)
ok(cw._quiet_for(ev3, "after") is True, "закрито — мовчимо")
evstate.mark("Лікар", "remembered", "x", start)
ok(evstate.status("Лікар", start) == "missed", "слабший статус не затирає закритий")
# _ack
cw._store = type("S", (), {"get": lambda s, i: {"evid": "e9", "title": "Йога ✅", "stage": "after", "start": start.isoformat()}})()
cw.do_miss("p")
ok(evstate.status("Йога", start) == "missed", "кнопка ‘не було’ → evstate")

# ── 5. proactive_actions
print("5. proactive_actions")
import proactive_actions as pa
pa._st = lambda: type("F", (), {"load": staticmethod(lambda f, default=None: MEM.get(f, default)),
                                "save": staticmethod(lambda f, d: MEM.__setitem__(f, d)),
                                "update_key": staticmethod(_uk),
                                "remove_key": staticmethod(lambda f, k: None)})
pa._send_card = lambda text, kb: (sent_cards.append(text) or True)
import context
context.get_calendar_events = lambda days=2: {"today": [("18:00", "🏃 Пробіжка 10 км", {})], "tomorrow": []}
d = pa._now().strftime("%Y-%m-%d")
ok(pa.offer({"kind": "reminder", "title": "Нагадування: Пробіжка 10 км", "date": d, "time": "",
             "message": "m"}) is False, "вже є в календарі — не пропонує")
ok(pa.offer({"kind": "reminder", "title": "Купити подарунок Яні", "date": d, "time": "",
             "message": "m"}) is True, "інше — пропонує")
evstate.mark("Сплатити рахунок", "done", "x", d)
ok(pa.offer({"kind": "reminder", "title": "Сплатити рахунок", "date": d, "time": "", "message": "m"}) is False,
   "закрита evstate — не пропонує")

print("FAILS:", len(FAILS))
print("OK", flush=True)
os._exit(1 if FAILS else 0)
