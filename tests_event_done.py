"""Тест: «Виконано?» не повторюється для подій, які вже відмічені (✅/❌) чи відповідані."""
import os
os.environ.setdefault("TELEGRAM_TOKEN", "x")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
import io
import json
from datetime import datetime, timezone, timedelta

import monitor as M
import storage

fails = []


def check(name, cond):
    if not cond:
        fails.append(name)
    print(("OK   " if cond else "FAIL ") + name)


# норма назв
check("norm: суфікс ❌", M._ev_norm("🧖 Сауна ❌") == "сауна")
check("norm: префікс ✅", M._ev_norm("✅ 🧖 Сауна") == "сауна")
check("norm: html із бота", M._ev_norm("📅 <b>Сауна</b>") == "сауна")
check("norm: однакові", M._ev_norm("🧖 Сауна ❌") == M._ev_norm("📅 <b>Сауна</b>"))
check("mark ✅", M._ev_mark("Спрей ✅") == "yes" and M._ev_mark("✅ Спрей") == "yes")
check("mark ❌", M._ev_mark("Сауна ❌") == "no")
check("mark нема", M._ev_mark("Зустріч") is None)

now = datetime.now(timezone.utc)
end = (now - timedelta(hours=1)).replace(microsecond=0)
start = end - timedelta(minutes=30)


def mkev(i, title):
    return {"id": i, "summary": title,
            "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}}


EVENTS = [mkev("a1", "🧖 Сауна ❌"), mkev("a2", "💈 Спрей для волосся ✅"),
          mkev("a3", "💧 Вода (2л+) ✅"), mkev("a4", "Стоматолог"), mkev("a5", "🤝 Зустріч з Яною")]

MEM = {"monitor_event_done.json": [], "monitor_event_results.json": {}}
storage.load = lambda name, default=None: MEM.get(name, default)
storage.save = lambda name, data: MEM.__setitem__(name, data)
M.load_json_file = lambda path, default=None: MEM.get(os.path.basename(path), default)
M.save_json_file = lambda path, data: MEM.__setitem__(os.path.basename(path), data)
M._calendar_access_token = lambda *a, **k: "t"
M._HAS_REQUESTS = False
M.local_offset = lambda *a, **k: timedelta(0)
sent = []


class _R(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


def fake_urlopen(req, timeout=0, **kw):
    url = req.full_url if hasattr(req, "full_url") else str(req)
    if "googleapis.com/calendar" in url:
        return _R(json.dumps({"items": EVENTS}).encode())
    if "api.telegram.org" in url:
        sent.append(json.loads(req.data)["text"])
        return _R(b"{}")
    return _R(b"{}")


M.urllib.request.urlopen = fake_urlopen
# тест не залежить від години доби (не нічний режим)
_real_dt = M.datetime


class _DT(_real_dt):
    @classmethod
    def now(cls, tz=None):
        base = _real_dt.now(timezone.utc).replace(hour=15, minute=0)
        return base if tz else base.replace(tzinfo=None)


# end події має бути < now: підганяємо now вручну
end2 = end


def run():
    sent.clear()
    M.check_event_done()


M.datetime = _DT
# now (15:00 UTC) може бути раніше за end → зсуваємо події на 3 год назад від умовного now
shift = _DT.now(timezone.utc) - now
for ev in EVENTS:
    e = datetime.fromisoformat(ev["end"]["dateTime"]) + shift - timedelta(hours=1)
    ev["end"]["dateTime"] = e.isoformat()
    ev["start"]["dateTime"] = (e - timedelta(minutes=30)).isoformat()

run()
asked_titles = " | ".join(sent)
check("відмічені ✅/❌ НЕ питаємо", not any(w in asked_titles for w in ("Сауна", "Спрей", "Вода")))
check("справжні події питаємо", "Стоматолог" in asked_titles and "Зустріч з Яною" in asked_titles)
res = MEM["monitor_event_results.json"]
today = (_DT.now(timezone.utc)).strftime("%Y-%m-%d")
check("✅ збережено для звітів", res.get(f"done_a2_{today}") == "yes" and res.get(f"done_a3_{today}") == "yes")
check("❌ збережено для звітів", res.get(f"done_a1_{today}") == "no")

# другий прохід — нічого не повторюється
run()
check("повторно нічого не шле", sent == [])

# Олег відповів на «Стоматолог» (бот додав ключі), назва змінилась на «✅ Стоматолог» — не питаємо знову
EVENTS[3]["summary"] = "✅ Стоматолог"
EVENTS[3]["id"] = "NEW-ID"   # інший id (recurring)
run()
check("після відповіді і перейменування не питаємо", sent == [])

M.datetime = _real_dt
print("FAILS:", fails)
raise SystemExit(1 if fails else 0)
