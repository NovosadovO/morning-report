"""narrative.py — розширені, щоразу нові описи для здоров'я та астро.

Запит Олега (16.12): «більш розширений опис по здоров'ю та астро, не
прив'язувати до конкретних слів, кожне сповіщення має бути новим і цікавим,
але тільки по актуальних даних».

Що робить (без AI-рішень і без нових повідомлень — тільки якість тексту
наявних):
  • directive(domain) — додаток до промпта: глибше (що означає число, проти
    ЙОГО норми, зв'язок із життям — лише якщо є в даних), без шаблонних
    зачинів і заголовків, новий ракурс щоразу (ротація), + останні тексти
    цього домену, які НЕ повторювати ні словами, ні каркасом.
  • remember(domain, text) — пам'ятає останні тексти (durable, переживає
    редеплой).
  • domain_of(tag) — які AI-виклики сюди належать.
Підключено централізовано в ai_kit._gem_call і вручну в monitor._get_astro_ai_analysis.
Алерти (порогові) лишаються без AI — це тільки опис.
"""
import json
import re

TAG = "narrative"
STATE_NAME = "narrative_state.json"
KEEP = 6            # скільки останніх текстів домену пам'ятаємо
SNIP = 230          # скільки символів кожного показуємо AI

HEALTH_PREFIX = ("healthai", "hcoach", "healthext", "healthideas", "healthfull",
                 "healthreport", "garmin_insight", "garmin_weekly", "run_insight",
                 "garmin_news")
ASTRO_PREFIX = ("astro_ai", "astroreport", "astro_view", "astroaspects",
                "astro_journal")

ANGLES = {
    "health": [
        "тренд проти ЙОГО власної норми (7–30 днів), а не проти «загальних» норм",
        "відновлення: сон, HRV, пульс спокою, Body Battery — як вони пов'язані між собою сьогодні",
        "що змінилось порівняно з учора/минулим тижнем — одна найпомітніша зміна",
        "біг у контексті тижня: навантаження, темп, ЧСС, відновлення після останнього заходу",
        "найнезвичніша цифра дня і чому вона варта уваги (або чесно: все в нормі)",
        "стрес і Body Battery протягом дня — коли було важко, коли відновлювався",
        "зв'язок із зміною/календарем, якщо вони справді є в даних",
        "що дані дозволяють сказати про найближчі години (тільки з цифр, без прогнозів з повітря)",
    ],
    "astro": [
        "найточніший транзит і сфера життя (дім), яку він зачіпає",
        "що нове порівняно з учора — і лише воно",
        "швидкі планети (Місяць, Меркурій) проти повільних: який ритм дня вони задають",
        "зв'язок транзиту з реальним днем: календар, зміна, Garmin — якщо є в даних",
        "один аспект, розкритий глибоко, з одним практичним кроком",
        "ретроградність, ingress або фаза Місяця — лише якщо це справді є у фактах",
        "як сьогоднішній транзит торкається натальної планети і що це означає для Олега особисто",
    ],
}

_STATE = None


def domain_of(tag):
    t = str(tag or "")
    if t.startswith(HEALTH_PREFIX):
        return "health"
    if t.startswith(ASTRO_PREFIX):
        return "astro"
    return None


def _load():
    global _STATE
    if _STATE is None:
        try:
            import durable
            d = durable.load(STATE_NAME)
        except Exception:
            d = {}
        _STATE = d if isinstance(d, dict) else {}
    return _STATE


def _save():
    try:
        import durable
        durable.save(STATE_NAME, _STATE or {})
    except Exception:
        pass


def _gist(text, n=SNIP):
    t = re.sub(r"<[^>]+>", "", str(text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    return t[:n]


def _text_from(raw):
    """З відповіді (текст або JSON) дістає найдовший змістовний рядок."""
    s = str(raw or "").strip()
    if not s:
        return ""
    if s[:1] in "{[":
        try:
            obj = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.M))
            best = []

            def walk(o):
                if isinstance(o, str):
                    best.append(o)
                elif isinstance(o, dict):
                    for v in o.values():
                        walk(v)
                elif isinstance(o, list):
                    for v in o:
                        walk(v)
            walk(obj)
            best = [b for b in best if len(b) > 40]
            return max(best, key=len) if best else ""
        except Exception:
            pass
        # обрізаний/кривий JSON — беремо довгі рядкові значення регексом
        vals = re.findall(r'"([^"]{40,})"', s)
        return max(vals, key=len) if vals else ""
    return s


def remember(domain, raw):
    if domain not in ANGLES:
        return
    g = _gist(_text_from(raw))
    if len(g) < 40:
        return
    st = _load()
    rec = st.setdefault(domain, {"texts": [], "n": 0})
    if rec["texts"] and rec["texts"][-1] == g:
        return
    rec["texts"] = (rec.get("texts") or [])[-(KEEP - 1):] + [g]
    _save()


def _topics_block(domain):
    """Книга тем здоров'я (htopic): що вже було сьогодні і що ще не покрито."""
    if domain != "health":
        return ""
    try:
        import htopic
        return htopic.directive_block()
    except Exception:
        return ""


def directive(domain):
    """Додаток до промпта. '' для чужих доменів."""
    if domain not in ANGLES:
        return ""
    st = _load()
    rec = st.setdefault(domain, {"texts": [], "n": 0})
    angles = ANGLES[domain]
    i = int(rec.get("n", 0)) % len(angles)
    rec["n"] = int(rec.get("n", 0)) + 1
    prev = [t for t in (rec.get("texts") or []) if t][-KEEP:]
    prev_block = ""
    if prev:
        prev_block = ("\nОСТАННІ ТВОЇ ТЕКСТИ ТАКОГО РОДУ (НЕ повторюй ні слів, ні зачину, "
                      "ні каркаса, ні порядку думок; новий кут і нова подача):\n"
                      + "\n".join(f"— {t}" for t in prev) + "\n")
    who = ("Здоров'я: ЛИШЕ дані Garmin із блоків вище." if domain == "health"
           else "Астро: ЛИШЕ транзити/дати/аспекти з блоків вище.")
    return (
        "\n\n━━━ ЯКІСТЬ ОПИСУ (запит Олега) ━━━\n"
        "• Пиши розгорнутіше й змістовніше, ніж зазвичай (приблизно на третину–половину): "
        "не лише ЩО за число/аспект, а що воно означає саме для Олега, проти ЙОГО норми, "
        "і до чого це може бути дотичним у його дні — лише якщо це видно з даних.\n"
        "• Жодних шаблонних зачинів, готових формул і однакових заголовків; кожен текст "
        "будується по-новому — інший перший рядок, інша структура, інший ритм речень.\n"
        "• Цікаво: знайди в даних те, що справді варто помітити (контраст, зсув, "
        "несподіваний зв'язок), і почни з нього. Без води й загальних порад.\n"
        f"• Ракурс цього разу (якщо в даних для нього є підстава; ні — обери інший, де є): {angles[i]}.\n"
        f"• {who} Кожне число/дата — з даних. Чого немає — не вигадуй і не згадуй; "
        "про відсутні дані не пиши («запис відсутній», «даних немає») — бери те, що є.\n"
        "• Формат відповіді (JSON чи текст), задані поля й HTML-розмітку не змінюй."
        + prev_block + _topics_block(domain)
    )


def boost(max_tokens, domain):
    """Розширений текст потребує більше токенів (з запасом, щоб не різало JSON)."""
    if domain not in ANGLES:
        return max_tokens
    try:
        return min(int(max_tokens * 1.4) + 100, 3600)
    except Exception:
        return max_tokens
