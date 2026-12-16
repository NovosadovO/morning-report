"""healthfull.py — AI-розбір УСІХ даних Garmin (вода, активність, стрес, Body Battery,
сон, готовність, навантаження, форма, прогноз забігів).

Запит Олега 16.12: «більше АІ по здоров'ю по усім даним, які є в Garmin
(наприклад про воду не було)».

Принцип: числа — з garmin_extra.json (збирає garmin_full) і health.json; код
малює детермінований блок «цифри», AI лише тлумачить і кожне речення проходить
truth.verify. Якщо AI мовчить — користувач отримує блок цифр без AI.

Команда /здоров_все (+ /вода). Кнопка «🔬 Усі дані Garmin» у звіті hrp_ (hrp_full).
"""
import re
from datetime import datetime, timedelta

import ai_kit as K
import garmin_full as GF

TAG = "healthfull"

_PROMPT = """Ти особистий аналітик здоров'я Олега (37 р., Кошице, бігун, змінний графік 06:00-18:00 / 18:00-06:00, ціль — 75 кг).
Нижче РЕАЛЬНІ дані з його Garmin (годинник Venu X1). Усі числа пораховані кодом.
{facts}

СУВОРО: використовуй ТІЛЬКИ числа й факти з тексту вище. Нічого не вигадуй: самопочуття, настрій, причини, діагнози.
Кореляція — не причина: формулюй «схоже на звʼязок». Якщо чогось не видно — «з даних не видно».
«Сьогодні» — день ще не закінчений: вода, кроки, калорії, стрес за сьогодні НЕповні — не роби висновків «мало», порівнюй вчорашній день і 7-денне середнє.
Вода: це лише те, що Олег вніс у Garmin Connect; відсутність запису ≠ «не пив» — пиши «внесено/не внесено».
Тлумач терміни Garmin простими словами (Training Readiness, acute/chronic load, load balance, Body Battery), без виправдань і кліше. Без привітань.
Формат — ТІЛЬКИ JSON:
{{"verdict":"2-3 речення: загальна картина організму за цими даними",
"water":"вода: скільки внесено vs ціль, регулярність за 7 днів, зв'язок з потом/активністю якщо видно; 2-3 речення",
"energy":"Body Battery + стрес + дихання/SpO2: що видно, 2-3 речення",
"sleep":"сон у деталях (структура, потреба, пробудження, темп. шкіри, режим); що виправити; 2-3 речення",
"training":"готовність, статус тренувань, навантаження acute/chronic, баланс легке/інтенсивне/анаеробне, VO2max/форма; що це означає для бігу; 3-4 речення",
"links":["зв'язки між показниками, лише якщо видно з чисел, до 3, кожен до 220 символів"],
"plan":["4-5 конкретних дій на 1-3 дні з числами з даних, кожна до 150 символів"],
"watch":["на що звернути увагу, до 2 пунктів"]}}"""


def _log(m):
    K.log(TAG, m)


def _esc(x):
    return K.esc(str(x))


def refresh():
    """Свіжі базові + розширені дані Garmin (тихо, зі своїм обмеженням частоти)."""
    try:
        import garmin_fresh
        garmin_fresh.ensure_fresh()
    except Exception as e:
        _log("ensure_fresh: " + str(e))
    try:
        db = GF.load()
        today = GF.local_today()
        rec = db.get(today)
        if not isinstance(rec, dict) or GF._age_min(rec) > 120:
            import garmin_sync
            garmin_sync.refresh_extra(force=True)
    except Exception as e:
        _log("refresh_extra: " + str(e))


# ─── детермінований блок цифр ────────────────────────────────────────────────

def water_history(db, today, n=7):
    out = []
    for d, v in GF._series(db, "water_ml", today, n):
        rec = db.get(d) if isinstance(db.get(d), dict) else None
        goal = rec.get("water_goal_ml") if rec else None
        if v is None:
            out.append((d, None, goal))
        else:
            out.append((d, v, goal))
    return out


def numbers_block(db, today) -> str:
    """HTML-блок «цифри» — без AI."""
    t = db.get(today) or {}
    y = db.get((datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")) or {}
    base = t or y
    L = []
    wh = water_history(db, today, 7)
    if any(v is not None for _, v, _ in wh):
        parts = []
        for d, v, goal in wh:
            if v is None:
                parts.append(f"{GF._dm(d)} —")
            else:
                parts.append(f"{GF._dm(d)} {v}" + (f"/{goal}" if goal else ""))
        L.append("💧 <b>Вода за 7 днів</b> (мл, випито/ціль): " + ", ".join(parts))
    if base.get("bb_wake") is not None or base.get("bb_low") is not None:
        L.append(f"🔋 Body Battery: на пробудженні {GF._fmt(base.get('bb_wake'))}, мінімум {GF._fmt(base.get('bb_low'))}, "
                 f"пік {GF._fmt(base.get('bb_high'))}")
    rd = (t.get("ready_morning") or t.get("ready_last") or y.get("ready_morning") or {})
    if rd.get("score") is not None:
        L.append(f"⚡ Готовність до тренувань: {GF._fmt(rd['score'])}/100 ({GF.READY_UA.get(rd.get('level'), '—')})")
    tl = GF.training_lines(base)
    for line in tl[:2]:
        L.append("🏃 " + _esc(line))
    if base.get("sleep_score") is not None:
        L.append(f"😴 Сон: оцінка {GF._fmt(base['sleep_score'])}, потреба {GF._hm(base.get('sleep_need_min'))}")
    if base.get("stress_avg") is not None:
        L.append(f"🧘 Стрес: середній {GF._fmt(base['stress_avg'])}")
    return "\n".join(L)


# ─── AI ──────────────────────────────────────────────────────────────────────

def facts(today=None, db=None) -> str:
    db = GF.load() if db is None else db
    today = today or GF.local_today()
    ex = GF.facts_text(today, db)
    base = ""
    try:
        import healthai
        base = "ОСНОВНІ ПОКАЗНИКИ (14 днів):\n" + healthai.facts_block(healthai.analytics(14))
    except Exception as e:
        _log("base facts: " + str(e))
    return (ex + ("\n\n" + base if base else "")).strip()


def build_ai(ft: str) -> dict:
    prompt = _PROMPT.format(facts=ft)
    try:
        data = K.gemini_json(prompt, max_tokens=2200, temperature=0.5, tag="healthfull", want="dict")
    except Exception as e:
        _log("ai: " + str(e))
        return {}
    if not isinstance(data, dict) or not str(data.get("verdict") or "").strip():
        return {}

    def ver(x, lim=520):
        x = str(x or "").strip()[:lim]
        if not x:
            return ""
        try:
            import truth
            x = (truth.verify(prompt, x, "healthfull") or "").strip()
        except Exception as e:
            _log("truth: " + str(e))
        return x

    out = {"verdict": ver(data.get("verdict"), 600)}
    for k in ("water", "energy", "sleep", "training"):
        out[k] = ver(data.get(k))
    for key, mx, lim in (("links", 3, 240), ("plan", 5, 170), ("watch", 2, 240)):
        v = data.get(key) or []
        if isinstance(v, str):
            v = [v]
        out[key] = [y for y in (ver(x, lim) for x in v[:mx]) if y]
    return out if out["verdict"] else {}


def render(db, today, ai) -> list:
    """-> [str] (кожен < 3900)."""
    head = f"🔬 <b>Garmin · усі дані</b> · {GF._dm(today)}"
    nb = numbers_block(db, today)
    if not nb:
        return [head + "\n\nУ Garmin поки немає розширених даних (вода, готовність, навантаження). "
                       "Вони підтягнуться при найближчому синку — спробуй за кілька хвилин."]
    parts = [head]
    try:
        import garmin_fresh, storage
        parts.append("<i>" + _esc(garmin_fresh.sync_line(storage.load_health() or {})) + "</i>")
    except Exception:
        pass
    parts += ["", nb]
    if not ai:
        parts.append("\n⚠️ AI зараз не відповів (або відповідь не пройшла перевірку фактів) — лише цифри з Garmin.")
        return ["\n".join(parts)]
    parts.append("\n📌 " + _esc(ai["verdict"]))
    for icon, title, key in (("💧", "Вода", "water"), ("🔋", "Енергія і стрес", "energy"),
                             ("😴", "Сон", "sleep"), ("🏃", "Тренування і форма", "training")):
        if ai.get(key):
            parts.append(f"\n{icon} <b>{title}</b>\n" + _esc(ai[key]))

    def sec(title, items):
        if items:
            parts.append(f"\n{title}\n" + "\n".join("• " + _esc(x) for x in items))
    sec("🔗 <b>Звʼязки</b>", ai.get("links"))
    sec("🎯 <b>План на 1–3 дні</b>", ai.get("plan"))
    sec("👀 <b>Увага</b>", ai.get("watch"))
    parts.append("\n<i>Числа — з Garmin Connect, AI лише тлумачить. Вода — те, що внесено вручну. Звʼязки — кореляції, не доведені причини.</i>")
    msgs, cur = [], ""
    for blk in "\n".join(parts).split("\n\n"):
        if len(cur) + len(blk) + 2 > 3700 and cur:
            msgs.append(cur)
            cur = blk
        else:
            cur = (cur + "\n\n" + blk) if cur else blk
    if cur:
        msgs.append(cur)
    return [m[:3900] for m in msgs]


def keyboard():
    return [[{"text": "📅 День", "callback_data": "hrp_day"}, {"text": "🗒 Тиждень", "callback_data": "hrp_week"}],
            [{"text": "🔄 Оновити", "callback_data": "hrp_full"},
             {"text": "🧠 Глибокий (тиждень)", "callback_data": "hrp_deep_week"}],
            [{"text": "📚 Розширений розбір + план", "callback_data": "hrp_ext"}]]


def send_full(sender=None) -> bool:
    refresh()
    db = GF.load()
    today = GF.local_today()
    ai = {}
    if db:
        ft = facts(today, db)
        ai = build_ai(ft) if ft else {}
    msgs = render(db, today, ai)
    send = sender or (lambda t, kb: K.send_card(t, kb, tag=TAG))
    ok = True
    for i, m in enumerate(msgs):
        ok = bool(send(m, keyboard() if i == len(msgs) - 1 else None)) and ok
    return ok


def handle(data):
    if (data or "") == "hrp_full":
        ok = send_full()
        return {"ok": ok, "text": "Надіслано" if ok else "Не вдалось надіслати"}
    return {"ok": False, "text": "Невідома дія"}
