"""Тести garmin_full / healthfull / healthai._ext (усе на моках, без мережі)."""
import json, os, sys, tempfile
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
import garmin_full as GF
import healthfull as HF
import ai_kit as K

ok = True
def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL"), name)
    ok = ok and bool(cond)

# ── in-memory сховище ──
DB = {}
GF.load = lambda: json.loads(json.dumps(DB))
def _save(db):
    DB.clear(); DB.update(json.loads(json.dumps(db)))
GF._save = _save

# ── collect: клієнт, що кидає на все → не падає ──
class Boom:
    def __getattr__(self, n):
        def f(*a, **k): raise RuntimeError("no " + n)
        return f
class Empty:
    def __getattr__(self, n):
        def f(*a, **k): return {}
        return f
check("collect: усе кидає -> dict", isinstance(GF.collect(Boom(), "2026-12-15"), dict))
check("collect: порожні відповіді -> dict", isinstance(GF.collect(Empty(), "2026-12-15"), dict))

class Hyd:
    def __getattr__(self, n):
        def f(*a, **k):
            if n == "get_hydration_data":
                return {"valueInML": 1700, "goalInML": 3977, "sweatLossInML": 977}
            raise RuntimeError("no")
        return f
r = GF.collect(Hyd(), "2026-12-15")
check("collect: вода", r.get("water_ml") == 1700 and r.get("water_goal_ml") == 3977)

# ── update: тротлінг, вчора, backfill ──
calls = []
GF.collect = lambda c, d: (calls.append(d) or {"water_ml": 500, "sleep_score": 70})
done = GF.update(None, "2026-12-16", sleep_s=0)
check("update: сьогодні+вчора+3 пропущені", done[0] == "2026-12-16" and "2026-12-15" in done and len(done) == 5)
check("update: вчора _final, сьогодні ні", DB["2026-12-15"].get("_final") and not DB["2026-12-16"].get("_final"))
calls.clear()
done = GF.update(None, "2026-12-16", sleep_s=0)
check("update: 2й виклик не чіпає сьогодні (тротлінг) і вчора (_final)", "2026-12-16" not in done and "2026-12-15" not in done)
done = GF.update(None, "2026-12-16", force=True, sleep_s=0)
check("update: force знову збирає сьогодні", "2026-12-16" in done)

# ── facts_text ──
DB.clear()
DB["2026-12-15"] = {"water_ml": 1700, "water_goal_ml": 3977, "water_sweat_ml": 977, "stress_avg": 31,
                    "bb_wake": 78, "ready_morning": {"score": 88, "level": "HIGH", "ts": "x"},
                    "ts_phrase": "PRODUCTIVE_1", "load_acute": 342, "acwr": 1.2, "acwr_status": "OPTIMAL",
                    "vo2max": 55, "_at": "2026-12-15T10:00:00", "_final": True}
ft = GF.facts_text("2026-12-17", DB)
check("facts: старі дані маркуються", "СВІЖИХ ДАНИХ НЕМАЄ" in ft and "СТАРІ" in ft)
DB["2026-12-16"] = {"water_ml": 0, "water_goal_ml": 3000, "stress_avg": 40, "_at": "2026-12-16T09:00:00"}
ft = GF.facts_text("2026-12-16", DB)
check("facts: свіжі без маркера", "СВІЖИХ ДАНИХ НЕМАЄ" not in ft and "Вода сьогодні" in ft and "Вода вчора (15.12): випито 1700" in ft)
check("facts: готовність і статус", "Готовність до тренувань" in ft and "Статус тренувань" in ft)
check("facts: порожня БД -> ''", GF.facts_text("2026-12-16", {}) == "")

# ── healthfull ──
HF.refresh = lambda: None
GF.local_today = lambda: "2026-12-16"
import healthai
healthai.facts_block = lambda *a, **k: "база"
healthai.analytics = lambda *a, **k: {}
AI = {"verdict": "Загальна картина нормальна.", "water": "Вода внесена частково.", "energy": "ok", "sleep": "ok",
      "training": "ok", "links": ["a"], "plan": ["p1", "p2"], "watch": ["w"]}
K.gemini_json = lambda *a, **k: dict(AI)
import truth
truth.verify = lambda p, ans, tag="x": ans
ai = HF.build_ai(HF.facts("2026-12-16", DB))
check("build_ai: структура", ai.get("verdict") and ai.get("plan") == ["p1", "p2"])
truth.verify = lambda p, ans, tag="x": ""
ai0 = HF.build_ai("x")
check("build_ai: truth відсікає все -> {}", ai0 == {})
truth.verify = lambda p, ans, tag="x": ans
K.gemini_json = lambda *a, **k: None
check("build_ai: AI мовчить -> {}", HF.build_ai("x") == {})
msgs = HF.render(DB, "2026-12-16", ai)
check("render: з AI", msgs and "📌" in msgs[0] and all(len(m) <= 3900 for m in msgs))
msgs = HF.render(DB, "2026-12-16", {})
check("render: без AI -> лише цифри + примітка", len(msgs) == 1 and "AI зараз не відповів" in msgs[0])
msgs = HF.render({}, "2026-12-16", {})
check("render: без даних", "поки немає" in msgs[0])

K.gemini_json = lambda *a, **k: dict(AI)
sent = []
HF.send_full(sender=lambda t, kb: sent.append((t, kb)) or True)
check("send_full: надсилає, кнопки на останньому", sent and sent[-1][1] and any("hrp_full" in b["callback_data"] for r in sent[-1][1] for b in r))

# ── handle / клавіатура healthreport ──
import healthreport as HR
check("healthreport.keyboard має hrp_full", any(b["callback_data"] == "hrp_full" for r in HR.keyboard("day") for b in r))
HF.send_full = lambda sender=None: True
check("healthreport.handle(hrp_full)", HR.handle("hrp_full").get("ok") is True)

# ── healthai._ext ──
GF.facts_text = lambda *a, **k: "ФАКТИ"
check("healthai._ext", "ФАКТИ" in healthai._ext())
GF.facts_text = lambda *a, **k: ""
check("healthai._ext порожній", healthai._ext() == "")

print("ALL OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
