"""Пропозиції з кнопками: те саме іншими словами / після відповіді — не повторювати."""
import os
os.environ.setdefault("TELEGRAM_TOKEN", "x")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
import proactive_actions as pa

FAILS = []
def check(n, c):
    print(("OK  " if c else "FAIL"), n)
    if not c:
        FAILS.append(n)

MEM = {}
class FakeStorage:
    @staticmethod
    def load(f, default=None):
        return MEM.get(f, default)
    @staticmethod
    def save(f, d):
        MEM[f] = d
    @staticmethod
    def update_key(f, k, v, default=None):
        MEM.setdefault(f, {})[k] = v
    @staticmethod
    def remove_key(f, k):
        MEM.get(f, {}).pop(k, None)
pa._st = lambda: FakeStorage
sent = []
pa._send_card = lambda text, kb: (sent.append(text) or True)

d = pa._now().strftime("%Y-%m-%d")
def offer(kind, title, date=d, uid=""):
    return pa.offer({"kind": kind, "title": title, "date": date, "time": "",
                     "message": "m", "email_uid": uid})

check("перша пропозиція йде", offer("reminder", "Заплатити за страхування KOOPERATIVA") is True)
check("те саме іншими словами — ні", offer("reminder", "Оплатити страхування KOOPERATIVA") is False)
check("і ще інакше — ні", offer("reminder", "Сплата страхування Kooperativa") is False)
check("інша дата — це інша подія", offer("reminder", "Сплата страхування KOOPERATIVA", date="2027-01-20") is True)
check("інша тема йде", offer("reminder", "Продовжити паспорт") is True)

# відповів кнопкою -> 30 днів, навіть якщо запис «пропонував» старий
MEM["proactive_actions_sent.json"] = {}
pid_title = "Подати декларацію PIT"
offer("reminder", pid_title)
pa._mark_answered({"kind": "reminder", "title": pid_title, "date": d})
# старіємо «пропонував», лишаємо «відповів»
for k in list(MEM["proactive_actions_sent.json"]):
    if not k.startswith("ans_"):
        MEM["proactive_actions_sent.json"][k] = "2020-01-01T00:00:00"
check("після відповіді кнопкою не повторює", offer("reminder", "Декларація PIT подати") is False)

# лист: той самий uid не пропонується знову іншими словами
MEM["proactive_actions_sent.json"] = {}
check("лист: перша картка", offer("reply", "Відповісти на лист про результати аналізів", date="", uid="123") is True)
check("лист: той самий uid — ні", offer("reply", "Перевірити результати крові", date="", uid="123") is False)
check("лист: інший uid — так", offer("reply", "Лист від Minebea Benefity", date="", uid="456") is True)

# skip теж запам'ятовується
MEM["proactive_actions_sent.json"] = {}
MEM["proactive_actions_store.json"] = {"p1": {"kind": "note", "title": "Купити горіхи і мед", "date": ""}}
pa.do_skip("p1")
check("після «Не треба» не повторює", offer("note", "Горіхи та мед купити", date="") is False)

print("FAILS:", FAILS)
raise SystemExit(1 if FAILS else 0)
