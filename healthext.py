"""healthext.py — РОЗШИРЕНИЙ розбір здоров'я: усі дані Garmin + план + рекомендації.

Запит Олега 16.12: «Хочу більш розширений опис даних здоров'я по всім даним,
план, рекомендації і ще щось».

Структура (усе ТІЛЬКИ з Garmin Connect; нічого не вигадується):
  1. ДЕТЕРМІНОВАНІ розділи без AI — кожен показник: вчора/сьогодні, середнє за 7 днів
     проти попередніх 7, найкращий і найгірший день за 14 днів. Сон, відновлення,
     стрес/енергія, активність, тренування, біг, вага, вода.
  2. AI-тлумачення (виклик A): що означає кожен розділ + звʼязки.
  3. AI-план (виклик B): пріоритети, сьогодні / 3 дні / тиждень, біг з урахуванням змін,
     рекомендації, цілі, на що звернути увагу, чого бракує в даних, що внести.
Кожне речення AI проходить truth.verify. Якщо AI мовчить — лишаються розділи з цифрами.

Лише за запитом (/здоров_розширено, кнопка «📚 Розширений розбір»). Автоматично не шлеться.
"""
import re
from datetime import datetime, timedelta

import ai_kit as K
import garmin_full as GF

TAG = "healthext"
WEIGHT_GOAL = 75.0
WINDOW = 14


def _log(m):
    K.log(TAG, m)


def _esc(x):
    return K.esc(str(x))


# ─── джерела ────────────────────────────────────────────────────────────────

def base_db() -> dict:
    """Базові щоденні дані Garmin (qwatch_data.json): кроки, сон, HRV, пульс, SpO2, вага…"""
    try:
        import storage
        d = storage.load_health() or {}
        return d if isinstance(d, dict) else {}
    except Exception as e:
        _log("base_db: " + str(e))
        return {}


def _day(today, back):
    return (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=back)).strftime("%Y-%m-%d")


def _getter(db, key):
    def g(d):
        rec = db.get(d)
        if not isinstance(rec, dict):
            return None
        v = rec.get(key)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    return g


# (назва, джерело, ключ, знаків, одиниця, cum, напрямок: +1 більше=краще, −1 менше=краще, 0 нейтрально)
# cum=True — показник накопичується за день: «сьогодні» неповне і не входить у середні.
SECTIONS = [
    ("😴", "Сон", [
        ("Тривалість сну", "b", "sleep_hours", 1, "год", False, +1),
        ("Оцінка сну Garmin", "e", "sleep_score", 0, "/100", False, +1),
        ("Глибокий сон", "e", "sleep_deep_pct", 0, "%", False, 0),
        ("REM-сон", "e", "sleep_rem_pct", 0, "%", False, 0),
        ("Пробуджень за ніч", "e", "sleep_awake_cnt", 0, "", False, -1),
        ("Стрес уві сні", "e", "sleep_stress", 0, "", False, -1),
        ("Пульс уві сні", "e", "sleep_hr", 0, "уд/хв", False, -1),
        ("Температура шкіри (від норми)", "e", "skin_temp_dev", 1, "°C", False, 0),
    ]),
    ("❤️", "Відновлення", [
        ("HRV за ніч", "b", "hrv", 0, "мс", False, +1),
        ("Пульс спокою", "e", "hr_rest", 0, "уд/хв", False, -1),
        ("Пульс мінімум за день", "b", "hr_min", 0, "уд/хв", True, 0),
        ("Пульс максимум за день", "b", "hr_max", 0, "уд/хв", True, 0),
        ("Body Battery на пробудженні", "e", "bb_wake", 0, "/100", False, +1),
        ("Body Battery мінімум за день", "e", "bb_low", 0, "/100", True, +1),
        ("SpO2 середній", "e", "spo2_avg", 0, "%", True, +1),
        ("SpO2 мінімум", "e", "spo2_low", 0, "%", True, +1),
        ("Дихання уві сні", "e", "resp_sleep", 1, "вд/хв", False, 0),
    ]),
    ("🧘", "Стрес і енергія", [
        ("Стрес середній", "e", "stress_avg", 0, "", True, -1),
        ("Хвилин високого стресу", "e", "stress_high_min", 0, "хв", True, -1),
        ("Body Battery зарядилось", "e", "bb_charged", 0, "", False, +1),
        ("Body Battery витрачено", "e", "bb_drained", 0, "", True, 0),
    ]),
    ("🚶", "Активність", [
        ("Кроки", "b", "steps", 0, "", True, +1),
        ("Дистанція за день", "e", "dist_km", 1, "км", True, +1),
        ("Активні калорії", "e", "kcal_active", 0, "ккал", True, +1),
        ("Калорії всього", "e", "kcal_total", 0, "ккал", True, 0),
        ("Хвилин високої активності", "e", "min_high_active", 0, "хв", True, +1),
        ("Малорухомих хвилин", "e", "min_sedentary", 0, "хв", True, -1),
        ("Поверхів вгору", "e", "floors_up", 0, "", True, +1),
    ]),
    ("💧", "Вода", [
        ("Вода внесена", "e", "water_ml", 0, "мл", True, +1),
        ("Втрата води з потом (оцінка Garmin)", "e", "water_sweat_ml", 0, "мл", True, 0),
    ]),
    ("🏋️", "Навантаження і форма", [
        ("VO2max", "e", "vo2max", 1, "", False, +1),
        ("Гостре навантаження (7 дн)", "e", "load_acute", 0, "", False, 0),
        ("Хронічне навантаження", "e", "load_chronic", 0, "", False, 0),
        ("Співвідношення гострого/хронічного", "e", "acwr", 2, "", False, 0),
    ]),
]


def _trend_word(cur, prev, direction):
    if cur is None or prev is None or abs(prev) < 1:
        return ""
    ch = (cur - prev) / abs(prev) * 100
    if abs(ch) < 3:
        return " ≈ без змін"
    arrow = "▲" if ch > 0 else "▼"
    mark = ""
    if direction:
        good = (ch > 0) == (direction > 0)
        mark = " 🟢" if good else " 🔴"
    return f" {arrow}{abs(ch):.0f}%{mark}"


SYNC_LINE = ""
SYNC_AT = ""   # «HH:MM» останнього синку годинника; ставиться в compose()


def metric_row(label, get, today, nd, unit, cum, direction):
    """-> рядок (2 рядки тексту) або '' якщо даних немає."""
    f = lambda v: GF._fmt(v, nd) + (f" {unit}" if unit else "")
    off = 1 if cum else 0
    pts = [(_day(today, i), get(_day(today, i))) for i in range(off, WINDOW + off)]
    pts = [(d, v) for d, v in pts if v is not None]
    if not pts:
        return ""
    cur7 = [v for d, v in pts if d >= _day(today, 6 + off)]
    prev7 = [v for d, v in pts if _day(today, 13 + off) <= d < _day(today, 6 + off)]
    a7, n7 = GF._avg(cur7)
    ap, np_ = GF._avg(prev7)
    yv, tv = get(_day(today, 1)), get(today)
    head = []
    if yv is not None:
        head.append(f"вчора {f(yv)}")
    if tv is not None:
        head.append(f"сьогодні {f(tv)}" + (" (день не закінчено; станом на " + SYNC_AT + ")" if cum and SYNC_AT else
                                            " (день не закінчено)" if cum else ""))
    if not head:
        ld, lv = pts[0]
        head.append(f"останній запис {GF._dm(ld)}: {f(lv)}")
    tail = []
    if a7 is not None and n7 >= 3:
        s = f"7 дн. середнє {f(a7)}"
        if ap is not None and np_ >= 3:
            s += f" (раніше {f(ap)}{_trend_word(a7, ap, direction)})"
        tail.append(s)
    if len(pts) >= 4:
        hi = max(pts, key=lambda p: p[1])
        lo = min(pts, key=lambda p: p[1])
        if hi[1] != lo[1]:
            best, worst = (hi, lo) if direction >= 0 else (lo, hi)
            if direction:
                tail.append(f"найкраще {f(best[1])} ({GF._dm(best[0])}), найгірше {f(worst[1])} ({GF._dm(worst[0])})")
            else:
                tail.append(f"діапазон {f(lo[1])} ({GF._dm(lo[0])}) … {f(hi[1])} ({GF._dm(hi[0])})")
    out = f"{label}: " + " · ".join(head)
    if tail:
        out += "\n   " + " · ".join(tail)
    return out


# ─── окремі детерміновані блоки ─────────────────────────────────────────────

def _latest_ext(db, today, key, back=8):
    for i in range(back):
        r = db.get(_day(today, i))
        if isinstance(r, dict) and r.get(key) not in (None, "", {}):
            return _day(today, i), r
    return None, {}


def extra_lines(sec, ext, base, today):
    """Додаткові рядки-статуси (не ряди) для розділу."""
    L = []
    t = ext.get(today) or {}
    y = ext.get(_day(today, 1)) or {}
    last = t if t.get("sleep_score") is not None else y
    if sec == "Сон":
        bt = base.get(today) or base.get(_day(today, 1)) or {}
        if last.get("sleep_need_min") is not None:
            L.append(f"Потреба сну за Garmin: {GF._hm(last.get('sleep_need_min'))}")
        al = GF.SLEEP_ALIGN_UA.get(last.get("sleep_align"))
        if al:
            L.append(f"Режим сну: {al}")
        if bt.get("sleep_deep_min") is not None:
            L.append(f"Структура останньої ночі ({GF._dm(bt.get('date') or today)}): глибокий {bt.get('sleep_deep_min')} хв, "
                     f"REM {bt.get('sleep_rem_min')} хв, легкий {bt.get('sleep_light_min')} хв, неспання {bt.get('sleep_awake_min')} хв")
    elif sec == "Відновлення":
        h = last if last.get("hrv_status") else (t or y)
        if h.get("hrv_status"):
            L.append(f"HRV: статус «{GF.HRV_UA.get(h.get('hrv_status'), h.get('hrv_status'))}», тижневе середнє "
                     f"{GF._fmt(h.get('hrv_week'))} мс, норма {GF._fmt(h.get('hrv_base_low'))}–{GF._fmt(h.get('hrv_base_high'))} мс")
        rd = t.get("ready_morning") or t.get("ready_last") or y.get("ready_morning") or {}
        if rd.get("score") is not None:
            L.append(f"Готовність до тренувань: {GF._fmt(rd['score'])}/100 ({GF.READY_UA.get(rd.get('level'), '—')})")
    elif sec == "Активність":
        r = t if t.get("im_week_total") is not None else y
        if r.get("im_week_total") is not None:
            L.append(f"Інтенсивні хвилини за тиждень: {r.get('im_week_total')} з цілі {r.get('im_week_goal')}")
    elif sec == "Навантаження і форма":
        d, r = _latest_ext(ext, today, "ts_phrase")
        for line in GF.training_lines(r)[:4]:
            L.append(line)
    return L


def weight_block(today) -> list:
    L = []
    try:
        import healthai
        ser = healthai._weight_series(120)
    except Exception as e:
        _log("weight: " + str(e))
        ser = []
    if not ser:
        return ["Ваги з Garmin за 120 днів немає."]
    d, w = ser[-1]
    age = (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(d, "%Y-%m-%d")).days
    L.append(f"Остання вага: {w:.1f} кг ({GF._dm(d)}" + (f", {age} дн. тому" if age > 0 else ", сьогодні") + ")")
    L.append(f"До цілі {GF._fmt(WEIGHT_GOAL)} кг: {w - WEIGHT_GOAL:+.1f} кг")

    def near(back):
        tgt = _day(today, back)
        c = [(abs((datetime.strptime(x, "%Y-%m-%d") - datetime.strptime(tgt, "%Y-%m-%d")).days), x, v)
             for x, v in ser]
        c = [p for p in c if p[0] <= 3]
        return min(c) if c else None
    for back, name in ((7, "тиждень"), (30, "30 днів"), (90, "90 днів")):
        p = near(back)
        if p:
            L.append(f"Зміна за {name}: {w - p[2]:+.1f} кг (було {p[2]:.1f} кг, {GF._dm(p[1])})")
    last30 = [v for x, v in ser if x >= _day(today, 30)]
    if len(last30) >= 3:
        L.append(f"За 30 днів: мін {min(last30):.1f}, макс {max(last30):.1f}, замірів {len(last30)}")
    return L


def run_block(today) -> list:
    L = []
    try:
        import run_insight as RI
        rs = RI.runs(90)
    except Exception as e:
        _log("runs: " + str(e))
        rs = []
    if not rs:
        return ["Пробіжок ≥2 км за 90 днів у Garmin не знайдено."]
    now = datetime.strptime(today, "%Y-%m-%d").replace(hour=23, minute=59)
    wk = RI.weekly_km(rs, 6, now)
    L.append("Км по тижнях (пн–нд, останній — поточний): " + ", ".join(f"{GF._dm(a.strftime('%Y-%m-%d'))}: {km:g}" for a, km in wk))
    lr = RI.load_ratio(rs, now)
    if lr.get("ratio"):
        L.append(f"Бігове навантаження: 7 днів {lr['acute']:g} км, норма {lr['chronic']:g} км/тиж (×{lr['ratio']:g})")
    for r in rs[-4:]:
        s = f"{r['date'].strftime('%d.%m')}: {r['km']:g} км, темп {RI.fmt_pace(r['pace'])}/км"
        if r.get("hr"):
            s += f", пульс {r['hr']:g}"
        if r.get("te"):
            s += f", ефект {r['te']:g}"
        L.append("Біг " + s)
    last4 = rs[-4:]
    if len(rs) >= 4 and last4[0]["pace"]:
        prev = rs[-8:-4]
        if len(prev) >= 3:
            pa = sum(r["pace"] for r in prev) / len(prev)
            ca = sum(r["pace"] for r in last4) / len(last4)
            L.append(f"Середній темп: останні 4 пробіжки {RI.fmt_pace(ca)}/км, попередні {len(prev)} — {RI.fmt_pace(pa)}/км")
    try:
        rd = RI.readiness(rs=rs)
        pl = RI.plan(rd, rs)
        lvl = {"green": "зелений", "yellow": "жовтий", "red": "червоний"}.get(rd["level"], rd["level"])
        L.append(f"Готовність до бігу за правилами бота: {lvl}" + (" — " + "; ".join(rd["reasons"]) if rd.get("reasons") else ""))
        L.append(f"Орієнтир сесії: {pl['title']}" + (f", ~{pl['km']:g} км" if pl.get("km") else "")
                 + (f", пульс до {pl['hr_cap']:g}" if pl.get("hr_cap") else ""))
    except Exception as e:
        _log("run readiness: " + str(e))
    return L


def schedule_line(today) -> str:
    try:
        sm = K.shift_map(7)
    except Exception as e:
        _log("shift_map: " + str(e))
        return ""
    ua = {"early": "рання 06:00–18:00", "night": "нічна 18:00–06:00", "free": "вільний"}
    ds = ["пн", "вт", "ср", "чт", "пт", "сб", "нд"]
    parts = []
    for d in sorted(sm):
        try:
            wd = ds[datetime.strptime(d, "%Y-%m-%d").weekday()]
        except Exception:
            wd = ""
        parts.append(f"{GF._dm(d)} {wd} — {ua.get(sm[d], sm[d])}")
    return "; ".join(parts)


def build_sections(db, base, today) -> list:
    """-> [(icon, title, [рядки])]; порожні розділи відкидаються."""
    out = []
    for icon, title, rows in SECTIONS:
        L = []
        for label, src, key, nd, unit, cum, direction in rows:
            get = _getter(db if src == "e" else base, key)
            r = metric_row(label, get, today, nd, unit, cum, direction)
            if r:
                L.append(r)
        L += extra_lines(title, db, base, today)
        if L:
            out.append((icon, title, L))
        if title == "Навантаження і форма":
            rl = run_block(today)
            if rl:
                out.append(("🏃", "Біг (за активностями Garmin)", rl))
            wl = weight_block(today)
            if wl:
                out.append(("⚖️", "Вага", wl))
    return out


def sections_text(secs) -> str:
    return "\n\n".join(f"[{t}]\n" + "\n".join(L) for _, t, L in secs)


# ─── AI ──────────────────────────────────────────────────────────────────────

_RULES = """СУВОРО: використовуй ТІЛЬКИ числа й факти з даних нижче. Нічого не вигадуй: самопочуття, настрій, причини, діагнози, ліки, харчування.
Кореляція — не причина: пиши «схоже на звʼязок». Чого не видно — «з даних не видно».
Дані «сьогодні» неповні (день не закінчений): кроки, вода, калорії, стрес за сьогодні НЕ вважай «мало». Вода — лише те, що Олег вніс у Garmin; не внесено ≠ не пив.
Усі числа бери з даних РІВНО як є: НЕ округлюй (13710 — не «13 тисяч»), не оцінюй «приблизно». Якщо в даних є рядок про синк годинника — «сьогодні» лише до того часу, реально більше.
Усі числа бери з даних. Для нових цілей (хвилини, км) використовуй орієнтир сесії з розділу «Біг» або числа з даних.
Графік змін береш ТІЛЬКИ з рядка ГРАФІК; часів виходу на роботу не вигадуй.
Мова українська, прості слова, терміни Garmin тлумач коротко. Без привітань і кліше."""

_P_ANALYSIS = """Ти особистий аналітик здоров'я Олега (37 р., Кошице, бігун, змінний графік, ціль — 75 кг). Дані — з Garmin (Venu X1).
{rules}

ДАНІ:
{facts}

Формат — ТІЛЬКИ JSON, кожне поле 2-4 речення з числами:
{{"verdict":"загальна картина за 14 днів: що добре, що просідає",
"sleep":"сон: тривалість, структура, оцінка, режим, що виправити",
"recovery":"HRV, пульс спокою, Body Battery, SpO2, готовність: чи відновлюється",
"stress_energy":"стрес і енергія за днями, що забирає/дає батарейку",
"activity":"кроки, дистанція, калорії, інтенсивні хвилини, малорухомий час",
"training":"статус тренувань, навантаження acute/chronic, баланс, VO2max, прогнози забігів",
"running":"біг: обсяг по тижнях, темп/пульс, готовність, що означає",
"weight":"вага: динаміка, відстань до цілі",
"water":"вода: внесено vs ціль, регулярність",
"links":["до 4 звʼязків між показниками (лише якщо видно з чисел), кожен до 230 символів"]}}"""

_P_PLAN = """Ти особистий коуч здоров'я Олега (37 р., Кошице, бігун, змінний графік, ціль — 75 кг). Дані — з Garmin (Venu X1).
{rules}

ДАНІ:
{facts}

Склади ПЛАН і РЕКОМЕНДАЦІЇ. Кожен пункт конкретний, привʼязаний до числа з даних (до 190 символів). Формат — ТІЛЬКИ JSON:
{{"priorities":["3 головні пріоритети на найближчий тиждень, за важливістю"],
"today":["2-4 дії на сьогодні/найближчу ніч з урахуванням графіка і відновлення"],
"next3":["3-4 дії на найближчі 3 дні"],
"week":["3-5 цілей на тиждень (біг, сон, вода, рух, вага) із цифрами"],
"running":["2-3 пункти по бігу: коли, який тип (легкий/рівний), орієнтир по пульсу — з урахуванням графіка, готовності і балансу навантаження Garmin"],
"recommendations":["4-6 рекомендацій: сон, вода, відновлення, навантаження, вага — кожна з причиною з даних"],
"goals":["2-3 пункти про прогрес до цілей: вага 75 кг, VO2max, форма — де зараз і що змінити"],
"watch":["до 3 ризиків/на що звернути увагу, лише якщо видно з даних"],
"data_gaps":["до 3 речей, яких бракує в даних Garmin для кращого аналізу (що не заміряється чи не внесено)"],
"ask":["до 3 коротких питань до Олега або що варто внести/відзначити в Garmin, щоб наступний розбір був точніший"]}}"""

_A_KEYS = ("sleep", "recovery", "stress_energy", "activity", "training", "running", "weight", "water")
_P_KEYS = (("priorities", 3, 200), ("today", 4, 200), ("next3", 4, 200), ("week", 5, 200), ("running", 3, 210),
           ("recommendations", 6, 220), ("goals", 3, 220), ("watch", 3, 220), ("data_gaps", 3, 200), ("ask", 3, 200))


def _verify(prompt, x, lim):
    x = str(x or "").strip()[:lim]
    if not x:
        return ""
    try:
        import truth
        x = (truth.verify(prompt, x, TAG) or "").strip()
    except Exception as e:
        _log("truth: " + str(e))
    return x


def _list(data, key, mx, lim, prompt):
    v = data.get(key) or []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    return [y for y in (_verify(prompt, x, lim) for x in v[:mx]) if y]


def facts(db, base, today, secs) -> str:
    parts = [SYNC_LINE.replace("⌚ ", "СИНК ГОДИННИКА: ") if SYNC_LINE else "", sections_text(secs)]
    sc = schedule_line(today)
    if sc:
        parts.append("ГРАФІК (з календаря, 7 днів): " + sc)
    try:
        ft = GF.facts_text(today, db, with_trends=False)
        if ft:
            parts.append(ft)
    except Exception as e:
        _log("facts_text: " + str(e))
    return "\n\n".join(p for p in parts if p).strip()


def build_analysis(ft) -> dict:
    prompt = _P_ANALYSIS.format(rules=_RULES, facts=ft)
    try:
        data = K.gemini_json(prompt, max_tokens=2800, temperature=0.5, tag="healthext_a", want="dict")
    except Exception as e:
        _log("ai A: " + str(e))
        return {}
    if not isinstance(data, dict) or not str(data.get("verdict") or "").strip():
        return {}
    out = {"verdict": _verify(prompt, data.get("verdict"), 700)}
    for k in _A_KEYS:
        out[k] = _verify(prompt, data.get(k), 650)
    out["links"] = _list(data, "links", 4, 250, prompt)
    return out if out["verdict"] else {}


def build_plan(ft) -> dict:
    prompt = _P_PLAN.format(rules=_RULES, facts=ft)
    try:
        data = K.gemini_json(prompt, max_tokens=3000, temperature=0.5, tag="healthext_p", want="dict")
    except Exception as e:
        _log("ai B: " + str(e))
        return {}
    if not isinstance(data, dict):
        return {}
    out = {k: _list(data, k, mx, lim, prompt) for k, mx, lim in _P_KEYS}
    return out if any(out.values()) else {}


# ─── рендер ──────────────────────────────────────────────────────────────────

def _row_html(line):
    first, _, rest = line.partition("\n")
    name, sep, val = first.partition(": ")
    if sep:
        first = f"<b>{_esc(name)}</b>: {_esc(val)}"
    else:
        first = _esc(first)
    return first + (("\n" + _esc(rest)) if rest else "")


def _pack(blocks, limit=3700) -> list:
    msgs, cur = [], ""
    for b in blocks:
        if len(b) > limit:
            b = b[:limit]
        if cur and len(cur) + len(b) + 2 > limit:
            msgs.append(cur)
            cur = b
        else:
            cur = (cur + "\n\n" + b) if cur else b
    if cur:
        msgs.append(cur)
    return msgs


def render(secs, an, pl, today) -> list:
    blocks = [f"📚 <b>Розширений розбір здоров'я</b> · {GF._dm(today)}\n<i>Усе з Garmin Connect. Порівняння: останні 7 днів проти попередніх 7. 🟢 краще · 🔴 гірше</i>"
              + (("\n" + SYNC_LINE) if SYNC_LINE else "")]
    if an.get("verdict"):
        blocks.append("📌 <b>Загальна картина</b>\n" + _esc(an["verdict"]))
    titles = {"Сон": "sleep", "Відновлення": "recovery", "Стрес і енергія": "stress_energy",
              "Активність": "activity", "Навантаження і форма": "training",
              "Біг (за активностями Garmin)": "running", "Вага": "weight", "Вода": "water"}
    for icon, title, L in secs:
        body = "\n".join(_row_html(r) for r in L)
        k = titles.get(title)
        if an.get(k):
            body += "\n💬 " + _esc(an[k])
        blocks.append(f"{icon} <b>{_esc(title)}</b>\n" + body)
    if an.get("links"):
        blocks.append("🔗 <b>Звʼязки між показниками</b>\n" + "\n".join("• " + _esc(x) for x in an["links"]))

    def sec(icon, title, items):
        if items:
            blocks.append(f"{icon} <b>{title}</b>\n" + "\n".join("• " + _esc(x) for x in items))
    sec("⭐", "Пріоритети на тиждень", pl.get("priorities"))
    sec("🎯", "Сьогодні", pl.get("today"))
    sec("📆", "Найближчі 3 дні", pl.get("next3"))
    sec("🗓", "Цілі на тиждень", pl.get("week"))
    sec("🏃", "Біг", pl.get("running"))
    sec("💡", "Рекомендації", pl.get("recommendations"))
    sec("🏁", "Цілі і прогрес", pl.get("goals"))
    sec("👀", "Увага", pl.get("watch"))
    sec("🕳", "Чого бракує в даних", pl.get("data_gaps"))
    sec("✍️", "Що внести / уточнити", pl.get("ask"))
    if not an and not pl:
        blocks.append("⚠️ AI зараз не відповів (або відповідь не пройшла перевірку фактів) — лише цифри з Garmin.")
    else:
        if not an:
            blocks.append("⚠️ AI-тлумачення розділів недоступне — лише цифри й план.")
        if not pl:
            blocks.append("⚠️ AI-план недоступний — лише цифри й тлумачення.")
    blocks.append("<i>Числа — з Garmin Connect, AI лише тлумачить. Звʼязки — кореляції, не причини. Це не медична порада.</i>")
    return [m[:3900] for m in _pack(blocks)]


def keyboard():
    return [[{"text": "🔬 Усі дані + AI", "callback_data": "hrp_full"},
             {"text": "🔄 Оновити", "callback_data": "hrp_ext"}],
            [{"text": "📅 День", "callback_data": "hrp_day"}, {"text": "🗒 Тиждень", "callback_data": "hrp_week"}]]


def compose(today=None):
    """-> (messages, had_data). Без відправки."""
    db = GF.load()
    base = base_db()
    today = today or GF.local_today()
    global SYNC_AT, SYNC_LINE
    SYNC_AT, SYNC_LINE = "", ""
    try:
        import garmin_fresh as GFR
        t = GFR.device_sync_dt(base)
        SYNC_AT = t.strftime("%H:%M") if t else ""
        SYNC_LINE = GFR.sync_line(base)
    except Exception as e:
        _log("sync_line: " + str(e))
    secs = build_sections(db, base, today) if (db or base) else []
    if not secs:
        return ([f"📚 <b>Розширений розбір</b> · {GF._dm(today)}\n\nУ Garmin поки немає даних для розбору. "
                 "Вони підтягнуться при найближчому синку — спробуй за кілька хвилин."], False)
    an, pl = {}, {}
    ft = facts(db, base, today, secs)
    if ft:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as ex:
            fa = ex.submit(build_analysis, ft)
            fp = ex.submit(build_plan, ft)
            try:
                an = fa.result(timeout=170) or {}
            except Exception as e:
                _log("A: " + str(e))
            try:
                pl = fp.result(timeout=170) or {}
            except Exception as e:
                _log("B: " + str(e))
    return render(secs, an, pl, today), True


def send_ext(sender=None) -> bool:
    try:
        import healthfull
        healthfull.refresh()
    except Exception as e:
        _log("refresh: " + str(e))
    msgs, _ = compose()
    send = sender or (lambda t, kb: K.send_card(t, kb, tag=TAG))
    ok = True
    for i, m in enumerate(msgs):
        ok = bool(send(m, keyboard() if i == len(msgs) - 1 else None)) and ok
    return ok


def handle(data):
    if (data or "") == "hrp_ext":
        ok = send_ext()
        return {"ok": ok, "text": "Надіслано" if ok else "Не вдалось надіслати"}
    return {"ok": False, "text": "Невідома дія"}
