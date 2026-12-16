#!/usr/bin/env python3
"""
healthreport.py — звіти по здоров'ю з Garmin за ДЕНЬ, МІСЯЦЬ і РІК.

Принцип: усі числа, тренди й висновки «добре/погано» рахує КОД з реальних
даних Garmin Connect (health.json + пробіжки). AI лише формулює пояснення з уже
пораховних фактів, і кожне його речення проходить truth.verify. Немає даних —
метрика пропускається і про це чесно сказано. Нічого не вигадується.

Періоди:
  day   — найсвіжіший день проти особистої норми за попередні 30 днів
          (+ лінія тренду останніх 14 днів);
  month — останні 30 днів проти попередніх 30 (+ лінія тренду, найкращий і
          найгірший день);
  year  — уся доступна історія (до 365 днів): місяць за місяцем і тренд.
          Історія Garmin у боті починається з 17.05.2026, тож «рік» поки що
          це ~пів року — звіт про це прямо пише.

Тренд = лінійна регресія по днях. Він «значущий», якщо |r| ≥ 0.3 і зміна за
період ≥ порога метрики (інакше «без змін»). Напрям оцінюється знаком метрики:
HRV/сон/кроки вищі — краще, пульс спокою/стрес вищі — гірше.

Автоматично (мало, щоб не спамити): щодня один компактний текст о 9–20 (тільки
коли в Garmin вже є сон/HRV за сьогодні; /здоров_авто вмикає/вимикає),
раз на місяць 1–3 числа, раз на рік 1–3 січня. Тиша/mute поважаються.
Команди: /здоров_день /здоров_місяць /здоров_рік /звіт_здоровя. Кнопки hrp_*.
"""
import io
import math
import re
import statistics
import healthextra as X
from datetime import datetime, timedelta

import ai_kit as K

TAG = "healthreport"
STATE_FILE = "healthreport_state.json"
GOAL_KG = 75.0
HISTORY_START = "2026-05-17"

# поле, назва, одиниця, знак (+1 вище=гірше, -1 вище=краще), поріг зміни в %, знаків після коми
FIELDS = [
    ("sleep_hours", "Сон", "год", -1, 4.0, 1),
    ("hrv", "HRV", "мс", -1, 4.0, 0),
    ("hr_avg", "Пульс спокою", "уд/хв", +1, 2.5, 0),
    ("stress", "Стрес", "", +1, 5.0, 0),
    ("body_battery", "Body Battery", "/100", -1, 5.0, 0),
    ("steps", "Кроки", "", -1, 6.0, 0),
    ("spo2", "SpO₂", "%", -1, 0.7, 1),
    ("weight_kg", "Вага", "кг", 0, 1.0, 1),
    ("vo2max", "VO₂max", "", -1, 2.0, 1),
]
# Зсув виміру в самих даних Garmin: до 08.10.2026 пульс ~70–98 і HRV ~28–45, з 08.10 —
# пульс ~44–53 і HRV ~50–62 за ОДИН день (фізіологічно неможливо: інший пристрій/спосіб виміру).
# Щоб не будувати «тренд» на артефакті, ці два показники беремо лише з цієї дати й чесно про це пишемо.
SINCE = {"hr_avg": "2026-10-08", "hrv": "2026-10-08"}
SINCE_WHY = ("Пульс спокою і HRV до {d} у Garmin-даних виміряні інакше (стрибок за добу: пульс ~75→~48, "
             "HRV ~35→~55) — для чесних трендів беру їх лише з {d}.")
INCOMPLETE_TODAY = ("steps", "stress", "body_battery")
CORE = ("sleep_hours", "hrv", "hr_avg")
MIN_N = {"day": 7, "week": 4, "month": 10, "year": 20}
PERIOD_NAME = {"day": "день", "week": "тиждень", "month": "місяць", "year": "рік"}
PREV_LABEL = {"week": "попередні 7 днів", "month": "попередні 30 днів"}
ARROW = {1: "↗", -1: "↘", 0: "→"}


def _log(m):
    K.log(TAG, m)


def _why(t):
    try:
        import watch_health
        watch_health.why(TAG, t)
    except Exception:
        pass


def _today():
    return K.now().date()


def _d(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


def _ds(d):
    return d.strftime("%Y-%m-%d")


def _dm(d):
    return d.strftime("%d.%m")


# ─── ЧИСЛА ───────────────────────────────────────────────────────────────────

def _health():
    import garmin_weekly
    return garmin_weekly._health()


def _series(health, field, start, end, today=None):
    import garmin_weekly
    if field in SINCE and start < _d(SINCE[field]):
        start = _d(SINCE[field])
    out = garmin_weekly._daily(health, field, start, end) if start <= end else {}
    today = today or _today()
    if field in INCOMPLETE_TODAY:
        out.pop(_ds(today), None)
        # запис, збережений того ж дня зарання, — це знімок, а не підсумок дня
        for k in list(out):
            sv = str((health.get(k) or {}).get("saved_at") or "")
            if sv[:10] == k and len(sv) >= 13 and int(sv[11:13] or 0) < 22:
                out.pop(k, None)
    return out


def _linreg(pts):
    """pts=[(x,y)] -> (slope, r). Без numpy."""
    n = len(pts)
    if n < 3:
        return 0.0, 0.0
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    syy = sum((p[1] - my) ** 2 for p in pts)
    sxy = sum((p[0] - mx) * (p[1] - my) for p in pts)
    if sxx <= 0:
        return 0.0, 0.0
    slope = sxy / sxx
    r = sxy / math.sqrt(sxx * syy) if syy > 0 else 0.0
    return slope, r


def _rolling(vals: dict, win: int):
    ks = sorted(vals)
    out = {}
    for k in ks:
        d = _d(k)
        w = [vals[x] for x in ks if 0 <= (d - _d(x)).days < win]
        if w:
            out[k] = sum(w) / len(w)
    return out


def _fmt(v, dec=1):
    if v is None:
        return "—"
    if dec == 0:
        return f"{v:,.0f}".replace(",", " ")
    return f"{v:.{dec}f}"


def _sgn_state(delta_dir, sign):
    """delta_dir: +1 зросло, -1 впало; sign: +1 вище=гірше. -> good/bad/flat"""
    if not delta_dir or not sign:
        return "flat"
    return "bad" if delta_dir * sign > 0 else "good"


def _trend(vals: dict, start, end, thr_pct, sign, min_n):
    """Лінія тренду по днях у вікні [start,end]."""
    pts = [((_d(k) - start).days, v) for k, v in vals.items()]
    # мало заміряних днів у вікні — лінію тренду не будуємо (була б вигадкою)
    if len(pts) < min_n or len(pts) < 0.4 * ((end - start).days + 1):
        return None
    slope, r = _linreg(pts)
    span = max((end - start).days, 1)
    change = slope * span
    mean = sum(p[1] for p in pts) / len(pts)
    pct = (change / mean * 100.0) if mean else 0.0
    sig = abs(r) >= 0.3 and abs(pct) >= thr_pct
    dirn = (1 if change > 0 else -1) if sig else 0
    return {"slope": slope, "r": round(r, 2), "change": change, "pct": round(pct, 1),
            "dir": dirn, "state": _sgn_state(dirn, sign), "a": change_start(slope, pts)}


def change_start(slope, pts):
    """Значення лінії тренду на початку вікна (для малювання)."""
    n = len(pts)
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    return my - slope * mx


def _combine(cmp_state, trend_state):
    if cmp_state == "flat":
        return trend_state
    if trend_state == "flat" or trend_state == cmp_state:
        return cmp_state
    return "mixed"


def windows(period, today, health):
    """-> dict start,end,pstart,pend (pstart None для day/year), trend_start."""
    if period == "day":
        days = [k for k in health if _d(k) <= today and
                sum(1 for f in CORE if _val_ok(health[k], f)) >= 2]
        end = _d(max(days)) if days else today
        return {"start": end, "end": end, "pstart": end - timedelta(days=30), "pend": end - timedelta(days=1),
                "tstart": end - timedelta(days=13)}
    if period == "week":
        end = today
        return {"start": end - timedelta(days=6), "end": end, "pstart": end - timedelta(days=13),
                "pend": end - timedelta(days=7), "tstart": end - timedelta(days=6)}
    if period == "month":
        end = today
        return {"start": end - timedelta(days=29), "end": end, "pstart": end - timedelta(days=59),
                "pend": end - timedelta(days=30), "tstart": end - timedelta(days=29)}
    first = min([_d(k) for k in health] or [today])
    start = max(first, today - timedelta(days=364))
    return {"start": start, "end": today, "pstart": None, "pend": None, "tstart": start}


def _val_ok(rec, field):
    import garmin_weekly
    return garmin_weekly._val(rec, field) is not None


def analyze_metric(health, spec, period, w, today):
    field, name, unit, sign, thr, dec = spec
    cur = _series(health, field, w["start"], w["end"], today)
    if not cur:
        if field in INCOMPLETE_TODAY and period == "day":
            return {"field": field, "name": name, "skipped": "день ще не завершено — це лише знімок"}
        return None
    row = {"field": field, "name": name, "unit": unit, "dec": dec, "n": len(cur), "sign": sign,
           "cur_vals": cur}
    first_day, last_day = min(cur), max(cur)
    row["first_day"], row["last_day"] = first_day, last_day
    mean = statistics.mean(cur.values())
    row["mean"] = mean
    row["last"] = cur[last_day]
    # знак ваги: ціль 75 кг — якщо вище, нижче = краще
    if field == "weight_kg":
        sign = +1 if mean > GOAL_KG + 0.5 else 0
        row["sign"] = sign
    min_n = MIN_N[period]
    # ── порівняння ──
    cmp_state, row["cmp"] = "flat", None
    if period == "day":
        base = _series(health, field, w["pstart"], w["pend"], today)
        if len(base) >= MIN_N["day"]:
            bm = statistics.mean(base.values())
            sd = statistics.pstdev(base.values())
            v = cur[last_day]
            pct = ((v - bm) / bm * 100.0) if bm else 0.0
            z = ((v - bm) / sd) if sd > 0 else 0.0
            notable = abs(z) >= 1.0 and abs(pct) >= thr * 0.5
            dirn = (1 if v > bm else -1) if notable else 0
            cmp_state = _sgn_state(dirn, sign)
            row["cmp"] = {"base": bm, "sd": sd, "pct": round(pct, 1), "z": round(z, 2), "n": len(base),
                          "dir": dirn, "label": "норма за 30 днів", "state": cmp_state}
            row["base_vals"] = base
    elif period in ("month", "week"):
        prev = _series(health, field, w["pstart"], w["pend"], today)
        if len(prev) >= min_n:
            pm = statistics.mean(prev.values())
            pct = ((mean - pm) / pm * 100.0) if pm else 0.0
            notable = abs(pct) >= thr
            dirn = (1 if mean > pm else -1) if notable else 0
            cmp_state = _sgn_state(dirn, sign)
            row["cmp"] = {"base": pm, "pct": round(pct, 1), "dir": dirn, "n": len(prev),
                          "label": PREV_LABEL[period], "state": cmp_state, "prev_vals": prev}
    else:
        # рік: перші 30 днів історії проти останніх 30
        ks = sorted(cur)
        head = {k: cur[k] for k in ks if (_d(k) - _d(ks[0])).days < 30}
        tail = {k: cur[k] for k in ks if (_d(ks[-1]) - _d(k)).days < 30}
        if (_d(ks[-1]) - _d(ks[0])).days >= 60 and len(head) >= 5 and len(tail) >= 5:
            hm, tm = statistics.mean(head.values()), statistics.mean(tail.values())
            pct = ((tm - hm) / hm * 100.0) if hm else 0.0
            notable = abs(pct) >= thr
            dirn = (1 if tm > hm else -1) if notable else 0
            cmp_state = _sgn_state(dirn, sign)
            row["cmp"] = {"base": hm, "now": tm, "pct": round(pct, 1), "dir": dirn,
                          "label": f"перші 30 днів ({_dm(_d(ks[0]))})", "state": cmp_state}
    # ── лінія тренду ──
    tstart = w["tstart"]
    tvals = _series(health, field, tstart, w["end"], today) if period == "day" else cur
    # тиждень = 7 точок: лінія тренду на них — шум (сон 4.7→11.1 дав би «+7 год»), тому лише порівняння з попереднім
    tr = None if period == "week" else _trend(tvals, tstart, w["end"], thr, sign, MIN_N["day"] if period == "day" else min_n)
    row["trend"] = tr
    row["tvals"] = tvals
    row["state"] = _combine(cmp_state, tr["state"] if tr else "flat")
    # ── найкращий / найгірший день ──
    if sign and len(cur) >= 5 and period != "day":
        best = (max if sign < 0 else min)(cur, key=cur.get)
        worst = (min if sign < 0 else max)(cur, key=cur.get)
        row["best"] = (best, cur[best])
        row["worst"] = (worst, cur[worst])
    if period == "year":
        months = {}
        for k, v in cur.items():
            months.setdefault(k[:7], []).append(v)
        row["months"] = {m: (statistics.mean(v), len(v)) for m, v in sorted(months.items()) if len(v) >= 5}
    return row


def runs_stats(period, w, acts=None, today=None):
    try:
        import run_insight
        rs = run_insight.runs(days=400, acts=acts) if acts is not None else run_insight.runs(days=400)
    except Exception as e:
        _log("runs: " + str(e))
        return {}
    today = today or _today()

    def pick(a, b):
        return [r for r in rs if a <= r["date"].date() <= b]

    def agg(L):
        if not L:
            return {"n": 0, "km": 0.0, "pace": None, "hr": None, "load": None, "longest": None}
        km = sum(r["km"] for r in L)
        sec = sum(r["dur"] for r in L)
        hrs = [r["hr"] for r in L if r.get("hr")]
        loads = [r["load"] for r in L if r.get("load")]
        return {"n": len(L), "km": round(km, 1), "pace": round(sec / km) if km else None,
                "hr": round(sum(hrs) / len(hrs)) if hrs else None,
                "load": round(sum(loads)) if loads else None,
                "longest": round(max(r["km"] for r in L), 1)}
    cur = pick(w["start"], w["end"])
    out = {"cur": agg(cur), "list": cur}
    km_by = {}
    for r in rs:
        k = _ds(r["date"].date())
        km_by[k] = km_by.get(k, 0.0) + r["km"]
    out["all_km"] = km_by
    if w["pstart"] and period in ("month", "week"):
        out["prev"] = agg(pick(w["pstart"], w["pend"]))
    if period == "year":
        mon = {}
        for r in cur:
            mon.setdefault(r["date"].strftime("%Y-%m"), []).append(r)
        out["months"] = {m: agg(L) for m, L in sorted(mon.items())}
        if cur:
            out["first_run"] = _ds(cur[0]["date"].date())
    if period == "month":
        wk = {}
        for r in cur:
            i = (r["date"].date() - w["start"]).days // 7
            wk[i] = wk.get(i, 0.0) + r["km"]
        out["weeks"] = [round(wk.get(i, 0.0), 1) for i in range(5)]
        if out["weeks"][-1] == 0:
            out["weeks"].pop()
    return out


def analyze(health, period, today=None, acts=None):
    today = today or _today()
    w = windows(period, today, health)
    rows, skipped = [], []
    for spec in FIELDS:
        r = analyze_metric(health, spec, period, w, today)
        if r is None:
            skipped.append(spec[1])
        elif r.get("skipped"):
            skipped.append(f"{r['name']} ({r['skipped']})")
        else:
            rows.append(r)
    a = {"period": period, "w": w, "today": today, "rows": rows, "skipped": skipped,
         "runs": runs_stats(period, w, acts, today)}
    ds = sorted({k for r in rows for k in r["cur_vals"]})
    a["days_with_data"] = len(ds)
    a["last_data_day"] = ds[-1] if ds else ""
    a["first_data_day"] = ds[0] if ds else ""
    a["notes"] = _notes(a)
    try:
        _extras(a, health)
    except Exception as e:
        _log("extras: " + str(e))
    a["recs"] = rules(a)
    return a


def _extras(a, health):
    """Індекс відновлення, кореляції, патерн днів тижня, рекорди, ціль — усе кодом, з Garmin."""
    w, today, per = a["w"], a["today"], a["period"]
    a["rec"] = X.recovery_summary(health, w["start"], w["end"], w["pstart"], w["pend"], _series, today)
    lo = max(w["end"] - timedelta(days=89 if per != "year" else 400), _d(HISTORY_START))
    km = (a.get("runs") or {}).get("all_km")
    a["corr"] = X.correlations(health, lo, w["end"], _series, today, run_km=km)
    wd = []
    for f in ("sleep_hours", "hrv", "stress", "steps"):
        x = X.weekday(health, f, lo, w["end"], _series, today)
        if x:
            wd.append(x)
    a["wd"] = wd
    a["records"] = X.records(health, w["start"], w["end"], _series, today) if per != "day" else {}
    a["goal"] = X.goal(health, _series, today, GOAL_KG, _d(HISTORY_START))


def _notes(a):
    N = []
    today = a["today"]
    if a["last_data_day"]:
        age = (today - _d(a["last_data_day"])).days
        if age >= 2:
            N.append(f"Найсвіжіші дані Garmin у боті — {_dm(_d(a['last_data_day']))} ({age} дн. тому): "
                     "синхронізація могла відстати, висновки про останні дні неповні.")
    if a["period"] == "year" and a["first_data_day"]:
        days = (today - _d(a["first_data_day"])).days + 1
        N.append(f"Історія Garmin у боті є лише з {_dm(_d(a['first_data_day']))}.{a['first_data_day'][:4]} "
                 f"({days} дн.), тому «рік» — це лише {days} дн.")
    w = a["w"]
    lo = w["pstart"] or w["start"]
    clipped = [f for f in SINCE if any(r["field"] == f for r in a["rows"]) and lo < _d(SINCE[f])]
    if clipped:
        N.append(SINCE_WHY.format(d=_dm(_d(SINCE[clipped[0]]))))
    if a["period"] == "week":
        n = a["days_with_data"]
        if n and n < 5:
            N.append(f"З 7 днів дані є лише за {n} — висновки тижня приблизні.")
    if a["period"] == "month":
        n = a["days_with_data"]
        if n and n < 20:
            N.append(f"З 30 днів дані є лише за {n} — тренди приблизні.")
    return N


# ─── ПРАВИЛА (детерміновані рекомендації) ────────────────────────────────────

def _row(a, f):
    for r in a["rows"]:
        if r["field"] == f:
            return r
    return None


def _st(r):
    return r["state"] if r else "none"


def rules(a):
    """[(тип '+','-','•', текст)]. Лише з реальних чисел, без AI."""
    R = []
    sl, hrv, hr = _row(a, "sleep_hours"), _row(a, "hrv"), _row(a, "hr_avg")
    stress, steps, wt = _row(a, "stress"), _row(a, "steps"), _row(a, "weight_kg")
    bb = _row(a, "body_battery")
    per = a["period"]
    if _st(hrv) in ("bad",) and _st(hr) in ("bad",):
        R.append(("-", "HRV падає, а пульс спокою росте — ознака недовідновлення. "
                       "Знизь інтенсивність на 2–3 дні (легкий біг/ходьба), лягай раніше."))
    elif _st(hrv) == "bad":
        R.append(("-", "HRV нижче за норму — дай тілу день легшого навантаження, стеж за сном і стресом."))
    elif _st(hr) == "bad":
        R.append(("-", "Пульс спокою підвищений — перевір сон, алкоголь/пізню їжу, не нарощуй навантаження."))
    if _st(hrv) == "good" and _st(hr) in ("good", "flat"):
        R.append(("+", "HRV зростає/вище норми — відновлення в порядку, можна тримати або обережно додавати навантаження."))
    if sl:
        m = sl["mean"]
        if per != "day" and m < 7.0:
            R.append(("-", f"Сон у середньому {m:.1f} год — менше 7. Найпростіший важіль для HRV, стресу і бігу: "
                           "фіксуй час відбою, особливо між змінами."))
        elif per == "day" and sl["last"] < 6.0:
            R.append(("-", f"Сьогодні сну лише {sl['last']:.1f} год — тримай легкий день, без інтенсиву."))
        elif _st(sl) == "good":
            R.append(("+", "Сон покращується — це найкраще, що можна зберегти."))
        elif _st(sl) == "bad":
            R.append(("-", "Сон скорочується — пріоритет номер один на найближчі дні."))
    if stress and _st(stress) == "bad":
        R.append(("-", "Стрес росте — 5–10 хв дихальної вправи або прогулянка після зміни; зверни увагу на дні піку."))
    elif stress and _st(stress) == "good":
        R.append(("+", "Стрес знижується — що б ти не робив останнім часом, воно працює."))
    if bb and _st(bb) == "bad":
        R.append(("-", "Body Battery заряджається гірше — відновлення вночі недостатнє."))
    if steps and _st(steps) == "bad":
        R.append(("-", "Активність (кроки) просіла — додай короткі прогулянки в дні без бігу."))
    elif steps and _st(steps) == "good":
        R.append(("+", "Щоденна активність росте."))
    rc = a.get("rec")
    if rc and rc.get("delta") is not None and per != "day":
        if rc["delta"] <= -8:
            R.append(("-", f"Індекс відновлення впав: {rc['prev_mean']:.0f} → {rc['mean']:.0f}. "
                           "Подивись, який компонент просів (сон, HRV чи пульс), і почни зі сну."))
        elif rc["delta"] >= 8:
            R.append(("+", f"Індекс відновлення виріс: {rc['prev_mean']:.0f} → {rc['mean']:.0f} — режим працює."))
    if rc and per == "day" and rc["last"] < 40:
        R.append(("-", f"Індекс відновлення сьогодні {rc['last']} з 100 — день без інтенсиву, рано лягти."))
    for c in ((a.get("corr") or [])[:1] if per != "day" else []):
        R.append(("•", c["text"] + " (звʼязок, а не доведена причина)."))
    for x in (a.get("wd") or []):
        if x["field"] == "sleep_hours" and per != "day":
            R.append(("•", f"Найкоротший сон у твоїх даних — {X.WEEKDAYS[x['lo']]} ({x['means'][x['lo']]:.1f} год), "
                           f"найдовший — {X.WEEKDAYS[x['hi']]} ({x['means'][x['hi']]:.1f} год): "
                           "плануй відбій перед днем із коротким сном."))
            break
    if wt:
        last = wt["last"]
        if last > GOAL_KG:
            msg = f"Вага {last:.1f} кг, до цілі {GOAL_KG:g} кг ще {last - GOAL_KG:.1f} кг."
            if wt["trend"] and wt["trend"]["dir"] < 0:
                g = a.get("goal") or {}
                eta = (f" Якщо темп {g['per_week']:+.2f} кг/тиж. збережеться, це ~{g['eta_days']} дн. (екстраполяція, не обіцянка)."
                       if g.get("eta_days") and g.get("per_week") else "")
                R.append(("+", msg + " Тренд іде вниз — тримай темп." + eta))
            elif wt["trend"] and wt["trend"]["dir"] > 0:
                R.append(("-", msg + " Але тренд іде вгору — переглянь харчування у дні зі змінами."))
            else:
                R.append(("•", msg + " Тренд стабільний."))
    runs = a.get("runs") or {}
    c, p = runs.get("cur"), runs.get("prev")
    if per in ("week", "month") and c is not None:
        if c["n"] == 0:
            R.append(("-", ("За 7 днів" if per == "week" else "За 30 днів") + " жодної пробіжки в даних Garmin."))
        elif p and p["km"] > 0 and c["km"] > p["km"] * 1.3 and _st(hrv) in ("bad", "mixed") or \
                (p and p["km"] > 0 and c["km"] > p["km"] * 1.3 and _st(hr) == "bad"):
            R.append(("-", f"Кілометраж виріс ({p['km']:g} → {c['km']:g} км), а показники відновлення гіршають — "
                           "навантаження росте швидше за відновлення, додай легких днів."))
        elif p and p["km"] > 0 and c["km"] > p["km"] * 1.1 and _st(hrv) in ("good", "flat"):
            R.append(("+", f"Кілометраж виріс ({p['km']:g} → {c['km']:g} км) без просідання HRV — навантаження переноситься добре."))
        elif p and p["km"] > 0 and c["km"] < p["km"] * 0.6:
            R.append(("•", f"Бігу стало менше ({p['km']:g} → {c['km']:g} км)."))
    if per == "year" and c is not None and c["n"] == 0:
        R.append(("-", "За весь період у даних Garmin немає пробіжок."))
    if a["period"] != "day" and a["days_with_data"] < 5:
        R.append(("•", "Даних Garmin замало для надійних висновків."))
    return R


# ─── ТЕКСТ ───────────────────────────────────────────────────────────────────

def _u(r):
    return (" " + r["unit"]) if r["unit"] else ""


def _line(r, per):
    d = r["dec"]
    st = {"good": "✅", "bad": "⚠️", "mixed": "↔️", "flat": "➖"}[r["state"]]
    if per == "day":
        s = f"{st} <b>{r['name']}</b>: {_fmt(r['last'], d)}{_u(r)}"
        c = r["cmp"]
        if c:
            s += f" (норма {_fmt(c['base'], d)}, {c['pct']:+.0f}%)"
        tr = r["trend"]
        if tr and tr["dir"]:
            s += f" · 14 днів {ARROW[tr['dir']]} {tr['change']:+.{d}f}{_u(r)}"
        return s
    s = f"{st} <b>{r['name']}</b>: сер. {_fmt(r['mean'], d)}{_u(r)}"
    c = r["cmp"]
    if c and per in ("month", "week"):
        s += f" ({c['pct']:+.0f}% до попередніх {7 if per == 'week' else 30} дн.)"
    elif c and per == "year":
        s += f" (було {_fmt(c['base'], d)} → стало {_fmt(c['now'], d)}, {c['pct']:+.0f}%)"
    tr = r["trend"]
    if tr and tr["dir"]:
        s += f" · тренд {ARROW[tr['dir']]} {tr['change']:+.{d}f}{_u(r)} за період"
    elif tr:
        s += " · тренд плоский"
    return s


def _pace(sec):
    sec = int(round(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def _runs_text(a):
    runs = a.get("runs") or {}
    c = runs.get("cur")
    if c is None:
        return ""
    per = a["period"]
    if c["n"] == 0:
        return "🏃 <b>Біг:</b> пробіжок у цьому періоді немає."
    if per == "day":
        L = []
        for r in runs["list"]:
            s = f"{r['km']:g} км, {_pace(r['pace'])}/км"
            if r.get("hr"):
                s += f", пульс {r['hr']:.0f}"
            if r.get("te"):
                s += f", TE {r['te']:.1f}"
            L.append(s)
        return "🏃 <b>Біг:</b> " + "; ".join(L)
    s = f"🏃 <b>Біг:</b> {c['n']} пробіжок, {c['km']:g} км, найдовша {c['longest']:g} км"
    if c["pace"]:
        s += f", темп {_pace(c['pace'])}/км"
    if c["hr"]:
        s += f", пульс {c['hr']}"
    p = runs.get("prev")
    if p and p["n"]:
        s += f"\n   {PREV_LABEL.get(per, 'попередній період')}: {p['n']} пр., {p['km']:g} км" + (f", темп {_pace(p['pace'])}/км" if p["pace"] else "")
    if runs.get("weeks"):
        s += "\n   км по тижнях: " + " · ".join(f"{x:g}" for x in runs["weeks"])
    if runs.get("months"):
        s += "\n   км по місяцях: " + " · ".join(f"{m[5:]}: {v['km']:g}" for m, v in runs["months"].items())
    return s


def head(a):
    per, w = a["period"], a["w"]
    if per == "day":
        return f"📅 <b>Garmin · день {_dm(w['end'])}</b>"
    if per == "week":
        return f"🗒 <b>Garmin · тиждень</b> · {_dm(w['start'])}–{_dm(w['end'])}"
    if per == "month":
        return f"🗓 <b>Garmin · місяць</b> · {_dm(w['start'])}–{_dm(w['end'])}"
    return f"📆 <b>Garmin · рік</b> · {_dm(w['start'])}.{w['start'].year}–{_dm(w['end'])}.{w['end'].year}"


def facts_text(a):
    """Чисті факти для AI й тестів (без HTML)."""
    per = a["period"]
    L = [f"Період: {PERIOD_NAME[per]}, {a['w']['start']}..{a['w']['end']}, днів з даними: {a['days_with_data']}"]
    for r in a["rows"]:
        d = r["dec"]
        s = f"{r['name']}: "
        s += (f"значення {_fmt(r['last'], d)}" if per == "day" else f"середнє {_fmt(r['mean'], d)}") + _u(r)
        s += f" (n={r['n']})"
        c = r["cmp"]
        if c:
            s += f"; {c['label']}: {_fmt(c['base'], d)}, зміна {c['pct']:+.1f}%"
        tr = r["trend"]
        if tr:
            s += f"; тренд {'вгору' if tr['dir'] > 0 else 'вниз' if tr['dir'] < 0 else 'плоский'}"
            if tr["dir"]:
                s += f" {tr['change']:+.{d}f}{_u(r)} (r={tr['r']})"
        s += {"good": " — ПОЗИТИВНО", "bad": " — НЕГАТИВНО", "mixed": " — суперечливо", "flat": " — без змін"}[r["state"]]
        if r.get("best"):
            s += f"; найкращий день {_dm(_d(r['best'][0]))} ({_fmt(r['best'][1], d)}), найгірший {_dm(_d(r['worst'][0]))} ({_fmt(r['worst'][1], d)})"
        if r.get("months"):
            s += "; по місяцях: " + ", ".join(f"{m[5:]}={_fmt(v[0], d)}" for m, v in r["months"].items())
        L.append(s)
    rt = _runs_text(a)
    if rt:
        L.append(re.sub(r"<[^>]+>", "", rt))
    L.extend(extras_facts(a))
    if a["skipped"]:
        L.append("Нема даних: " + ", ".join(a["skipped"]))
    for n in a["notes"]:
        L.append("Увага: " + n)
    return "\n".join(L)


def extras_facts(a):
    L = []
    rc = a.get("rec")
    if rc:
        s = (f"Індекс відновлення 0–100 (рахує код; {X.FORMULA}): "
             + (f"сьогодні/останній {rc['last']} ({_dm(_d(rc['last_day']))})" if a["period"] == "day"
                else f"середнє {rc['mean']:.0f} ({rc['label']}, n={rc['n']})"))
        if rc.get("delta") is not None:
            s += f"; було {rc['prev_mean']:.0f}, зміна {rc['delta']:+.0f}"
        if a["period"] != "day":
            s += f"; найкращий день {_dm(_d(rc['best'][0]))} ({rc['best'][1]}), найгірший {_dm(_d(rc['worst'][0]))} ({rc['worst'][1]})"
        L.append(s)
    for c in a.get("corr") or []:
        L.append("Звʼязок (кореляція, не причина): " + c["text"])
    for x in a.get("wd") or []:
        nm = next((f[1] for f in FIELDS if f[0] == x["field"]), x["field"])
        L.append(f"Дні тижня, {nm}: найвище {X.WEEKDAYS[x['hi']]} ({_fmt(x['means'][x['hi']], 1)}), "
                 f"найнижче {X.WEEKDAYS[x['lo']]} ({_fmt(x['means'][x['lo']], 1)}), розкид {x['spread']}% (n={x['n']})")
    for f, (k, v) in (a.get("records") or {}).items():
        nm = next((q[1] for q in FIELDS if q[0] == f), f)
        L.append(f"Рекорд періоду, {nm}: {_fmt(v, 1)} ({_dm(_d(k))})")
    g = a.get("goal")
    if g:
        s = f"Вага: {g['last']:.1f} кг ({_dm(_d(g['last_day']))}), до цілі {GOAL_KG:g} кг: {g['to_goal']:+.1f}; від початку історії {g['change']:+.1f} кг"
        if g.get("per_week") is not None:
            s += f"; темп за 30 днів {g['per_week']:+.2f} кг/тиж."
        L.append(s)
    return L


_PROMPT = """Ти особистий асистент Олега (Кошице, нічні/ранні зміни, ціль 75 кг, біг).
Нижче РЕАЛЬНІ підсумки з його Garmin за {per}. Позначки ПОЗИТИВНО/НЕГАТИВНО вже пораховані кодом — не оскаржуй їх.
{facts}

Правила-рекомендації, які вже виведено з цих чисел:
{rules}

Завдання (українською, без привітання і кліше):
1. "summary": 3-4 речення — головна картина періоду і ЯК показники пов'язані між собою (наприклад сон ↔ HRV ↔ біг),
   лише якщо це видно з чисел. Якщо причини в даних нема — так і скажи.
2. "actions": 2-3 конкретні дії на найближчий час (короткі, до 110 символів кожна), що випливають з чисел.
Використовуй ТІЛЬКИ числа з тексту вище, нічого не вигадуй (настрій, самопочуття, причини поза даними — заборонено).
Формат — ТІЛЬКИ JSON: {{"summary":"...","actions":["..",".."]}}"""


def build_ai(a):
    facts = facts_text(a)
    rl = "\n".join(f"{t} {x}" for t, x in a["recs"]) or "—"
    prompt = _PROMPT.format(per=PERIOD_NAME[a["period"]], facts=facts, rules=rl)
    try:
        data = K.gemini_json(prompt, max_tokens=900, temperature=0.5, tag="healthreport", want="dict")
    except Exception as e:
        _log("ai: " + str(e))
        return {}
    if not isinstance(data, dict) or not str(data.get("summary") or "").strip():
        return {}
    out = {"summary": str(data["summary"]).strip(), "actions": []}
    try:
        import truth
        out["summary"] = (truth.verify(prompt, out["summary"], "healthreport") or "").strip()
    except Exception as e:
        _log("truth: " + str(e))
    for x in (data.get("actions") or [])[:3]:
        x = str(x).strip()[:140]
        if not x:
            continue
        try:
            import truth
            x = (truth.verify(prompt, x, "healthreport") or "").strip()
        except Exception:
            pass
        if x:
            out["actions"].append(x)
    return out if out["summary"] else {}


def recovery_line(a):
    rc = a.get("rec")
    if not rc:
        return ""
    if a["period"] == "day":
        s = f"🔋 <b>Відновлення:</b> {rc['last']}/100 ({X.label(rc['last'])})"
        if rc.get("delta") is not None:
            s += f" · середнє за 30 дн. {rc['prev_mean']:.0f}"
        return s
    s = f"🔋 <b>Відновлення:</b> {rc['mean']:.0f}/100 ({rc['label']})"
    if rc.get("delta") is not None:
        s += f" · {ARROW[(rc['delta'] > 2) - (rc['delta'] < -2)]} {rc['delta']:+.0f} до попереднього періоду"
    return s


def render(a, ai=None):
    per = a["period"]
    L = [head(a)]
    for n in a["notes"]:
        L.append("<i>ℹ️ " + K.esc(n) + "</i>")
    rows = a["rows"]
    if not rows:
        L.append("\nУ Garmin-даних за цей період нічого немає — звіт не складаю, щоб не вигадувати.")
        return "\n".join(L)
    order = {"bad": 0, "mixed": 1, "good": 2, "flat": 3}
    L.append("")
    for r in sorted(rows, key=lambda r: order[r["state"]]):
        L.append(_line(r, per))
    rt = _runs_text(a)
    if rt:
        L.append("\n" + rt)
    if a["skipped"]:
        L.append("<i>Без даних: " + ", ".join(a["skipped"]) + "</i>")
    bad = [r["name"] for r in rows if r["state"] == "bad"]
    good = [r["name"] for r in rows if r["state"] == "good"]
    mixed = [r["name"] for r in rows if r["state"] == "mixed"]
    L.append("")
    L.append("📌 <b>Підсумок:</b> " + (("✅ краще: " + ", ".join(good)) if good else "✅ покращень нема")
             + " · " + (("⚠️ гірше: " + ", ".join(bad)) if bad else "⚠️ погіршень нема")
             + ((" · ↔️ суперечливо: " + ", ".join(mixed)) if mixed else ""))
    rl = recovery_line(a)
    if rl:
        L.append(rl)
    if ai and ai.get("summary"):
        L.append("\n🧠 " + K.esc(ai["summary"]))
    acts = (ai or {}).get("actions") or []
    if acts:
        L.append("\n🎯 <b>Що робити:</b>\n" + "\n".join("• " + K.esc(x) for x in acts))
    elif a["recs"]:
        L.append("\n🎯 <b>Рекомендації:</b>\n" + "\n".join(f"{t if t != '•' else '•'} {K.esc(x)}" for t, x in a["recs"][:5]))
    return "\n".join(L)[:3900]


# ─── ГРАФІК ──────────────────────────────────────────────────────────────────

def chart(a) -> bytes:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates
    except Exception as e:
        _log("matplotlib: " + str(e))
        return b""
    per = a["period"]
    rows = [r for r in a["rows"] if len(r["tvals"] if per == "day" else r["cur_vals"]) >= 3]
    runs = a.get("runs") or {}
    show_runs = per != "day" and bool(runs.get("weeks") or runs.get("months") or (per == "week" and runs.get("list")))
    rc = a.get("rec") or {}
    show_rec = per != "day" and len(rc.get("series") or {}) >= 3
    n = len(rows) + (1 if show_runs else 0) + (1 if show_rec else 0)
    if n < 2:
        return b""
    ncol = 3
    nrow = (n + ncol - 1) // ncol
    fig, axes = plt.subplots(nrow, ncol, figsize=(12, 3.1 * nrow), dpi=100)
    fig.patch.set_facecolor("#0D1117")
    axes = [axes] if nrow * ncol == 1 else list(getattr(axes, "flat", axes))
    COL = {"good": "#3FB950", "bad": "#F85149", "mixed": "#D29922", "flat": "#58A6FF"}
    for ax, r in zip(axes, rows):
        ax.set_facecolor("#161B22")
        vals = r["tvals"] if per == "day" else r["cur_vals"]
        ks = sorted(vals)
        xs = [datetime.strptime(k, "%Y-%m-%d") for k in ks]
        ys = [vals[k] for k in ks]
        col = COL[r["state"]]
        ax.plot(xs, ys, "o", color="#8B949E", ms=3, alpha=0.9)
        win = 3 if per in ("day", "week") else 7 if per == "month" else 14
        ro = _rolling(vals, win)
        if len(ro) >= 3:
            ax.plot([datetime.strptime(k, "%Y-%m-%d") for k in sorted(ro)], [ro[k] for k in sorted(ro)],
                    color="#C9D1D9", lw=1.4, alpha=0.9)
        tr = r["trend"]
        if tr:
            x0 = _d(ks[0]) if per != "day" else a["w"]["tstart"]
            s0 = a["w"]["tstart"] if per == "day" else a["w"]["start"]
            fx0 = (x0 - s0).days
            fx1 = (_d(ks[-1]) - s0).days
            y0 = tr["a"] + tr["slope"] * fx0
            y1 = tr["a"] + tr["slope"] * fx1
            ax.plot([datetime.combine(x0, datetime.min.time()), xs[-1]], [y0, y1], color=col, lw=2.2, ls="--")
        c = r["cmp"]
        if per == "day" and c:
            ax.axhspan(c["base"] - c["sd"], c["base"] + c["sd"], color="#58A6FF", alpha=0.12)
            ax.axhline(c["base"], color="#58A6FF", lw=0.9, ls=":")
            ax.plot([xs[-1]], [ys[-1]], "o", color=col, ms=8)
        d = r["dec"]
        shown = r["last"] if per == "day" else r["mean"]
        title = f"{r['name']}: {_fmt(shown, d)}{_u(r)}"
        if c:
            title += f" ({c['pct']:+.0f}%)"
        ax.set_title(title, color=col, fontsize=11, loc="left")
        ax.tick_params(colors="#8B949E", labelsize=8)
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m" if per != "year" else "%m.%y"))
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(maxticks=5))
        for sp in ax.spines.values():
            sp.set_color("#30363D")
        ax.grid(color="#30363D", lw=0.5, alpha=0.6)
    k = len(rows)
    if show_rec:
        ax = axes[k]
        k += 1
        ax.set_facecolor("#161B22")
        sr = rc["series"]
        ks = sorted(sr)
        xs = [datetime.strptime(x, "%Y-%m-%d") for x in ks]
        ys = [sr[x] for x in ks]
        ax.axhspan(0, 40, color="#F85149", alpha=0.08)
        ax.axhspan(75, 100, color="#3FB950", alpha=0.08)
        ax.plot(xs, ys, "o-" if per == "week" else "o", color="#A371F7", ms=3, lw=1.2)
        ro = _rolling(sr, 3 if per == "week" else 7 if per == "month" else 14)
        if len(ro) >= 3:
            ax.plot([datetime.strptime(x, "%Y-%m-%d") for x in sorted(ro)], [ro[x] for x in sorted(ro)],
                    color="#C9D1D9", lw=1.4)
        ax.set_ylim(0, 100)
        ax.set_title(f"Відновлення: {rc['mean']:.0f}/100", color="#A371F7", fontsize=11, loc="left")
        ax.tick_params(colors="#8B949E", labelsize=8)
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m" if per != "year" else "%m.%y"))
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(maxticks=5))
        for sp in ax.spines.values():
            sp.set_color("#30363D")
        ax.grid(color="#30363D", lw=0.5, alpha=0.6)
    if show_runs:
        ax = axes[k]
        ax.set_facecolor("#161B22")
        if per == "week":
            labs = [r["date"].strftime("%d.%m") for r in runs["list"]]
            vals = [r["km"] for r in runs["list"]]
        elif per == "month":
            labs = [f"т{i + 1}" for i in range(len(runs["weeks"]))]
            vals = runs["weeks"]
        else:
            labs = [m[5:] + "." + m[2:4] for m in runs["months"]]
            vals = [v["km"] for v in runs["months"].values()]
        ax.bar(labs, vals, color="#58A6FF")
        ax.set_title("Біг, км " + ("по пробіжках" if per == "week" else "по тижнях" if per == "month" else "по місяцях"), color="#58A6FF",
                     fontsize=11, loc="left")
        ax.tick_params(colors="#8B949E", labelsize=8)
        for sp in ax.spines.values():
            sp.set_color("#30363D")
        ax.grid(color="#30363D", lw=0.5, alpha=0.6, axis="y")
    for ax in axes[n:]:
        ax.axis("off")
    sub = {"day": "день проти норми за 30 днів; пунктир — лінія тренду 14 днів",
           "week": "7 днів: точки — дні, біла лінія — середнє за 3 дні, пунктир — лінія тренду",
           "month": "30 днів: точки — дні, біла лінія — середнє за 7 днів, пунктир — лінія тренду",
           "year": "уся історія: точки — дні, біла — середнє за 14 днів, пунктир — лінія тренду"}[per]
    fig.suptitle(f"Garmin · {_dm(a['w']['end']) if per == 'day' else PERIOD_NAME[per]} · {sub}  (зелений=краще, червоний=гірше)",
                 color="#E6EDF3", fontsize=11)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


# ─── ПОРІВНЯННЯ ──────────────────────────────────────────────────────────────

def compare_text(a):
    """Таблиця «зараз проти раніше» (HTML). Лише з чисел; день — проти норми 30 днів,
    тиждень/місяць — проти попереднього такого ж періоду, рік — по місяцях."""
    per = a["period"]
    rows = a["rows"]
    if not rows:
        return "Порівнювати нема чого — у Garmin-даних за період порожньо."
    st = {"good": "✅", "bad": "⚠️", "mixed": "↔️", "flat": "➖"}
    L = []
    if per == "year":
        months = sorted({m for r in rows for m in (r.get("months") or {})})
        if len(months) < 2:
            return "Для порівняння по місяцях треба хоча б 2 місяці даних (≥5 днів у кожному)."
        sel = [r for r in rows if r["field"] in ("sleep_hours", "hrv", "hr_avg", "stress", "steps") and r.get("months")]
        hdr = "міс.   " + " ".join(f"{r['name'][:6]:>7}" for r in sel) + "   км"
        L.append(hdr)
        runs = (a.get("runs") or {}).get("months") or {}
        for m in months:
            cells = []
            for r in sel:
                v = (r["months"].get(m) or (None,))[0]
                cells.append(f"{_fmt(v, r['dec']):>7}" if v is not None else f"{'—':>7}")
            km = runs.get(m, {}).get("km")
            L.append(f"{m[5:]}.{m[2:4]}  " + " ".join(cells) + f"  {km:g}" if km is not None else f"{m[5:]}.{m[2:4]}  " + " ".join(cells) + "   —")
        return (head(a) + "\n<b>Порівняння по місяцях</b> (середнє за місяць, місяці з ≥5 днів)\n<pre>"
                + K.esc("\n".join(L)) + "</pre>")
    lab = {"day": "норма 30 дн.", "week": "поперед. 7 дн.", "month": "поперед. 30 дн."}[per]
    L.append(f"{'':<13}{'зараз':>8}{lab:>16}{'Δ':>8}{'%':>7}")
    shown = 0
    for r in rows:
        c = r["cmp"]
        if not c:
            continue
        cur = r["last"] if per == "day" else r["mean"]
        d = r["dec"]
        delta = cur - c["base"]
        L.append(f"{r['name'][:12]:<13}{_fmt(cur, d):>8}{_fmt(c['base'], d):>16}{delta:>+8.{d}f}{c['pct']:>+6.0f}% {st[r['state']]}")
        shown += 1
    rc = a.get("rec")
    if rc and rc.get("delta") is not None:
        cur = rc["last"] if per == "day" else rc["mean"]
        L.append(f"{'Відновлення':<13}{cur:>8.0f}{rc['prev_mean']:>16.0f}{rc['delta']:>+8.0f}")
        shown += 1
    runs = a.get("runs") or {}
    c, p = runs.get("cur"), runs.get("prev")
    if c is not None and p is not None and (c["n"] or p["n"]):
        L.append(f"{'Біг, км':<13}{c['km']:>8g}{p['km']:>16g}{c['km'] - p['km']:>+8.1f}")
        L.append(f"{'Пробіжок':<13}{c['n']:>8}{p['n']:>16}{c['n'] - p['n']:>+8}")
        shown += 1
    if not shown:
        return head(a) + "\nУ попередньому періоді замало даних для порівняння — не вигадую."
    foot = "\n<i>✅ краще · ⚠️ гірше · ➖ без суттєвої зміни (порогові відсотки різні для кожної метрики)</i>"
    return head(a) + "\n<b>Порівняння</b>\n<pre>" + K.esc("\n".join(L)) + "</pre>" + foot


def chart_compare(a) -> bytes:
    """Поточний період (суцільна лінія) проти попереднього (сірий пунктир), по днях від початку періоду."""
    per = a["period"]
    if per == "day":
        return b""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as e:
        _log("matplotlib: " + str(e))
        return b""
    COL = {"good": "#3FB950", "bad": "#F85149", "mixed": "#D29922", "flat": "#58A6FF"}
    w = a["w"]
    panels = []
    if per == "year":
        for r in a["rows"]:
            if r.get("months") and len(r["months"]) >= 2 and r["field"] in ("sleep_hours", "hrv", "hr_avg", "stress", "steps", "weight_kg"):
                ms = sorted(r["months"])
                panels.append((r["name"], ms, [r["months"][m][0] for m in ms], None, COL[r["state"]], r))
    else:
        for r in a["rows"]:
            c = r["cmp"]
            pv = (c or {}).get("prev_vals")
            if c and pv and len(r["cur_vals"]) >= 3:
                cx = sorted(r["cur_vals"])
                px = sorted(pv)
                panels.append((r["name"],
                               [(_d(k) - w["start"]).days + 1 for k in cx], [r["cur_vals"][k] for k in cx],
                               ([(_d(k) - w["pstart"]).days + 1 for k in px], [pv[k] for k in px]),
                               COL[r["state"]], r))
        rc = a.get("rec") or {}
        if rc.get("prev_series") and len(rc.get("series") or {}) >= 3:
            cx, px = sorted(rc["series"]), sorted(rc["prev_series"])
            panels.append(("Відновлення", [(_d(k) - w["start"]).days + 1 for k in cx], [rc["series"][k] for k in cx],
                           ([(_d(k) - w["pstart"]).days + 1 for k in px], [rc["prev_series"][k] for k in px]),
                           "#A371F7", None))
    if len(panels) < 2:
        return b""
    ncol = 3
    nrow = (len(panels) + ncol - 1) // ncol
    fig, axes = plt.subplots(nrow, ncol, figsize=(12, 3.1 * nrow), dpi=100)
    fig.patch.set_facecolor("#0D1117")
    axes = [axes] if nrow * ncol == 1 else list(getattr(axes, "flat", axes))
    for ax, (name, xs, ys, prev, col, r) in zip(axes, panels):
        ax.set_facecolor("#161B22")
        if prev:
            ax.plot(prev[0], prev[1], "--o", color="#8B949E", ms=2.5, lw=1.2, label="раніше")
            ax.axhline(sum(prev[1]) / len(prev[1]), color="#8B949E", lw=0.7, ls=":")
        if per == "year":
            ax.plot(range(len(xs)), ys, "-o", color=col, lw=2, ms=4)
            ax.set_xticks(range(len(xs)))
            ax.set_xticklabels([m[5:] for m in xs], fontsize=8)
        else:
            ax.plot(xs, ys, "-o", color=col, lw=2, ms=3.5, label="зараз")
            ax.axhline(sum(ys) / len(ys), color=col, lw=0.7, ls=":")
        t = name
        if r and r.get("cmp") and per != "year":
            t += f": {r['mean']:.{r['dec']}f} ({r['cmp']['pct']:+.0f}%)"
        ax.set_title(t, color=col, fontsize=11, loc="left")
        ax.tick_params(colors="#8B949E", labelsize=8)
        for sp in ax.spines.values():
            sp.set_color("#30363D")
        ax.grid(color="#30363D", lw=0.5, alpha=0.6)
    for ax in axes[len(panels):]:
        ax.axis("off")
    what = {"week": "7 днів проти попередніх 7", "month": "30 днів проти попередніх 30",
            "year": "середнє по місяцях"}[per]
    fig.suptitle(f"Garmin · порівняння · {what}  (суцільна — зараз, сіра пунктирна — раніше, вісь X — день періоду)",
                 color="#E6EDF3", fontsize=11)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


def chart_weekday(a) -> bytes:
    wd = a.get("wd") or []
    if not wd:
        return b""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as e:
        _log("matplotlib: " + str(e))
        return b""
    n = len(wd)
    fig, axes = plt.subplots(1, n, figsize=(4 * n if n > 1 else 6, 3.2), dpi=100)
    fig.patch.set_facecolor("#0D1117")
    axes = [axes] if n == 1 else list(axes)
    for ax, x in zip(axes, wd):
        ax.set_facecolor("#161B22")
        nm = next((f[1] for f in FIELDS if f[0] == x["field"]), x["field"])
        sign = next((f[3] for f in FIELDS if f[0] == x["field"]), 0)
        vals = [x["means"][i] for i in range(7)]
        good_i = x["hi"] if sign < 0 else x["lo"]
        bad_i = x["lo"] if sign < 0 else x["hi"]
        cols = ["#58A6FF"] * 7
        if sign:
            cols[good_i], cols[bad_i] = "#3FB950", "#F85149"
        ax.bar(X.WEEKDAYS, vals, color=cols)
        ax.axhline(x["overall"], color="#8B949E", lw=0.8, ls=":")
        lo, hi = min(vals), max(vals)
        pad = (hi - lo) * 0.4 or 1
        ax.set_ylim(lo - pad, hi + pad)
        ax.set_title(f"{nm} за днями тижня", color="#E6EDF3", fontsize=11, loc="left")
        ax.tick_params(colors="#8B949E", labelsize=9)
        for sp in ax.spines.values():
            sp.set_color("#30363D")
        ax.grid(color="#30363D", lw=0.5, alpha=0.6, axis="y")
    fig.suptitle("Garmin · патерн за днями тижня (останні ~90 днів; зелений — найкращий, червоний — найгірший)",
                 color="#E6EDF3", fontsize=10)
    fig.tight_layout(rect=[0, 0, 1, 0.93])
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


# ─── ГЛИБОКИЙ AI-РОЗБІР ──────────────────────────────────────────────────────

_DEEP_PROMPT = """Ти особистий аналітик здоров'я Олега (Кошице, нічні/ранні зміни, ціль 75 кг, біг). Нижче РЕАЛЬНІ дані його Garmin за {per}.
Позначки ПОЗИТИВНО/НЕГАТИВНО, індекс відновлення, кореляції — вже пораховані кодом, не оскаржуй і не перераховуй.
{facts}

Рекомендації від правил:
{rules}

Зроби глибокий розбір українською, без привітання і кліше. СУВОРО: використовуй ТІЛЬКИ числа й факти з тексту вище.
Не вигадуй причин, самопочуття, настрою, медичних діагнозів. Кореляція — не причина: так і формулюй («схоже на звʼязок»).
Якщо чогось з даних не видно — напиши «з даних не видно».
Формат — ТІЛЬКИ JSON:
{{"verdict":"2-3 речення: головна картина періоду",
"improved":["що стало краще (з числами), до 3 пунктів"],
"worsened":["що стало гірше (з числами), до 3 пунктів"],
"links":["як показники повʼязані між собою, лише якщо видно з чисел, до 3"],
"running":"що з бігом: навантаження, темп, відновлення; 2-3 речення (або 'пробіжок у періоді немає')",
"sleep":"сон: що видно за даними і одна конкретна дія; 2 речення",
"plan":["4-5 конкретних дій на найближчий тиждень, кожна до 120 символів"],
"watch":["на що звернути увагу / ризики, до 2 пунктів"]}}"""


def build_deep(a):
    prompt = _DEEP_PROMPT.format(per=PERIOD_NAME[a["period"]], facts=facts_text(a),
                                 rules="\n".join(f"{t} {x}" for t, x in a["recs"]) or "—")
    try:
        data = K.gemini_json(prompt, max_tokens=1800, temperature=0.5, tag="healthreport_deep", want="dict")
    except Exception as e:
        _log("deep ai: " + str(e))
        return {}
    if not isinstance(data, dict) or not str(data.get("verdict") or "").strip():
        return {}

    def ver(x, lim=420):
        x = str(x or "").strip()[:lim]
        if not x:
            return ""
        try:
            import truth
            x = (truth.verify(prompt, x, "healthreport") or "").strip()
        except Exception as e:
            _log("truth: " + str(e))
        return x

    out = {"verdict": ver(data.get("verdict"), 600), "running": ver(data.get("running")),
           "sleep": ver(data.get("sleep"))}
    for key, mx, lim in (("improved", 3, 260), ("worsened", 3, 260), ("links", 3, 260), ("plan", 5, 160), ("watch", 2, 260)):
        v = data.get(key) or []
        if isinstance(v, str):
            v = [v]
        out[key] = [y for y in (ver(x, lim) for x in v[:mx]) if y]
    return out if out["verdict"] else {}


def render_deep(a, d):
    """-> [str] (кожен < 3900 символів)."""
    h = head(a) + " · 🧠 <b>глибокий розбір</b>"
    if not d:
        base = ["⚠️ AI зараз не відповів (або відповідь не пройшла перевірку фактів). Ось розбір за правилами, без AI:"]
        base += [f"{t} {K.esc(x)}" for t, x in a["recs"]] or ["Правил-висновків за цей період нема."]
        rl = recovery_line(a)
        return [h + "\n\n" + "\n".join(([rl] if rl else []) + base)]
    parts = [h, "", "📌 " + K.esc(d["verdict"])]
    rl = recovery_line(a)
    if rl:
        parts.append("\n" + rl)

    def sec(title, items):
        if items:
            parts.append(f"\n{title}\n" + "\n".join("• " + K.esc(x) for x in items))
    sec("✅ <b>Стало краще</b>", d.get("improved"))
    sec("⚠️ <b>Стало гірше</b>", d.get("worsened"))
    sec("🔗 <b>Звʼязки між показниками</b>", d.get("links"))
    if d.get("running"):
        parts.append("\n🏃 <b>Біг</b>\n" + K.esc(d["running"]))
    if d.get("sleep"):
        parts.append("\n😴 <b>Сон</b>\n" + K.esc(d["sleep"]))
    sec("🎯 <b>План на найближчий тиждень</b>", d.get("plan"))
    sec("👀 <b>На що звернути увагу</b>", d.get("watch"))
    parts.append("\n<i>Усі числа — з Garmin, рахує код; AI лише пояснює. Звʼязки — кореляції, не доведені причини.</i>")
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


# ─── ЗБІРКА І ВІДПРАВКА ──────────────────────────────────────────────────────

def make(period, health=None, acts=None, with_ai=True, with_chart=True, today=None):
    """-> {'a':..., 'text':..., 'png':...}"""
    health = _health() if health is None else health
    a = analyze(health, period, today=today, acts=acts)
    ai = build_ai(a) if (with_ai and a["rows"]) else {}
    return {"a": a, "text": render(a, ai), "png": chart(a) if (with_chart and a["rows"]) else b"", "ai": ai}


def keyboard(period, chart_btn=False):
    row = [{"text": ("• " if p == period else "") + t, "callback_data": "hrp_" + p}
           for p, t in (("day", "📅 День"), ("week", "🗒 Тиждень"), ("month", "🗓 Місяць"), ("year", "📆 Рік"))]
    kb = [row]
    r2 = []
    if chart_btn:
        r2.append({"text": "📈 Графік", "callback_data": "hrp_chart_" + period})
    r2.append({"text": "⚖️ Порівняння", "callback_data": "hrp_cmp_" + period})
    kb.append(r2)
    kb.append([{"text": "🧠 Глибокий AI-розбір", "callback_data": "hrp_deep_" + period},
               {"text": "🗓 Дні тижня", "callback_data": "hrp_wd_" + period}])
    kb.append([{"text": "🔬 Усі дані Garmin (вода, готовність, навантаження)", "callback_data": "hrp_full"}])
    kb.append([{"text": "📚 Розширений розбір + план", "callback_data": "hrp_ext"}])
    return kb


def send_report(period, with_chart=True, sender=None, chart_btn=False):
    """Збирає й шле звіт. sender(text, kb) -> bool; типово K.send_card."""
    try:
        import garmin_fresh
        garmin_fresh.ensure_fresh()
    except Exception as e:
        _log("ensure_fresh: " + str(e))
    rep = make(period, with_chart=with_chart)
    if not rep["a"]["rows"]:
        ok = K.send_card(rep["text"], keyboard(period), tag=TAG)
        return ok
    if rep["png"]:
        try:
            import garmin_weekly
            import quiet
            if not quiet.blocked("msg"):
                garmin_weekly._send_photo(rep["png"], head(rep["a"]))
        except Exception as e:
            _log("photo: " + str(e))
    return (sender or (lambda t, kb: K.send_card(t, kb, tag=TAG)))(rep["text"], keyboard(period, chart_btn))


def _photo(png, caption):
    if not png:
        return False
    import garmin_weekly
    import quiet
    if quiet.blocked("msg"):
        return False
    return garmin_weekly._send_photo(png, caption)


def _fresh():
    try:
        import garmin_fresh
        garmin_fresh.ensure_fresh()
    except Exception as e:
        _log("ensure_fresh: " + str(e))


def send_compare(period):
    _fresh()
    health = _health()
    a = analyze(health, period)
    if not a["rows"]:
        return K.send_card(render(a), keyboard(period), tag=TAG)
    png = chart_compare(a)
    if png:
        try:
            _photo(png, head(a) + " · порівняння")
        except Exception as e:
            _log("cmp photo: " + str(e))
    return K.send_card(compare_text(a), keyboard(period), tag=TAG)


def send_weekday(period):
    _fresh()
    a = analyze(_health(), period)
    png = chart_weekday(a)
    if not png:
        return K.send_card("🗓 Для патерну за днями тижня треба хоча б по 3 виміри на кожен день тижня — поки даних замало, не вигадую.",
                           keyboard(period), tag=TAG)
    ok = _photo(png, "🗓 Garmin · дні тижня")
    L = []
    for x in a["wd"]:
        nm = next((f[1] for f in FIELDS if f[0] == x["field"]), x["field"])
        L.append(f"• {nm}: найвище — {X.WEEKDAYS[x['hi']]} ({_fmt(x['means'][x['hi']], 1)}), "
                 f"найнижче — {X.WEEKDAYS[x['lo']]} ({_fmt(x['means'][x['lo']], 1)}), розкид {x['spread']:.0f}%")
    K.send_card("🗓 <b>Дні тижня (~90 днів)</b>\n" + "\n".join(L) +
                "\n<i>Це описова статистика, а не причини; зміни кількох тижнів можуть її зсунути.</i>", keyboard(period), tag=TAG)
    return ok


def send_deep(period):
    _fresh()
    a = analyze(_health(), period)
    if not a["rows"]:
        return K.send_card(render(a), keyboard(period), tag=TAG)
    msgs = render_deep(a, build_deep(a))
    ok = True
    for i, m in enumerate(msgs):
        ok = K.send_card(m, keyboard(period) if i == len(msgs) - 1 else None, tag=TAG) and ok
    return ok


def send_chart(period):
    rep = make(period, with_ai=False)
    if not rep["png"]:
        return False
    import garmin_weekly
    return garmin_weekly._send_photo(rep["png"], head(rep["a"]))


# ─── АВТО ────────────────────────────────────────────────────────────────────

def _local_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Bratislava")).replace(tzinfo=None)
    except Exception:
        return K.now().replace(tzinfo=None) + timedelta(hours=1)


def _state():
    try:
        import durable
        return durable.load(STATE_FILE) or {}
    except Exception:
        return {}


def _save(st):
    try:
        import durable
        durable.save(STATE_FILE, st)
    except Exception as e:
        _log("save: " + str(e))


def auto_daily_on(st=None):
    st = _state() if st is None else st
    return bool(st.get("daily_auto", True))


def set_daily_auto(on):
    st = _state()
    st["daily_auto"] = bool(on)
    _save(st)


def due(now, st):
    """-> (period, key) або (None, причина)."""
    if now.day <= 3 and now.month == 1 and 10 <= now.hour < 20 and st.get("year") != str(now.year):
        return "year", str(now.year)
    if now.day <= 3 and 10 <= now.hour < 20 and st.get("month") != now.strftime("%Y-%m"):
        return "month", now.strftime("%Y-%m")
    if auto_daily_on(st) and 9 <= now.hour < 20 and st.get("day") != now.strftime("%Y-%m-%d"):
        return "day", now.strftime("%Y-%m-%d")
    return None, "не час / вже надіслано"


def _fresh_today_ok(health, today):
    rec = health.get(_ds(today)) or {}
    return any(_val_ok(rec, f) for f in ("sleep_hours", "hrv"))


def run(force=False):
    now = _local_now()
    st = _state()
    period, key = due(now, st)
    if not period:
        return False
    try:
        import quiet
        if quiet.blocked("msg"):
            _why("тиха година / режим сну")
            return False
        import dismissed
        if dismissed.is_muted("hcoach") or dismissed.is_muted("healthai"):
            _why("заглушено (dismissed: hcoach/healthai)")
            return False
    except Exception:
        pass
    try:
        import garmin_fresh
        garmin_fresh.ensure_fresh()
    except Exception as e:
        _log("ensure_fresh: " + str(e))
    health = _health()
    today = _today()
    if period == "day":
        if not _fresh_today_ok(health, today):
            _why("у Garmin ще нема сну/HRV за сьогодні — чекаю")
            return False
    else:
        last = max([k for k in health] or [""])
        if not last or (today - _d(last)).days > 2:
            _why(f"{period}: Garmin-дані застарілі ({last}) — не шлю")
            return False
    rep = make(period, health=health, with_chart=(period != "day"))
    if len(rep["a"]["rows"]) < 3:
        _why(f"{period}: замало метрик ({len(rep['a']['rows'])})")
        return False
    ok = True
    if rep["png"]:
        try:
            import garmin_weekly
            ok = garmin_weekly._send_photo(rep["png"], head(rep["a"]))
        except Exception as e:
            _log("photo: " + str(e))
    if ok:
        ok = K.send_card(rep["text"], keyboard(period, chart_btn=(period == "day")), tag=TAG)
    if not ok:
        _why(f"{period}: відправка не вдалась / відсіяна outbox")
        return False
    K.topic_mark("health")
    st[period] = key
    st["sent_at"] = K.now().isoformat(timespec="seconds")
    _save(st)
    _log(f"✅ звіт {period} {key}")
    return True


def handle(data):
    """hrp_day|hrp_month|hrp_year|hrp_chart_<p> -> {'ok','text'}; відправку робить сам."""
    if (data or "") == "hrp_full":
        import healthfull
        return healthfull.handle(data)
    if (data or "") == "hrp_ext":
        import healthext
        return healthext.handle(data)
    m = re.match(r"^hrp_(day|week|month|year)$", data or "")
    if m:
        ok = send_report(m.group(1), chart_btn=(m.group(1) == "day"))
        return {"ok": bool(ok), "text": "Звіт надіслано" if ok else "Не вдалось надіслати звіт"}
    m = re.match(r"^hrp_(cmp|deep|wd)_(day|week|month|year)$", data or "")
    if m:
        fn = {"cmp": send_compare, "deep": send_deep, "wd": send_weekday}[m.group(1)]
        ok = fn(m.group(2))
        return {"ok": bool(ok), "text": "Надіслано" if ok else "Не вдалось надіслати"}
    m = re.match(r"^hrp_chart_(day|week|month|year)$", data or "")
    if m:
        ok = send_chart(m.group(1))
        return {"ok": bool(ok), "text": "Графік надіслано" if ok else "Нема даних для графіка"}
    return {"ok": False, "text": "Невідома дія"}


if __name__ == "__main__":
    import sys
    per = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in PERIOD_NAME else "month"
    rep = make(per, with_ai=False)
    print(re.sub(r"<[^>]+>", "", rep["text"]))
    if rep["png"]:
        open(f"/tmp/healthreport_{per}.png", "wb").write(rep["png"])
        print("chart:", f"/tmp/healthreport_{per}.png")
