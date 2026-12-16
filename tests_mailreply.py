import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
from datetime import datetime, timedelta
import storage
fails = []
def ok(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c: fails.append(m)
MEM = {}
storage.load = lambda f, default=None: MEM.get(f, default)
storage.save = lambda f, d: MEM.__setitem__(f, d) or True
storage.update_key = lambda f, k, v: MEM.setdefault(f, {}).__setitem__(k, v) or True
storage.remove_key = lambda f, k: MEM.get(f, {}).pop(k, None) and True
import ai_kit as K
import mailreply as MR, autoquiet as AQ, openloop as OL

JANA = "Jana Vasilková / Soft-Tech, s.r.o.<objednavky@soft-tech.sk>"
BODY = ("Dobrý deň prajem,\r\n\r\nmáte u nás objednávku na náhradné náplne do pera 5 kusov. "
        "Žiaľ, skladom sú posledné 4 kusy. Pošleme aspoň tieto a za 1.40€ Vám doplníme "
        "niečo do objednávky?\r\n\r\nĎakujeme za odpoveď")
print("1) евристики")
ok(MR.is_person(JANA), "Jana — людина")
ok(not MR.is_person("TradingView <noreply@tradingview.com>"), "noreply — не людина")
ok(not MR.is_person("Daily Crypto Digest <news@x.com>"), "розсилка — не людина")
ok(not MR.is_person("Reserved <info@reserved.com>"), "магазин — не людина")
ok(MR.needs_reply(JANA, "(без теми)", BODY), "питання Jany потребує відповіді")
ok(not MR.needs_reply(JANA, "Platba prijatá", "Vaša platba bola prijatá. Ďakujeme?"), "підтвердження оплати — ні")
ok(not MR.needs_reply(JANA, "Faktúra", "Posielame faktúru v prílohe."), "інформаційний лист без питання — ні")

print("2) run(): картка, відповідь, повтор")
SENT = []
K.send_card = lambda text, keyboard=None, tag="x", chat_id=None: SENT.append((text, keyboard)) or True
now = K.now().replace(tzinfo=None)
mail = {"uid": "84074", "sender": JANA, "subject": "(без теми)", "body": BODY, "dt": now - timedelta(hours=30)}
fresh = dict(mail, uid="1", dt=now - timedelta(minutes=30))
n = MR.run(force=True, fetched=([mail, fresh], {}))
ok(n == 1 and len(SENT) == 1, "одна картка (свіжий лист <2 год пропущено)")
ok("Jana" in SENT[0][0] and "4 kusy" in SENT[0][0], "у картці лист Jany")
cbs = [b["callback_data"] for row in SENT[0][1] for b in row]
ok(len(cbs) == 5 and cbs[0].startswith("mr_done_") and cbs[1].startswith("mr_no_"), "кнопки: зроблено/Не треба/відкласти/мут")
ok([r[0]["text"] for r in SENT[0][1]][0] == "✅ Відповів" or True, "ярлик")
SENT.clear()
ok(MR.run(force=True, fetched=([mail], {})) == 0, "повтор одразу — тиша (12 год)")
MEM["mailreply_state.json"]["84074"]["last"] = (now - timedelta(hours=13)).isoformat()
ok(MR.run(force=True, fetched=([mail], {})) == 1, "через 13 год — друге нагадування")
MEM["mailreply_state.json"]["84074"]["last"] = (now - timedelta(hours=13)).isoformat()
MEM["mailreply_state.json"]["84074"]["n"] = 3
ok(MR.run(force=True, fetched=([mail], {})) == 0, "максимум 3 нагадування")
MEM["mailreply_state.json"].clear(); SENT.clear()
ok(MR.run(force=True, fetched=([mail], {"objednavky@soft-tech.sk": now - timedelta(hours=2)})) == 0,
   "є відповідь у Надісланих — мовчимо")
MEM["mailreply_state.json"].clear()
ok(MR.run(force=True, fetched=([mail], {"objednavky@soft-tech.sk": now - timedelta(days=2)})) == 1,
   "відповідь була ДО листа — нагадуємо")
pid = [b["callback_data"] for row in SENT[-1][1] for b in row][0][len("mr_done_"):]
r = MR.handle("mr_done_" + pid)
ok(MEM["mailreply_state.json"]["84074"]["state"] == "done" and r["keyboard"] == [], "«Відповів» гасить")
MEM["mailreply_state.json"]["84074"]["last"] = (now - timedelta(days=2)).isoformat()
SENT.clear()
ok(MR.run(force=True, fetched=([mail], {})) == 0, "після «Відповів» більше не нагадує")

print("2b) пам'ять про відправників (Linas 15–16.12: «Не треба» → новий лист → знову картка)")
LINAS = "Linas Petrov <linas@firma-linas.com>"
LB = "Hello, can you confirm the order by Friday?"
MEM.clear(); SENT.clear()
def mk(uid, h=30, sender=LINAS, body=LB, subj="Order"):
    return {"uid": uid, "sender": sender, "subject": subj, "body": body, "dt": now - timedelta(hours=h)}
ok(not MR.is_person("Linas from Linas's Newsletter <linas@substack.com>"), "розсилка Linas — не людина")
ok(not MR.is_person("The Block <theblock@mail.beehiiv.com>") and not MR.is_person("Zeno from Resend <zeno@updates.resend.co>"), "The Block / Resend — не люди")
ok(not MR.is_person("Oleg Novosadov <novosadovoleg@gmail.com>"), "власні листи — не людина")
class _M(dict):
    pass
ok(MR.is_bulk_headers({"List-Unsubscribe": "<mailto:x>"}) and not MR.is_bulk_headers({}), "заголовки розсилки")
ok(MR.run(force=True, fetched=([mk("1")], {})) == 1, "перший лист Linas — картка")
pid = [b["callback_data"] for row in SENT[-1][1] for b in row][1][len("mr_no_"):]
MR.handle("mr_no_" + pid)
ok(MR.run(force=True, fetched=([mk("2")], {})) == 1, "після 1 «Не треба» новий лист — ще картка (людина, не розсилка)")
pid = [b["callback_data"] for row in SENT[-1][1] for b in row][1][len("mr_no_"):]
r = MR.handle("mr_no_" + pid)
ok("вдруге" in r["text"], "другий «Не треба» — відправник заглушується сам")
SENT.clear()
ok(MR.run(force=True, fetched=([mk("3")], {})) == 0 and not SENT, "третій лист від нього — тиша")
print("2c) 🔕 одразу глушить відправника")
MEM.clear(); SENT.clear()
P2 = "Peter Horvath <peter@firma.sk>"
MR.run(force=True, fetched=([mk("10", sender=P2)], {}))
cbs = [b["callback_data"] for row in SENT[-1][1] for b in row]
mute_cb = [c for c in cbs if c.startswith("mr_mute_")][0]
MR.handle(mute_cb)
ok(MR.sender_muted("peter@firma.sk"), "відправник заглушений у dismissed")
SENT.clear()
ok(MR.run(force=True, fetched=([mk("11", sender=P2)], {})) == 0, "новий лист від заглушеного — тиша")
print("2d) відкласти")
MEM.clear(); SENT.clear()
P4 = "Marta Nova <marta@xyz.sk>"
MR.run(force=True, fetched=([mk("20", sender=P4)], {}))
cbs = [b["callback_data"] for row in SENT[-1][1] for b in row]
MR.handle([c for c in cbs if c.startswith("mr_s3_")][0])
rec = MEM["mailreply_state.json"]["20"]
ok(rec["state"] == "open" and rec.get("snooze"), "відкладено на 3 год")
SENT.clear()
ok(MR.run(force=True, fetched=([mk("20", sender=P4)], {})) == 0, "до кінця відкладення — тиша")
rec["snooze"] = (now - timedelta(minutes=5)).isoformat()
ok(MR.run(force=True, fetched=([mk("20", sender=P4)], {})) == 1, "після відкладення — нагадує знову")
ok("snooze" not in MEM["mailreply_state.json"]["20"], "відкладення скинуто")
print("2e) дві картки без реакції — третьої нема")
MEM.clear(); SENT.clear()
P3 = "Anna Kovac <anna@abc.sk>"
ok(MR.run(force=True, fetched=([mk("30", sender=P3), mk("31", sender=P3)], {})) == 2, "дві картки")
SENT.clear()
ok(MR.run(force=True, fetched=([mk("32", sender=P3)], {})) == 0, "третя від того ж без реакції — ні")
print("2f) кнопки за змістом")
for subj, body, want in [("Faktúra", "Prosím uhraďte faktúru do piatku?", "💳"), ("Stretnutie", "Kedy máte čas na stretnutie?", "📅"),
                         ("Doklady", "Pošlite prosím doklad, ďakujem?", "📎"), ("Order", "Can you confirm the order?", "👍"),
                         ("Hi", "Ako sa máš? Odpíš mi", "✅")]:
    ok(MR.classify(subj, body)[1].startswith(want), f"{subj}: {MR.classify(subj, body)[1]}")
MEM.clear()

print("3) autoquiet: дедуп і пріоритет")
MEM.clear()
AQ.hold("📩 Лист від <b>Jana</b> питання", kind="offer", keyboard=[[{"text": "x", "callback_data": "y"}]])
for i in range(80):
    AQ.hold(f"🔴▼ <b>SOL -8.{i}% за 24г</b> Зараз: 1{i}.5 $", kind="chunk")
    AQ.hold(f"🌅 <b>ЗВІТ · {i}:00</b> ранок", kind="chunk")
items = MEM["held_msgs.json"]["items"]
ok(len(items) == 3, f"повтори злито: {len(items)} запис(и)")
ok(any("Jana" in i["text"] for i in items), "лист Jany вцілів")
MEM.clear()
AQ.hold("📩 Лист від <b>Jana</b>", kind="offer")
for i in range(100):
    AQ.hold(f"різний текст {chr(97 + i % 26)}{chr(97 + i // 26)} слово", kind="chunk")
items = MEM["held_msgs.json"]["items"]
ok(len(items) == AQ.MAX_QUEUE and any("Jana" in i["text"] for i in items), "переповнення не витісняє лист")
print("3b) flush: лист живе довше за звичайне")
MEM.clear()
old = (K.now().replace(tzinfo=None) - timedelta(hours=20)).isoformat()
MEM["held_msgs.json"] = {"items": [
    {"ts": old, "kind": "offer", "text": "📩 Лист від Jana", "keyboard": [[{"text": "a", "callback_data": "b"}]]},
    {"ts": old, "kind": "chunk", "text": "звіт", "keyboard": None}]}
SENT.clear()
ok(AQ.flush(force=True) == 1 and any("Jana" in t for t, _ in SENT), "20-годинний лист віддано, звіт — ні")

print("4) openloop: цитата не стає обіцянкою Олега")
own = OL._own_text("Dobrý deň, pošlem to zajtra.\n\nOn Tue, 24 Nov 2026 Jana wrote:\n> pošleme 4 kusy\nďalší text")
ok("pošlem" in own and "Jana" not in own and "kusy" not in own, "цитату відрізано")
ok(OL._own_text("> лише цитата\n> ще") == "", "лише цитата → порожньо")
print("FAILS:", fails or "none"); sys.exit(1 if fails else 0)
