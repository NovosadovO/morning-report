"""garmin_full.py — УСІ дані Garmin Connect (крім базових, що вже в qwatch_data.json).

Запит Олега 16.12: «більше АІ по здоров'ю по усім даним, які є в Garmin
(наприклад про воду не було)». qwsync.normalize відкидає невідомі ключі, тому
розширені метрики живуть в окремому сховищі garmin_extra.json {дата: запис}.

Що збираємо (кожен блок у власному try — збій одного ендпоінта не валить інші):
  вода (hydration), калорії/дистанція/поверхи/активні хвилини, стрес по зонах,
  Body Battery (зарядка/витрата/пік/мінімум/на пробудженні/за сон), дихання,
  SpO2 (мін.), інтенсивні хвилини за тиждень, Training Readiness і 6 його
  факторів, Training Status + навантаження (acute/chronic/ACWR) + баланс
  навантаження, Endurance/Hill score, прогноз забігів, Fitness Age, HRV-базова
  лінія, деталі сну (оцінка, потреба, розбуджень, шкірна темп., дихальні
  порушення, регулярність), Running Tolerance.

AI нічого не вигадує: усі числа — з цього сховища; тут лише збір і текст фактів.
"""
import time
from datetime import datetime, timedelta

TAG = "garmin_full"
FILE = "garmin_extra.json"
KEEP_DAYS = 120
THROTTLE_MIN = 40          # не частіше разу на 40 хв для одного дня
BACKFILL_DAYS = 14
BACKFILL_MAX = 3

# ─── переклади enum-ів Garmin ─────────────────────────────────────────────────
TS_UA = {
    "PRODUCTIVE": "продуктивний (форма росте)", "MAINTAINING": "підтримка форми",
    "RECOVERY": "відновлення", "UNPRODUCTIVE": "непродуктивний (навантаження не дає росту)",
    "DETRAINING": "втрата форми (замало тренувань)", "PEAKING": "пік форми",
    "OVERREACHING": "перевантаження", "NO_STATUS": "статусу нема",
}
READY_UA = {"PRIME": "ідеальна", "HIGH": "висока", "MODERATE": "помірна", "LOW": "низька", "POOR": "дуже низька"}
FACTOR_UA = {"VERY_GOOD": "дуже добре", "GOOD": "добре", "MODERATE": "середньо", "FAIR": "середньо",
             "POOR": "погано", "VERY_POOR": "дуже погано", "LOW": "низько", "HIGH": "високо"}
QUAL_UA = {"EXCELLENT": "відмінно", "GOOD": "добре", "FAIR": "посередньо", "POOR": "погано"}
ACWR_UA = {"OPTIMAL": "оптимальне", "LOW": "низьке", "HIGH": "високе", "VERY_HIGH": "дуже високе"}
HRV_UA = {"BALANCED": "у нормі", "UNBALANCED": "поза нормою", "LOW": "знижена", "POOR": "погана", "NONE": "без статусу"}
STRESS_UA = {"calm": "спокійний", "balanced": "збалансований", "stressful": "напружений",
             "very_stressful": "дуже напружений", "stressful_balanced": "збалансований/напружений"}
BAL_UA = {
    "AEROBIC_LOW_SHORTAGE": "бракує легкого аеробного навантаження (повільні тривалі пробіжки)",
    "AEROBIC_HIGH_SHORTAGE": "бракує інтенсивного аеробного (темпо/інтервали)",
    "ANAEROBIC_SHORTAGE": "бракує анаеробного (короткі прискорення, спринти)",
    "AEROBIC_LOW_SURPLUS": "забагато легкого аеробного",
    "AEROBIC_HIGH_SURPLUS": "забагато інтенсивного аеробного",
    "ANAEROBIC_SURPLUS": "забагато анаеробного",
    "BALANCED": "навантаження збалансоване",
    "ON_TARGET": "навантаження в цілі",
    "NO_DATA": "даних замало",
}
FEEDBACK_UA = {
    "WELL_RECOVERED": "добре відновлений", "RECOVERED_AND_READY": "відновлений і готовий",
    "IMPROVED_BY_NAPPING": "покращилась через денний сон", "EXCELLENT_RECOVERY": "відмінне відновлення",
    "GOOD_RECOVERY": "добре відновлення", "RECOVERED_AND_READY": "відновлений і готовий",
    "HIGH_STRESS": "високий стрес", "POOR_SLEEP": "поганий сон", "INCREASE_LOAD": "можна підвищувати навантаження",
}
SLEEP_ALIGN_UA = {"IRREGULAR": "нерегулярний режим сну", "REGULAR": "регулярний режим сну",
                  "SOMEWHAT_REGULAR": "режим сну більш-менш регулярний"}
BREATH_UA = {"NONE": "немає", "MILD": "легкі", "MODERATE": "помірні", "SEVERE": "виражені"}


def local_today() -> str:
    try:
        from tzclock import local_offset
        from datetime import timezone
        return (datetime.now(timezone.utc).replace(tzinfo=None) + local_offset()).strftime("%Y-%m-%d")
    except Exception:
        return datetime.utcnow().strftime("%Y-%m-%d")


def _log(m):
    print(f"[{TAG}] {m}", flush=True)


def _num(x, nd=None):
    try:
        if x is None or isinstance(x, bool):
            return None
        v = float(x)
        if v != v:
            return None
        if nd is None:
            return int(v) if v == int(v) else round(v, 1)
        return round(v, nd) if nd else int(round(v))
    except Exception:
        return None


def _put(rec, key, val):
    if val is None or val == "" or val == []:
        return
    rec[key] = val


def _enum(v):
    return str(v).strip() if isinstance(v, str) and v.strip() else None


def _try(rec, name, fn):
    try:
        fn()
    except Exception as e:
        rec.setdefault("_err", []).append(f"{name}: {str(e)[:60]}")


# ─── збір одного дня ──────────────────────────────────────────────────────────

def collect(client, day: str) -> dict:
    """Один день з Garmin Connect -> плоский dict без None. Не кидає винятків."""
    r = {}

    def hydration():
        h = client.get_hydration_data(day) or {}
        _put(r, "water_ml", _num(h.get("valueInML")))
        _put(r, "water_goal_ml", _num(h.get("goalInML")))
        _put(r, "water_sweat_ml", _num(h.get("sweatLossInML")))
        _put(r, "water_act_ml", _num(h.get("activityIntakeInML")))
    _try(r, "hydration", hydration)

    def stats():
        s = client.get_stats(day) or {}
        _put(r, "kcal_total", _num(s.get("totalKilocalories")))
        _put(r, "kcal_active", _num(s.get("activeKilocalories")))
        _put(r, "kcal_bmr", _num(s.get("bmrKilocalories")))
        dist = _num(s.get("totalDistanceMeters"))
        _put(r, "dist_km", round(dist / 1000, 2) if dist is not None else None)
        _put(r, "steps_goal", _num(s.get("dailyStepGoal")))
        for src, dst in (("highlyActiveSeconds", "min_high_active"), ("activeSeconds", "min_active"),
                         ("sedentarySeconds", "min_sedentary"), ("sleepingSeconds", "min_sleeping")):
            v = _num(s.get(src))
            _put(r, dst, int(round(v / 60)) if v is not None else None)
        _put(r, "int_mod", _num(s.get("moderateIntensityMinutes")))
        _put(r, "int_vig", _num(s.get("vigorousIntensityMinutes")))
        _put(r, "int_goal", _num(s.get("intensityMinutesGoal")))
        _put(r, "floors_up", _num(s.get("floorsAscended"), 0))
        _put(r, "floors_down", _num(s.get("floorsDescended"), 0))
        _put(r, "floors_goal", _num(s.get("userFloorsAscendedGoal")))
        _put(r, "hr_min", _num(s.get("minHeartRate")))
        _put(r, "hr_max", _num(s.get("maxHeartRate")))
        _put(r, "hr_rest", _num(s.get("restingHeartRate")))
        _put(r, "hr_rest_7d", _num(s.get("lastSevenDaysAvgRestingHeartRate")))
        _put(r, "stress_avg", _num(s.get("averageStressLevel")))
        _put(r, "stress_max", _num(s.get("maxStressLevel")))
        for src, dst in (("restStressDuration", "stress_rest_min"), ("lowStressDuration", "stress_low_min"),
                         ("mediumStressDuration", "stress_med_min"), ("highStressDuration", "stress_high_min")):
            v = _num(s.get(src))
            _put(r, dst, int(round(v / 60)) if v is not None else None)
        _put(r, "stress_q", _enum(s.get("stressQualifier")))
        _put(r, "bb_charged", _num(s.get("bodyBatteryChargedValue")))
        _put(r, "bb_drained", _num(s.get("bodyBatteryDrainedValue")))
        _put(r, "bb_high", _num(s.get("bodyBatteryHighestValue")))
        _put(r, "bb_low", _num(s.get("bodyBatteryLowestValue")))
        _put(r, "bb_wake", _num(s.get("bodyBatteryAtWakeTime")))
        _put(r, "bb_sleep", _num(s.get("bodyBatteryDuringSleep")))
        _put(r, "spo2_avg", _num(s.get("averageSpo2")))
        _put(r, "spo2_low", _num(s.get("lowestSpo2")))
        _put(r, "resp_wake", _num(s.get("avgWakingRespirationValue")))
        # Події Body Battery (сон/дрімота/активність) — компактно
        ev = []
        for e in (s.get("bodyBatteryActivityEventList") or [])[:12]:
            if isinstance(e, dict) and e.get("eventType"):
                ev.append({"t": str(e.get("eventType")), "i": _num(e.get("bodyBatteryImpact")),
                           "m": _num((e.get("durationInMilliseconds") or 0) / 60000, 0)})
        _put(r, "bb_events", ev)
    _try(r, "stats", stats)

    def resp():
        x = client.get_respiration_data(day) or {}
        _put(r, "resp_sleep", _num(x.get("avgSleepRespirationValue")))
        _put(r, "resp_low", _num(x.get("lowestRespirationValue")))
        _put(r, "resp_high", _num(x.get("highestRespirationValue")))
        if "resp_wake" not in r:
            _put(r, "resp_wake", _num(x.get("avgWakingRespirationValue")))
    _try(r, "resp", resp)

    def intensity():
        x = client.get_intensity_minutes_data(day) or {}
        _put(r, "im_week_mod", _num(x.get("weeklyModerate")))
        _put(r, "im_week_vig", _num(x.get("weeklyVigorous")))
        _put(r, "im_week_total", _num(x.get("weeklyTotal")))
        _put(r, "im_week_goal", _num(x.get("weekGoal")))
    _try(r, "intensity", intensity)

    def _ready_pack(x):
        if not isinstance(x, dict) or x.get("score") is None:
            return None
        out = {"score": _num(x.get("score")), "level": _enum(x.get("level")),
               "fb": _enum(x.get("feedbackShort")), "sleep_score": _num(x.get("sleepScore")),
               "recovery_min": _num(x.get("recoveryTime")), "acute_load": _num(x.get("acuteLoad")),
               "hrv_week": _num(x.get("hrvWeeklyAverage")), "ts": str(x.get("timestampLocal") or "")[:16]}
        for k, src in (("sleep", "sleepScoreFactor"), ("recovery", "recoveryTimeFactor"), ("acwr", "acwrFactor"),
                       ("stress", "stressHistoryFactor"), ("hrv", "hrvFactor"), ("sleep_hist", "sleepHistoryFactor")):
            p, f = _num(x.get(src + "Percent")), _enum(x.get(src + "Feedback"))
            if p is not None or f:
                out["f_" + k] = [p, f]
        return {k: v for k, v in out.items() if v is not None}

    def readiness():
        lst = client.get_training_readiness(day)
        if isinstance(lst, dict):
            lst = [lst]
        lst = [x for x in (lst or []) if isinstance(x, dict) and x.get("score") is not None]
        if lst:
            lst.sort(key=lambda x: str(x.get("timestamp") or ""))
            _put(r, "ready_last", _ready_pack(lst[-1]))
        try:
            m = client.get_morning_training_readiness(day)
            _put(r, "ready_morning", _ready_pack(m))
        except Exception:
            pass
    _try(r, "readiness", readiness)

    def status():
        t = client.get_training_status(day) or {}
        latest = ((t.get("mostRecentTrainingStatus") or {}).get("latestTrainingStatusData")) or {}
        best = None
        for v in latest.values():
            if isinstance(v, dict) and (best is None or v.get("primaryTrainingDevice")):
                best = v
        if best:
            ph = _enum(best.get("trainingStatusFeedbackPhrase"))
            _put(r, "ts_phrase", ph)
            a = best.get("acuteTrainingLoadDTO") or {}
            _put(r, "acwr_pct", _num(a.get("acwrPercent")))
            _put(r, "acwr_status", _enum(a.get("acwrStatus")))
            _put(r, "load_acute", _num(a.get("dailyTrainingLoadAcute")))
            _put(r, "load_chronic", _num(a.get("dailyTrainingLoadChronic")))
            _put(r, "load_chronic_min", _num(a.get("minTrainingLoadChronic"), 0))
            _put(r, "load_chronic_max", _num(a.get("maxTrainingLoadChronic"), 0))
            _put(r, "acwr", _num(a.get("dailyAcuteChronicWorkloadRatio"), 2))
        lb = ((t.get("mostRecentTrainingLoadBalance") or {}).get("metricsTrainingLoadBalanceDTOMap")) or {}
        bb = None
        for v in lb.values():
            if isinstance(v, dict) and (bb is None or v.get("primaryTrainingDevice")):
                bb = v
        if bb:
            bal = {}
            for k, src in (("low", "monthlyLoadAerobicLow"), ("high", "monthlyLoadAerobicHigh"), ("ana", "monthlyLoadAnaerobic")):
                bal[k] = _num(bb.get(src), 0)
                bal[k + "_min"] = _num(bb.get(src + "TargetMin"))
                bal[k + "_max"] = _num(bb.get(src + "TargetMax"))
            bal["fb"] = _enum(bb.get("trainingBalanceFeedbackPhrase"))
            _put(r, "load_balance", {k: v for k, v in bal.items() if v is not None})
        vo = ((t.get("mostRecentVO2Max") or {}).get("generic")) or {}
        _put(r, "vo2max", _num(vo.get("vo2MaxPreciseValue") or vo.get("vo2MaxValue")))
    _try(r, "training_status", status)

    def endurance():
        e = client.get_endurance_score(day) or {}
        sc = _num(e.get("overallScore"))
        if sc is None:
            return
        _put(r, "endurance", sc)
        names = [("classificationLowerLimitElite", "елітний"), ("classificationLowerLimitSuperior", "видатний"),
                 ("classificationLowerLimitExpert", "експертний"), ("classificationLowerLimitWellTrained", "добре треноване тіло"),
                 ("classificationLowerLimitTrained", "треноване тіло"), ("classificationLowerLimitIntermediate", "середній")]
        cls = "початковий"
        for k, nm in names:
            lim = _num(e.get(k))
            if lim is not None and sc >= lim:
                cls = nm
                break
        _put(r, "endurance_cls", cls)
    _try(r, "endurance", endurance)

    def hill():
        h = client.get_hill_score(day) or {}
        _put(r, "hill", _num(h.get("overallScore")))
        _put(r, "hill_strength", _num(h.get("strengthScore")))
        _put(r, "hill_endurance", _num(h.get("enduranceScore")))
        if "vo2max" not in r:
            _put(r, "vo2max", _num(h.get("vo2MaxPreciseValue")))
    _try(r, "hill", hill)

    def race():
        x = client.get_race_predictions() or {}
        rp = {k: _num(x.get(src)) for k, src in (("5k", "time5K"), ("10k", "time10K"),
                                                  ("half", "timeHalfMarathon"), ("full", "timeMarathon"))}
        _put(r, "race", {k: v for k, v in rp.items() if v})
    _try(r, "race", race)

    def fitage():
        x = client.get_fitnessage_data(day) or {}
        _put(r, "fit_age", _num(x.get("fitnessAge"), 1))
        _put(r, "fit_age_real", _num(x.get("chronologicalAge")))
        _put(r, "fit_age_best", _num(x.get("achievableFitnessAge"), 1))
        comp = x.get("components") or {}
        bmi = comp.get("bmi") or {}
        _put(r, "bmi", _num(bmi.get("value"), 1))
        _put(r, "bmi_target", _num(bmi.get("targetValue"), 1))
        vm = comp.get("vigorousMinutesAvg") or {}
        _put(r, "vig_min_avg", _num(vm.get("value"), 1))
        _put(r, "vig_min_target", _num(vm.get("targetValue")))
    _try(r, "fitage", fitage)

    def hrv():
        h = (client.get_hrv_data(day) or {}).get("hrvSummary") or {}
        _put(r, "hrv_status", _enum(h.get("status")))
        _put(r, "hrv_week", _num(h.get("weeklyAvg")))
        _put(r, "hrv_night", _num(h.get("lastNightAvg")))
        _put(r, "hrv_5min_high", _num(h.get("lastNight5MinHigh")))
        b = h.get("baseline") or {}
        _put(r, "hrv_base_low", _num(b.get("balancedLow")))
        _put(r, "hrv_base_high", _num(b.get("balancedUpper")))
    _try(r, "hrv", hrv)

    def sleep():
        s = client.get_sleep_data(day) or {}
        d = s.get("dailySleepDTO") or {}
        sc = d.get("sleepScores") or {}
        ov = sc.get("overall") or {}
        _put(r, "sleep_score", _num(ov.get("value")))
        _put(r, "sleep_score_q", _enum(ov.get("qualifierKey")))
        for key, src in (("rem", "remPercentage"), ("deep", "deepPercentage"), ("light", "lightPercentage")):
            x = sc.get(src) or {}
            _put(r, f"sleep_{key}_pct", _num(x.get("value")))
            _put(r, f"sleep_{key}_q", _enum(x.get("qualifierKey")))
        _put(r, "sleep_stress_q", _enum((sc.get("stress") or {}).get("qualifierKey")))
        _put(r, "sleep_restless_q", _enum((sc.get("restlessness") or {}).get("qualifierKey")))
        _put(r, "sleep_awake_cnt", _num(d.get("awakeCount")))
        _put(r, "sleep_stress", _num(d.get("avgSleepStress")))
        _put(r, "sleep_hr", _num(d.get("avgHeartRate")))
        _put(r, "sleep_spo2", _num(d.get("averageSpO2Value")))
        _put(r, "sleep_spo2_low", _num(d.get("lowestSpO2Value")))
        _put(r, "sleep_resp", _num(d.get("averageRespirationValue")))
        need = d.get("sleepNeed") or {}
        _put(r, "sleep_need_min", _num(need.get("actual") or need.get("baseline")))
        nxt = d.get("nextSleepNeed") or {}
        _put(r, "sleep_need_next_min", _num(nxt.get("actual")))
        nap = _num(d.get("napTimeSeconds"))
        _put(r, "nap_min", int(round(nap / 60)) if nap else None)
        _put(r, "breath_disrupt", _enum(d.get("breathingDisruptionSeverity")))
        _put(r, "sleep_align", _enum((d.get("sleepAlignment") or {}).get("status")))
        _put(r, "sleep_fb", _enum(d.get("sleepScoreFeedback")))
        _put(r, "restless_cnt", _num(s.get("restlessMomentsCount")))
        _put(r, "skin_temp_dev", _num(s.get("avgSkinTempDeviationC"), 1))
        _put(r, "hrv_overnight", _num(s.get("avgOvernightHrv")))
        _put(r, "bb_change_sleep", _num(s.get("bodyBatteryChange")))
    _try(r, "sleep", sleep)

    def tolerance():
        x = client.get_running_tolerance(day, day)
        if isinstance(x, list) and x:
            x = x[-1]
        if isinstance(x, dict):
            _put(r, "run_impact", _num(x.get("totalImpactLoad")))
            _put(r, "run_tolerance", _num(x.get("tolerance")))
    _try(r, "tolerance", tolerance)

    if r.get("_err"):
        _log(f"{day}: пропущені блоки: {'; '.join(r['_err'])}")
    r.pop("_err", None)
    return {k: v for k, v in r.items() if v is not None}


# ─── сховище ──────────────────────────────────────────────────────────────────

def load() -> dict:
    try:
        import storage
        d = storage.load(FILE, default={}) or {}
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(db: dict):
    keys = sorted(db)
    if len(keys) > KEEP_DAYS:
        db = {k: db[k] for k in keys[-KEEP_DAYS:]}
    try:
        import storage
        storage.save(FILE, db)
    except Exception as e:
        _log(f"save: {e}")


def _age_min(rec) -> float:
    try:
        return (datetime.utcnow() - datetime.fromisoformat(rec["_at"])).total_seconds() / 60
    except Exception:
        return 1e9


def update(client, today: str, force: bool = False, sleep_s: float = 0.5) -> list:
    """Збирає сьогодні + вчора (+ до 3 пропущених за 14 днів) і зберігає.
    Повертає список оброблених дат. Ніколи не кидає винятків."""
    done = []
    try:
        db = load()
        t0 = datetime.strptime(today, "%Y-%m-%d")
        ymd = lambda i: (t0 - timedelta(days=i)).strftime("%Y-%m-%d")
        todo = []
        tr = db.get(today)
        if force or not isinstance(tr, dict) or _age_min(tr) >= THROTTLE_MIN:
            todo.append(today)
        yr = db.get(ymd(1))
        if not isinstance(yr, dict) or not yr.get("_final"):
            todo.append(ymd(1))      # вчора: фінальний перерахунок після півночі
        missing = [ymd(i) for i in range(2, BACKFILL_DAYS + 1) if not isinstance(db.get(ymd(i)), dict)]
        todo += missing[:BACKFILL_MAX]
        for d in todo:
            rec = collect(client, d)
            if not rec:
                continue
            rec["_at"] = datetime.utcnow().isoformat(timespec="seconds")
            if d < today:
                rec["_final"] = True
            db[d] = rec
            done.append(d)
            time.sleep(sleep_s)
        if done:
            _save(db)
            _log(f"збережено: {', '.join(done)}")
    except Exception as e:
        _log(f"update error: {e}")
    return done


# ─── текст фактів ─────────────────────────────────────────────────────────────

def _fmt(v, nd=None):
    if v is None:
        return "—"
    try:
        f = float(v)
        if nd is None:
            return str(int(f)) if f == int(f) else f"{f:.1f}"
        return f"{f:.{nd}f}"
    except Exception:
        return str(v)


def _hm(minutes):
    m = _num(minutes)
    if m is None:
        return "—"
    return f"{int(m) // 60} год {int(m) % 60:02d} хв"


def _pace(sec):
    s = _num(sec)
    if not s:
        return "—"
    s = int(s)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def _avg(vals):
    v = [float(x) for x in vals if isinstance(x, (int, float))]
    return (sum(v) / len(v), len(v)) if v else (None, 0)


def _series(db, key, today, n=7):
    out = []
    t0 = datetime.strptime(today, "%Y-%m-%d")
    for i in range(n):
        d = (t0 - timedelta(days=i)).strftime("%Y-%m-%d")
        rec = db.get(d)
        out.append((d, rec.get(key) if isinstance(rec, dict) else None))
    return out


def _dm(d):
    return f"{d[8:10]}.{d[5:7]}"


def day_lines(rec: dict, label: str) -> list:
    """Факти одного дня (Ukr), тільки наявні значення."""
    L = []
    if not rec:
        return L
    g = rec.get

    if g("water_ml") is not None:
        goal = g("water_goal_ml")
        pct = f" ({round(g('water_ml') / goal * 100)}% цілі)" if goal else ""
        extra = ""
        if g("water_sweat_ml"):
            extra = f"; втрата з потом {_fmt(g('water_sweat_ml'))} мл"
        L.append(f"Вода {label}: випито {_fmt(g('water_ml'))} мл" + (f" з цілі {_fmt(goal)} мл{pct}" if goal else "") + extra)
    elif g("water_goal_ml") is not None:
        L.append(f"Вода {label}: у Garmin нічого не внесено (ціль {_fmt(g('water_goal_ml'))} мл)")

    act = []
    if g("kcal_total") is not None:
        act.append(f"калорії {_fmt(g('kcal_total'))} (активні {_fmt(g('kcal_active'))}, спокою {_fmt(g('kcal_bmr'))})")
    if g("dist_km") is not None:
        act.append(f"дистанція {_fmt(g('dist_km'), 1)} км")
    if g("floors_up") is not None:
        act.append(f"поверхів вгору {_fmt(g('floors_up'))}" + (f" з {_fmt(g('floors_goal'))}" if g("floors_goal") else ""))
    if g("min_active") is not None or g("min_high_active") is not None:
        act.append(f"активних хв {_fmt((g('min_active') or 0) + (g('min_high_active') or 0))}")
    if g("min_sedentary") is not None:
        act.append(f"малорухомих {_hm(g('min_sedentary'))}")
    if act:
        L.append(f"Активність {label}: " + "; ".join(act))
    if g("int_mod") is not None or g("int_vig") is not None:
        L.append(f"Інтенсивні хвилини {label}: помірних {_fmt(g('int_mod'))}, високих {_fmt(g('int_vig'))}"
                 + (f"; за тиждень {_fmt(g('im_week_total'))} з цілі {_fmt(g('im_week_goal'))}" if g("im_week_total") is not None else ""))

    st = []
    if g("stress_avg") is not None:
        st.append(f"середній {_fmt(g('stress_avg'))}" + (f", макс {_fmt(g('stress_max'))}" if g("stress_max") else ""))
    zones = [(g("stress_rest_min"), "спокій"), (g("stress_low_min"), "низький"),
             (g("stress_med_min"), "середній"), (g("stress_high_min"), "високий")]
    if any(z[0] is not None for z in zones):
        st.append("за зонами: " + ", ".join(f"{n} {_hm(v)}" for v, n in zones if v is not None))
    if g("stress_q"):
        st.append("оцінка дня: " + STRESS_UA.get(str(g("stress_q")).lower(), str(g("stress_q")).lower()))
    if st:
        L.append(f"Стрес {label}: " + "; ".join(st))

    bb = []
    for k, n in (("bb_wake", "на пробудженні"), ("bb_high", "пік"), ("bb_low", "мінімум"),
                 ("bb_charged", "зарядилось"), ("bb_drained", "витрачено"), ("bb_sleep", "за сон")):
        if g(k) is not None:
            bb.append(f"{n} {_fmt(g(k))}")
    if bb:
        L.append(f"Body Battery {label}: " + ", ".join(bb))

    br = []
    if g("resp_wake") is not None:
        br.append(f"вдень {_fmt(g('resp_wake'))} вд/хв")
    if g("resp_sleep") is not None:
        br.append(f"уві сні {_fmt(g('resp_sleep'))} вд/хв")
    if g("spo2_avg") is not None:
        br.append(f"SpO2 серед. {_fmt(g('spo2_avg'))}%" + (f", мін {_fmt(g('spo2_low'))}%" if g("spo2_low") is not None else ""))
    if br:
        L.append(f"Дихання/SpO2 {label}: " + "; ".join(br))

    sl = []
    if g("sleep_score") is not None:
        q = QUAL_UA.get(str(g("sleep_score_q")), "")
        sl.append(f"оцінка {_fmt(g('sleep_score'))}" + (f" ({q})" if q else ""))
    for k, n in (("deep", "глибокий"), ("rem", "REM"), ("light", "легкий")):
        if g(f"sleep_{k}_pct") is not None:
            q = QUAL_UA.get(str(g(f"sleep_{k}_q")), "")
            sl.append(f"{n} {_fmt(g(f'sleep_{k}_pct'))}%" + (f" ({q})" if q else ""))
    if g("sleep_need_min") is not None:
        sl.append(f"потреба {_hm(g('sleep_need_min'))}")
    if g("sleep_awake_cnt") is not None:
        sl.append(f"пробуджень {_fmt(g('sleep_awake_cnt'))}")
    if g("restless_cnt") is not None:
        sl.append(f"неспокійних моментів {_fmt(g('restless_cnt'))}")
    if g("sleep_stress") is not None:
        sl.append(f"стрес уві сні {_fmt(g('sleep_stress'))}")
    if g("sleep_hr") is not None:
        sl.append(f"пульс уві сні {_fmt(g('sleep_hr'))}")
    if g("skin_temp_dev") is not None:
        sl.append(f"темп. шкіри {'+' if g('skin_temp_dev') > 0 else ''}{_fmt(g('skin_temp_dev'))}°C від норми")
    if g("breath_disrupt"):
        sl.append("дихальні порушення: " + BREATH_UA.get(str(g("breath_disrupt")), str(g("breath_disrupt")).lower()))
    if g("sleep_align"):
        sl.append(SLEEP_ALIGN_UA.get(str(g("sleep_align")), str(g("sleep_align")).lower()))
    if g("nap_min"):
        sl.append(f"денний сон {_hm(g('nap_min'))}")
    if sl:
        L.append(f"Сон (деталі) {label}: " + "; ".join(sl))

    if g("hrv_status") or g("hrv_night") is not None:
        h = []
        if g("hrv_night") is not None:
            h.append(f"за ніч {_fmt(g('hrv_night'))} мс")
        if g("hrv_week") is not None:
            h.append(f"тижневе середнє {_fmt(g('hrv_week'))} мс")
        if g("hrv_base_low") is not None and g("hrv_base_high") is not None:
            h.append(f"норма {_fmt(g('hrv_base_low'))}–{_fmt(g('hrv_base_high'))} мс")
        if g("hrv_status"):
            h.append("статус: " + HRV_UA.get(str(g("hrv_status")), str(g("hrv_status")).lower()))
        L.append(f"HRV {label}: " + "; ".join(h))

    for key, nm in (("ready_morning", "ранкова"), ("ready_last", "остання за день")):
        rd = g(key)
        if isinstance(rd, dict) and rd.get("score") is not None:
            if key == "ready_last" and g("ready_morning") and rd.get("ts") == g("ready_morning", {}).get("ts"):
                continue
            s = f"Готовність до тренувань ({nm}) {label}: {_fmt(rd['score'])}/100 — {READY_UA.get(rd.get('level'), str(rd.get('level') or '').lower())}"
            fs = []
            for fk, fn in (("sleep", "сон"), ("recovery", "час відновлення"), ("acwr", "навантаження"),
                           ("stress", "історія стресу"), ("hrv", "HRV"), ("sleep_hist", "історія сну")):
                v = rd.get("f_" + fk)
                if v:
                    fs.append(f"{fn} {_fmt(v[0])}% ({FACTOR_UA.get(v[1], str(v[1]).lower())})")
            if fs:
                s += "; фактори: " + ", ".join(fs)
            if rd.get("recovery_min"):
                s += f"; до повного відновлення ~{_fmt(rd['recovery_min'] / 60, 0)} год"
            if rd.get("fb"):
                s += "; Garmin: " + FEEDBACK_UA.get(rd["fb"], rd["fb"].lower().replace("_", " "))
            L.append(s)
    return L


def training_lines(rec: dict) -> list:
    L = []
    if not rec:
        return L
    g = rec.get
    if g("ts_phrase"):
        base = str(g("ts_phrase")).split("_")[0]
        s = f"Статус тренувань: {TS_UA.get(base, base.lower())}"
        if g("load_acute") is not None:
            s += f"; гостре навантаження {_fmt(g('load_acute'))}"
        if g("load_chronic") is not None:
            s += f", хронічне {_fmt(g('load_chronic'))}"
            if g("load_chronic_min") is not None:
                s += f" (оптимум {_fmt(g('load_chronic_min'))}–{_fmt(g('load_chronic_max'))})"
        if g("acwr") is not None:
            s += f"; співвідношення гострого/хронічного {_fmt(g('acwr'), 1)} — {ACWR_UA.get(g('acwr_status'), str(g('acwr_status') or '').lower())}"
        L.append(s)
    lb = g("load_balance")
    if isinstance(lb, dict) and lb:
        parts = []
        for k, n in (("low", "аеробне легке"), ("high", "аеробне інтенсивне"), ("ana", "анаеробне")):
            if lb.get(k) is not None:
                tg = f" (ціль {_fmt(lb.get(k + '_min'))}–{_fmt(lb.get(k + '_max'))})" if lb.get(k + "_min") is not None else ""
                parts.append(f"{n} {_fmt(lb[k])}{tg}")
        s = "Баланс навантаження за 4 тижні: " + "; ".join(parts)
        if lb.get("fb"):
            s += "; Garmin: " + BAL_UA.get(lb["fb"], lb["fb"].lower().replace("_", " "))
        L.append(s)
    fit = []
    if g("vo2max") is not None:
        fit.append(f"VO2max {_fmt(g('vo2max'))}")
    if g("endurance") is not None:
        fit.append(f"витривалість {_fmt(g('endurance'))}" + (f" ({g('endurance_cls')})" if g("endurance_cls") else ""))
    if g("hill") is not None:
        fit.append(f"гірська форма {_fmt(g('hill'))} (сила {_fmt(g('hill_strength'))}, витривалість {_fmt(g('hill_endurance'))})")
    if g("fit_age") is not None:
        fit.append(f"фітнес-вік {_fmt(g('fit_age'))} при паспортному {_fmt(g('fit_age_real'))}"
                   + (f" (досяжно {_fmt(g('fit_age_best'))})" if g("fit_age_best") is not None else ""))
    if fit:
        L.append("Форма: " + "; ".join(fit))
    if g("bmi") is not None:
        L.append(f"ІМТ за даними Garmin {_fmt(g('bmi'))}" + (f" (ціль {_fmt(g('bmi_target'))})" if g("bmi_target") else ""))
    rc = g("race")
    if isinstance(rc, dict) and rc:
        L.append("Прогноз Garmin на забіги: " + ", ".join(
            f"{n} {_pace(rc[k])}" for k, n in (("5k", "5 км"), ("10k", "10 км"), ("half", "півмарафон"), ("full", "марафон")) if rc.get(k)))
    if g("run_tolerance") is not None:
        L.append(f"Бігове навантаження тижня (ударне): {_fmt(g('run_impact'))} з допустимих {_fmt(g('run_tolerance'))}")
    return L


def trend_lines(db: dict, today: str) -> list:
    """Середні за 7 днів і порівняння з попередніми 7 (лише де є ≥3 значення)."""
    spec = (("water_ml", "Вода, мл/день (лише дні з внесеним)", 0, True), ("kcal_total", "Калорії всього", 0, False),
            ("kcal_active", "Активні калорії", 0, False), ("dist_km", "Дистанція за день, км", 1, False),
            ("stress_avg", "Стрес (середній)", 0, False), ("sleep_score", "Оцінка сну", 0, False),
            ("bb_wake", "Body Battery на пробудженні", 0, False), ("resp_sleep", "Дихання уві сні", 1, False),
            ("sleep_awake_cnt", "Пробуджень за ніч", 1, False), ("min_sedentary", "Малорухомий час за день", 0, False))
    out = []
    for key, name, nd, skip0 in spec:
        cur = [v for _, v in _series(db, key, today, 7) if v is not None and not (skip0 and v == 0)]
        prev_all = _series(db, key, today, 14)[7:]
        prev = [v for _, v in prev_all if v is not None and not (skip0 and v == 0)]
        a, n = _avg(cur)
        if a is None or n < 3:
            continue
        f = _hm if key == "min_sedentary" else (lambda v, nd=nd: _fmt(v, nd))
        s = f"{name}: середнє за 7 днів {f(a)} (днів з даними {n})"
        b, m = _avg(prev)
        if b is not None and m >= 3:
            s += f"; попередні 7 днів {f(b)}"
        out.append(s)
    return out


def facts_text(today: str = None, db: dict = None, with_trends: bool = True) -> str:
    """Один блок фактів для AI-промптів. Порожній рядок, якщо даних нема."""
    try:
        db = load() if db is None else db
        if not db:
            return ""
        if today is None:
            today = local_today()
        y = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        L = []
        try:
            import garmin_fresh, storage
            sl = garmin_fresh.sync_line(storage.load_health() or {})
            L.append("СИНК ГОДИННИКА: " + sl.replace("⌚ ", "") +
                     " Числа бери рівно як у даних, НЕ округлюй.")
        except Exception as e:
            _log(f"sync_line: {e}")
        tr, yr = db.get(today) or {}, db.get(y) or {}
        L += day_lines(tr, f"сьогодні ({_dm(today)})")
        L += day_lines(yr, f"вчора ({_dm(y)})")
        last = None
        if not tr and not yr:
            ks = sorted(k for k in db if isinstance(db.get(k), dict) and len(k) == 10 and k < today)
            if ks:
                last = ks[-1]
                L.append(f"[!!СВІЖИХ ДАНИХ НЕМАЄ: сьогодні {_dm(today)}, останній запис Garmin за {_dm(last)} — "
                         f"НЕ подавай його як сьогоднішній!!]")
                L += day_lines(db[last], f"за {_dm(last)} (СТАРІ)")
        # тренувальні дані: найсвіжіший запис (до 7 днів назад), де вони є
        t0 = datetime.strptime(today, "%Y-%m-%d")
        trn = {}
        for i in range(0, 8):
            r = db.get((t0 - timedelta(days=i)).strftime("%Y-%m-%d"))
            if isinstance(r, dict) and (r.get("ts_phrase") or r.get("vo2max") is not None or r.get("load_balance")):
                trn = r
                break
        L += training_lines(trn)
        if with_trends:
            L += trend_lines(db, today)
        if not L:
            return ""
        return ("РОЗШИРЕНІ ДАНІ GARMIN (вода, активність, стрес, Body Battery, сон, готовність, навантаження). "
                "Вода — це те, що внесено в Garmin Connect вручну; 0 або відсутність = не внесено, а не «не пив».\n"
                + "\n".join(L))
    except Exception as e:
        _log(f"facts_text: {e}")
        return ""
