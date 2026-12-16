#!/usr/bin/env python3
"""Повторні нагадування: звички (90/180 хв, макс 2) і rereminder (одноразові, події)."""
import os, sys
from datetime import datetime, timedelta
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
FAILS = []
def ok(c, n):
    print(("  ok  " if c else "  FAIL ") + n)
    if not c: FAILS.append(n)

# ── 1. звички ────────────────────────────────────────────────────────────────
import habits as H
STATE = {}; SENT = {}; DB = {}; API = []
H._load_persist_state = lambda: STATE
H._save_persist_state = lambda d: None
H.load_sent = lambda: SENT
H.load_data = lambda: DB
H.api = lambda m, d=None: API.append((m, d))
H.today_key = lambda: "2026-12-16"
import quiet
quiet.blocked = lambda k="msg": False
import types
H.__dict__["_DIR"] = H.__dict__.get("_DIR", ".")

def at(hh, mm):
    H.now_local = lambda: datetime(2026, 12, 16, hh, mm)
    API.clear()
    H.check_persistent_reminders()
    return [d for m, d in API if m == "sendMessage" and "пропустив" in d["text"]]

print("1. звички")
SENT.update({"2026-12-16_vitamins": True, "2026-12-16_nuts": True, "2026-12-16_honey": True, "2026-12-16_run": True})
DB["2026-12-16"] = {"honey": True}
ok(at(10, 5) == [], "перший прохід тільки фіксує відлік")
ok(at(11, 0) == [], "через 55 хв — ще рано")
m = at(11, 40)
ok(len(m) == 1, "через 95 хв — одне групове повідомлення")
txt = m[0]["text"] if m else ""
ok("Горіхи" in txt and "Вітаміни" in txt and "Мед" not in txt, "тільки без відповіді (мед відмічено — немає)")
cds = [b["callback_data"] for r in (m[0]["reply_markup"]["inline_keyboard"] if m else []) for b in r]
ok("habit_yes_nuts" in cds and "habit_no_vitamins" in cds, "кнопки на кожну звичку")
ok(at(11, 55) == [], "одразу після — тиша")
ok(at(13, 0) == [], "через 80 хв після повтору 1 — ще рано")
ok(len(at(14, 50)) == 1, "друге повторення через 3 год")
ok(at(18, 0) == [] and at(20, 0) == [], "третього немає")
DB["2026-12-16"]["nuts"] = False
STATE.clear(); STATE.update({"persist_habit_2026-12-16_run_t0": 1, "persist_habit_2026-12-16_run_ts": 1})
m = at(19, 20)
ok(len(m) == 1 and "Біг" in m[0]["text"], "run: бачить через старий ts")
SENT.clear(); STATE.clear(); DB.clear()
SENT.update({"2026-12-16_invest": True})
at(20, 31)
ok(at(21, 10) == [], "після 21:00 не нагадує")
quiet.blocked = lambda k="msg": True
SENT.clear(); SENT["2026-12-16_tea"] = True; STATE.clear()
at(10, 0); ok(at(12, 0) == [], "режим тиші: мовчить")
ok(STATE.get("persist_habit_2026-12-16_tea_n", 0) == 0, "у тиші лічильник не росте")
quiet.blocked = lambda k="msg": False
ok(len(at(12, 5)) == 1, "після тиші — нагадує")
STATE["persist_habit_2026-12-15_run_n"] = 2
at(12, 10); ok("persist_habit_2026-12-15_run_n" not in STATE, "стан минулого дня чиститься")

# ── 2. rereminder ────────────────────────────────────────────────────────────
print("2. rereminder")
import rereminder as R, durable
MEM = {}
durable.load = lambda n, local_path=None: MEM.get(n, {})
durable.save = lambda n, d, local_path=None, keep=400: MEM.__setitem__(n, d) or True
R._CACHE["data"] = None
CLOCK = [datetime(2026, 12, 16, 9, 0)]
R.K.now = lambda: CLOCK[0]
CARDS = []
R.K.send_card = lambda t, kb=None, tag="x", chat_id=None: CARDS.append((t, kb)) or True
KB = [[{"text": "✅ Зробив", "callback_data": "reminder_yes_a"}, {"text": "❌ Не зробив", "callback_data": "reminder_no_a"}]]
def go(h, m):
    CLOCK[0] = datetime(2026, 12, 16, h, m); n = len(CARDS); R.tick(); return len(CARDS) - n

R.track("reminder", "a", "💊 Купити ліки", KB)
ok(go(9, 30) == 0, "через 30 хв — тиша")
ok(go(10, 31) == 1, "через 91 хв — повтор")
ok("Ти пропустив відмітити" in CARDS[-1][0] and "Купити ліки" in CARDS[-1][0] and CARDS[-1][1] == KB, "текст і ті самі кнопки")
ok(go(11, 0) == 0 and go(12, 0) == 0, "між повторами — тиша")
ok(go(13, 32) == 1 and "останнє" in CARDS[-1][0], "друге (останнє) через 3 год")
ok(go(18, 0) == 0 and "reminder:a" not in R._load()["items"], "третього немає, запис видалено")

R.track("reminder", "b", "Подзвонити", KB)
R.K.now = lambda: CLOCK[0]
CLOCK[0] = datetime(2026, 12, 16, 9, 0)
# track ставить last = реальний now() із підміненого годинника
R._load()["items"]["reminder:b"].update(t0=int(CLOCK[0].timestamp()), last=int(CLOCK[0].timestamp()))
R.close("reminder", "b")
ok(go(11, 0) == 0, "після відповіді — нічого")

R.track("reminder", "c", "Ніч", KB)
R._load()["items"]["reminder:c"].update(t0=int(datetime(2026,12,16,20,0).timestamp()), last=int(datetime(2026,12,16,20,0).timestamp()))
ok(go(22, 40) == 0, "після 22:30 не шле")
ok(go(3, 0) == 0, "вночі не шле")
quiet.blocked = lambda k="msg": True
CLOCK[0] = datetime(2026, 12, 16, 21, 45)
ok(go(21, 45) == 0, "режим тиші: мовчить")
quiet.blocked = lambda k="msg": False
ok(go(21, 50) == 1, "після тиші — шле")

# два одночасно: по одному з паузою ≥10 хв
R._load().pop("last_any", None)
R.track("evdone", "e1", "📅 Зустріч", KB); R.track("evdone", "e2", "📅 Лікар", KB)
for k in ("evdone:e1", "evdone:e2"):
    R._load()["items"][k].update(t0=int(datetime(2026,12,16,7,0).timestamp()), last=int(datetime(2026,12,16,7,0).timestamp()))
a = go(12, 0); b = go(12, 3); c = go(12, 11)
ok((a, b, c) == (1, 0, 1), "по одному, пауза 10 хв")
# застарілі
R.track("reminder", "old", "Старе", KB)
R._load()["items"]["reminder:old"].update(t0=int(datetime(2026,12,14,9,0).timestamp()), last=0)
go(12, 30); ok("reminder:old" not in R._load()["items"], "старше 24 год — забуто")

# ── 3. outbox не ковтає повтор ───────────────────────────────────────────────
print("3. outbox")
import outbox
body = "💊 <b>Купити ліки</b> у аптеці біля дому сьогодні ввечері, обов'язково не забути рецепт"
outbox._state["dirty"] = False
outbox._load = lambda: {"sent": [], "qs": [], "drops": [], "counts": {}, "stats": {}}
outbox._flush = lambda force=False: None
outbox._is_user_context = lambda: False
outbox._record = lambda t: None
rows = [{"ts": outbox._now().isoformat(timespec="seconds"), "fp": None}]
ok(outbox._dup_reason("x" * 5, []) == "", "sanity")
r1 = outbox.check_request("https://api.telegram.org/botx/sendMessage", None, {"chat_id": 1, "text": "⏰ <b>Ти пропустив відмітити:</b>\n\n" + body})
ok(r1 is False, "повтор не ковтається")

# ── 4. bot callback ──────────────────────────────────────────────────────────
print("4. callback")
import bot
CALLS = []
bot.api = lambda m, d=None: CALLS.append((m, d))
R.track("reminder", "z", "тест", KB)
bot.handle_reminder_callback({"data": "reminder_yes_z", "id": "1", "message": {"message_id": 1, "chat": {"id": 1}, "text": "тест"}})
ok("reminder:z" not in R._load()["items"], "reminder_yes закриває повтор")
R.track("evdone", "k_1", "Подія", KB)
bot.handle_event_done_callback({"data": "evdone_no_k_1", "id": "1", "message": {"message_id": 1, "chat": {"id": 1}, "text": "Подія\nx"}})
ok("evdone:k_1" not in R._load()["items"], "evdone закриває повтор")

# груповий habit-callback лишає решту кнопок
import habits as HB
store = {}
HB.load_data = lambda: store; HB.save_data = lambda d: None
CALLS.clear()
rows = [[{"text": "✅ Горіхи", "callback_data": "habit_yes_nuts"}, {"text": "❌ Ні", "callback_data": "habit_no_nuts"}],
        [{"text": "✅ Вітаміни", "callback_data": "habit_yes_vitamins"}, {"text": "❌ Ні", "callback_data": "habit_no_vitamins"}]]
bot.handle_habit_callback({"data": "habit_yes_nuts", "id": "1", "message": {"message_id": 7, "chat": {"id": 1}, "text": "Ти пропустив", "reply_markup": {"inline_keyboard": rows}}})
ed = [d for m, d in CALLS if m == "editMessageText"]
ok(ed and len(ed[0]["reply_markup"]["inline_keyboard"]) == 1 and ed[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "habit_yes_vitamins", "після відповіді лишається кнопка вітамінів")
CALLS.clear()
bot.handle_habit_callback({"data": "habit_no_vitamins", "id": "1", "message": {"message_id": 7, "chat": {"id": 1}, "text": "x", "reply_markup": {"inline_keyboard": rows[1:]}}})
ed = [d for m, d in CALLS if m == "editMessageText"]
ok(ed and ed[0]["reply_markup"]["inline_keyboard"] == [], "остання — кнопки зникають")

print("\nFAILS:", len(FAILS)); [print(" -", f) for f in FAILS]
sys.exit(1 if FAILS else 0)
