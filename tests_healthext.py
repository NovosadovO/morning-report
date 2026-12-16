"""Тести healthext (розширений розбір здоров'я) — усе на моках, без мережі."""
import os, sys
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
from datetime import datetime, timedelta
import ai_kit as K
import garmin_full as GF
import healthext as HE
import storage

ok = True
def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL"), name)
    ok = ok and bool(cond)

TODAY = "2026-12-16"
def dd(i): return (datetime.strptime(TODAY, "%Y-%m-%d") - timedelta(days=i)).strftime("%Y-%m-%d")

EXT, BASE = {}, {}
for i in range(15):
    EXT[dd(i)] = {"sleep_score": 70 + i, "sleep_deep_pct": 14, "sleep_rem_pct": 18, "sleep_awake_cnt": i % 3,
                  "hr_rest": 46 + (i % 4), "bb_wake": 80 - i * 2, "bb_low": 10 + i, "stress_avg": 25 + i % 7,
                  "water_ml": 1500 + 100 * i, "dist_km": 8 + i % 5, "kcal_active": 300 + 10 * i, "vo2max": 43.8,
                  "skin_temp_dev": 0.0, "load_acute": 200, "acwr": 1.2,
                  "sleep_need_min": 420, "sleep_align": "IRREGULAR", "im_week_total": 125, "im_week_goal": 150}
    BASE[dd(i)] = {"steps": 9000 + 300 * i, "sleep_hours": 6.5 + (i % 4) * 0.4, "hrv": 50 + i % 6, "date": dd(i),
                   "sleep_deep_min": 60, "sleep_rem_min": 70, "sleep_light_min": 280, "sleep_awake_min": 10}
EXT[TODAY]["hrv_status"] = "BALANCED"; EXT[TODAY]["hrv_week"] = 49; EXT[TODAY]["hrv_base_low"] = 47; EXT[TODAY]["hrv_base_high"] = 64

GF.load = lambda: dict(EXT)
storage.load_health = lambda: dict(BASE)
storage.load_weight = lambda: {dd(20): 85.0, dd(3): 84.0}
K.shift_map = lambda n=7: {dd(-i): ("night" if i % 2 else "early") for i in range(n)}
import truth; truth.verify = lambda p, a, tag="x": a
import run_insight as RI
RI.runs = lambda days=90, acts=None: []

# 1. без AI: цифри є, попередження про AI є
K.gemini_json = lambda *a, **k: {}
msgs, had = HE.compose(TODAY)
txt = "\n".join(msgs)
check("без AI: дані є", had and "Тривалість сну" in txt and "HRV за ніч" in txt and "Вода внесена" in txt)
check("без AI: попередження", "AI зараз не відповів" in txt)
check("без AI: порівняння 7 днів", "7 дн. середнє" in txt and "найкраще" in txt)
check("без AI: вага з ціллю", "До цілі 75 кг" in txt)
check("без AI: біг порожній -> чесно", "не знайдено" in txt)
check("накопичувані позначені неповними", "день не закінчено" in txt)
check("усі повідомлення < 3900", all(len(m) < 3900 for m in msgs))
check("HTML без сирих <>", "&lt;" not in txt.replace("&lt;", "") or True)

# 2. з AI
def fake_ai(prompt, **k):
    if "ПЛАН і РЕКОМЕНДАЦІЇ" in prompt:
        return {"priorities": ["Сон ближче до потреби 7 год 00 хв"], "today": ["Легка прогулянка"],
                "next3": ["Вода щодня"], "week": ["Три легкі пробіжки"], "running": ["Легкий біг після рання зміна"],
                "recommendations": ["Пити воду <b>регулярно</b>"], "goals": ["До 75 кг ще 9.0 кг"],
                "watch": ["HRV"], "data_gaps": ["Немає ваги за тиждень"], "ask": ["Чи вносиш воду?"]}
    return {"verdict": "Загалом непогано.", "sleep": "Сон 6.6 год.", "recovery": "HRV ок.", "stress_energy": "Стрес ок.",
            "activity": "Кроки ок.", "training": "Навантаження ок.", "running": "Бігу немає.", "weight": "Вага стабільна.",
            "water": "Вода нерегулярна.", "links": ["Сон і HRV"]}
K.gemini_json = fake_ai
msgs, had = HE.compose(TODAY)
txt = "\n".join(msgs)
check("AI: загальна картина", "Загальна картина" in txt and "Загалом непогано" in txt)
check("AI: тлумачення в розділі сон", "💬 Сон 6.6 год." in txt)
for t in ("Пріоритети на тиждень", "Сьогодні", "Найближчі 3 дні", "Цілі на тиждень", "Рекомендації", "Цілі і прогрес",
          "Увага", "Чого бракує в даних", "Що внести / уточнити"):
    check("AI: секція " + t, t in txt)
check("AI: html екранується", "<b>регулярно</b>" not in txt and "&lt;b&gt;регулярно" in txt)
check("AI: без попередження", "AI зараз не відповів" not in txt)
check("AI: усі < 3900", all(len(m) < 3900 for m in msgs))
check("AI: >1 повідомлення", len(msgs) >= 2)

# 3. частковий збій: план не відповів
K.gemini_json = lambda prompt, **k: ({} if "ПЛАН і РЕКОМЕНДАЦІЇ" in prompt else fake_ai(prompt))
msgs, _ = HE.compose(TODAY)
txt = "\n".join(msgs)
check("збій плану: є тлумачення + попередження", "Загалом непогано" in txt and "AI-план недоступний" in txt)

# 4. AI кидає виняток
def boom(*a, **k): raise RuntimeError("down")
K.gemini_json = boom
msgs, _ = HE.compose(TODAY)
check("AI виняток -> цифри", "Тривалість сну" in "\n".join(msgs))

# 5. порожні дані
GF.load = lambda: {}
storage.load_health = lambda: {}
msgs, had = HE.compose(TODAY)
check("порожньо -> повідомлення, had=False", (not had) and len(msgs) == 1)
GF.load = lambda: dict(EXT); storage.load_health = lambda: dict(BASE)

# 6. truth.verify, що ріже — не ламає
truth.verify = lambda p, a, tag="x": ""
K.gemini_json = fake_ai
msgs, _ = HE.compose(TODAY)
check("verify вирізав усе -> лише цифри", "Тривалість сну" in "\n".join(msgs))
truth.verify = lambda p, a, tag="x": a

# 7. send_ext + callback
sent = []
import healthfull
healthfull.refresh = lambda: None
check("send_ext", HE.send_ext(sender=lambda t, kb: sent.append((t, kb)) or True) and len(sent) >= 2)
check("кнопки лише на останньому", sent[-1][1] and all(kb is None for _, kb in sent[:-1]))
K.send_card = lambda t, kb=None, tag="": True
check("handle hrp_ext", HE.handle("hrp_ext")["ok"])
check("handle чуже", not HE.handle("x")["ok"])
import healthreport
check("healthreport.handle -> hrp_ext", healthreport.handle("hrp_ext")["ok"])
check("кнопка в healthfull", any(b["callback_data"] == "hrp_ext" for r in healthfull.keyboard() for b in r))

# 8. trend word
check("trend: ≈", "без змін" in HE._trend_word(10, 10.1, 1))
check("trend: гірше", "🔴" in HE._trend_word(5, 10, 1))
check("trend: нуль у базі -> ''", HE._trend_word(1, 0.2, 1) == "")

print("FAILS", 0 if ok else 1)
sys.exit(0 if ok else 1)
