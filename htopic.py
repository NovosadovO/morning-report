"""htopic.py — книга тем здоров'я: одна й та сама тема не приходить двічі з різних джерел.

Запит Олега (31.12): «щоб не приходили одинакові по одній і тій самій темі; завжди різні;
рекомендації мають бути по всім даним здоров'я».

Проблема: порівняння тексту/чисел (outbox) не ловить, коли сон/HRV/вагу знову описують
інші модулі іншими словами (31.12: сон ×4, вага ×3, HRV ×2 за день).

Що робить (без AI, чисті правила):
  • classify(text) — які ЧИСЛОВІ теми здоров'я є в тексті (сон, HRV, пульс спокою, стрес,
    Body Battery, кроки, вага, біг, SpO2, дихання, VO2max, активність). Згадка без цифри не рахується.
  • gate_reason(text, ledger) — якщо УСІ теми тексту вже були (добові — раз на добу,
    денні — з паузою), повідомлення зайве. Комплексні звіти (≥4 тем, дашборд, тиждень) і
    тривоги (🔴/🚨/⚠️) не чіпаємо.
  • record(text, ledger) — запам'ятати теми надісланого.
  • directive_block(ledger) — для промпта AI: що сьогодні вже було (не повторювати навіть
    побіжно) і що ще НЕ покрито (вибрати одну з них, де є цифри).
Книга лежить у журналі outbox (d["ht"]) — без додаткових мережевих викликів.
"""
import re
from datetime import datetime, timedelta

TAG = "htopic"

# тема -> (підпис, години паузи або 0 = раз на місцеву добу)
TOPICS = {
    "sleep": ("сон", 0),
    "hrv": ("HRV", 0),
    "rhr": ("пульс спокою", 0),
    "weight": ("вага", 0),
    "spo2": ("SpO2 / кисень у крові", 0),
    "vo2": ("VO2max", 0),
    "resp": ("дихання", 0),
    "readiness": ("готовність до тренування", 0),
    "load": ("тренувальне навантаження / час відновлення", 0),
    "water": ("вода", 4),
    "stress": ("стрес", 4),
    "battery": ("Body Battery", 4),
    "steps": ("кроки", 5),
    "activity": ("калорії / хвилини активності", 6),
    "run": ("біг", 6),
}

_N = r"\d"
_RULES = {
    "sleep": [r"(?:\bсон\b|\bсну\b|\bсном\b|\bсні\b|спав\w*|спала)[^\n]{0,45}?" + _N,
              _N + r"[.,]?\d*\s*(?:год\w*|г)\s*(?:сну|сон)"],
    "hrv": [r"(?:hrv|варіабельн\w*)[^\n]{0,40}?" + _N],
    "rhr": [r"(?:пульс\w*\s+(?:у\s+)?спокою|пульс\w*\s+спокої|rhr|resting)[^\n]{0,40}?" + _N],
    "stress": [r"\bстрес\w*[^\n]{0,30}?" + _N],
    "battery": [r"(?:body\s*battery|боді\s*баттері|\bbb\b)[^\n]{0,30}?" + _N],
    "steps": [r"\bкрок\w*[^\n]{0,30}?" + _N, _N + r"[\d\s/]*\s*кроків"],
    "weight": [r"\bваг[аиуіо]\w*[^\n]{0,30}?" + _N, r"\d+[.,]?\d*\s*кг\b"],
    "run": [r"(?:\bбіг\w*|пробіж\w*|пробіг\w*)[^\n]{0,60}?\d+[.,]?\d*\s*км",
            r"\d+[.,]?\d*\s*км[^\n]{0,40}?(?:біг|пробіж|пробіг)"],
    "spo2": [r"(?:spo2|spo₂|сатурац\w*|насичення\s+кисн\w*)"],
    "vo2": [r"vo2\s*max[^\n]{0,20}?" + _N],
    "resp": [r"дихан\w*[^\n]{0,30}?" + _N],
    "readiness": [r"готовність\w*[^\n]{0,25}?" + _N, r"readiness[^\n]{0,25}?" + _N],
    "load": [r"(?:навантаженн\w*|training\s*load|час\s+відновленн\w*|recovery\s*time)[^\n]{0,30}?" + _N],
    "water": [r"\bвод[аиуіо]\w*[^\n]{0,30}?\d+[.,]?\d*\s*(?:мл|л\b)", r"\d+\s*мл\b"],
    "activity": [_N + r"[\d\s]*\s*ккал", r"хвилин\w*\s+(?:інтенсивн|активн)\w*[^\n]{0,20}?" + _N],
}
_RX = {k: [re.compile(p, re.I) for p in v] for k, v in _RULES.items()}

_ASTRO = re.compile(r"транзит|натал|🔮|астро|ретроград|асцендент|куспід", re.I)
_REPORT = re.compile(r"дашборд|трекінг|за тиждень|тижнев|тижня|місячн|за місяць|підсумок (?:тижня|місяця)", re.I)
_ALERT = ("🔴", "🚨", "⚠️")
MULTI = 4            # стільки тем = комплексний звіт, не чіпаємо
_TAG = re.compile(r"<[^>]+>")


def _clean(t):
    return _TAG.sub("", str(t or "")).replace("\xa0", " ")


def classify(text):
    """Множина тем із ЦИФРАМИ в тексті. Астро-тексти й порожні -> пусто."""
    t = _clean(text)
    low = t.lower()
    if len(low) < 25 or _ASTRO.search(low):
        return set()
    res = set()
    for name, rxs in _RX.items():
        if any(rx.search(low) for rx in rxs):
            res.add(name)
    return res


def _local_now(now=None):
    if now is not None:
        return now
    try:
        import tzclock
        return tzclock.local_now().replace(tzinfo=None)
    except Exception:
        return datetime.now()


def _ts(now):
    return now.isoformat(timespec="seconds")


def is_covered(topic, ledger, now=None):
    now = _local_now(now)
    ts = (ledger or {}).get(topic)
    if not ts:
        return False
    try:
        t = datetime.fromisoformat(str(ts))
    except Exception:
        return False
    hrs = TOPICS.get(topic, ("", 0))[1]
    if hrs == 0:
        return t.date() == now.date()
    return now - t < timedelta(hours=hrs) and t <= now + timedelta(minutes=5)


def _skip(text, topics):
    if len(topics) >= MULTI:
        return True
    if _REPORT.search(_clean(text).lower()):
        return True
    return False


def is_alert(text):
    return any(a in str(text) for a in _ALERT)


def gate_reason(text, ledger, now=None):
    """'' -> пропустити; інакше причина, чому повідомлення зайве (усі теми вже були)."""
    if is_alert(text):
        return ""
    topics = classify(text)
    if not topics or _skip(text, topics):
        return ""
    now = _local_now(now)
    if all(is_covered(t, ledger, now) for t in topics):
        names = ", ".join(TOPICS[t][0] for t in sorted(topics))
        when = ", ".join(sorted({str(ledger[t])[11:16] for t in topics}))
        return "тема здоров'я вже була (" + names + ") о " + when + " — не повторюю"
    return ""


def record(text, ledger, now=None):
    """Позначити теми надісланого тексту. Повертає True, якщо книга змінилась."""
    if ledger is None:
        return False
    topics = classify(text)
    if not topics or _skip(text, topics):
        return False
    now = _local_now(now)
    ch = False
    for t in topics:
        if not is_covered(t, ledger, now):       # не «продовжуємо» паузу побіжною згадкою
            ledger[t] = _ts(now)
            ch = True
    return ch


def state(ledger, now=None):
    """(вже_було, ще_не_покрито) — списки ключів тем."""
    now = _local_now(now)
    done = [k for k in TOPICS if is_covered(k, ledger, now)]
    todo = [k for k in TOPICS if k not in done]
    return done, todo


def directive_block(ledger=None, now=None):
    """Текст для промпта AI. '' якщо книга недоступна."""
    if ledger is None:
        ledger = get_ledger()
    if ledger is None:
        return ""
    done, todo = state(ledger, now)
    lines = ["", "━━━ ТЕМИ ЗДОРОВ'Я СЬОГОДНІ (запит Олега: не повторювати, охопити ВСІ дані) ━━━"]
    if done:
        lines.append("• Уже було в чаті — НЕ згадуй, навіть побіжно, ні числа, ні висновки: "
                     + ", ".join(TOPICS[k][0] for k in done) + ".")
    if todo:
        lines.append("• Ще НЕ покрито — обери ОДНУ з цих тем, по якій у даних вище є числа, "
                     "і зроби її головною (з порадою саме по ній): "
                     + ", ".join(TOPICS[k][0] for k in todo) + ".")
    lines.append("• Про відсутні дані не пиши взагалі (жодних «даних немає / запис відсутній»): "
                 "просто візьми тему, по якій дані є. Числа — лише з блоків вище.")
    return "\n".join(lines) + "\n"


def get_ledger():
    """Книга з журналу outbox (у пам'яті, без мережі)."""
    try:
        import outbox
        d = outbox._load()
        return d.setdefault("ht", {})
    except Exception:
        return None


def uncovered(now=None):
    """Чи лишились теми, яких сьогодні ще не було. None — книга недоступна."""
    led = get_ledger()
    if led is None:
        return None
    return state(led, now)[1]
