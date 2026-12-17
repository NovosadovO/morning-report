"""Тест: «завтра» не бреше (17.12 — автосервіс сьогодні видали за завтра)."""
import os
os.environ.setdefault("TELEGRAM_TOKEN", "x")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
from datetime import datetime, timedelta

import calendar_watch as cw
import tomorrow as T
import truth

NOW = datetime(2026, 12, 17, 21, 31)


def ev(title, start, hours=1, allday=False, shift=False, routine=False):
    return {"id": title, "title": title, "start": start, "end": start + timedelta(hours=hours),
            "allday": allday, "routine": routine, "shift": shift, "location": ""}


EVS = [
    ev("Автосервіс", datetime(2026, 12, 17, 8, 30)),
    ev("З'їсти ложечку меду", datetime(2026, 12, 18, 10, 0), routine=True),
    ev("Зустріч з лікарем", datetime(2026, 12, 19, 14, 0)),
]
cw._raw_events = lambda hours_ahead=192, hours_back=4: EVS
T._now = lambda: NOW

fails = []


def check(name, cond):
    if not cond:
        fails.append(name)
    print(("OK   " if cond else "FAIL ") + name)


# 1. факти: сьогодні минуле позначене, завтра порожньо — явно
txt = T.facts_text(NOW)
check("минуле сьогодні позначене", "ВЖЕ ВІДБУЛОСЬ" in txt and "Автосервіс" in txt)
check("завтра: подій НЕМАЄ явно", "подій у календарі НЕМАЄ" in txt and "п'ятниця 18.12" in txt)
check("зміни завтра НЕМАЄ явно", "зміни завтра в календарі НЕМАЄ" in txt)

# 2. речення зі скріншоту ловиться
bad = ("Завтра п'ятниця, о 08:30 треба зганяти на автосервіс із твоїм VW Golf, тож плануй підйом. "
       "Вночі на зміну в Minebea Mitsumi — виспись як слід.")
iss = T.tomorrow_issues(bad, NOW)
check("автосервіс не завтра", any("Автосервіс" in i and "СЬОГОДНІ" in i for i in iss))
iss2 = T.tomorrow_issues("Завтра вночі на зміну — виспись.", NOW)
check("вигадана зміна завтра", any("зміни завтра" in i for i in iss2))
check("audit ловить", len(truth.audit("дані", bad)) >= 1)

# 3. чисті речення не зачіпаються
good = "Сьогодні автосервіс уже позаду. Завтра вільний день — вистачить часу на пробіжку."
check("чистий текст проходить", T.tomorrow_issues(good, NOW) == [])
check("сьогодні без «завтра» не чіпаємо", T.tomorrow_issues("Автосервіс о 08:30 був сьогодні.", NOW) == [])

# 4. подія на інший день, названа «завтра»
iss3 = T.tomorrow_issues("Завтра в 14:00 зустріч з лікарем.", NOW)
check("лікар 19.12, а не завтра", any("19.12" in i for i in iss3))

# 5. реальна подія завтра — не флагуємо
EVS.append(ev("Стоматолог", datetime(2026, 12, 18, 16, 0)))
check("реальна подія завтра ок", T.tomorrow_issues("Завтра о 16:00 стоматолог.", NOW) == [])
txt2 = T.facts_text(NOW)
check("факти містять завтрашню подію", "16:00 Стоматолог" in txt2)

# 6. реальна зміна завтра: збіг ок, розбіжність ловиться
EVS.append(ev("Нічна зміна", datetime(2026, 12, 18, 18, 0), hours=12, shift=True))
check("нічна завтра ок", T.tomorrow_issues("Завтра вночі на зміну.", NOW) == [])
iss4 = T.tomorrow_issues("Завтра на ранню зміну, лягай раніше.", NOW)
check("рання, коли в календарі нічна", any("не рання" in i for i in iss4))

# 7. strip_lies прибирає лише брехню
EVS[:] = EVS[:3]
cleaned, cut = T.strip_lies(bad, NOW)
check("strip_lies прибрав обидва", cut == 2 and cleaned == "")
cleaned2, cut2 = T.strip_lies("Звички на 80%. Завтра о 08:30 автосервіс.", NOW)
check("strip_lies лишив правду", cut2 == 1 and "Звички" in cleaned2 and "автосервіс" not in cleaned2.lower())

# 8. календар недоступний
cw._raw_events = lambda hours_ahead=192, hours_back=4: None
check("недоступний: явний блок", "НЕДОСТУПНИЙ" in T.facts_text(NOW))
check("недоступний: не перевіряємо", T.tomorrow_issues(bad, NOW) == [])

# 8b. «сьогодні/вчора/післязавтра» + подія з іншого дня
cw._raw_events = lambda hours_ahead=192, hours_back=4: EVS
i1 = T.tomorrow_issues("Сьогодні зустріч з лікарем о 14:00.", NOW)
check("сьогодні лікар, а він 19.12 — флаг", any("19.12" in i for i in i1))
check("сьогодні автосервіс — правда", T.tomorrow_issues("Сьогодні вранці був автосервіс.", NOW) == [])
check("післязавтра лікар — правда", T.tomorrow_issues("Післязавтра зустріч з лікарем.", NOW) == [])
i2 = T.tomorrow_issues("Післязавтра автосервіс.", NOW)
check("післязавтра автосервіс — флаг", len(i2) >= 1)
check("вчора лікар — флаг", len(T.tomorrow_issues("Вчора була зустріч з лікарем.", NOW)) >= 1)
check("загальний текст без подій не чіпаємо", T.tomorrow_issues("Сьогодні гарний день, вода 2 літри.", NOW) == [])
cl, ct = T.strip_lies("Сьогодні зустріч з лікарем. Вода 2 літри.", NOW)
check("strip_lies сьогодні/лікар", ct == 1 and "Вода" in cl and "лікар" not in cl)

# 9. інтеграція: _ai_personal_message не пропускає брехню про «завтра»
import json, io
os.environ["GEMINI_API_KEY"] = "k"
cw._raw_events = lambda hours_ahead=192, hours_back=4: EVS
import monitor as M
import urllib.request as ur
captured = {}


class _R(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


def fake_urlopen(req, timeout=0):
    captured["prompt"] = json.loads(req.data)["contents"][0]["parts"][0]["text"]
    txt = ("Звички закрито на 80%, вага рухається вниз. Завтра о 08:30 треба зганяти на автосервіс. "
           "Вночі на зміну — виспись.")
    return _R(json.dumps({"candidates": [{"content": {"parts": [{"text": txt}]}}]}).encode())


ur.urlopen = fake_urlopen
M.urllib.request.urlopen = fake_urlopen
truth.verify = lambda p, ans, tag="x": ans
M._get_calendar_events_text = lambda: "СЬОГОДНІ: 08:30 (ВЖЕ МИНУЛО сьогодні) Автосервіс"
M.get_emails = lambda *a, **k: []
out = M._ai_personal_message("Вечір", {"Звички сьогодні": "4/5"})
check("інтеграція: автосервіс прибрано", "автосервіс" not in out.lower())
check("інтеграція: зміну прибрано", "зміну" not in out.lower())
check("інтеграція: правда лишилась", "Звички" in out)
check("промпт має факти про завтра", "ФАКТИ ПРО ЗАВТРА" in captured.get("prompt", ""))

print("FAILS:", fails)
raise SystemExit(1 if fails else 0)
