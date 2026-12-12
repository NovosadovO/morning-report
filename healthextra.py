#!/usr/bin/env python3
"""
healthextra.py — чисті обчислення для звітів Garmin (без AI, без мережі):
  • recovery_score — індекс відновлення 0–100 з ЯВНОЮ формулою;
  • correlations   — звʼязки між показниками (лише якщо статистично помітні);
  • weekday        — патерн за днями тижня;
  • records        — рекорди періоду;
  • goal           — прогрес до цілі ваги.

Усе рахується тільки з Garmin-даних. `ser(health, field, start, end, today)` — функція з
healthreport (враховує зсув вимірів 08.10 і «недозавершений» сьогоднішній день).
Кореляція ≠ причина: у тексті це завжди так і названо.
"""
import math
import statistics
from datetime import date, datetime, timedelta

WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "нд"]

# Формула індексу (ваги перенормовуються на наявні компоненти; потрібно ≥3, серед них сон або HRV):
#   сон:   7–9 год = 100; менше — год/7·100; більше 9 — 100 − (год−9)·10
#   HRV:   50 + 25·z  (z — відхилення від власної норми 30 днів у σ), обмежено 0..100
#   пульс спокою: 50 − 25·z (вищий пульс = гірше)
#   стрес: 100 − стрес
#   Body Battery: як є
WEIGHTS = {"sleep_hours": 0.30, "hrv": 0.25, "hr_avg": 0.20, "body_battery": 0.15, "stress": 0.10}
FORMULA = ("Індекс відновлення = зважена сума: сон 30% (7–9 год = 100), HRV 25% і пульс спокою 20% "
           "(проти ТВОЄЇ норми за 30 днів), Body Battery 15%, стрес 10% (100 − стрес).")
INCOMPLETE = ("stress", "body_battery")


def _d(s):
    return datetime.strptime(s, "%Y-%m-%d").date() if isinstance(s, str) else s


def _ds(d):
    return d.strftime("%Y-%m-%d")


def _clip(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


def _sleep_score(h):
    if h < 7.0:
        return _clip(h / 7.0 * 100.0)
    if h <= 9.0:
        return 100.0
    return _clip(100.0 - (h - 9.0) * 10.0)


def _z_score(v, base, invert=False):
    if len(base) < 7:
        return None
    m = statistics.mean(base)
    sd = statistics.pstdev(base)
    if sd <= 0:
        return None
    z = (v - m) / sd
    return _clip(50.0 + 25.0 * (-z if invert else z))


def label(score):
    if score >= 75:
        return "добре відновлений"
    if score >= 55:
        return "норма"
    if score >= 40:
        return "відновлення недостатнє"
    return "виснажений"


def recovery_day(health, day, ser, today):
    """-> {'score','parts','n'} або None. day — date."""
    ds = _ds(day)
    parts = {}
    base_start, base_end = day - timedelta(days=30), day - timedelta(days=1)
    for f in WEIGHTS:
        cur = ser(health, f, day, day, today).get(ds)
        if cur is None:
            continue
        if f in INCOMPLETE and day >= today:
            continue
        if f == "sleep_hours":
            parts[f] = _sleep_score(cur)
        elif f == "hrv":
            s = _z_score(cur, list(ser(health, f, base_start, base_end, today).values()))
            if s is not None:
                parts[f] = s
        elif f == "hr_avg":
            s = _z_score(cur, list(ser(health, f, base_start, base_end, today).values()), invert=True)
            if s is not None:
                parts[f] = s
        elif f == "stress":
            parts[f] = _clip(100.0 - cur)
        elif f == "body_battery":
            parts[f] = _clip(cur)
    if len(parts) < 3 or not ("sleep_hours" in parts or "hrv" in parts):
        return None
    wsum = sum(WEIGHTS[f] for f in parts)
    score = sum(WEIGHTS[f] * v for f, v in parts.items()) / wsum
    return {"score": round(score), "parts": {f: round(v) for f, v in parts.items()}, "n": len(parts)}


def recovery_series(health, start, end, ser, today):
    out = {}
    d = start
    while d <= end:
        r = recovery_day(health, d, ser, today)
        if r:
            out[_ds(d)] = r["score"]
        d += timedelta(days=1)
    return out


def recovery_summary(health, start, end, pstart, pend, ser, today):
    """Індекс за період і порівняння з попереднім. Малий зразок — чесно позначаємо."""
    cur = recovery_series(health, start, end, ser, today)
    if not cur:
        return None
    out = {"series": cur, "mean": statistics.mean(cur.values()), "n": len(cur),
           "last": cur[max(cur)], "last_day": max(cur)}
    out["label"] = label(out["mean"])
    worst = min(cur, key=cur.get)
    best = max(cur, key=cur.get)
    out["best"], out["worst"] = (best, cur[best]), (worst, cur[worst])
    if pstart:
        prev = recovery_series(health, pstart, pend, ser, today)
        if len(prev) >= max(3, min(5, out["n"])):
            out["prev_mean"] = statistics.mean(prev.values())
            out["prev_n"] = len(prev)
            out["delta"] = out["mean"] - out["prev_mean"]
            out["prev_series"] = prev
    return out


# ─── кореляції ───────────────────────────────────────────────────────────────

def pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(sxx * syy)


def significant(r, n, min_n=14, min_r=0.30, min_t=2.0):
    if n < min_n or abs(r) < min_r or abs(r) >= 0.9999:
        return False
    t = abs(r) * math.sqrt(n - 2) / math.sqrt(1 - r * r)
    return t >= min_t


# (поле X, зсув днів, поле Y, назва) — X за день d, Y за день d+lag
PAIRS = [
    ("sleep_hours", 0, "hrv", "Сон → HRV того ж ранку"),
    ("sleep_hours", 1, "stress", "Сон → стрес наступного дня"),
    ("sleep_hours", 1, "steps", "Сон → кроки наступного дня"),
    ("stress", 1, "hrv", "Стрес дня → HRV наступного ранку"),
    ("steps", 1, "sleep_hours", "Кроки дня → сон наступної ночі"),
    ("steps", 1, "hrv", "Кроки дня → HRV наступного ранку"),
]


def correlations(health, start, end, ser, today, run_km=None):
    """-> [{'name','r','n','text'}] лише значущі, відсортовано за |r|. run_km: {date_str: км}."""
    out = []
    series = {}
    for f in {p[0] for p in PAIRS} | {p[2] for p in PAIRS}:
        series[f] = ser(health, f, start, end + timedelta(days=1), today)
    for fx, lag, fy, name in PAIRS:
        xs, ys = [], []
        for k, x in series[fx].items():
            k2 = _ds(_d(k) + timedelta(days=lag))
            if k2 in series[fy]:
                xs.append(x)
                ys.append(series[fy][k2])
        n = len(xs)
        r = pearson(xs, ys)
        if significant(r, n):
            out.append({"name": name, "r": round(r, 2), "n": n, "fx": fx, "fy": fy,
                        "text": _corr_text(name, r, n)})
    if run_km is not None:
        hrv = series["hrv"]
        hr = ser(health, "hr_avg", start, end + timedelta(days=1), today)
        for fy, ser_y, nm in (("hrv", hrv, "HRV"), ("hr_avg", hr, "пульс спокою")):
            ran, rest = [], []
            for k, v in ser_y.items():
                prev = _ds(_d(k) - timedelta(days=1))
                (ran if run_km.get(prev, 0) >= 3.0 else rest).append(v)
            if len(ran) >= 4 and len(rest) >= 8:
                mr, mo = statistics.mean(ran), statistics.mean(rest)
                pct = (mr - mo) / mo * 100.0 if mo else 0.0
                if abs(pct) >= 4.0:
                    out.append({"name": f"Біг ≥3 км → {nm} наступного ранку", "r": None, "n": len(ran) + len(rest),
                                "fx": "run", "fy": fy,
                                "text": f"Після бігових днів ({len(ran)}) {nm} у середньому {mr:.0f} проти {mo:.0f} "
                                        f"після днів без бігу ({len(rest)}), {pct:+.0f}%."})
    out.sort(key=lambda c: -abs(c["r"]) if c["r"] is not None else -0.3)
    return out[:4]


def _corr_text(name, r, n):
    strength = "сильний" if abs(r) >= 0.6 else "помірний" if abs(r) >= 0.4 else "слабкий"
    way = "прямий" if r > 0 else "обернений"
    return f"{name}: {strength} {way} звʼязок (r={r:+.2f}, {n} днів)"


# ─── патерн за днями тижня ───────────────────────────────────────────────────

def weekday(health, field, start, end, ser, today, thr_pct=6.0, min_each=3):
    vals = ser(health, field, start, end, today)
    by = {i: [] for i in range(7)}
    for k, v in vals.items():
        by[_d(k).weekday()].append(v)
    if any(len(by[i]) < min_each for i in range(7)):
        return None
    means = {i: statistics.mean(by[i]) for i in range(7)}
    overall = statistics.mean(vals.values())
    hi, lo = max(means, key=means.get), min(means, key=means.get)
    spread = (means[hi] - means[lo]) / overall * 100.0 if overall else 0.0
    if spread < thr_pct:
        return None
    return {"field": field, "means": means, "hi": hi, "lo": lo, "spread": round(spread, 1),
            "n": len(vals), "overall": overall}


# ─── рекорди ─────────────────────────────────────────────────────────────────

def records(health, start, end, ser, today):
    R = {}
    for f, hi_good in (("sleep_hours", True), ("hrv", True), ("steps", True), ("hr_avg", False)):
        v = ser(health, f, start, end, today)
        if len(v) >= 5:
            k = (max if hi_good else min)(v, key=v.get)
            R[f] = (k, v[k])
    return R


# ─── ціль ваги ───────────────────────────────────────────────────────────────

def goal(health, ser, today, goal_kg=75.0, history_start=None):
    first = history_start or date(2026, 5, 17)
    w = ser(health, "weight_kg", first, today, today)
    if not w:
        return None
    ks = sorted(w)
    last = w[ks[-1]]
    out = {"first_day": ks[0], "first": w[ks[0]], "last_day": ks[-1], "last": last, "n": len(w),
           "to_goal": round(last - goal_kg, 1), "change": round(last - w[ks[0]], 1)}
    recent = {k: v for k, v in w.items() if (today - _d(k)).days <= 30}
    if len(recent) >= 6 and (_d(max(recent)) - _d(min(recent))).days >= 14:
        x0 = _d(min(recent))
        pts = [((_d(k) - x0).days, v) for k, v in recent.items()]
        n = len(pts)
        mx = sum(p[0] for p in pts) / n
        my = sum(p[1] for p in pts) / n
        sxx = sum((p[0] - mx) ** 2 for p in pts)
        slope = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx if sxx else 0.0
        out["per_week"] = round(slope * 7, 2)
        if last > goal_kg and slope < -0.005:
            out["eta_days"] = int((last - goal_kg) / -slope)
    return out
