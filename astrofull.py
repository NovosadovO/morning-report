"""
astrofull.py — ПОВНИЙ АСТРО-ЗВІТ ТІЛЬКИ З НАТАЛУ + ТРАНЗИТІВ (запит Олега 27.12).

«Астро звіти виключно з даних натальної карти та транзитної. Всі аспекти дня та
головні аспекти місяця чи року. Аналіз і трактування. Що це означає для мене
враховуючи в яких домах у моїй карті.»

ЧЕСНО ПРО ДЖЕРЕЛО: Sotis — офлайн-програма, API в неї немає, бот до неї не
підключається. Усе рахується тут же: Swiss Ephemeris (kerykeion), Плацидус,
натал 22.09.1989 02:52 Львів. У звіті про Sotis як про джерело НЕ сказано.

ЩО ВХОДИТЬ (і більше нічого — ні календаря, ні Garmin, ні розкладу змін):
  • ДЕНЬ: УСІ аспекти транзит→натал (включно з ASC і MC), Місяць→натал по годинах,
    Місяць→транзитні планети, транзит↔транзит. Для кожного: знак, градус,
    ДІМ транзитної планети і ДІМ натальної точки, орб, зближення/розходження,
    вікно дії, дата точності.
  • МІСЯЦЬ і РІК (ковзні вікна від сьогодні: 30 і 365 днів): головні аспекти,
    нові/повні місяці (з домом), затемнення, станції, входи, повільні планети
    по домах і коли вони змінять дім.
  • ТРАКТУВАННЯ: детерміноване (з бази) працює завжди; AI лише розгортає
    трактування в 3 речення про дім транзитної планети + дім натальної точки.
    Кожен фрагмент AI проходить перевірку: дати й час — лише з фактів,
    номери домів — лише з фактів цього аспекту, потім truth.verify.

API:
    day_html(d=None, ai=True)        -> [str]   розділ «день»
    long_html(d=None, ai=True)       -> [str]   розділи «місяць» + «рік»
    daily_html(local_hour=None)      -> str     для monitor (ранок: усе; вечір: решта дня + завтра)
    send_full(kind="full")           -> bool    /астро_все
"""

import re
from datetime import timedelta

import ai_kit as K
import astroreport as A
import astroaspects as AA
import astro_houses as AH

TAG = "astrofull"

MAX_TN_DAY = 24      # скільки аспектів транзит→натал за добу показуємо (усі в орбі, за важливістю)
AI_DAY = 10          # скільки з них розгортає AI
MAX_TT = 6
MAX_MT = 8
MONTH_N = 8
YEAR_N = 8
MONTH_DAYS = 30
YEAR_DAYS = 365
SLOW = ("jupiter", "saturn", "uranus", "neptune", "pluto")
ASP_WORD = {0: "Кон'юнкція", 60: "Секстиль", 90: "Квадрат", 120: "Трин", 180: "Опозиція"}
FOOTER = ("<i>Розрахунок за твоїми натальними даними (22.09.1989 02:52, Львів) і транзитами: "
          "Swiss Ephemeris, доми Плацидус. Астрологія — про тенденції, не гарантії.</i>")


def _log(m):
    K.log(TAG, m)


def _e(x):
    return K.esc(str(x))


# ───────────────────────────── дані: доми, знаки ─────────────────────────────
def _tctx(t, d):
    lon, retro = A.pos(d)[t]
    return {"sign": A.sign_of(lon), "deg": A.deg_in_sign(lon), "retro": bool(retro), "house": A.house_of(lon)}


def _nctx(n):
    lon = A.natal()["lons"][n]
    return {"sign": A.sign_of(lon), "deg": A.deg_in_sign(lon), "house": A.house_of(lon)}


def _h(h):
    return f"{h}-й дім ({A.HOUSE[h]})"


def _hin(h):
    return f"{h}-му домі ({A.HOUSE[h]})"


def _natal_name(n):
    return {"asc": "Асцендент (куспіда 1-го дому)", "mc": "MC (куспіда 10-го дому)"}.get(n, A.PL_UA[n])


def _tone(ang):
    return AH.ASPECT_TONE[ASP_WORD[ang]][1]


def _rx(retro):
    return " ℞" if retro else ""


def _fd(x):
    return x.strftime("%d.%m.%Y")


def win(ep):
    """Період дії з повними датами (з роком) — без двозначності."""
    a = "раніше" if ep["open_s"] else _fd(ep["start"])
    b = "далі" if ep["open_e"] else _fd(ep["end"])
    return f"{a} – {b}"


def exact_full(ep, d=None):
    """Усі точності аспекту з роком; минулі позначені."""
    d = d or A.local_today()
    ex = ep["exact"]
    if ex:
        ds = ", ".join(_fd(x) + (" (було)" if x < d else "") for x in ex[:4])
        return "точний " + ds + (" (℞-прохід)" if len(ex) > 1 else "")
    if ep["min_dev"] < 0.3:
        return f"майже точний {_fd(ep['peak'])} (орб {ep['min_dev']:.1f}°)"
    return f"пік {_fd(ep['peak'])} (до точного не доходить, мін. орб {ep['min_dev']:.1f}°)"


def _exact_in(ep, s, e, year=None):
    """Точні дати ТІЛЬКИ в межах вікна [s,e]; якщо там точності немає — чесно кажемо де вона."""
    ex = [x for x in ep["exact"] if s <= x <= e]
    if ex:
        return "точний " + ", ".join(_fd(x) for x in ex[:4]) + (" (℞-прохід)" if len(ex) > 1 else "")
    if ep["exact"]:
        return "у цьому вікні точності немає (точний " + ", ".join(_fd(x) for x in ep["exact"][:3]) + ")"
    if s <= ep["peak"] <= e:
        if ep["min_dev"] < 0.3:
            return f"майже точний {_fd(ep['peak'])} (орб {ep['min_dev']:.1f}°)"
        return f"пік {_fd(ep['peak'])} (до точного не доходить, мін. орб {ep['min_dev']:.1f}°)"
    return f"у цьому вікні точності немає (пік {_fd(ep['peak'])})"


def _phase(ep, d):
    t = AA._phase_txt(ep, d)
    return t if d == A.local_today() else t.replace("сьогодні", "цього дня")


# ───────────────────────────── ДЕНЬ: розрахунок ─────────────────────────────
def day_items(d):
    """Усі аспекти доби: [{kind: tn|mn|mt|tt, ...}] у порядку важливості/часу."""
    eps = A._merge_eps([x for x in A.episodes_for(d, d) if A.in_range(x, d, d)])
    tn = []
    for ep in eps:
        dev = A.in_range(ep, d, d).get(d)
        if dev is None:
            continue
        score = ep["weight"] * (1.0 - dev / ep["orb"]) * (1.15 if d in ep["exact"] else 1.0)
        tn.append((score, ep, dev))
    tn.sort(key=lambda x: (-x[0], A.label(x[1])))
    items = [{"kind": "tn", "ep": ep, "dev": dev, "nature": ep["nature"], "score": sc}
             for sc, ep, dev in tn[:MAX_TN_DAY]]
    cut = max(0, len(tn) - MAX_TN_DAY)
    moon, ing = A.moon_today(d)
    for m in moon:
        items.append({"kind": "mn", "n": m["n"], "ang": m["ang"], "time": m["time"],
                      "nature": m["nature"], "dev": 0.0})
    tt = AA._transit_transit(d)
    mt = sorted([x for x in tt if x["kind"] == "mt"], key=lambda x: x["time"])[:MAX_MT]
    pp = sorted([x for x in tt if x["kind"] == "tt"], key=lambda x: x["dev"])[:MAX_TT]
    items += mt + pp
    for i, it in enumerate(items):
        it["i"] = i
    return {"items": items, "cut": cut, "ing": ing}


def _tn_houses(it, d):
    ep = it["ep"]
    return _tctx(ep["t"], d), _nctx(ep["n"])


def house_line(it, d):
    """📍-рядок: де транзитна планета і де натальна точка (знак, градус, дім)."""
    ep = it["ep"]
    tc, nc = _tn_houses(it, d)
    nn = _natal_name(ep["n"])
    return (f"транзитний {A.PL_UA[ep['t']]}: {tc['sign']} {tc['deg']}°{_rx(tc['retro'])}, {_h(tc['house'])} → "
            f"натальний {nn}: {nc['sign']} {nc['deg']}°, {_h(nc['house'])}")


def det_meaning(it, d):
    """Детерміноване трактування (без AI): база + дім транзитної планети + дім натальної точки."""
    ep = it["ep"]
    tc, nc = _tn_houses(it, d)
    T = A.PL_UA[ep["t"]]
    base = AA.base_text(it)
    eff = AH.PLANET_IN_HOUSE.get(T, "")
    s = (f"{base} Транзитний {T} зараз у {_hin(tc['house'])}" + (f": він {eff}" if eff else "") + ". "
         f"Він зачіпає натальний {_natal_name(ep['n'])} у {_hin(nc['house'])} — {_tone(ep['ang'])}.")
    return s


def fact_tn(it, d):
    """Рядок фактів для AI (усе пораховано кодом)."""
    ep = it["ep"]
    tc, nc = _tn_houses(it, d)
    return (f"{A.label(ep)} [{A.NATURE_WORD[ep['nature']]}], орб у цей день {it['dev']:.1f}°, {_phase(ep, d)}, "
            f"діє {win(ep)}, {exact_full(ep, d)}; "
            f"транзитний {A.PL_UA[ep['t']]} ({A.THEME[ep['t']]}){_rx(tc['retro'])} у {tc['sign']} {tc['deg']}°, "
            f"{_h(tc['house'])}; натальний {_natal_name(ep['n'])} ({A.THEME[ep['n']]}) у {nc['sign']} {nc['deg']}°, "
            f"{_h(nc['house'])}")


def _allowed_houses(it, d):
    tc, nc = _tn_houses(it, d)
    return {tc["house"], nc["house"]}


# ───────────────────────────── ДОВГІ ВІКНА: розрахунок ─────────────────────────────
def _score_in(ep, s, e):
    inr = A.in_range(ep, s, e)
    best = min(inr.values())
    ex = [x for x in ep["exact"] if s <= x <= e]
    return ep["weight"] * (1.0 - best / ep["orb"]) * (1.15 if ex else 1.0) * (min(len(inr), 30) ** 0.35), best


def window_top(s, e, n, skip=()):
    """Головні аспекти вікна [s,e]: ті самі ваги, що в astroreport.analyze."""
    out = []
    for ep in A._merge_eps([x for x in A.episodes_for(s, e) if A.in_range(x, s, e)]):
        if (ep["t"], ep["n"], ep["ang"]) in skip:
            continue
        sc, best = _score_in(ep, s, e)
        out.append({"ep": ep, "score": sc, "best": best})
    out.sort(key=lambda x: (-x["score"], A.label(x["ep"])))
    return out[:n]


def _houses_span(t, s, e):
    """Дома, які транзитна планета займає у вікні (початок, пік пізніше — у порядку проходу)."""
    seen = []
    d = s
    step = 1 if (e - s).days <= 60 else 3
    while d <= e:
        h = A.house_of(A.pos(d)[t][0])
        if h not in seen:
            seen.append(h)
        d += timedelta(days=step)
    h = A.house_of(A.pos(e)[t][0])
    if h not in seen:
        seen.append(h)
    return seen


def lr_item(row, s, e, year):
    ep = row["ep"]
    t_h = _houses_span(ep["t"], max(s, ep["start"]), min(e, ep["end"]) if ep["end"] >= s else e)
    pk = min(max(ep["peak"], s), e)
    tc = _tctx(ep["t"], pk)
    nc = _nctx(ep["n"])
    if tc["house"] not in t_h:
        t_h.append(tc["house"])
    return {"ep": ep, "nature": ep["nature"], "score": row["score"], "best": row["best"], "pk": pk,
            "tc": tc, "nc": nc, "t_houses": t_h, "s": s, "e": e, "year": year}


def lr_houses_text(it):
    tc, nc, ep = it["tc"], it["nc"], it["ep"]
    th = it["t_houses"]
    if len(th) > 1:
        tpart = f"транзитний {A.PL_UA[ep['t']]} проходить дому: " + " → ".join(_h(h) for h in th)
    else:
        tpart = f"транзитний {A.PL_UA[ep['t']]} у {tc['sign']} {tc['deg']}°{_rx(tc['retro'])}, {_h(th[0])}"
    return f"{tpart}; натальний {_natal_name(ep['n'])}: {nc['sign']} {nc['deg']}°, {_h(nc['house'])}"


def lr_fact(it):
    ep = it["ep"]
    return (f"{A.label(ep)} [{A.NATURE_WORD[ep['nature']]}], діє {win(ep)}, "
            f"{_exact_in(ep, it['s'], it['e'])}; {A.PL_UA[ep['t']]}: {A.THEME[ep['t']]}; "
            f"{lr_houses_text(it)}; натальна точка: {A.THEME[ep['n']]}")


def lr_det(it):
    ep, nc = it["ep"], it["nc"]
    T = A.PL_UA[ep["t"]]
    base = A.describe(ep) or f"{T} ({A.THEME[ep['t']]}) торкається натального {A.PL_UA[ep['n']]} ({A.THEME[ep['n']]})."
    eff = AH.PLANET_IN_HOUSE.get(T, "")
    th = it["t_houses"]
    sph = ", ".join(_hin(h) for h in th)
    return (f"{base} {T} у цей період у {sph}" + (f" — він {eff}" if eff else "") + f". "
            f"Натальна точка у {_hin(nc['house'])}: {_tone(ep['ang'])}.")


def slow_houses(d, days=YEAR_DAYS):
    """Повільні планети: знак, дім сьогодні + коли найближчим часом змінять дім (за ефемеридами)."""
    out = []
    for t in SLOW:
        tc = _tctx(t, d)
        nxt = None
        cur = tc["house"]
        x = d + timedelta(days=1)
        while x <= d + timedelta(days=days):
            h = A.house_of(A.pos(x)[t][0])
            if h != cur:
                nxt = (x, h, A.pos(x)[t][1])
                break
            x += timedelta(days=1)
        out.append({"t": t, "tc": tc, "next": nxt})
    return out


def slow_line(r):
    t, tc = r["t"], r["tc"]
    T = A.PL_UA[t]
    s = (f"<b>{_e(T)}</b> · {_e(tc['sign'])} {tc['deg']}°{_rx(tc['retro'])} · {_e(_h(tc['house']))}: "
         f"{_e(AH.PLANET_IN_HOUSE.get(T, ''))}.")
    if r["next"]:
        x, h, rt = r["next"]
        s += f" Змінить дім: {A.fmt_y(x)} → {_e(_h(h))}" + (" (℞, повернення назад)" if rt else "") + "."
    else:
        s += " У найближчі 12 міс. дім не змінює."
    return s


def events_lines(s, e, period, cap):
    try:
        evs = A._prio_events(A.events(s, e, period), cap)
    except Exception as ex:
        _log("events: " + str(ex))
        return []
    evs = [v for v in evs if s <= v["date"] <= e]
    out = []
    for v in evs:
        tail = ""
        if v["kind"] in ("new_moon", "full_moon") and v.get("house"):
            tail = f" — у твоєму {_hin(v['house'])}"
        out.append(f"• {A.fmt_y(v['date'])} — {_e(v['text'])}{_e(tail)}")
    return out


# ───────────────────────────── перевірка AI ─────────────────────────────
_HOUSE_RES = (re.compile(r"(\d{1,2})\s*-?\s*(?:й|го|му|ий|м|ому|ім)?\s+дом"),
              re.compile(r"дом\w*\s*(?:№|N|#)?\s*(\d{1,2})\b"))


def _houses_ok(text, allowed):
    """Усі згадані «N-й дім» мають бути серед домів цього аспекту (проти вигаданих домів)."""
    for rx in _HOUSE_RES:
        for m in rx.findall(text or ""):
            if int(m) not in allowed:
                return False
    return True


def _ver(prompt, text, lim, allowed):
    text = str(text or "").strip()
    if not text:
        return ""
    if not _houses_ok(text, allowed):
        _log("AI: дім не з фактів — відкинуто: " + text[:80])
        return ""
    return AA._ver(prompt, text, prompt, lim)


def _prev_texts():
    try:
        import narrative
        rec = narrative._load().get("astro", {})
        return [t for t in (rec.get("texts") or []) if t][-3:]
    except Exception:
        return []


def _prev_block():
    p = _prev_texts()
    if not p:
        return ""
    return "\nОСТАННІ ТВОЇ ТЕКСТИ (не повторюй ні зачин, ні каркас, ні порядок думок):\n" + "\n".join("— " + x[:300] for x in p) + "\n"


_RULES = """СУВОРО: працюй ТІЛЬКИ з натальної карти і транзитів вище. Нічого про його роботу, графік, здоров'я, гроші чи події — таких даних у тебе немає, не вигадуй;
сфери життя бери лише зі значень домів. Дати (дд.мм), час (гг:хх) і номери домів — ТІЛЬКИ з фактів вище. Жодних «точно станеться», прогнозів цін, діагнозів — лише тенденції.
Без вступу й кліше, українською, кожного разу по-новому."""

_DAY_PROMPT = """Ти досвідчений астролог. Розбираєш для Олега транзити за його натальною картою.
Натальна карта (Плацидус, пораховано кодом): {natal}
Значення домів: {legend}
Дата {date}. Місяць: {moon}.

Аспекти доби, пораховані ефемеридами (орби, дати, знаки й доми — факти, не оскаржуй і не перераховуй):
{facts}

Для КОЖНОГО аспекту — 3 речення: (1) яку сферу життя активує транзитна планета, бо вона зараз у ТАКОМУ домі; (2) яку натальну тему й сферу (дім натальної точки) вона зачіпає; (3) що це означає для Олега: як це проявиться і як цим скористатись або чого стерегтись.
""" + _RULES + """
Формат — ТІЛЬКИ JSON:
{{"items":[{{"n":1,"meaning":"3 речення","action":"1 конкретна порада, до 120 символів"}}],
"combo":"3-4 речення: головний сюжет дня — як ці аспекти й доми працюють РАЗОМ",
"focus":["до 3 коротких підсумків-порад на день (до 110 символів)"]}}
n — номер аспекту зі списку."""

_LR_PROMPT = """Ти досвідчений астролог. Розбираєш для Олега головні транзити на місяць і на рік за його натальною картою.
Натальна карта (Плацидус, пораховано кодом): {natal}
Значення домів: {legend}
Сьогодні {date}. Нижче аспекти, пораховані ефемеридами (вікно дії, точні дати, доми — факти, не оскаржуй):
{facts}

Для КОЖНОГО аспекту — 2-3 речення: що це за період для Олега з урахуванням домів (транзитна планета проходить такі-то доми, натальна точка в такому-то домі): яка сфера життя в центрі, як це може проявлятись, у який момент вікна найгостріше (за датами з фактів).
""" + _RULES + """
Формат — ТІЛЬКИ JSON:
{{"items":[{{"n":1,"meaning":"2-3 речення"}}],
"month_theme":"3 речення: головна тема місяця за домами",
"year_theme":"3-4 речення: головна тема року за домами й повільними планетами"}}
n — номер аспекту зі списку."""


def _legend():
    return "; ".join(f"{h}-й — {A.HOUSE[h]}" for h in range(1, 13))


def _json(prompt, tokens):
    try:
        data = K.gemini_json(prompt, max_tokens=tokens, temperature=0.55, tag=TAG, want="dict")
    except Exception as ex:
        _log("ai: " + str(ex))
        return {}
    return data if isinstance(data, dict) else {}


def ai_day(d, chosen):
    """chosen — tn-аспекти (з item['i']). -> {'items': {i: {meaning, action}}, 'combo', 'focus'} або {}."""
    if not chosen:
        return {}
    m = A.moon_info(d)
    facts = "\n".join(f"{n}. {fact_tn(it, d)}" for n, it in enumerate(chosen, 1))
    prompt = _DAY_PROMPT.format(natal=AA.natal_block(), legend=_legend(), date=A.fmt_y(d), facts=facts,
                                moon=f"{m['phase']}, {m['sign']} {m['deg']}°, {m['house']}-й натальний дім")
    prompt += _prev_block()
    data = _json(prompt, 6000)
    if not data:
        return {}
    union = set()
    for it in chosen:
        union |= _allowed_houses(it, d)
    union.add(m["house"])
    out = {"items": {}, "combo": "", "focus": []}
    for row in (data.get("items") or [])[:len(chosen)]:
        if not isinstance(row, dict):
            continue
        try:
            n = int(row.get("n"))
        except Exception:
            continue
        if not 1 <= n <= len(chosen):
            continue
        it = chosen[n - 1]
        allowed = _allowed_houses(it, d)
        mean = _ver(prompt, row.get("meaning"), 700, allowed)
        if mean:
            out["items"][it["i"]] = {"meaning": mean, "action": _ver(prompt, row.get("action"), 160, allowed)}
    out["combo"] = _ver(prompt, data.get("combo"), 800, union)
    f = data.get("focus") or []
    f = [f] if isinstance(f, str) else f
    out["focus"] = [y for y in (_ver(prompt, x, 150, union) for x in f[:3]) if y]
    return out if (out["items"] or out["combo"]) else {}


def ai_long(d, month, year):
    """-> {'items': {id(ep-key): meaning}, 'month_theme', 'year_theme'} або {}."""
    rows = [("М", it) for it in month] + [("Р", it) for it in year]
    if not rows:
        return {}
    facts = "\n".join(f"{n}. ({'місяць' if w == 'М' else 'рік'}) {lr_fact(it)}" for n, (w, it) in enumerate(rows, 1))
    prompt = _LR_PROMPT.format(natal=AA.natal_block(), legend=_legend(), date=A.fmt_y(d), facts=facts) + _prev_block()
    data = _json(prompt, 6000)
    if not data:
        return {}
    union = set()
    for _, it in rows:
        union |= set(it["t_houses"]) | {it["nc"]["house"]}
    out = {"items": {}, "month_theme": "", "year_theme": ""}
    for row in (data.get("items") or [])[:len(rows)]:
        if not isinstance(row, dict):
            continue
        try:
            n = int(row.get("n"))
        except Exception:
            continue
        if not 1 <= n <= len(rows):
            continue
        w, it = rows[n - 1]
        allowed = set(it["t_houses"]) | {it["nc"]["house"]}
        mean = _ver(prompt, row.get("meaning"), 650, allowed)
        if mean:
            out["items"][(w, it["ep"]["t"], it["ep"]["n"], it["ep"]["ang"], it["ep"]["start"])] = mean
    out["month_theme"] = _ver(prompt, data.get("month_theme"), 700, union)
    out["year_theme"] = _ver(prompt, data.get("year_theme"), 800, union)
    return out if (out["items"] or out["month_theme"] or out["year_theme"]) else {}


# ───────────────────────────── ПОКАЗ ─────────────────────────────
def _tn_block(it, d, ai_row=None, detailed=True):
    ep = it["ep"]
    ic = A.NATURE_ICON[ep["nature"]]
    L = [f"{ic} <b>{_e(A.label(ep))}</b> · {_e(ASP_WORD[ep['ang']].lower())} · орб {it['dev']:.1f}° · {_e(_phase(ep, d))}",
         f"   📍 {_e(house_line(it, d))}",
         f"   📅 діє {_e(win(ep))} · {_e(exact_full(ep, d))}"]
    if detailed:
        if ai_row and ai_row.get("meaning"):
            L.append("   💬 " + _e(ai_row["meaning"]))
            if ai_row.get("action"):
                L.append("   ▶ " + _e(ai_row["action"]))
        else:
            L.append("   💬 " + _e(det_meaning(it, d)))
    else:
        tc, nc = _tn_houses(it, d)
        L.append(f"   ↳ {_e(_tone(ep['ang']))}; сфери: {_e(A.HOUSE[tc['house']])} ↔ {_e(A.HOUSE[nc['house']])}")
    return L


def _moon_line(it):
    nc = _nctx(it["n"])
    return [f"{A.NATURE_ICON[it['nature']]} <b>{it['time']}</b> · Місяць {A.ASP_SYM[it['ang']]} н.{_e(_natal_name(it['n']))} "
            f"({_e(nc['sign'])} {nc['deg']}°, {_e(_h(nc['house']))})",
            f"   ↳ {_e(AA.base_text(it))}"]


def _mt_line(it, d):
    return (f"{A.NATURE_ICON[it['nature']]} {it['time']} · Місяць {A.ASP_SYM[it['ang']]} {_e(A.PL_UA[it['b']])} "
            f"(у небі: {_e(_tctx(it['b'], d)['sign'])}, {_e(_h(_tctx(it['b'], d)['house']))})")


def _tt_line(it, d):
    ta, tb = _tctx(it["a"], d), _tctx(it["b"], d)
    rx = (" · ℞ " + ", ".join(A.PL_UA[k] for k in it["retro"])) if it["retro"] else ""
    return [f"{A.NATURE_ICON[it['nature']]} <b>{_e(A.PL_UA[it['a']])} {A.ASP_SYM[it['ang']]} {_e(A.PL_UA[it['b']])}</b> · орб {it['dev']:.1f}°{_e(rx)}",
            f"   📍 {_e(A.PL_UA[it['a']])}: {_e(ta['sign'])}, {_e(_h(ta['house']))}; "
            f"{_e(A.PL_UA[it['b']])}: {_e(tb['sign'])}, {_e(_h(tb['house']))}",
            f"   ↳ {_e(AA.base_text(it))}"]


def day_html(d=None, ai=True, ai_n=AI_DAY, title="АСПЕКТИ ДНЯ"):
    """Розділ «день» -> [str] (кожен рядок самодостатній для HTML)."""
    d = d or A.local_today()
    try:
        data = day_items(d)
    except Exception as ex:
        _log("day_items: " + str(ex))
        return []
    items = data["items"]
    tn = [x for x in items if x["kind"] == "tn"]
    mn = [x for x in items if x["kind"] == "mn"]
    mt = [x for x in items if x["kind"] == "mt"]
    tt = [x for x in items if x["kind"] == "tt"]
    res = {}
    if ai and tn:
        try:
            res = ai_day(d, tn[:ai_n])
        except Exception as ex:
            _log("ai_day: " + str(ex))
            res = {}
    m = A.moon_info(d)
    L = [f"🔮 <b>АСТРО-РОЗБІР · {A.fmt_y(d)}</b>",
         "<i>лише натал + транзити</i>",
         f"{_e(m['phase'])} · {_e(m['sign'])} {m['deg']}° · {_e(_h(m['house']))}", ""]
    if res.get("combo"):
        L += ["🧩 <b>Головний сюжет дня</b>", _e(res["combo"]), ""]
    if res.get("focus"):
        L += ["🎯 <b>Підсумок</b>"] + ["• " + _e(x) for x in res["focus"]] + [""]
    L.append(f"━━ <b>{title}: транзит → твій натал ({len(tn)})</b> ━━")
    L.append("")
    for k, it in enumerate(tn):
        L += _tn_block(it, d, (res.get("items") or {}).get(it["i"]), detailed=k < ai_n)
        L.append("")
    if data["cut"]:
        L.append(f"<i>Ще {data['cut']} слабших аспектів у межах орбу не показано.</i>")
        L.append("")
    if mn or data["ing"]:
        L.append("━━ <b>🌙 Місяць по годинах → натал</b> ━━")
        if data["ing"]:
            L.append(f"🌙 {data['ing']['time']} Місяць входить у знак {_e(data['ing']['sign'])}")
        for it in mn:
            L += _moon_line(it)
        L.append("")
    if mt or tt:
        L.append("━━ <b>⇄ Небо загалом (транзит ↔ транзит)</b> ━━")
        for it in mt:
            L.append(_mt_line(it, d))
        for it in tt:
            L += _tt_line(it, d)
        L.append("")
    if not tn and not mn:
        L.append("Сьогодні немає тісних аспектів до натальної карти — спокійний фон.")
        L.append("")
    if tn and not res:
        L.append("⚠️ AI зараз не відповів або відповідь не пройшла перевірку — вище трактування з бази (за домами).")
    try:
        import narrative
        if res.get("combo"):
            narrative.remember("astro", res["combo"])
    except Exception:
        pass
    L.append(FOOTER)
    return L


def long_html(d=None, ai=True):
    """Розділи «місяць» і «рік» (ковзні вікна від сьогодні) -> [str]."""
    d = d or A.local_today()
    ms, me = d, d + timedelta(days=MONTH_DAYS - 1)
    ys, ye = d, d + timedelta(days=YEAR_DAYS - 1)
    try:
        mrows = window_top(ms, me, MONTH_N)
        skip = {(r["ep"]["t"], r["ep"]["n"], r["ep"]["ang"]) for r in mrows}
        yrows = window_top(ys, ye, YEAR_N, skip=skip)
        month = [lr_item(r, ms, me, ms.year) for r in mrows]
        year = [lr_item(r, ys, ye, ys.year) for r in yrows]
        slow = slow_houses(d)
    except Exception as ex:
        _log("long: " + str(ex))
        return []
    res = {}
    if ai and (month or year):
        try:
            res = ai_long(d, month, year)
        except Exception as ex:
            _log("ai_long: " + str(ex))
            res = {}

    def blk(w, it):
        ep = it["ep"]
        ic = A.NATURE_ICON[ep["nature"]]
        key = (w, ep["t"], ep["n"], ep["ang"], ep["start"])
        mean = (res.get("items") or {}).get(key) or lr_det(it)
        return [f"{ic} <b>{_e(A.label(ep))}</b> · {_e(ASP_WORD[ep['ang']].lower())}",
                f"   📅 діє {_e(win(ep))} · {_e(_exact_in(ep, it['s'], it['e']))}",
                f"   📍 {_e(lr_houses_text(it))}",
                "   💬 " + _e(mean), ""]
    L = [f"🗓 <b>МІСЯЦЬ: {A.fmt_y(ms)} – {A.fmt_y(me)}</b>", "<i>головні аспекти до твого натала</i>", ""]
    if res.get("month_theme"):
        L += ["🧩 <b>Тема місяця</b>", _e(res["month_theme"]), ""]
    for it in month:
        L += blk("М", it)
    ev = events_lines(ms, me, "month", 8)
    if ev:
        L += ["🌙 <b>Події неба (місяць)</b>"] + ev + [""]
    L += [f"📆 <b>РІК: {A.fmt_y(ys)} – {A.fmt_y(ye)}</b>", "<i>ще головні аспекти, яких немає в місяці</i>", ""]
    if res.get("year_theme"):
        L += ["🧩 <b>Тема року</b>", _e(res["year_theme"]), ""]
    for it in year:
        L += blk("Р", it)
    L += ["🪐 <b>Повільні планети по твоїх домах</b>"] + [slow_line(r) for r in slow] + [""]
    ev = events_lines(ys, ye, "year", 12)
    if ev:
        L += ["🌑 <b>Події неба (рік)</b>"] + ev + [""]
    if (month or year) and not res:
        L.append("⚠️ AI зараз не відповів або відповідь не пройшла перевірку — трактування з бази (за домами).")
    L.append(FOOTER)
    return L


def evening_html(d=None, ai=True):
    """Вечір: що ще буде сьогодні (Місяць) + аспекти ЗАВТРА. Без повтору ранкового розбору."""
    d = d or A.local_today()
    nd = d + timedelta(days=1)
    try:
        tdata = day_items(d)
        ndata = day_items(nd)
    except Exception as ex:
        _log("evening: " + str(ex))
        return []
    now = A._local_now().strftime("%H:%M") if hasattr(A, "_local_now") else "00:00"
    left = [x for x in tdata["items"] if x["kind"] == "mn" and x["time"] >= now]
    tn = [x for x in ndata["items"] if x["kind"] == "tn"]
    res = {}
    if ai and tn:
        try:
            res = ai_day(nd, tn[:6])
        except Exception as ex:
            _log("ai_day evening: " + str(ex))
    L = [f"🌙 <b>АСТРО · ВЕЧІР {A.fmt_y(d)} → ЗАВТРА {A.fmt(nd)}</b>", "<i>лише натал + транзити</i>", ""]
    if left:
        L.append("━━ <b>Ще сьогодні (Місяць → натал)</b> ━━")
        for it in left:
            L += _moon_line(it)
        L.append("")
    if res.get("combo"):
        L += ["🧩 <b>Сюжет завтрашнього дня</b>", _e(res["combo"]), ""]
    L.append(f"━━ <b>Завтра: транзит → твій натал ({len(tn)})</b> ━━")
    L.append("")
    for k, it in enumerate(tn):
        L += _tn_block(it, nd, (res.get("items") or {}).get(it["i"]), detailed=k < 6)
        L.append("")
    if tn and not res:
        L.append("⚠️ AI зараз не відповів — трактування з бази (за домами).")
    L.append(FOOTER)
    return L


# ───────────────────────────── ВІДПРАВКА ─────────────────────────────
def _split_lines(lines, lim=3800):
    return A._split("\n".join(lines), lim)


def daily_html(local_hour=None):
    """Текст для monitor (він сам ділить по 3800). Ранок (<14) — день+місяць+рік, вечір — решта дня + завтра."""
    try:
        if local_hour is None:
            local_hour = A._local_now().hour
        lines = day_html() + [""] + long_html() if local_hour < 14 else evening_html()
        return "\n".join(lines).strip()
    except Exception as ex:
        _log("daily_html: " + str(ex))
        return ""


def send_full(kind="full", sender=None):
    """/астро_все: kind = full | day | long | evening."""
    d = A.local_today()
    if kind == "day":
        lines = day_html(d)
    elif kind == "long":
        lines = long_html(d)
    elif kind == "evening":
        lines = evening_html(d)
    else:
        lines = day_html(d) + [""] + long_html(d)
    if not lines:
        return False
    chunks = _split_lines(lines)
    send = sender or K.send_card
    ok = True
    for i, ch in enumerate(chunks):
        kb = []
        if i == len(chunks) - 1:
            kb = [[{"text": "🎯 Обрати аспекти дня для розбору", "callback_data": "asa_open_" + d.strftime("%Y%m%d")}],
                  [{"text": "🗓 Місяць", "callback_data": "asr_month"}, {"text": "📆 Рік", "callback_data": "asr_year"}]]
        ok = bool(send(ch, kb, TAG)) and ok
    return ok


if __name__ == "__main__":
    import sys
    k = sys.argv[1] if len(sys.argv) > 1 else "full"
    lines = {"day": lambda: day_html(ai=False), "long": lambda: long_html(ai=False),
             "evening": lambda: evening_html(ai=False)}.get(k, lambda: day_html(ai=False) + long_html(ai=False))()
    for m in _split_lines(lines):
        print(re.sub(r"<[^>]+>", "", m), "\n---")
