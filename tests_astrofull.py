"""Тести astrofull (повний астро-розбір: натал+транзити+доми). Моки, без мережі."""
import os, re, json
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
from datetime import date, timedelta
import astrofull as F
import astroreport as A
import astro
import ai_kit as K
import durable, truth

ok = True
def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL"), name)
    ok = ok and bool(cond)

DB = {}
durable.load = lambda f, *a, **k: json.loads(json.dumps(DB.get(f, {})))
def _s(f, v, *a, **k): DB[f] = json.loads(json.dumps(v)); return True
durable.save = _s
truth.verify = lambda p, ans, tag="x": ans

AI_CALLS = []
K.gemini_json = lambda *a, **k: (AI_CALLS.append(1), None)[1]     # AI «впав»
K.gemini_text = lambda *a, **k: (AI_CALLS.append(1), "")[1]
SENT = []
K.send_card = lambda text, kb=None, tag="x": (SENT.append((text, kb)), True)[1]

D = date(2026, 12, 31)
A.local_today = lambda: D

# ── день
data = F.day_items(D)
its = data["items"]
check("day_items не порожній", len(its) > 0)
tn = [i for i in its if i.get("kind") == "tn"]
check("є транзит→натал з домами", tn and all(F.house_line(i, D) for i in tn))
check("cut>0 → у тексті сказано про відсікання", data["cut"] == 0 or "ще" in "\n".join(F.day_html(D, ai=False)))

# дім планети = дім із astro._get_natal_house (узгодженість двох реалізацій)
n = A.natal()
cusps = n["cusps"]
import random
random.seed(1)
lons = [random.uniform(0, 360) for _ in range(200)]
check("house_of узгоджений з astro._get_natal_house", all(A.house_of(l) == astro._get_natal_house(l, cusps) for l in lons))

# ── без AI (AI повернув None) — текст є, детермінований
AI_CALLS.clear()
lines = F.day_html(D)
txt = "\n".join(lines)
check("день: текст непорожній без AI", len(txt) > 500)
check("день: сказано про відмову AI або є детерміноване трактування", "💬" in txt or "ℹ" in txt or "AI" in txt)
check("день: роки в датах", re.search(r"\d\d\.\d\d\.20\d\d", txt) is not None)

# ── довгі вікна
long = "\n".join(F.long_html(D, ai=False))
check("місяць: заголовок із датами", "31.12.2026 – 29.01.2027" in long)
check("рік: заголовок із датами", "31.12.2026 – 30.12.2027" in long)
ms, me = D, D + timedelta(days=29)
mrows = F.window_top(ms, me, F.MONTH_N)
skip = {(r["ep"]["t"], r["ep"]["n"], r["ep"]["ang"]) for r in mrows}
yrows = F.window_top(D, D + timedelta(days=364), F.YEAR_N, skip=skip)
check("рік не повторює аспекти місяця", not ({(r["ep"]["t"], r["ep"]["n"], r["ep"]["ang"]) for r in yrows} & skip))
check("місяць: є аспекти і ≤MONTH_N", 0 < len(mrows) <= F.MONTH_N)

# ── _exact_in: тільки дати у вікні
ep = {"exact": [date(2026, 5, 5), date(2027, 1, 23)], "peak": date(2027, 1, 23), "min_dev": 0.0}
t = F._exact_in(ep, D, D + timedelta(days=29))
check("_exact_in: лише дати з вікна", "23.01.2027" in t and "05.05.2026" not in t)
t2 = F._exact_in({"exact": [date(2026, 5, 5)], "peak": date(2026, 5, 5), "min_dev": 0.0}, D, D + timedelta(days=29))
check("_exact_in: нема точності у вікні — чесно", "точності немає" in t2)

# ── exact_full: рік завжди, минуле позначене
ef = F.exact_full({"exact": [date(2026, 5, 22), date(2027, 1, 5)], "peak": date(2027, 1, 5), "min_dev": 0.0}, D)
check("exact_full: роки й (було)", "22.05.2026 (було)" in ef and "05.01.2027" in ef and "05.01.2027 (було)" not in ef)

# ── _phase: «сьогодні» лише для сьогодні
class Ep(dict): pass
import astroaspects as AA
AA_phase_orig = AA._phase_txt
AA._phase_txt = lambda ep, d: "ТОЧНИЙ сьогодні"
check("_phase: сьогодні", F._phase({}, D) == "ТОЧНИЙ сьогодні")
check("_phase: інший день", F._phase({}, D + timedelta(days=1)) == "ТОЧНИЙ цього дня")
AA._phase_txt = AA_phase_orig

# ── перевірка AI: доми
check("_houses_ok відкидає чужий дім", F._houses_ok("це у 5-му домі", {9, 10}) is False)
check("_houses_ok приймає правильний", F._houses_ok("це у 9-му домі і 10-й дім", {9, 10}) is True)
check("_houses_ok без домів — ок", F._houses_ok("просто текст", {1}) is True)

# ── поділ і відправка
big = ["x" * 900 for _ in range(12)]
ch = F._split_lines(big)
check("_split_lines ≤3800", all(len(c) <= 3800 for c in ch) and len(ch) >= 3)

SENT.clear()
r = F.send_full("full")
check("send_full ok", r is True and len(SENT) >= 2)
check("клавіатура лише на останньому", all(kb == [] for _, kb in SENT[:-1]) and SENT[-1][1])
check("кожен шматок ≤3800", all(len(t) <= 3800 for t, _ in SENT))
check("HTML-теги не розірвані між шматками",
      all(t.count("<b>") == t.count("</b>") and t.count("<i>") == t.count("</i>") for t, _ in SENT))
print("повідомлень у full:", len(SENT))

# ── ранок/вечір — різні гілки
am = F.daily_html(9)
pm = F.daily_html(18)
check("daily_html(9) = день+місяць+рік", "МІСЯЦЬ" in am and "РІК" in am)
check("daily_html(18) = вечір, без МІСЯЦЬ", "ВЕЧІР" in pm and "МІСЯЦЬ" not in pm)

# ── footer чесний (не Sotis)
check("футер не обіцяє дані Sotis", "sotis" not in (F.FOOTER or "").lower())

print("OK" if ok else "FAILED", flush=True)
os._exit(0 if ok else 1)
