"""Тест воріт правди aigate: усі Gemini-відповіді (прямі urllib-виклики теж) перевіряються."""
import os
os.environ.setdefault("TELEGRAM_TOKEN", "x")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
import io
import json
import urllib.request
from datetime import datetime, timedelta

import calendar_watch as cw
import tomorrow as T
import truth
import aigate

NOW = datetime(2026, 12, 17, 21, 31)


def ev(title, start, hours=1, routine=False, shift=False):
    return {"id": title, "title": title, "start": start, "end": start + timedelta(hours=hours),
            "allday": False, "routine": routine, "shift": shift, "location": ""}


EVS = [ev("Автосервіс", datetime(2026, 12, 17, 8, 30)),
       ev("Зустріч з лікарем", datetime(2026, 12, 19, 14, 0))]
cw._raw_events = lambda hours_ahead=192, hours_back=4: EVS
T._now = lambda: NOW
truth.verify = lambda p, ans, tag="x": ans   # мережа в тесті не потрібна

fails = []


def check(name, cond):
    if not cond:
        fails.append(name)
    print(("OK   " if cond else "FAIL ") + name)


class _R(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


calls = []
REPLY = {"text": ""}
RAISE = {"on": False}


def fake_orig(req, timeout=0, **kw):
    calls.append(req)
    if RAISE["on"]:
        raise OSError("boom")
    return _R(json.dumps({"candidates": [{"content": {"parts": [{"text": REPLY["text"]}]}}]}).encode())


# встановлюємо ворота поверх фейкового «справжнього» urlopen
urllib.request.urlopen = fake_orig
aigate._installed = False
aigate.install()
check("встановлено", urllib.request.urlopen is aigate._gated_urlopen)
aigate.install()
check("ідемпотентно", aigate._orig_urlopen is fake_orig)

URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key=k"


def mk(prompt, extra=None, url=URL):
    body = {"contents": [{"parts": [{"text": prompt}]}]}
    if extra:
        body.update(extra)
    return urllib.request.Request(url, data=json.dumps(body).encode(),
                                  headers={"Content-Type": "application/json", "Content-Length": "5"})


def ask(req):
    with urllib.request.urlopen(req, timeout=5) as r:
        d = json.load(r)
    return d["candidates"][0]["content"]["parts"][0]["text"]


# 1. брехня про «завтра» прибирається, правда лишається; промпт збагачений
REPLY["text"] = ("Звички закрито на 80%, вага рухається вниз. Завтра о 08:30 треба на автосервіс. "
                 "Гарного вечора!")
calls.clear()
out = ask(mk("Напиши вечірнє повідомлення"))
check("брехню прибрано", "автосервіс" not in out.lower())
check("правда лишилась", "Звички" in out and "вечора" in out)
sent = json.loads(calls[0].data)["contents"][0]["parts"][0]["text"]
check("промпт має факти", "ПЕРЕВІРЕНІ ФАКТИ ПРО ДНІ" in sent and "ВЖЕ ВІДБУЛОСЬ" in sent)
check("марка рівно один раз", sent.count(aigate.MARK) == 1)
check("Content-length прибрано", "Content-length" not in calls[0].headers)

# 2. повторний запит із міткою — без дубля фактів
calls.clear()
ask(mk(sent))
sent2 = json.loads(calls[0].data)["contents"][0]["parts"][0]["text"]
check("без дубля", sent2.count(aigate.MARK) == 1)

# 3. JSON-відповідь не чіпаємо (парсери)
REPLY["text"] = '{"a": "Завтра автосервіс", "b": 1}'
calls.clear()
out = ask(mk("Поверни JSON", {"generationConfig": {"responseMimeType": "application/json"}}))
check("JSON не змінено", out == REPLY["text"])
sent = json.loads(calls[0].data)["contents"][0]["parts"][0]["text"]
check("у JSON-промпт нічого не додано", aigate.MARK not in sent)

# 4. медіа (транскрипція голосу) не чіпаємо
body = {"contents": [{"parts": [{"text": "Розшифруй"}, {"inline_data": {"mime_type": "audio/ogg", "data": "AAA"}}]}]}
req = urllib.request.Request(URL, data=json.dumps(body).encode())
REPLY["text"] = "Завтра автосервіс о 08:30, ось що сказав користувач."
out = ask(req)
check("медіа: відповідь не змінено", out == REPLY["text"])

# 5. не-Gemini запити проходять без змін
calls.clear()
r = urllib.request.urlopen(urllib.request.Request("https://api.example.com/x", data=b"{}"), timeout=3)
check("інший URL проходить", calls and calls[0].data == b"{}" and r is not None)

# 6. збій оригіналу — виняток йде як звичайно (не ковтаємо мережеві помилки)
RAISE["on"] = True
try:
    ask(mk("Привіт, напиши щось довге"))
    check("мережева помилка проброшена", False)
except OSError:
    check("мережева помилка проброшена", True)
RAISE["on"] = False

# 7. збій самої перевірки — віддається оригінал
orig_strip = T.strip_lies
T.strip_lies = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
REPLY["text"] = "Завтра о 08:30 автосервіс — просто текст, що перевірка зламалась."
out = ask(mk("Напиши"))
check("збій перевірки: оригінал", out == REPLY["text"])
T.strip_lies = orig_strip

# 8. рекурсія: verify, що сам кличе Gemini, не зациклюється
n = {"c": 0}


def verify_calls_gemini(p, ans, tag="x"):
    n["c"] += 1
    ask(mk("перевір це ще раз"))
    return ans


truth.verify = verify_calls_gemini
REPLY["text"] = "Звичайний довгий текст відповіді без жодних подій і днів тут."
ask(mk("Напиши"))
check("без рекурсії (verify викликано 1 раз)", n["c"] == 1)
truth.verify = lambda p, ans, tag="x": ans

# 9. read() / getcode / headers працюють на обгортці
REPLY["text"] = "Звичайна відповідь довша за двадцять символів."
r = urllib.request.urlopen(mk("Напиши"), timeout=3)
raw = r.read()
check("read()", json.loads(raw)["candidates"][0]["content"]["parts"][0]["text"] == REPLY["text"])
check("getcode()", r.getcode() == 200)

# 10. календар недоступний — відповідь не ріжемо, але правило додано
cw._raw_events = lambda hours_ahead=192, hours_back=4: None
REPLY["text"] = "Завтра о 08:30 автосервіс — календар недоступний, перевірити не можна."
out = ask(mk("Напиши"))
check("календар недоступний: не ріжемо", out == REPLY["text"])

print("FAILS:", fails)
raise SystemExit(1 if fails else 0)
