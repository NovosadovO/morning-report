"""astroaspects.py — ВСІ аспекти дня + вибір, які з них трактувати (AI).

Запит Олега 16.12: «всі аспекти дня і клавіші, які з них я хочу щоб АІ трактував для мене».

Потік:
  /астро_аспекти [завтра|вчора|дд.мм]  або кнопка «🎯 Аспекти дня» під астро-звітом дня
    -> повідомлення зі СПИСКОМ усіх аспектів дня (кнопки-перемикачі ☐/✅)
       групи: транзит→натал, Місяць→натал (по годинах), транзит↔транзит
    -> «✅ Трактувати вибрані» | «Усі» | «Скинути» | «◀ день / день ▶»
    -> AI трактує ТІЛЬКИ вибрані, персонально під натальну карту Олега.

Числа, дати, час, орби, природа аспекту — рахує код (ефемериди, astroreport). AI тільки тлумачить:
дати/час, яких нема у фактах, відкидаються; кожне речення проходить truth.verify;
якщо AI мовчить — показуємо базове (детерміноване) трактування з бази без AI.

callback_data (до 64 байт):
  asa_open_<YYYYMMDD>        показати список
  asa_t_<YYYYMMDD>_<i>       перемкнути аспект i
  asa_all_<YYYYMMDD> / asa_clr_<YYYYMMDD>
  asa_go_<YYYYMMDD>          трактувати вибрані
Вибір зберігається в durable (astro_aspects_sel.json), ключ — дата.
"""
import re
from datetime import datetime, timedelta, timezone

import ai_kit as K
import astroreport as A

TAG = "astroaspects"
SEL_FILE = "astro_aspects_sel.json"
MAX_TN = 18          # транзит→натал у списку (за важливістю)
MAX_TT = 8           # транзит↔транзит
MAX_AI = 12          # скільки максимум трактує AI за раз
WD = ["пн", "вт", "ср", "чт", "пт", "сб", "нд"]
TT_ORB = {0: 3.0, 60: 2.0, 90: 3.0, 120: 3.0, 180: 3.0}
OUTER = ("jupiter", "saturn", "uranus", "neptune", "pluto")

_CACHE = {}


def _log(m):
    K.log(TAG, m)


def _esc(x):
    return K.esc(str(x))


# ───────────────────────────── розрахунок ─────────────────────────────
def _tt_nature(ang):
    return A.SOFT if ang in (60, 120) else (A.HARD if ang in (90, 180) else A.NEUT)


def _transit_transit(d):
    """Транзитні планети між собою (12:00 UTC) + Місяць до планет по годинах."""
    out = []
    P = A.pos(d)
    keys = A.TR_KEYS
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            diff = (P[a][0] - P[b][0]) % 360.0
            for ang in A.ANG:
                dev = min(abs(A._norm(diff - ang)), abs(A._norm(diff + ang))) if ang not in (0, 180) \
                    else abs(A._norm(diff - ang))
                orb = TT_ORB[ang]
                if a in OUTER and b in OUTER:
                    orb = min(orb, 1.5)       # повільні пари тривають роками — лише точні
                if dev <= orb:
                    out.append({"kind": "tt", "a": a, "b": b, "ang": ang, "dev": dev,
                                "nature": _tt_nature(ang), "retro": [k for k in (a, b) if P[k][1]]})
    # Місяць → планети: перетини по годинах доби (локально)
    tz = A._local_tz()
    base = datetime(d.year, d.month, d.day, 0, 0)
    pts = []
    for h in range(0, 26):
        loc = base + timedelta(hours=h)
        utc = loc.replace(tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None) if tz else loc - timedelta(hours=1)
        try:
            pts.append((loc, A._pos_at(utc)["moon"][0]))
        except Exception:
            return out
    for k in keys:
        lon = P[k][0]
        for ang in A.ANG:
            for sgn in ((1,) if ang in (0, 180) else (1, -1)):
                tgt = lon + sgn * ang
                for i in range(len(pts) - 1):
                    x, y = A._norm(pts[i][1] - tgt), A._norm(pts[i + 1][1] - tgt)
                    if x * y < 0 and abs(x) < 3 and abs(y) < 3:
                        fr = abs(x) / (abs(x) + abs(y))
                        t = pts[i][0] + timedelta(hours=fr)
                        if t.date() == d:
                            out.append({"kind": "mt", "a": "moon", "b": k, "ang": ang, "time": t.strftime("%H:%M"),
                                        "dev": 0.0, "nature": _tt_nature(ang), "retro": []})
    return out


def build_items(d):
    """Усі аспекти доби d -> [item]. Порядок детермінований (потрібен для стабільних індексів кнопок)."""
    if d in _CACHE:
        return _CACHE[d]
    nat = A.natal()["lons"]
    items = []
    # 1) транзит→натал
    eps = A._merge_eps([x for x in A.episodes_for(d, d) if A.in_range(x, d, d)])
    tn = []
    for ep in eps:
        dev = A.in_range(ep, d, d).get(d)
        if dev is None:
            continue
        score = ep["weight"] * (1.0 - dev / ep["orb"]) * (1.15 if d in ep["exact"] else 1.0)
        tn.append((score, ep, dev))
    tn.sort(key=lambda x: (-x[0], A.label(x[1])))
    for score, ep, dev in tn[:MAX_TN]:
        items.append({"kind": "tn", "ep": ep, "dev": dev, "nature": ep["nature"], "score": score})
    # 2) Місяць→натал по годинах
    moon, _ing = A.moon_today(d)
    for m in moon:
        items.append({"kind": "mn", "n": m["n"], "ang": m["ang"], "time": m["time"], "nature": m["nature"],
                      "dev": 0.0})
    # 3) транзит↔транзит
    tt = _transit_transit(d)
    mt = [x for x in tt if x["kind"] == "mt"]
    pp = sorted([x for x in tt if x["kind"] == "tt"], key=lambda x: x["dev"])[:MAX_TT]
    mt.sort(key=lambda x: x["time"])
    items += mt[:8] + pp
    for i, it in enumerate(items):
        it["i"] = i
    _CACHE[d] = items
    if len(_CACHE) > 8:
        _CACHE.pop(next(iter(_CACHE)))
    return items


def _sym(ang):
    return A.ASP_SYM[ang]


def short(it):
    """Короткий підпис для кнопки."""
    if it["kind"] == "tn":
        ep = it["ep"]
        tail = f"{it['dev']:.1f}°"
        return f"{A.PL_UA[ep['t']]} {_sym(ep['ang'])} н.{A.PL_UA[ep['n']]} · {tail}"
    if it["kind"] == "mn":
        return f"🌙 {it['time']} Місяць {_sym(it['ang'])} н.{A.PL_UA[it['n']]}"
    if it["kind"] == "mt":
        return f"🌙 {it['time']} Місяць {_sym(it['ang'])} {A.PL_UA[it['b']]}(транзит)"
    return f"⇄ {A.PL_UA[it['a']]} {_sym(it['ang'])} {A.PL_UA[it['b']]} · {it['dev']:.1f}°"


def full_label(it):
    """Назва, за якою AI і код впізнають аспект."""
    if it["kind"] == "tn":
        return A.label(it["ep"])
    if it["kind"] == "mn":
        return f"Місяць {_sym(it['ang'])} н.{A.PL_UA[it['n']]} ({it['time']})"
    if it["kind"] == "mt":
        return f"Місяць {_sym(it['ang'])} {A.PL_UA[it['b']]} (транзитний, {it['time']})"
    return f"{A.PL_UA[it['a']]} {_sym(it['ang'])} {A.PL_UA[it['b']]} (транзит↔транзит)"


def _natal_ctx(n):
    lon = A.natal()["lons"][n]
    s = f"натальний {A.PL_UA[n]} у {A.sign_of(lon)} {A.deg_in_sign(lon)}°"
    if n not in ("asc", "mc"):
        h = A.house_of(lon)
        s += f", {h}-й дім ({A.HOUSE[h]})"
    return s


def _phase_txt(ep, d):
    ex = ep.get("exact") or []
    if d in ex:
        return "ТОЧНИЙ сьогодні"
    fut = [x for x in ex if x > d]
    if fut:
        return f"зближується, наступний точний {A.fmt(fut[0])}"
    if ep["peak"] > d:
        return f"зближується, найближчий пік {A.fmt(ep['peak'])}"
    if ep["peak"] < d:
        return "розходиться (точність уже минула)"
    return "найближчий до точності сьогодні"


def fact_line(it, d):
    """Один рядок фактів про аспект (все пораховано кодом)."""
    nat = A.NATURE_WORD
    if it["kind"] == "tn":
        ep = it["ep"]
        s = (f"{A.label(ep)} [{nat[ep['nature']]}], орб сьогодні {it['dev']:.1f}°, {_phase_txt(ep, d)}, "
             f"діє {A.window_text(ep)}; транзитний {A.PL_UA[ep['t']]}: {A.THEME[ep['t']]}"
             + (" (ретроградний)" if ep.get("retro") else "") + f"; {_natal_ctx(ep['n'])}")
        return s
    if it["kind"] == "mn":
        return (f"{full_label(it)} [{nat[it['nature']]}], точний о {it['time']}, короткий (години); "
                f"Місяць: {A.THEME['moon']}; {_natal_ctx(it['n'])}")
    if it["kind"] == "mt":
        return (f"{full_label(it)} [{nat[it['nature']]}], точний о {it['time']}; "
                f"Місяць: {A.THEME['moon']}; {A.PL_UA[it['b']]}: {A.THEME[it['b']]} (небо загалом, не натал)")
    P = A.pos(d)
    return (f"{full_label(it)} [{nat[it['nature']]}], орб {it['dev']:.1f}°; "
            f"{A.PL_UA[it['a']]} у {A.sign_of(P[it['a']][0])}: {A.THEME[it['a']]}; "
            f"{A.PL_UA[it['b']]} у {A.sign_of(P[it['b']][0])}: {A.THEME[it['b']]} (небо загалом, не натал)"
            + (f"; ретроградні: {', '.join(A.PL_UA[k] for k in it['retro'])}" if it["retro"] else ""))


def base_text(it):
    """Детерміноване трактування-основа (без AI)."""
    if it["kind"] == "tn":
        ep = it["ep"]
        t = A.describe(ep)
        if t:
            return t
        return f"{A.PL_UA[ep['t']]} ({A.THEME[ep['t']]}) торкається натального {A.PL_UA[ep['n']]} ({A.THEME[ep['n']]})."
    if it["kind"] == "mn":
        return f"Місяць ({A.THEME['moon']}) на кілька годин торкається натального {A.PL_UA[it['n']]} ({A.THEME[it['n']]})."
    if it["kind"] == "mt":
        return f"Місяць ({A.THEME['moon']}) у контакті з транзитним {A.PL_UA[it['b']]} ({A.THEME[it['b']]}) — настрій дня."
    return f"{A.PL_UA[it['a']]} ({A.THEME[it['a']]}) і {A.PL_UA[it['b']]} ({A.THEME[it['b']]}) у взаємному аспекті на небі."


def natal_block():
    nat = A.natal()["lons"]
    L = []
    for k in ("sun", "moon", "asc", "mc", "mercury", "venus", "mars", "jupiter", "saturn", "uranus", "neptune", "pluto"):
        lon = nat[k]
        h = "" if k in ("asc", "mc") else f", {A.house_of(lon)}-й дім"
        L.append(f"{A.PL_UA[k]} {A.sign_of(lon)} {A.deg_in_sign(lon)}°{h}")
    return "; ".join(L)


# ───────────────────────────── вибір (durable) ─────────────────────────────
def _key(d):
    return d.strftime("%Y%m%d")


def _sel_load():
    try:
        import durable
        return durable.load(SEL_FILE) or {}
    except Exception:
        return {}


def get_sel(d):
    v = _sel_load().get(_key(d)) or []
    return sorted({int(x) for x in v if str(x).lstrip("-").isdigit()})


def set_sel(d, sel):
    st = _sel_load()
    st[_key(d)] = sorted(set(int(x) for x in sel))
    for k in sorted(st)[:-6]:
        st.pop(k, None)
    try:
        import durable
        durable.save(SEL_FILE, st)
    except Exception as e:
        _log("save sel: " + str(e))


# ───────────────────────────── список + клавіатура ─────────────────────────────
def keyboard(d, items=None, sel=None):
    items = build_items(d) if items is None else items
    sel = set(get_sel(d) if sel is None else sel)
    k = _key(d)
    kb = []
    for it in items:
        mark = "✅" if it["i"] in sel else "☐"
        kb.append([{"text": f"{mark} {A.NATURE_ICON[it['nature']]} {short(it)}"[:60],
                    "callback_data": f"asa_t_{k}_{it['i']}"}])
    n = len(sel)
    kb.append([{"text": f"🔮 Трактувати вибрані ({n})" if n else "🔮 Трактувати вибрані", "callback_data": f"asa_go_{k}"}])
    kb.append([{"text": "Усі", "callback_data": f"asa_all_{k}"}, {"text": "Скинути", "callback_data": f"asa_clr_{k}"}])
    prev, nxt = d - timedelta(days=1), d + timedelta(days=1)
    kb.append([{"text": "◀ " + A.fmt(prev), "callback_data": "asa_open_" + _key(prev)},
               {"text": A.fmt(nxt) + " ▶", "callback_data": "asa_open_" + _key(nxt)}])
    return kb


def list_text(d, items=None):
    items = build_items(d) if items is None else items
    m = A.moon_info(d)
    g = {"tn": 0, "mn": 0, "mt": 0, "tt": 0}
    for it in items:
        g[it["kind"]] += 1
    L = [f"🎯 <b>Аспекти дня · {A.fmt_y(d)} ({WD[d.weekday()]})</b>",
         f"{m['phase']}, Місяць у {m['sign']} {m['deg']}° ({m['house']}-й натальний дім)",
         "",
         f"Усього <b>{len(items)}</b>: транзит→натал {g['tn']} · Місяць→натал {g['mn']} · "
         f"Місяць→планети {g['mt']} · планети між собою {g['tt']}.",
         "Познач кнопками, які з них трактувати, і натисни «🔮 Трактувати вибрані».",
         "🟢 підтримка · 🔴 напруга · 🟡 змішано. «н.» — натальна точка, «⇄» — аспект між планетами на небі, число — орб."]
    if len(items) >= MAX_TN:
        L.append(f"<i>Транзит→натал показано {MAX_TN} найсильніших за вагою.</i>")
    return "\n".join(L)


def send_list(d=None, sender=None):
    d = d or A.local_today()
    try:
        items = build_items(d)
    except Exception as e:
        _log("build_items: " + str(e))
        return False
    if not items:
        send = sender or (lambda t, kb: K.send_card(t, kb, tag=TAG))
        return bool(send(f"🎯 <b>Аспекти дня · {A.fmt_y(d)}</b>\n\nТочних аспектів до твоєї карти цього дня не знайдено.",
                         [[{"text": "◀ " + A.fmt(d - timedelta(days=1)), "callback_data": "asa_open_" + _key(d - timedelta(days=1))},
                           {"text": A.fmt(d + timedelta(days=1)) + " ▶", "callback_data": "asa_open_" + _key(d + timedelta(days=1))}]]))
    send = sender or (lambda t, kb: K.send_card(t, kb, tag=TAG))
    return bool(send(list_text(d, items), keyboard(d, items)))


# ───────────────────────────── AI ─────────────────────────────
_PROMPT = """Ти астролог Олега (ДН 22.09.1989 Львів; живе в Кошице; змінний графік 06:00-18:00 / 18:00-06:00, біг, ціль 75 кг, інвестує в крипто).
Його натальна карта (пораховано кодом): {natal}
Сьогодні {date}. {moon}

Олег ВИБРАВ ці аспекти дня, трактуй саме їх (природа, орби, час, дати — пораховано кодом, не оскаржуй і не перераховуй):
{facts}

Для кожного аспекту поясни, що це означає саме для Олега: враховуй натальну точку, її знак і дім, тему транзитної планети.
«Транзит↔транзит» — це небо загалом, не персональний аспект до натала: так і подай. Аспекти Місяця коротші (години).
СУВОРО: дати (дд.мм) і час (гг:хх) — ТІЛЬКИ з тексту вище; жодних вигаданих подій, діагнозів, прогнозів цін чи «точно станеться»
(це тенденції). Без вступу й кліше, українською.
Формат — ТІЛЬКИ JSON:
{{"items":[{{"n":1,"meaning":"2-3 речення: що це за вплив для Олега","action":"1 конкретна дія на сьогодні, до 120 символів"}}],
"combo":"2-3 речення: як вибрані аспекти працюють РАЗОМ, головний сюжет дня",
"focus":["до 3 коротких порад на день (до 110 символів): де енергія, де обережність (біг/здоров'я, гроші/крипто, робота/зміни)"]}}
n — номер аспекту зі списку вище."""

_TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")


def _times_ok(text, facts):
    have = set(f"{int(h)}:{m}" for h, m in _TIME_RE.findall(facts))
    return all(f"{int(h)}:{m}" in have for h, m in _TIME_RE.findall(text or ""))


def _ver(prompt, text, facts, lim):
    text = str(text or "").strip()[:lim]
    if not text:
        return ""
    if not A._dates_ok(text, facts) or not _times_ok(text, facts):
        _log("AI: дата/час не з фактів — відкинуто: " + text[:80])
        return ""
    try:
        import truth
        text = (truth.verify(prompt, text, "astroaspects") or "").strip()
    except Exception as e:
        _log("truth: " + str(e))
    return text


def build_ai(d, chosen):
    """chosen — список item. -> {'items': {i: {meaning, action}}, 'combo', 'focus'} або {}."""
    m = A.moon_info(d)
    flines = [f"{n}. {fact_line(it, d)}" for n, it in enumerate(chosen, 1)]
    facts = "\n".join(flines)
    moon = f"Місяць: {m['phase']}, {m['sign']} {m['deg']}°, {m['house']}-й натальний дім."
    prompt = _PROMPT.format(natal=natal_block(), date=A.fmt_y(d), moon=moon, facts=facts)
    vfacts = prompt          # дозволені дати/час — усе, що є в промпті
    try:
        data = K.gemini_json(prompt, max_tokens=3200, temperature=0.5, tag="astroaspects", want="dict")
    except Exception as e:
        _log("ai: " + str(e))
        return {}
    if not isinstance(data, dict):
        return {}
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
        mean = _ver(prompt, row.get("meaning"), vfacts, 520)
        if mean:
            out["items"][chosen[n - 1]["i"]] = {"meaning": mean, "action": _ver(prompt, row.get("action"), vfacts, 160)}
    out["combo"] = _ver(prompt, data.get("combo"), vfacts, 600)
    f = data.get("focus") or []
    f = [f] if isinstance(f, str) else f
    out["focus"] = [y for y in (_ver(prompt, x, vfacts, 150) for x in f[:3]) if y]
    return out if (out["items"] or out["combo"]) else {}


# ───────────────────────────── показ ─────────────────────────────
def render(d, chosen, ai, cut=0):
    L = [f"🔮 <b>Трактування аспектів · {A.fmt_y(d)}</b> · обрано {len(chosen)}"]
    if cut:
        L.append(f"<i>Вибрано більше {MAX_AI}: взяв {MAX_AI} найважливіших, ще {cut} лишив без розбору.</i>")
    L.append("")
    ai = ai or {}
    for it in chosen:
        L.append(f"{A.NATURE_ICON[it['nature']]} <b>{_esc(full_label(it))}</b>")
        L.append("   <i>" + _esc(base_text(it)) + "</i>")
        row = (ai.get("items") or {}).get(it["i"])
        if row:
            L.append("   🔮 " + _esc(row["meaning"]))
            if row.get("action"):
                L.append("   ▶ " + _esc(row["action"]))
        L.append("")
    if ai.get("combo"):
        L.append("🧩 <b>Разом</b>\n" + _esc(ai["combo"]) + "\n")
    if ai.get("focus"):
        L.append("🎯 <b>Поради на день</b>\n" + "\n".join("• " + _esc(x) for x in ai["focus"]) + "\n")
    if not ai:
        L.append("⚠️ AI зараз не відповів (або відповідь не пройшла перевірку) — вище лише базове трактування з бази.")
    L.append("<i>Аспекти, орби й час — з ефемерид (код). Астрологія — про тенденції, не гарантії.</i>")
    return A._split("\n".join(L))


def interpret(d, sel=None, sender=None):
    items = build_items(d)
    sel = get_sel(d) if sel is None else sel
    chosen = [items[i] for i in sel if 0 <= i < len(items)]
    if not chosen:
        return False
    chosen.sort(key=lambda x: -(x.get("score") or (0.5 if x["kind"] in ("mn", "mt") else 0.2)))
    cut = max(0, len(chosen) - MAX_AI)
    chosen = chosen[:MAX_AI]
    chosen.sort(key=lambda x: x["i"])
    ai = build_ai(d, chosen)
    send = sender or (lambda t, kb: K.send_card(t, kb, tag=TAG))
    msgs = render(d, chosen, ai, cut)
    back = [[{"text": "↩ До списку аспектів", "callback_data": "asa_open_" + _key(d)}]]
    ok = True
    for i, m in enumerate(msgs):
        ok = bool(send(m, back if i == len(msgs) - 1 else None)) and ok
    return ok


# ───────────────────────────── обробка кнопок ─────────────────────────────
def _d(s):
    return datetime.strptime(s, "%Y%m%d").date()


def handle(data):
    """-> {'ok','text'} і для перемикачів 'kb' (нова клавіатура для editMessageReplyMarkup)."""
    data = data or ""
    m = re.match(r"^asa_open_(\d{8})$", data)
    if m:
        ok = send_list(_d(m.group(1)))
        return {"ok": ok, "text": "Список надіслано" if ok else "Не вдалось надіслати список"}
    m = re.match(r"^asa_t_(\d{8})_(\d+)$", data)
    if m:
        d, i = _d(m.group(1)), int(m.group(2))
        items = build_items(d)
        if i >= len(items):
            return {"ok": False, "text": "Список змінився — відкрий його знову"}
        sel = set(get_sel(d))
        sel.symmetric_difference_update({i})
        set_sel(d, sel)
        return {"ok": True, "text": "", "kb": keyboard(d, items, sel), "silent": True}
    m = re.match(r"^asa_(all|clr)_(\d{8})$", data)
    if m:
        d = _d(m.group(2))
        items = build_items(d)
        sel = set(range(len(items))) if m.group(1) == "all" else set()
        set_sel(d, sel)
        return {"ok": True, "text": "", "kb": keyboard(d, items, sel), "silent": True}
    m = re.match(r"^asa_go_(\d{8})$", data)
    if m:
        d = _d(m.group(1))
        if not get_sel(d):
            return {"ok": False, "text": "Спершу познач аспекти кнопками ☐ у списку"}
        ok = interpret(d)
        return {"ok": ok, "text": "Розбір надіслано" if ok else "Не вдалось надіслати розбір"}
    return {"ok": False, "text": "Невідома дія"}


def parse_date(arg):
    """'', 'завтра', 'вчора', 'дд.мм' -> date."""
    today = A.local_today()
    a = (arg or "").strip().lower()
    if not a or a in ("сьогодні", "today"):
        return today
    if a in ("завтра", "tomorrow"):
        return today + timedelta(days=1)
    if a in ("вчора", "yesterday"):
        return today - timedelta(days=1)
    m = re.match(r"^(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?$", a)
    if m:
        y = int(m.group(3)) if m.group(3) else today.year
        y = y + 2000 if y < 100 else y
        try:
            return datetime(y, int(m.group(2)), int(m.group(1))).date()
        except ValueError:
            return None
    return None
