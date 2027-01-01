"""tests_htopic — книга тем здоров'я (без мережі)."""
import os, sys
os.environ.setdefault("TELEGRAM_TOKEN", "x")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
from datetime import datetime, timedelta
import htopic as H

F = []
def ok(c, m):
    if not c:
        F.append(m)
        print("FAIL:", m)

D = datetime(2026, 12, 31, 9, 5)
def at(h, m=0, day=0):
    return D.replace(hour=h, minute=m) + timedelta(days=day)

T_BB = "⌚ Garmin · що нового\nBody Battery 29→94, пульс у нормі"
T_HRV = "✨ HRV 62.0 мс — тіло відновилось, можна навантаження"
T_HRV2 = "🤔 На перший погляд, показник HRV 62.0 (за 30.12) трохи вищий за норму"
T_SLEEP_W = "😴 Гарний сон 9.3 год, глибокий 1 год 40 хв. Вага 84.2 кг без змін"
T_W = "🏋️ Твоя вага сьогодні 84.2 кг — стабільно"
T_SLEEP2 = "⌚ Garmin · що нового\nСон 9 год 16 хв, оцінка 86"
T_SLEEP3 = "😴 Середня тривалість сну за 14 днів 8.5 год"
T_STEPS_W = "🚶 Кроки відстають 2204/8000. Твоя вага сьогодні 84.2 кг"

# --- classify
c = H.classify
ok(c(T_BB) == {"battery"}, "bb: %s" % c(T_BB))
ok(c(T_HRV) == {"hrv"}, "hrv: %s" % c(T_HRV))
ok(c(T_HRV2) == {"hrv"}, "hrv2: %s" % c(T_HRV2))
ok(c(T_SLEEP_W) == {"sleep", "weight"}, "sleep+w: %s" % c(T_SLEEP_W))
ok(c(T_W) == {"weight"}, "w: %s" % c(T_W))
ok("sleep" in c(T_SLEEP2), "sleep2: %s" % c(T_SLEEP2))
ok("sleep" in c(T_SLEEP3), "sleep3: %s" % c(T_SLEEP3))
ok(c(T_STEPS_W) == {"steps", "weight"}, "steps+w: %s" % c(T_STEPS_W))
ok(c("Сьогодні хороший день, тримай темп і не забувай пити воду вдосталь") == set(), "no digits -> empty")
ok(c("🔮 Транзит Марс квадрат натальний Сатурн, орб 1.2° — день складний для сну 7 год") == set(), "astro empty")
ok(c("ок") == set(), "short empty")
ok(c("Біг: 10.2 км за 55 хв, темп 5:23") == {"run"}, "run")
ok(c("Поточний курс BTC 97000, Ethereum 3400, зміна за 24 год 2.1%") == set(), "crypto no health")
ok(c("📅 Завтра зустріч о 10:00, потім сон о 23:00 і ще справи по проєкту") <= {"sleep"}, "calendar ok-ish")
ok(c("Випито 750 мл води, ще 1250 мл до цілі") == {"water"}, "water: %s" % c("Випито 750 мл води, ще 1250 мл до цілі"))

# --- replay 31.12
led = {}
seq = [
    (at(8, 30), T_BB, True),
    (at(9, 5), T_HRV, True),
    (at(9, 40), T_HRV2, False),
    (at(10, 9), T_W, True),      # вага перша
    (at(10, 40), T_SLEEP_W, True),  # сон новий, вага стара -> проходить
    (at(11, 37), T_SLEEP2, False),
    (at(11, 50), T_W, False),
    (at(13, 8), T_SLEEP3, False),
    (at(14, 3), T_STEPS_W, True),   # кроки нові
]
for now, txt, exp in seq:
    r = H.gate_reason(txt, led, now)
    ok((r == "") == exp, "%s expected pass=%s got %r" % (now.strftime("%H:%M"), exp, r))
    if r == "":
        H.record(txt, led, now)
ok(set(led) == {"battery", "hrv", "weight", "sleep", "steps"}, "ledger %s" % sorted(led))

# --- наступна доба
ok(H.gate_reason(T_HRV, led, at(9, 0, 1)) == "", "next day HRV passes")
ok(H.gate_reason(T_SLEEP2, led, at(9, 0, 1)) == "", "next day sleep passes")

# --- внутрішньодобові паузи
ok(H.gate_reason("🚶 Кроки 5000/8000 — ще трохи пройтись вечором", led, at(15, 0)) != "", "steps within 5h gated")
ok(H.gate_reason("🚶 Кроки 6500/8000 — ще трохи пройтись вечором", led, at(19, 30)) == "", "steps after 5h pass")
ok(H.gate_reason(T_BB, led, at(11, 0)) == "", "battery after 2h30 ... 8:30+4h=12:30")  if False else None
ok(H.gate_reason(T_BB, led, at(11, 0)) != "", "battery within 4h gated")
ok(H.gate_reason(T_BB, led, at(12, 40)) == "", "battery after 4h pass")

# --- тривоги / комплексні звіти
alert = "🔴 HRV 22.0 — різке падіння, пульс спокою 70"
ok(H.gate_reason(alert, led, at(15)) == "", "alert bypass")
multi = "📊 Огляд: сон 7.5 год, HRV 50, пульс спокою 55, кроки 9000, вага 84.0 кг"
ok(len(H.classify(multi)) >= 4, "multi classified")
ok(H.gate_reason(multi, led, at(15)) == "", "multi not gated")
led2 = {}
ok(H.record(multi, led2, at(15)) is False and led2 == {}, "multi not recorded")
dash = "📈 Дашборд здоров'я: сон 7 год, вага 84 кг"
ok(H.gate_reason(dash, led, at(15)) == "", "dashboard not gated")
ok(H.record(dash, {}, at(15)) is False, "dashboard not recorded")

# --- побіжна згадка не продовжує паузу
led3 = {"steps": at(9).isoformat()}
H.record("🚶 Кроки 9000, ціль майже є. Вага 84 кг без змін", led3, at(13))
ok(led3["steps"] == at(9).isoformat() and "weight" in led3, "passing mention keeps original stamp")

# --- directive_block
blk = H.directive_block(led, at(15))
ok("Уже було" in blk and "вага" in blk and "Ще НЕ покрито" in blk and "HRV" in blk.split("Ще НЕ покрито")[0], "directive block done")
ok("пульс спокою" in blk.split("Ще НЕ покрито")[1], "directive block todo")
blk0 = H.directive_block({}, at(15))
ok("Уже було" not in blk0 and "Ще НЕ покрито" in blk0, "directive empty ledger")

# --- інтеграція з outbox
import outbox as O
MEM = {}
class _S:
    @staticmethod
    def load(name, default=None):
        return MEM.get(name, default)
    @staticmethod
    def save(name, data, *a, **k):
        MEM[name] = data
        return True
try:
    d = {"sent": [], "qs": [], "drops": [], "stats": {}, "ht": {}}
    r0 = O._health_topic_reason(T_HRV, d)
    ok(r0 == "", "outbox: first passes (%r)" % r0)
    O._record(T_HRV, d) if False else None
    H.record(T_HRV, d["ht"])
    r1 = O._health_topic_reason(T_HRV2, d)
    ok(r1 != "", "outbox: repeat hrv gated")
    ok(O._health_topic_reason("🔴 HRV 20.0 — критично низький", d) == "", "outbox: alert passes")
except Exception as e:
    ok(False, "outbox integration exception: %r" % e)

# сирий JSON / код
import re
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "outbox.py"), encoding="utf-8").read()
ok("сирий JSON" in src, "outbox has raw JSON drop")
try:
    rx = re.compile(r'^\s*(```|\{\s*"[a-z_]+"\s*:)')
    ok(rx.match('```json\n{"a":1}\n```') and rx.match('{"text": "x"}') and not rx.match("Привіт, HRV 50"), "json regex")
except Exception as e:
    ok(False, str(e))

print("FAILS:", len(F))
print("OK" if not F else "BAD", flush=True)
os._exit(1 if F else 0)
