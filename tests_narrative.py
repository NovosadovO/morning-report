import os, sys, json
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
os.environ["GEMINI_API_KEY"] = "k"
import ai_kit as K
import durable
import narrative as N

MEM = {}
durable.load = lambda name, local_path=None: MEM.get(name, {})
durable.save = lambda name, data, local_path=None, keep=400: MEM.__setitem__(name, json.loads(json.dumps(data))) or True
N._STATE = None

SENT = []
RESP = ["Місяць у Близнюках дає неспокій у думках, тож сьогодні варто не поспішати з рішеннями ввечері.",
        "Пульс спокою 52 — на два удари нижче за його норму за місяць, це гарний знак відновлення."]


def fake_post(url, body, timeout=0, tag="", max_retries=0):
    b = json.loads(body)
    SENT.append((tag, b["contents"][0]["parts"][0]["text"], b["generationConfig"]["maxOutputTokens"]))
    return {"candidates": [{"content": {"parts": [{"text": RESP[(len(SENT) - 1) % 2]}]}}]}

import monitor
monitor._gem_post = fake_post
K.GEMINI_KEY = "k"

# 1) домени
assert N.domain_of("healthai") == "health"
assert N.domain_of("healthext_a") == "health"
assert N.domain_of("run_insight") == "health"
assert N.domain_of("astro_ai") == "astro"
assert N.domain_of("astroreport_deep") == "astro"
assert N.domain_of("crypto_ai") is None
assert N.domain_of("") is None and N.domain_of(None) is None

# 2) директива додається для здоров'я, не додається для крипто
out = K.gemini_text("ПРОМПТ ЗДОРОВ'Я", max_tokens=500, tag="healthai")
tag, p1, mt1 = SENT[-1]
assert "ЯКІСТЬ ОПИСУ" in p1 and p1.startswith("ПРОМПТ ЗДОРОВ'Я"), p1[:200]
assert "ЛИШЕ дані Garmin" in p1
assert mt1 == 800, mt1                      # 500*1.4+100
assert "ОСТАННІ ТВОЇ ТЕКСТИ" not in p1      # історії ще нема
K.gemini_text("ПРОМПТ КРИПТО", max_tokens=500, tag="crypto_ai")
tag, pc, mtc = SENT[-1]
assert "ЯКІСТЬ ОПИСУ" not in pc and mtc == 500

# 3) попередній текст потрапляє в наступний промпт (здоров'я), астро окремо
K.gemini_text("ДРУГИЙ", max_tokens=500, tag="healthai")
p2 = SENT[-1][1]
assert "ОСТАННІ ТВОЇ ТЕКСТИ" in p2 and "Місяць у Близнюках" in p2
K.gemini_text("АСТРО", max_tokens=500, tag="astro_view")
pa = SENT[-1][1]
assert "ЛИШЕ транзити" in pa and "ОСТАННІ ТВОЇ ТЕКСТИ" not in pa   # історія астро порожня

# 4) ракурс ротується
a1 = [l for l in p1.split("\n") if l.startswith("• Ракурс")][0]
a2 = [l for l in p2.split("\n") if l.startswith("• Ракурс")][0]
assert a1 != a2

# 5) JSON-відповідь: у пам'ять йде найдовший текст, а не розмітка
N.remember("health", json.dumps({"a": "x", "text": "Довгий змістовний текст про сон і відновлення Олега за тиждень."}))
assert "Довгий змістовний" in MEM["narrative_state.json"]["health"]["texts"][-1]
# обрізаний JSON не ламає
N.remember("health", '{"text": "Обрізаний json з довгим текстом про пульс спокою і навантаження, що не зак')

# 6) історія обмежена
for i in range(20):
    N.remember("astro", f"Унікальний текст номер {i} достатньо довгий щоб пройти поріг довжини у сорок символів")
assert len(MEM["narrative_state.json"]["astro"]["texts"]) == N.KEEP
assert "номер 19" in MEM["narrative_state.json"]["astro"]["texts"][-1]

# 7) стан переживає «редеплой» (перезавантаження _STATE)
N._STATE = None
assert "номер 19" in N.directive("astro")

# 8) чужий домен і порожня відповідь
assert N.directive("crypto") == "" and N.boost(500, "crypto") == 500
N.remember("health", "")
N.remember("health", "коротко")

# 9) збій модуля narrative не ламає виклик
real = N.directive
N.directive = lambda d: (_ for _ in ()).throw(RuntimeError("boom"))
assert K.gemini_text("ПРОМПТ", max_tokens=300, tag="healthai")
N.directive = real
print("OK narrative")
