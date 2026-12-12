#!/usr/bin/env python3
"""tests_astroreport.py — астро-звіти день/тиждень/місяць/рік (на моках, без мережі)."""
import os
import sys
from datetime import date, datetime

os.environ.setdefault("TELEGRAM_TOKEN", "x")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import astroreport as A  # noqa: E402
import ai_kit as K  # noqa: E402
import truth  # noqa: E402

truth.verify = lambda p, ans, tag="x": ans
FAILS = []


def check(name, cond, info=""):
    print(("ok  " if cond else "FAIL"), name, ("" if cond else info))
    if not cond:
        FAILS.append(name)


TODAY = date(2026, 12, 12)

# ── діапазони
check("day", A.period_range("day", TODAY, 0) == (TODAY, TODAY))
check("day off", A.period_range("day", TODAY, -1)[0] == date(2026, 12, 11))
check("week 7d", A.period_range("week", TODAY, 0) == (TODAY, date(2026, 12, 18)))
check("month", A.period_range("month", TODAY, 0) == (date(2026, 12, 1), date(2026, 12, 31)))
check("month +1 через рік", A.period_range("month", TODAY, 1) == (date(2027, 1, 1), date(2027, 1, 31)))
check("month -12", A.period_range("month", TODAY, -12)[0] == date(2025, 12, 1))
check("year", A.period_range("year", TODAY, 0) == (date(2026, 1, 1), date(2026, 12, 31)))

# ── епізоди: Сатурн ☌ н.MC має точний прохід 15.11.2026 (відомо з розрахунку)
a = A.analyze("month", today=TODAY, off=-1)
check("analyze ok", a.get("ok"), str(a))
sat_mc = [x for x in a["eps"] if x["t"] == "saturn" and x["n"] == "mc" and x["ang"] == 0]
check("Сатурн☌MC є в листопаді", bool(sat_mc))
check("точний 15.11", sat_mc and date(2026, 11, 15) in sat_mc[0]["exact_in"], str(sat_mc and sat_mc[0]["exact_in"]))
# дні епізоду, що виходять за період, не рахуються у баланс/«в періоді»
check("series довжина = днів у місяці", len(a["days"]) == 30 and len(a["hard"]) == 30)

# ── рік: без дублів однієї пари, без епізодів повністю поза роком
y = A.analyze("year", today=TODAY)
keys = [(x["t"], x["n"], x["ang"]) for x in y["eps"]]
check("рік: пари без дублів", len(keys) == len(set(keys)), str([k for k in keys if keys.count(k) > 1]))
check("рік: усі епізоди мають дні в 2026",
      all(any(date(2026, 1, 1) <= d <= date(2026, 12, 31) for d in x["devs"]) for x in y["eps"]))
tx = "\n".join(A.render(y))
check("рік: рекомендації без «позаду»-аспектів", "позаду" not in tx.split("Рекомендації")[-1])
check("рік: ≥1 затемнення в подіях", any(e.get("eclipse") for e in y["events"]))
ecl = [e["date"] for e in y["events"] if e.get("eclipse")]
check("затемнення 17.02.2026 знайдено", date(2026, 2, 17) in ecl, str(ecl))
check("рік: усі повідомлення < 4000", all(len(m) < 4000 for m in A.render(y)))

# ── день: Місяць, аспекти Місяця, фаза
d = A.analyze("day", today=TODAY)
check("day moon", d["moon"]["sign"] and 0 <= d["moon"]["ill"] <= 100)
check("day moon_asp — список", isinstance(d["moon_asp"], list))
check("day: Місяць фаза по віку", "Молодий" in d["moon"]["phase"] or "Новий" in d["moon"]["phase"], d["moon"]["phase"])
for x in d["moon_asp"]:
    check("moon_asp час HH:MM " + x["time"], len(x["time"]) == 5)

# ── правила без AI
rl = A.rules(d)
check("rules непусті", bool(rl))

# ── валідатор дат
facts = A.facts_text(d)
check("дата з фактів ок", A._dates_ok("див. " + A.fmt(d["top"][0]["peak"]), facts))
check("вигадана дата відкинута", not A._dates_ok("точний 31.02 буде", facts))

# ── AI: мок
calls = []


def fake_json(prompt, **kw):
    calls.append(kw.get("tag"))
    top = d["top"][0]
    if kw.get("tag") == "astroreport":
        return {"verdict": "Фон напружений, але керований.", "health": "Не форсуй темп.",
                "money": "Без рішень на емоціях 31.02", "work": "Тримай рутину.",
                "do": ["Лягти раніше"], "avoid": ["Спонтанні покупки"]}
    return {"summary": "Загальна картина.", "aspects": [
        {"label": A.label(top), "meaning": "Пояснення.", "action": "Крок."},
        {"label": "Марс ☌ н.Венера", "meaning": "вигадано", "action": "ні"}],
        "phases": ["Початок — акуратно"], "themes": ["Структура"], "practice": ["Прогулянка"]}


K.gemini_json = fake_json
ai = A.build_ai(d)
check("AI: вигадана дата видалена з money", ai.get("money") == "", str(ai))
check("AI: verdict лишився", ai.get("verdict", "").startswith("Фон"))
dp = A.build_deep(d)
check("deep: чужий аспект відкинуто", len(dp.get("aspects", [])) == 1, str(dp))
out = A.render_deep(d, dp)
check("deep render", out and "Структура" in "\n".join(out))
K.gemini_json = lambda *a_, **k: (_ for _ in ()).throw(RuntimeError("x"))
fb = A.render_deep(d, A.build_deep(d))
check("deep fallback без AI", fb and "без AI" in fb[0], str(fb))
check("build_ai при збої → {}", A.build_ai(d) == {})

# ── клавіатура й callbacks
kb = A.keyboard(A.analyze("month", today=TODAY))
cbs = [b["callback_data"] for row in kb for b in row]
check("kb: періоди", {"asr_day", "asr_week", "asr_month", "asr_year"} <= set(cbs), str(cbs))
check("kb: ◀▶", "asr_month_-1" in cbs and "asr_month_1" in cbs, str(cbs))
check("kb: deep", "asr_deep_month_0" in cbs)
check("kb: map", any(c.startswith("asr_map_") for c in cbs))
check("kb: callback_data ≤ 64 байт", all(len(c.encode()) <= 64 for c in cbs))

sent = []
photos = []
K.send_card = lambda t, kb=None, tag="x", **k: sent.append((t, kb)) or True
A._photo = lambda png, cap: photos.append((len(png or b""), cap)) or True
K.gemini_json = fake_json
r = A.handle("asr_month_-1")
check("handle month", r["ok"] and sent and sent[-1][1] is not None, str(r))
check("handle month: графік надіслано", photos and photos[-1][0] > 1000, str(photos))
sent.clear()
r = A.handle("asr_deep_week_0")
check("handle deep", r["ok"] and sent, str(r))
photos.clear()
r = A.handle("asr_map_20261115")
check("handle map", r["ok"] and photos and photos[-1][0] > 5000, str(r))
check("handle map: підпис з аспектами", "15.11.2026" in photos[-1][1], photos[-1][1][:100])
check("handle bad date", not A.handle("asr_map_20261399")["ok"])
check("handle unknown", not A.handle("asr_zzz")["ok"])

# ── авто-відправка
st = {}
check("due 05.12 нема", A.due(datetime(2026, 12, 5, 12), st)[0] is None)
check("due 01.12 ранок нема", A.due(datetime(2026, 12, 1, 8), st)[0] is None)
check("due 02.12 12:00 month", A.due(datetime(2026, 12, 2, 12), st)[0] == "month")
check("due 03.12 вже було", A.due(datetime(2026, 12, 3, 12), {"month": "2026-12"})[0] is None)
check("due 01.01 year", A.due(datetime(2027, 1, 1, 12), {})[0] == "year")
check("due 01.01 year вже → month", A.due(datetime(2027, 1, 1, 12), {"year": "2027"})[0] == "month")

store = {}
A._state = lambda: dict(store)
A._save = lambda s_: store.update(s_)
A._local_now = lambda: datetime(2027, 1, 2, 12, 0)
import quiet  # noqa: E402
quiet.blocked = lambda kind="msg": False
sent.clear()
check("run: надіслав year", A.run() is True and store.get("year") == "2027", str(store))
check("run: month теж позначено", store.get("month") == "2027-01", str(store))
n = len(sent)
check("run вдруге — нічого", A.run() is False and len(sent) == n)

store.clear()
A._local_now = lambda: datetime(2026, 12, 2, 12, 0)
quiet.blocked = lambda kind="msg": True
check("run у тиші — не шле і не позначає", A.run() is False and not store)
quiet.blocked = lambda kind="msg": False
K.send_card = lambda *a_, **k: False
check("run: невдача відправки — не позначає", A.run() is False and not store)

print("\nFAILS:", FAILS or "none")
sys.exit(1 if FAILS else 0)
