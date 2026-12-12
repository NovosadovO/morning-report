#!/usr/bin/env python3
"""tests_healthextra.py — тиждень, індекс відновлення, кореляції, порівняння, глибокий AI (на моках)."""
import os
import random
import sys
from datetime import date, timedelta

os.environ.setdefault("TELEGRAM_TOKEN", "x")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import healthextra as X  # noqa: E402
import healthreport as H  # noqa: E402
import ai_kit as K  # noqa: E402

FAILS = []


def check(name, cond, info=""):
    print(("ok  " if cond else "FAIL"), name, ("" if cond else info))
    if not cond:
        FAILS.append(name)


TODAY = date(2026, 12, 9)
random.seed(7)


def synth(days=100, link=True):
    h = {}
    for i in range(days):
        d = TODAY - timedelta(days=days - 1 - i)
        sl = 6.0 + (i * 7 % 5) * 0.6
        hrv = (40 + (sl - 6) * 5 + random.uniform(-1.5, 1.5)) if link else 50 + random.uniform(-6, 6)
        h[d.strftime("%Y-%m-%d")] = {"sleep_hours": sl, "hrv": hrv, "hr_avg": 48 + random.uniform(-2, 2),
                                    "stress": 28 + random.uniform(-4, 4), "body_battery": 40 + random.uniform(-8, 8),
                                    "steps": 12000 + random.uniform(-2000, 2000),
                                    "weight_kg": 85.0 - 0.02 * i,
                                    "saved_at": (d + timedelta(days=1)).strftime("%Y-%m-%d") + " 03:00"}
    return h


def ser(health, field, start, end, today):
    return H._series(health, field, start, end, today)


# 1. формула сну
check("sleep 8h=100", X._sleep_score(8.0) == 100)
check("sleep 3.5h=50", abs(X._sleep_score(3.5) - 50) < 1e-9)
check("sleep 11h<100", X._sleep_score(11.0) == 80)

# 2. індекс відновлення: рахується за формулою
h = synth()
day = TODAY - timedelta(days=3)
r = X.recovery_day(h, day, ser, TODAY)
check("recovery є", r is not None and 0 <= r["score"] <= 100, r)
if r:
    wsum = sum(X.WEIGHTS[f] for f in r["parts"])
    exp = sum(X.WEIGHTS[f] * v for f, v in r["parts"].items()) / wsum
    check("recovery = зважена сума", abs(exp - r["score"]) <= 0.51, (exp, r))
    check("recovery містить 5 компонентів", r["n"] == 5, r)
few = {k: {"steps": 9000} for k in list(h)[-40:]}
check("recovery без сну/HRV = None", X.recovery_day(few, TODAY - timedelta(days=1), ser, TODAY) is None)
only_sl = {k: {"sleep_hours": 7.5, "saved_at": k + " 23:00"} for k in list(h)[-40:]}
check("recovery з 1 компонентом = None", X.recovery_day(only_sl, TODAY - timedelta(days=1), ser, TODAY) is None)
# сьогоднішній незавершений день: стрес/BB не враховуємо
rt = X.recovery_day(h, TODAY, ser, TODAY)
check("сьогодні без стресу/BB", rt is None or ("stress" not in rt["parts"] and "body_battery" not in rt["parts"]), rt)
# хороший HRV дає вищий бал, ніж поганий
g, b = synth(), synth()
g[TODAY.strftime("%Y-%m-%d")] = dict(g[TODAY.strftime("%Y-%m-%d")], hrv=80)
b[TODAY.strftime("%Y-%m-%d")] = dict(b[TODAY.strftime("%Y-%m-%d")], hrv=20)
check("HRV вище → індекс вищий", X.recovery_day(g, TODAY, ser, TODAY)["score"] > X.recovery_day(b, TODAY, ser, TODAY)["score"])

# 3. кореляції
c = X.correlations(h, TODAY - timedelta(days=89), TODAY, ser, TODAY)
check("кореляція сон→HRV знайдена", any(x["fx"] == "sleep_hours" and x["fy"] == "hrv" and x["r"] > 0.6 for x in c), c)
hn = synth(link=False)
cn = X.correlations(hn, TODAY - timedelta(days=89), TODAY, ser, TODAY)
check("шум не дає сильного звʼязку сон→HRV", not any(x["fx"] == "sleep_hours" and x["fy"] == "hrv" for x in cn), cn)
check("significant: мало точок = ні", not X.significant(0.9, 8))
check("significant: ідеальна r=1 відкидається", not X.significant(1.0, 50))
check("pearson лінійна ≈1", abs(X.pearson(list(range(10)), [2 * i + 1 for i in range(10)]) - 1) < 1e-9)

# 4. день тижня
hw = {}
for i in range(84):
    d = TODAY - timedelta(days=83 - i)
    hw[d.strftime("%Y-%m-%d")] = {"sleep_hours": 5.0 if d.weekday() == 0 else 8.0, "saved_at": (d + timedelta(days=1)).strftime("%Y-%m-%d") + " 03:00"}
wd = X.weekday(hw, "sleep_hours", TODAY - timedelta(days=83), TODAY, ser, TODAY)
check("weekday: найгірший — пн", wd and wd["lo"] == 0, wd)
check("weekday: рівний сон — нічого", X.weekday({k: dict(v, sleep_hours=7.5) for k, v in hw.items()}, "sleep_hours",
                                                 TODAY - timedelta(days=83), TODAY, ser, TODAY) is None)
check("weekday: мало даних = None", X.weekday(dict(list(hw.items())[-10:]), "sleep_hours", TODAY - timedelta(days=83), TODAY, ser, TODAY) is None)

# 5. ціль
g = X.goal(h, ser, TODAY, 75.0, date(2026, 5, 17))
check("goal: до цілі", g and g["to_goal"] > 0 and g["per_week"] < 0 and g.get("eta_days", 0) > 0, g)
hg = {k: dict(v, weight_kg=85.0 + 0.02 * i) for i, (k, v) in enumerate(synth().items())}
check("goal: вага росте — ETA нема", "eta_days" not in X.goal(hg, ser, TODAY, 75.0, date(2026, 5, 17)))

# 6. тиждень
rep = H.make("week", health=h, acts=[], with_ai=False, today=TODAY)
a = rep["a"]
rows = {x["field"]: x for x in a["rows"]}
check("week: є метрики", len(rows) >= 5, list(rows))
check("week: порівняння з попередніми 7", rows["hrv"]["cmp"] and rows["hrv"]["cmp"]["label"] == "попередні 7 днів", rows["hrv"]["cmp"])
check("week: лінії тренду нема (7 точок = шум)", all(x["trend"] is None for x in a["rows"]))
check("week: заголовок", "тиждень" in H.head(a))
check("week: текст < 3900", len(rep["text"]) < 3900, len(rep["text"]))
check("week: графік PNG", rep["png"][:4] == b"\x89PNG")
check("week: індекс відновлення у тексті", "Відновлення" in rep["text"])
check("week: вікно 7 днів", (a["w"]["end"] - a["w"]["start"]).days == 6 and (a["w"]["pend"] - a["w"]["pstart"]).days == 6)

# 7. порівняння
ct = H.compare_text(a)
check("compare: таблиця <pre>", "<pre>" in ct and "поперед. 7 дн." in ct and "HRV" in ct, ct[:200])
png = H.chart_compare(a)
check("compare: графік PNG", png[:4] == b"\x89PNG")
check("compare: день = без графіка", H.chart_compare(H.analyze(h, "day", today=TODAY, acts=[])) == b"")
ay = H.analyze(h, "year", today=TODAY, acts=[])
cy = H.compare_text(ay)
check("compare: рік по місяцях", "по місяцях" in cy, cy[:200])
check("compare year: графік", H.chart_compare(ay)[:4] == b"\x89PNG")
check("weekday-графік", H.chart_weekday(dict(a, wd=[wd]))[:4] == b"\x89PNG")
check("weekday-графік: нема даних = b''", H.chart_weekday({"wd": []}) == b"")

# 8. клавіатура і callback
kb = H.keyboard("week", chart_btn=True)
cds = [b["callback_data"] for row in kb for b in row]
check("kb: 4 періоди", all(f"hrp_{p}" in cds for p in ("day", "week", "month", "year")), cds)
check("kb: порівняння/глибокий/дні тижня", all(x in cds for x in ("hrp_cmp_week", "hrp_deep_week", "hrp_wd_week", "hrp_chart_week")), cds)
check("kb: callback ≤ 64 байт", all(len(c.encode()) <= 64 for c in cds))
called = []
H.send_compare = lambda p: called.append(("cmp", p)) or True
H.send_deep = lambda p: called.append(("deep", p)) or True
H.send_weekday = lambda p: called.append(("wd", p)) or True
H.send_chart = lambda p: called.append(("chart", p)) or True
H.send_report = lambda p, **k: called.append(("rep", p)) or True
for d in ("hrp_week", "hrp_cmp_month", "hrp_deep_year", "hrp_wd_week", "hrp_chart_week"):
    H.handle(d)
check("handle: маршрути", called == [("rep", "week"), ("cmp", "month"), ("deep", "year"), ("wd", "week"), ("chart", "week")], called)
check("handle: невідоме", H.handle("hrp_zzz")["ok"] is False)

# 9. глибокий AI (мок)
good = {"verdict": "HRV 53 мс, відновлення 66/100.", "improved": ["HRV +8%"], "worsened": [], "links": ["Сон і HRV повʼязані"],
        "running": "пробіжок у періоді немає", "sleep": "Сон 7.9 год.", "plan": ["Лягати до 23:00", "Легкий біг 5 км"], "watch": ["Body Battery 29"]}
import truth  # noqa: E402
VER = []
truth.verify = lambda p, ans, tag="x": VER.append(ans) or ans
K.gemini_json = lambda *a_, **k: good
d = H.build_deep(a)
check("deep: кожен фрагмент пройшов truth.verify", len(VER) >= 8, len(VER))
check("deep: розібрано", d.get("verdict") and d["plan"] == good["plan"], d)
msgs = H.render_deep(a, d)
check("deep: повідомлення < 4096", all(len(m) < 4096 for m in msgs) and msgs, [len(m) for m in msgs])
check("deep: секції", "План" in msgs[0] and "Стало краще" in msgs[0])
K.gemini_json = lambda *a_, **k: None
check("deep: без AI = {}", H.build_deep(a) == {})
m0 = H.render_deep(a, {})
check("deep: fallback на правила", "без AI" in m0[0] and "HRV" in m0[0])
big = dict(good, plan=["x" * 150] * 5, improved=["y" * 250] * 3, worsened=["z" * 250] * 3, links=["w" * 250] * 3,
           running="r" * 400, sleep="s" * 400, watch=["q" * 250] * 2, verdict="v" * 500)
K.gemini_json = lambda *a_, **k: big
mb = H.render_deep(a, H.build_deep(a))
check("deep: довгий розбір ділиться, кожне < 4096", all(len(m) < 4096 for m in mb), [len(m) for m in mb])
K.gemini_json = lambda *a_, **k: "не dict"
check("deep: сміття від AI = {}", H.build_deep(a) == {})

# 10. факти для AI містять індекс і звʼязки
ft = H.facts_text(a)
check("facts: індекс відновлення і формула", "Індекс відновлення" in ft and "30%" in ft)
check("facts: кореляція позначена не-причиною", "не причина" in ft)

print("FAILS:", ", ".join(FAILS) if FAILS else "none")
sys.exit(1 if FAILS else 0)
