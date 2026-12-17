"""
tomorrow.py — ПРАВДА ПРО «ЗАВТРА» (запит Олега 17.12).

Проблема: у вечірньому підсумку AI написав «завтра о 08:30 автосервіс» — але
автосервіс був СЬОГОДНІ (подія вже минула), а на завтра в календарі його немає.
Причини: (1) у промпт потрапляв список подій сьогодні без позначки «вже минуло»,
(2) блок «події завтра» був зламаний і порожній, (3) зміна завтра не передавалась,
і AI вигадав «вночі на зміну» з профілю.

Цей модуль дає:
  facts()            — реальні події завтра / вже минулі сьогодні / зміна завтра
  facts_text()       — блок для промпту, що ЯВНО каже «завтра: нічого», якщо так
  tomorrow_issues()  — детермінована перевірка тексту: подія з іншого дня не може
                       стояти поруч зі словом «завтра»; зміна «завтра» мусить
                       збігатись з календарем.
Без AI-викликів.
"""

import re
from datetime import timedelta

TAG = "tomorrow"
_WD = ["понеділок", "вівторок", "середа", "четвер", "п'ятниця", "субота", "неділя"]


def _events():
    """None = календар недоступний; список = реальні дані."""
    import calendar_watch as cw
    return cw._raw_events(hours_ahead=96, hours_back=30)


def _now():
    import ai_kit as K
    return K.now().replace(tzinfo=None)


def _shift_kind(title, start):
    try:
        import context as C
        return C._classify_event_shift(title, start)
    except Exception:
        low = (title or "").lower()
        if "ніч" in low:
            return "night"
        if "ран" in low:
            return "early"
        return None


def facts(now=None):
    """-> dict або None, якщо календар недоступний."""
    evs = _events()
    if evs is None:
        return None
    n = now or _now()
    today = n.date()
    tom = today + timedelta(days=1)
    out = {"now": n, "today": today, "tomorrow": tom, "tomorrow_events": [],
           "today_passed": [], "today_left": [], "tomorrow_shift": set(),
           "all": evs}
    for e in evs:
        d = e["start"].date()
        if e["shift"]:
            if d == tom:
                k = _shift_kind(e["title"], e["start"])
                out["tomorrow_shift"].add(k or "unknown")
            continue
        if e["routine"]:
            continue
        if d == tom:
            out["tomorrow_events"].append(e)
        elif d == today:
            if not e["allday"] and e["end"] <= n:
                out["today_passed"].append(e)
            elif not e["allday"]:
                out["today_left"].append(e)
    return out


def _fmt(e):
    when = "весь день" if e["allday"] else e["start"].strftime("%H:%M")
    return f"{when} {e['title']}"


_SHIFT_UA = {"night": "нічна", "early": "рання", "unknown": "зміна (тип не вказано)"}


def facts_text(now=None):
    """Блок для AI-промпту. Завжди явний: що завтра, що вже минуло."""
    f = facts(now)
    if f is None:
        return ("КАЛЕНДАР НЕДОСТУПНИЙ — про події та зміну завтра нічого не стверджуй "
                "і не згадуй (даних немає).")
    tom = f["tomorrow"]
    head = f"ЗАВТРА ({_WD[tom.weekday()]} {tom.strftime('%d.%m')})"
    parts = []
    if f["tomorrow_events"]:
        parts.append(head + " події в календарі: " + "; ".join(_fmt(e) for e in f["tomorrow_events"][:6]))
    else:
        parts.append(head + ": подій у календарі НЕМАЄ (не вигадуй жодної)")
    if f["tomorrow_shift"]:
        parts.append("зміна завтра за календарем: "
                     + ", ".join(sorted(_SHIFT_UA.get(k, k) for k in f["tomorrow_shift"])))
    else:
        parts.append("зміни завтра в календарі НЕМАЄ (не пиши про зміну завтра)")
    if f["today_passed"]:
        parts.append("СЬОГОДНІ ВЖЕ ВІДБУЛОСЬ (це МИНУЛЕ, НЕ переносити на завтра): "
                     + "; ".join(_fmt(e) for e in f["today_passed"][:6]))
    return " | ".join(parts)


# ─── ПЕРЕВІРКА ТЕКСТУ ────────────────────────────────────────────────────────

_SENT_SPLIT = re.compile(r"(?<=[.!?…])\s+|\n+")
_TOM_RE = re.compile(r"(?<![а-яіїєґ])завтра(?![а-яіїєґ])|(?<![а-яіїєґ])завтрашн", re.I)
_SHIFT_RE = re.compile(r"(на зміну|змін[аиу]\b|на роботу|на завод|в нічну|у нічну|в ранню|у ранню)", re.I)
_NIGHT_RE = re.compile(r"(нічн|вночі|на ніч)", re.I)
_EARLY_RE = re.compile(r"(ранн|вранці|з ранку|рано)", re.I)
_WORD_RE = re.compile(r"[а-яіїєґa-z0-9']{5,}", re.I)
_TIME_RE = re.compile(r"(?<!\d)(\d{1,2})[:.](\d{2})(?!\d)")


def _stems(title):
    return {w.lower()[:5] for w in _WORD_RE.findall(title or "")
            if not w.isdigit()}


_DAYWORDS = (
    (re.compile(r"(?<![а-яіїєґ])сьогодні(?![а-яіїєґ])", re.I), 0, "сьогодні"),
    (re.compile(r"(?<![а-яіїєґ])вчора(?![а-яіїєґ])", re.I), -1, "вчора"),
    (re.compile(r"(?<![а-яіїєґ])післязавтра(?![а-яіїєґ])", re.I), 2, "післязавтра"),
)
_ANYDAY_RE = re.compile(r"(завтра|завтрашн|сьогодні|вчора|післязавтра)", re.I)


def _stem_hits(title, sl):
    st = _stems(title)
    if not st:
        return False
    hit = sum(1 for x in st if x in sl)
    return hit >= max(1, (len(st) + 1) // 2)


def _other_day_issue(s, f):
    """«сьогодні/вчора/післязавтра» + подія, яка за календарем в інший день."""
    found = [(delta, w) for rx, delta, w in _DAYWORDS if rx.search(s)]
    if len(found) != 1 or _TOM_RE.search(s):
        return None
    delta, word = found[0]
    claimed = f["today"] + timedelta(days=delta)
    sl = s.lower()
    named = [e for e in f["all"] if not e["routine"] and not e["shift"] and _stem_hits(e["title"], sl)]
    if not named or any(e["start"].date() == claimed for e in named):
        return None
    e = named[0]
    return (f"подія «{e['title'][:40]}» у календарі {e['start'].strftime('%d.%m')} "
            f"({_WD[e['start'].weekday()]}), а не {word} ({claimed.strftime('%d.%m')}): «{s.strip()[:80]}»")


_TODAYISH = re.compile(r"(сьогодні|сьогоднішн|вчора|зараз|цієї ночі|цієї зміни|сьогодні вночі)", re.I)


def _scan(answer, now=None):
    """-> (sentences, [(index, issue)]). Речення вважається «про завтра», якщо в ньому
    є «завтра», або попереднє було про завтра і саме воно не прив'язане до
    сьогодні/вчора/зараз (так було в реальному випадку: «Завтра п'ятниця… Вночі на
    зміну…» — друге речення без слова «завтра», але теж про завтра)."""
    sents = [x for x in _SENT_SPLIT.split(answer or "") if x and x.strip()]
    if not sents or not _ANYDAY_RE.search(answer):
        return sents, []
    try:
        f = facts(now)
    except Exception:
        return sents, []
    if f is None:
        return sents, []
    tom = f["tomorrow"]
    found = []
    tom_stems, tom_times = set(), set()
    for e in f["tomorrow_events"]:
        tom_stems |= _stems(e["title"])
        tom_times.add(e["start"].strftime("%H:%M"))
    other = [e for e in f["all"]
             if not e["routine"] and not e["shift"] and e["start"].date() != tom]
    prev_tom = False
    for i, s in enumerate(sents):
        _od = _other_day_issue(s, f)
        if _od:
            found.append((i, _od))
            prev_tom = False
            continue
        explicit = bool(_TOM_RE.search(s))
        about_tom = explicit or (prev_tom and not _TODAYISH.search(s))
        prev_tom = about_tom
        if not about_tom:
            continue
        sl = s.lower()
        hit = None
        for e in other:
            st = _stems(e["title"]) - tom_stems
            tm = e["start"].strftime("%H:%M")
            named = any(x in sl for x in st) if st else False
            timed = False
            if not e["allday"] and tm not in tom_times:
                for m in _TIME_RE.finditer(s):
                    if f"{int(m.group(1)):02d}:{m.group(2)}" == tm:
                        timed = True
            if named or (timed and not st):
                hit = e
                break
        if hit and explicit:
            d = hit["start"]
            rel = "СЬОГОДНІ" if d.date() == f["today"] else d.strftime("%d.%m")
            past = " (вже минула)" if (d.date() == f["today"] and not hit["allday"]
                                       and hit["end"] <= f["now"]) else ""
            found.append((i, f"подія «{hit['title'][:40]}» не завтра, а {rel}{past}: «{s.strip()[:80]}»"))
            continue
        if _SHIFT_RE.search(s):
            ts = f["tomorrow_shift"]
            if not ts:
                found.append((i, "зміни завтра в календарі немає, а текст про неї: «"
                              + s.strip()[:80] + "»"))
                continue
            kinds = {k for k in ts if k != "unknown"}
            if kinds and "unknown" not in ts:
                if _NIGHT_RE.search(s) and "night" not in kinds:
                    found.append((i, "завтра в календарі не нічна зміна: «" + s.strip()[:80] + "»"))
                elif _EARLY_RE.search(s) and "early" not in kinds and not _NIGHT_RE.search(s):
                    found.append((i, "завтра в календарі не рання зміна: «" + s.strip()[:80] + "»"))
    return sents, found


def tomorrow_issues(answer, now=None):
    """Претензії до речень про «завтра». Порожній список = суперечностей з календарем
    не знайдено (або календар недоступний — тоді не перевіряємо)."""
    if not answer or not _ANYDAY_RE.search(answer):
        return []
    return [m for _, m in _scan(answer, now)[1]][:4]


def strip_lies(answer, now=None):
    """Прибирає речення про «завтра», що суперечать календарю.
    Повертає (текст, скільки прибрано). Без ліміту довжини: краще коротше, ніж неправда."""
    if not answer or not _ANYDAY_RE.search(answer):
        return answer, 0
    sents, found = _scan(answer, now)
    bad = {i for i, _ in found}
    keep = [x.strip() for i, x in enumerate(sents) if i not in bad]
    return " ".join(keep).strip(), len(bad)
