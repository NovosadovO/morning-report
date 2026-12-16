"""Тести astroaspects (моки, без мережі)."""
import os, json
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
from datetime import date
import astroaspects as AA
import astroreport as AR
import ai_kit as K
import durable

ok = True
def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL"), name)
    ok = ok and bool(cond)

DB = {}
durable.load = lambda f, *a, **k: json.loads(json.dumps(DB.get(f, {})))
def _s(f, v, *a, **k): DB[f] = json.loads(json.dumps(v)); return True
durable.save = _s
import truth
truth.verify = lambda p, ans, tag="x": ans

D = date(2026, 12, 16)
items = AA.build_items(D)
check("items > 0", len(items) > 0)
check("kinds ok", {i["kind"] for i in items} <= {"tn", "mn", "mt", "tt"})
check("indices sequential", [i["i"] for i in items] == list(range(len(items))))
check("short/full_label/base_text non-empty", all(AA.short(i) and AA.full_label(i) and AA.base_text(i) for i in items))

kb = AA.keyboard(D, items, {0, 2})
flat = [b for r in kb for b in r]
check("callback_data <=64", all(len(b["callback_data"].encode()) <= 64 for b in flat))
check("✅ marks", sum(1 for b in flat if b["text"].startswith("✅")) == 2)
check("go button count", any("Трактувати вибрані (2)" in b["text"] for b in flat))

key = AA._key(D)
r = AA.handle(f"asa_go_{key}")
check("go empty -> not ok", r["ok"] is False and "Спершу познач" in r["text"])
r = AA.handle(f"asa_t_{key}_1")
check("toggle on", r["ok"] and AA.get_sel(D) == [1] and r.get("kb"))
r = AA.handle(f"asa_t_{key}_1")
check("toggle off", AA.get_sel(D) == [])
r = AA.handle(f"asa_t_{key}_999")
check("toggle out of range", r["ok"] is False)
AA.handle(f"asa_all_{key}")
check("all", AA.get_sel(D) == list(range(len(items))))
AA.handle(f"asa_clr_{key}")
check("clr", AA.get_sel(D) == [])
check("unknown", AA.handle("asa_zzz")["ok"] is False)

# interpret
sent = []
sender = lambda t, kb: (sent.append(t), True)[1]
AA.set_sel(D, {0, 1})
def good(prompt, **k):
    return {"items": [{"n": 1, "meaning": "Спокійний вплив без дат.", "action": "Не поспішай."},
                      {"n": 2, "meaning": "Тема спілкування.", "action": ""}],
            "combo": "Разом — рівний день.", "focus": ["Одна справа за раз"]}
K.gemini_json = lambda prompt, **k: good(prompt)
sent.clear()
check("interpret ok", AA.interpret(D, sender=sender) is True)
txt = "\n".join(sent)
check("AI shown", "Спокійний вплив" in txt and "Разом" in txt)
check("no AI warning", "AI зараз не відповів" not in txt)

K.gemini_json = lambda prompt, **k: {"items": [{"n": 1, "meaning": "Це станеться 03.03 о 23:47.", "action": ""}], "combo": "", "focus": []}
sent.clear(); AA.interpret(D, sender=sender)
txt = "\n".join(sent)
check("fake date/time rejected", "03.03" not in txt and "23:47" not in txt and "AI зараз не відповів" in txt)

K.gemini_json = lambda prompt, **k: None
sent.clear(); AA.interpret(D, sender=sender)
txt = "\n".join(sent)
check("AI None -> note + base", "AI зараз не відповів" in txt and AA.full_label(items[0]).split()[0] in txt)

# cut
n = len(items)
AA.set_sel(D, set(range(n)))
K.gemini_json = lambda prompt, **k: None
sent.clear(); AA.interpret(D, sender=sender)
txt = "\n".join(sent)
check("cut notice", (n <= AA.MAX_AI) or ("лишив без розбору" in txt))
check("empty sel -> False", AA.interpret(date(2026, 12, 17), sender=sender) is False)

# parse_date
today = AR.A.local_today() if hasattr(AR, "A") else None
check("parse ''", AA.parse_date("") is not None)
check("parse завтра", (AA.parse_date("завтра") - AA.parse_date("")).days == 1)
check("parse вчора", (AA.parse_date("") - AA.parse_date("вчора")).days == 1)
p = AA.parse_date("20.12")
check("parse 20.12", p and (p.month, p.day) == (12, 20))
check("parse garbage", AA.parse_date("абв") is None and AA.parse_date("31.02") is None)

# astroreport keyboard
try:
    rep = AR.build("day") if hasattr(AR, "build") else None
except Exception as e:
    rep = None
import inspect
src = inspect.getsource(AR.keyboard)
check("astroreport kb has asa_open_", "asa_open_" in src)

print("ALL OK" if ok else "SOME FAILED")
raise SystemExit(0 if ok else 1)
