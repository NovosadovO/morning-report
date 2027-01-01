#!/usr/bin/env python3
"""
astroreport.py — астро-звіти за день / 7 днів / місяць / рік: аспекти транзитів до
натальної карти Олега, їх вікна (вхід → точний → вихід), трактування, рекомендації,
графіки (таймлайн аспектів + баланс «підтримка/напруга» і колесо карти на дату піка).

Усе обчислюється локально (kerykeion/swisseph, ефемериди ~1 мс на дату): дати,
градуси, ретроградність, фази Місяця, ingress-и, затемнення — ЖОДНОГО вигадування.
AI тільки трактує готові факти: кожна дата (дд.мм) у відповіді AI звіряється з
переліком фактів, фрагмент із чужою датою відкидається; далі truth.verify.

Автоматично (мало, щоб не спамити): місячний огляд 1–3 числа та річний 1–3 січня,
по одному разу (durable-стан). День і тиждень — тільки за запитом.
Команди: /астро_день /астро_тиждень /астро_місяць /астро_рік /звіт_астро. Кнопки asr_*.
"""
import io
import math
import os
import re
import tempfile
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

import ai_kit as K

TAG = "astroreport"
STATE_FILE = "astroreport_state.json"

PERIODS = ("day", "week", "month", "year")
PERIOD_NAME = {"day": "день", "week": "7 днів", "month": "місяць", "year": "рік"}

NATAL_DATA = (1989, 9, 22, 2, 52, 49.8383, 24.0233, "Europe/Kiev")
TR_KEYS = ["sun", "mercury", "venus", "mars", "jupiter", "saturn", "uranus", "neptune", "pluto"]
NAT_KEYS = ["sun", "moon", "mercury", "venus", "mars", "jupiter", "saturn", "uranus", "neptune", "pluto",
            "asc", "mc"]
PL_UA = {"sun": "Сонце", "moon": "Місяць", "mercury": "Меркурій", "venus": "Венера", "mars": "Марс",
         "jupiter": "Юпітер", "saturn": "Сатурн", "uranus": "Уран", "neptune": "Нептун", "pluto": "Плутон",
         "asc": "Асцендент", "mc": "MC"}
THEME = {"sun": "воля, енергія, самоповага", "moon": "емоції, самопочуття, звички",
         "mercury": "думки, спілкування, документи", "venus": "стосунки, гроші, задоволення",
         "mars": "дія, спорт, агресія", "jupiter": "ріст, удача, можливості",
         "saturn": "дисципліна, межі, відповідальність", "uranus": "зміни, несподіванки, свобода",
         "neptune": "інтуїція, туман, ілюзії", "pluto": "трансформація, влада, кризи",
         "asc": "тіло, самоподача", "mc": "кар'єра, статус"}
HOUSE = {1: "я, тіло, самопочуття", 2: "гроші, цінності", 3: "комунікація, короткі поїздки",
         4: "дім, сімʼя", 5: "творчість, хобі, ризик", 6: "здоров'я, робота, рутина, біг",
         7: "партнерство", 8: "спільні гроші, кризи, трансформація", 9: "навчання, далекі поїздки",
         10: "кар'єра, статус", 11: "друзі, цілі", 12: "відновлення, підсвідоме, самотність"}
SIGNS = ["Овен ♈", "Телець ♉", "Близнюки ♊", "Рак ♋", "Лев ♌", "Діва ♍", "Терези ♎", "Скорпіон ♏",
         "Стрілець ♐", "Козеріг ♑", "Водолій ♒", "Риби ♓"]

ANG = {0: "conj", 60: "sext", 90: "sq", 120: "trine", 180: "opp"}
ASP_NAME = {0: "Кон'юнкція ☌", 60: "Секстиль ⚹", 90: "Квадрат □", 120: "Трин △", 180: "Опозиція ☍"}
ASP_SYM = {0: "☌", 60: "⚹", 90: "□", 120: "△", 180: "☍"}
ORB_T = {"sun": 3.0, "mercury": 2.5, "venus": 2.5, "mars": 3.0, "jupiter": 3.0, "saturn": 3.0,
         "uranus": 2.5, "neptune": 2.5, "pluto": 2.5}
GAP_T = {"sun": 4, "mercury": 10, "venus": 15, "mars": 30, "jupiter": 90, "saturn": 120,
         "uranus": 150, "neptune": 150, "pluto": 150}
TW = {"sun": 1.2, "mercury": 0.8, "venus": 1.0, "mars": 1.6, "jupiter": 2.6, "saturn": 3.2,
      "uranus": 3.0, "neptune": 2.6, "pluto": 3.2}
NW = {"sun": 3.0, "moon": 3.0, "asc": 3.0, "mc": 2.4, "mercury": 2.0, "venus": 2.0, "mars": 2.0,
      "jupiter": 1.8, "saturn": 1.8, "uranus": 1.4, "neptune": 1.4, "pluto": 1.4}
AW = {0: 1.0, 90: 1.0, 180: 1.0, 120: 0.8, 60: 0.6}
PAD = 450          # днів запасу з обох боків, щоб знайти справжній вхід/вихід аспекту
TOP_N = {"day": 6, "week": 8, "month": 10, "year": 14}

SOFT, HARD, NEUT = "soft", "hard", "neutral"
NATURE_ICON = {SOFT: "🟢", HARD: "🔴", NEUT: "🟡"}
NATURE_WORD = {SOFT: "підтримка", HARD: "напруга", NEUT: "нейтрально/змішано"}

ADVICE = {
    ("sun", HARD): "Не перевантажуй себе, бережи сили; відкладай суперечки про «хто головний».",
    ("sun", SOFT): "Хороший час проявитися: важливі розмови, стартові рішення.",
    ("mercury", HARD): "Перечитуй документи й повідомлення двічі; не підписуй і не купуй на емоціях.",
    ("mercury", SOFT): "Ясна голова: навчання, перемовини, планування.",
    ("venus", HARD): "Імпульсивні покупки та сварки з близькими — головний ризик; тримай бюджет.",
    ("venus", SOFT): "Тепло в стосунках, приємні дрібниці; можна дозволити собі відпочинок.",
    ("mars", HARD): "Висока дратівливість і ризик травм; у бігу — без форсування, розминка обовʼязкова.",
    ("mars", SOFT): "Енергія є: гарне вікно для тренування та складних справ.",
    ("jupiter", HARD): "Ризик перегнути з оптимізмом/витратами; перевіряй цифри перед угодою.",
    ("jupiter", SOFT): "Вікно можливостей: росту, навчання, корисних знайомств.",
    ("saturn", HARD): "Час дисципліни й рутин; розбий велике на кроки, не чекай швидких результатів.",
    ("saturn", SOFT): "Стабільність: добре закріплювати режим, закривати «хвости».",
    ("uranus", HARD): "Можливі раптові зміни планів; май запас часу/грошей і не вирішуй різко.",
    ("uranus", SOFT): "Свіжі ідеї та приємні несподіванки; пробуй нове в дрібницях.",
    ("neptune", HARD): "Туман і самообман: не ухвалюй великих фінансових рішень «на відчуттях», вистачай сну.",
    ("neptune", SOFT): "Інтуїція та творчість підсилені; добре для відновлення.",
    ("pluto", HARD): "Тиснуть глибинні теми контролю; без різких кроків, обирай поступові зміни.",
    ("pluto", SOFT): "Підтримка глибоких змін: розбирай завали, закривай непотрібне.",
}
ADVICE_NEUT = {
    "jupiter": "Підсилення теми: використовуй для росту, але стеж за мірою.",
    "venus": "Підсилення теми стосунків/задоволень.",
}


def _log(m):
    K.log(TAG, m)


def _why(t):
    try:
        import watch_health
        watch_health.why(TAG, t)
    except Exception:
        pass


# ───────────────────────────── дані: натал і транзити ─────────────────────────────
@lru_cache(maxsize=1)
def natal():
    import astro_chart as AC
    y, mo, d, h, mi, la, lo, tz = NATAL_DATA
    s = AC.AstrologicalSubject("natal", y, mo, d, h, mi, lat=la, lng=lo, tz_str=tz,
                               zodiac_type="Tropic", houses_system_identifier="P", online=False)
    lons = {k: getattr(s, k).abs_pos for k in NAT_KEYS[:10]}
    hk = ["first_house", "second_house", "third_house", "fourth_house", "fifth_house", "sixth_house",
          "seventh_house", "eighth_house", "ninth_house", "tenth_house", "eleventh_house", "twelfth_house"]
    cusps = [getattr(s, k).abs_pos for k in hk]
    lons["asc"] = cusps[0]
    lons["mc"] = cusps[9]
    return {"lons": lons, "cusps": cusps}


def house_of(lon):
    cusps = natal()["cusps"]
    lon %= 360
    for i in range(12):
        a, b = cusps[i] % 360, cusps[(i + 1) % 12] % 360
        if (a <= lon < b) if a < b else (lon >= a or lon < b):
            return i + 1
    return 12


def sign_of(lon):
    return SIGNS[int((lon % 360) // 30)]


def deg_in_sign(lon):
    return int(lon % 30)


_P = {}   # date -> {key: (lon, retro)} на 12:00 UTC


def _pos_at(dt_utc):
    import astro
    s = astro._subject_at(dt_utc)
    out = {}
    for k in TR_KEYS + ["moon"]:
        p = getattr(s, k)
        out[k] = (float(p.abs_pos), bool(p.retrograde))
    return out


def pos(d):
    if d not in _P:
        _P[d] = _pos_at(datetime(d.year, d.month, d.day, 12, 0))
    return _P[d]


def _norm(x):
    return ((x + 180.0) % 360.0) - 180.0


def _local_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Bratislava")
    except Exception:
        return None


def local_today():
    tz = _local_tz()
    try:
        return datetime.now(tz).date() if tz else (datetime.utcnow() + timedelta(hours=1)).date()
    except Exception:
        return (datetime.utcnow() + timedelta(hours=1)).date()


def fmt(d):
    return d.strftime("%d.%m")


def fmt_y(d):
    return d.strftime("%d.%m.%Y")


# ───────────────────────────── періоди ─────────────────────────────
def period_range(period, today, off=0):
    if period == "day":
        d = today + timedelta(days=off)
        return d, d
    if period == "week":
        s = today + timedelta(days=7 * off)
        return s, s + timedelta(days=6)
    if period == "month":
        m = today.year * 12 + today.month - 1 + off
        y, mo = divmod(m, 12)
        s = date(y, mo + 1, 1)
        e = (date(y + (mo + 1) // 12, (mo + 1) % 12 + 1, 1) - timedelta(days=1))
        return s, e
    y = today.year + off
    return date(y, 1, 1), date(y, 12, 31)


def period_title(period, s, e):
    if period == "day":
        return fmt_y(s)
    if period == "month":
        mn = ["січень", "лютий", "березень", "квітень", "травень", "червень", "липень", "серпень",
              "вересень", "жовтень", "листопад", "грудень"][s.month - 1]
        return f"{mn} {s.year}"
    if period == "year":
        return str(s.year)
    return f"{fmt(s)}–{fmt_y(e)}"


# ───────────────────────────── аспекти: вікна ─────────────────────────────
def nature_of(t, ang):
    if ang in (60, 120):
        return SOFT
    if ang == 0:
        if t in ("jupiter", "venus"):
            return SOFT
        if t in ("saturn", "mars", "pluto", "uranus", "neptune"):
            return HARD
        return NEUT
    if t == "jupiter":
        return NEUT
    if t == "venus" and ang == 90:
        return NEUT
    return HARD


def _episodes(days):
    """Усі епізоди аспектів транзит→натал на днях `days` (послідовні дати)."""
    nat = natal()["lons"]
    P = [pos(d) for d in days]
    out = []
    for t in TR_KEYS:
        lt = [p[t][0] for p in P]
        for n in NAT_KEYS:
            ln = nat[n]
            diff = [(x - ln) % 360.0 for x in lt]
            for ang in ANG:
                orb = ORB_T[t] - (1.0 if ang == 60 else 0.0)
                sv = []
                for df in diff:
                    s1 = _norm(df - ang)
                    if ang in (0, 180):
                        sv.append(s1)
                    else:
                        s2 = _norm(df + ang)
                        sv.append(s1 if abs(s1) <= abs(s2) else s2)
                act = [i for i, v in enumerate(sv) if abs(v) <= orb]
                if not act:
                    continue
                runs = []
                st = prev = act[0]
                for i in act[1:]:
                    if i - prev > GAP_T[t]:
                        runs.append((st, prev))
                        st = i
                    prev = i
                runs.append((st, prev))
                for a, b in runs:
                    devs = {days[i]: abs(sv[i]) for i in range(a, b + 1) if abs(sv[i]) <= orb}
                    exact = []
                    for i in range(a, b):
                        if sv[i] * sv[i + 1] < 0 and abs(sv[i]) < 6 and abs(sv[i + 1]) < 6:
                            fr = abs(sv[i]) / (abs(sv[i]) + abs(sv[i + 1]))
                            exact.append(days[i] if fr < 0.5 else days[i + 1])
                    if abs(sv[a]) <= 1e-9:
                        exact.append(days[a])
                    pk = min(devs, key=devs.get)
                    out.append({
                        "t": t, "n": n, "ang": ang, "kind": ANG[ang], "orb": orb,
                        "start": days[a], "end": days[b], "peak": pk, "min_dev": devs[pk],
                        "exact": sorted(set(exact)), "devs": devs,
                        "open_s": a == 0, "open_e": b == len(days) - 1,
                        "nature": nature_of(t, ang),
                        "weight": TW[t] * NW[n] * AW[ang],
                        "retro": bool(P[days.index(pk)][t][1]),
                    })
    return out


@lru_cache(maxsize=16)
def _episodes_cached(s, e):
    days = [s + timedelta(days=i) for i in range((e - s).days + 1)]
    return _episodes(days)


def episodes_for(s, e):
    """Епізоди з запасом PAD днів; кеш по (s,e)."""
    return _episodes_cached(s - timedelta(days=PAD), e + timedelta(days=PAD))


def _merge_eps(eps):
    """Ретроградні проходи однієї пари (t,n,ang) в одному періоді -> один запис."""
    by = {}
    for ep in eps:
        by.setdefault((ep["t"], ep["n"], ep["ang"]), []).append(ep)
    out = []
    for lst in by.values():
        if len(lst) == 1:
            out.append(lst[0])
            continue
        lst = sorted(lst, key=lambda x: x["start"])
        m = dict(lst[0])
        m["devs"] = {}
        for x in lst:
            m["devs"].update({d: min(v, m["devs"].get(d, 99)) for d, v in x["devs"].items()})
        m["start"] = lst[0]["start"]
        m["end"] = max(x["end"] for x in lst)
        m["open_s"] = lst[0]["open_s"]
        m["open_e"] = max(lst, key=lambda x: x["end"])["open_e"]
        m["exact"] = sorted({d for x in lst for d in x["exact"]})
        m["peak"] = min(m["devs"], key=m["devs"].get)
        m["min_dev"] = m["devs"][m["peak"]]
        out.append(m)
    return out


def in_range(ep, s, e):
    """Дні епізоду, що потрапляють у [s,e] (з орбом у межах)."""
    return {d: v for d, v in ep["devs"].items() if s <= d <= e}


def series(eps, s, e):
    n = (e - s).days + 1
    days = [s + timedelta(days=i) for i in range(n)]
    hard, soft = [0.0] * n, [0.0] * n
    for ep in eps:
        for i, d in enumerate(days):
            v = ep["devs"].get(d)
            if v is None:
                continue
            w = ep["weight"] * (1.0 - v / ep["orb"])
            if ep["nature"] == HARD:
                hard[i] += w
            elif ep["nature"] == SOFT:
                soft[i] += w
            else:
                hard[i] += w * 0.3
                soft[i] += w * 0.3
    return days, hard, soft


def _spread_pick(days, vals, k, gap):
    idx = sorted(range(len(days)), key=lambda i: -vals[i])
    out = []
    for i in idx:
        if vals[i] <= 0:
            break
        if all(abs((days[i] - days[j]).days) >= gap for j in out):
            out.append(i)
        if len(out) >= k:
            break
    return [days[i] for i in sorted(out)]


# ───────────────────────────── події: ingress, стояння, фази Місяця ─────────────────────────────
def _moon_lat(d):
    try:
        import swisseph as swe
        jd = swe.julday(d.year, d.month, d.day, 12.0)
        return float(swe.calc_ut(jd, swe.MOON)[0][1])
    except Exception:
        return None


def events(s, e, period):
    pad_s, pad_e = s - timedelta(days=2), e + timedelta(days=2)
    days = [pad_s + timedelta(days=i) for i in range((pad_e - pad_s).days + 1)]
    P = [pos(d) for d in days]
    out = []
    ing_keys = TR_KEYS[:] if period != "year" else ["mars", "jupiter", "saturn", "uranus", "neptune", "pluto"]
    if period == "day":
        ing_keys = [k for k in TR_KEYS if k != "sun"] + ["sun"]
    for k in ing_keys:
        for i in range(1, len(days)):
            if not (s <= days[i] <= e):
                continue
            a, b = P[i - 1][k][0], P[i][k][0]
            if int(a // 30) != int(b // 30):
                out.append({"date": days[i], "kind": "ingress", "planet": k,
                            "text": f"{PL_UA[k]} входить у знак {sign_of(b)}"
                                    + (" (ретроградно)" if P[i][k][1] else "")})
    for k in TR_KEYS[1:]:
        for i in range(1, len(days)):
            if not (s <= days[i] <= e):
                continue
            if P[i - 1][k][1] != P[i][k][1]:
                out.append({"date": days[i], "kind": "station", "planet": k,
                            "text": f"{PL_UA[k]} " + ("стає ретроградним ℞" if P[i][k][1]
                                                       else "знову прямий (D)") + f" у {sign_of(P[i][k][0])}"})
    for i in range(1, len(days)):
        el0 = (P[i - 1]["moon"][0] - P[i - 1]["sun"][0]) % 360
        el1 = (P[i]["moon"][0] - P[i]["sun"][0]) % 360
        for kind, target in (("new_moon", 0.0), ("full_moon", 180.0)):
            if target == 0.0:
                hit = el0 > 270 and el1 < 90
                d0, d1 = (el0 - 360.0), el1
            else:
                hit = el0 < 180 <= el1
                d0, d1 = el0, el1
            if not hit:
                continue
            fr = (target - d0) / (d1 - d0) if d1 != d0 else 0.5
            fr = min(max(fr, 0.0), 1.0)
            t_utc = datetime(days[i - 1].year, days[i - 1].month, days[i - 1].day, 12) + timedelta(days=fr)
            tz = _local_tz()
            t_loc = t_utc.replace(tzinfo=timezone.utc).astimezone(tz) if tz else t_utc + timedelta(hours=1)
            dd = t_loc.date()
            if not (s <= dd <= e):
                continue
            ml = P[i - 1]["moon"][0] + (_norm(P[i]["moon"][0] - P[i - 1]["moon"][0])) * fr
            lat = _moon_lat(dd)
            ecl = lat is not None and abs(lat) < (1.4 if kind == "new_moon" else 1.0)
            hits = []
            nat = natal()["lons"]
            for n in NAT_KEYS:
                if abs(_norm(ml - nat[n])) <= 3.0 and n != "moon":
                    hits.append(f"Сонце/Місяць на натальному {PL_UA[n]}")
            for n in NAT_KEYS:
                if abs(_norm(ml + 180 - nat[n])) <= 3.0 and n != "moon":
                    hits.append(f"вісь проти натального {PL_UA[n]}")
            name = "🌑 Новий місяць" if kind == "new_moon" else "🌕 Повний місяць"
            if ecl:
                name += " (затемнення ⚠️)"
            out.append({"date": dd, "kind": kind, "planet": "moon", "time": t_loc.strftime("%H:%M"),
                        "text": f"{name} {t_loc.strftime('%H:%M')} у знаку {sign_of(ml)} {deg_in_sign(ml)}°"
                                + (f"; {'; '.join(hits[:2])}" if hits else ""),
                        "eclipse": bool(ecl), "house": house_of(ml)})
    out.sort(key=lambda x: (x["date"], x["kind"]))
    return out


# ───────────────────────────── день: Місяць по годинах ─────────────────────────────
def moon_info(d):
    p = pos(d)
    sun, moon = p["sun"][0], p["moon"][0]
    import astro
    _, el = astro._moon_phase(sun, moon)
    age_d = el / 12.19
    ph = ("🌑 Новий місяць" if age_d < 1.0 or age_d > 28.5 else "🌒 Молодий місяць (серп)" if age_d < 6.5
          else "🌓 Перша чверть" if age_d < 8.5 else "🌔 Зростаючий місяць" if age_d < 13.5
          else "🌕 Повний місяць" if age_d < 16.0 else "🌖 Спадний місяць" if age_d < 21.0
          else "🌗 Остання чверть" if age_d < 23.0 else "🌘 Старий місяць (серп)")
    ill = (1 - math.cos(math.radians(el))) / 2 * 100
    return {"lon": moon, "sign": sign_of(moon), "deg": deg_in_sign(moon), "phase": ph,
            "age": el / 12.19, "ill": ill, "house": house_of(moon)}


def moon_today(d):
    """Місячні аспекти до натальних у добу d (локально): [(HH:MM, n, ang)] і зміна знака."""
    tz = _local_tz()
    base = datetime(d.year, d.month, d.day, 0, 0)
    pts = []
    for h in range(0, 26):
        loc = base + timedelta(hours=h)
        if tz:
            utc = loc.replace(tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
        else:
            utc = loc - timedelta(hours=1)
        try:
            pts.append((loc, _pos_at(utc)["moon"][0]))
        except Exception:
            return [], None
    nat = natal()["lons"]
    res = []
    for n in NAT_KEYS:
        if n == "moon":
            continue
        for ang in ANG:
            for sgn in ((1,) if ang in (0, 180) else (1, -1)):
                tgt = nat[n] + sgn * ang
                for i in range(len(pts) - 1):
                    a, b = _norm(pts[i][1] - tgt), _norm(pts[i + 1][1] - tgt)
                    if a * b < 0 and abs(a) < 3 and abs(b) < 3:
                        fr = abs(a) / (abs(a) + abs(b))
                        t = pts[i][0] + timedelta(hours=fr)
                        if t.date() == d:
                            res.append({"time": t.strftime("%H:%M"), "n": n, "ang": ang,
                                        "nature": nature_of("moon", ang) if ang != 0 else NEUT})
    res.sort(key=lambda x: x["time"])
    ing = None
    for i in range(len(pts) - 1):
        if int(pts[i][1] // 30) != int(pts[i + 1][1] // 30) and pts[i][0].date() == d:
            ing = {"time": (pts[i][0] + timedelta(minutes=30)).strftime("%H:00"),
                   "sign": sign_of(pts[i + 1][1])}
    return res, ing


# ───────────────────────────── аналіз ─────────────────────────────
def label(ep):
    return f"{PL_UA[ep['t']]} {ASP_SYM[ep['ang']]} н.{PL_UA[ep['n']]}"


def analyze(period, today=None, off=0):
    today = today or local_today()
    s, e = period_range(period, today, off)
    try:
        eps_all = episodes_for(s, e)
    except Exception as ex:
        _log("episodes: " + str(ex))
        return {"ok": False, "period": period, "err": str(ex)}
    eps = []
    for ep in _merge_eps([x for x in eps_all if in_range(x, s, e)]):
        inr = in_range(ep, s, e)
        best = min(inr.values())
        ex = [d for d in ep["exact"] if s <= d <= e]
        c = dict(ep)
        c["dev_in"] = best
        c["exact_in"] = ex
        c["score"] = ep["weight"] * (1.0 - best / ep["orb"]) * (1.15 if ex else 1.0) \
            * (min(len(inr), 30) ** 0.35)
        if period == "day":
            c["dev_today"] = inr.get(s)
        eps.append(c)
    eps.sort(key=lambda x: -x["score"])
    if period == "day":
        eps = [x for x in eps if x["t"] != "sun" or x["dev_in"] < 2.0]
    top = eps[:TOP_N[period]]
    days, hard, soft = series(eps, s, e)
    n = len(days)
    ps, pe = period_range(period, today, off - 1)
    try:
        pe_eps = episodes_for(ps, pe)
        pe_in = [x for x in pe_eps if in_range(x, ps, pe)]
        _, ph, psf = series(pe_in, ps, pe)
        p_h = sum(ph) / max(len(ph), 1)
        p_s = sum(psf) / max(len(psf), 1)
    except Exception:
        p_h = p_s = None
    ev = events(s, e, period)
    a = {"ok": True, "period": period, "off": off, "today": today, "start": s, "end": e,
         "eps": eps, "top": top, "days": days, "hard": hard, "soft": soft,
         "avg_hard": sum(hard) / max(n, 1), "avg_soft": sum(soft) / max(n, 1),
         "prev_hard": p_h, "prev_soft": p_s, "events": ev}
    k = {"day": 1, "week": 2, "month": 3, "year": 5}[period]
    gap = {"day": 1, "week": 2, "month": 3, "year": 10}[period]
    a["best"] = _spread_pick(days, [soft[i] - hard[i] for i in range(n)], k, gap) if n > 1 else []
    a["tense"] = _spread_pick(days, [hard[i] - soft[i] for i in range(n)], k, gap) if n > 1 else []
    if period == "day":
        a["moon"] = moon_info(s)
        a["moon_asp"], a["moon_ing"] = moon_today(s)
    a["retro"] = [k for k in TR_KEYS[1:] if pos(s)[k][1]] if period != "year" else []
    a["slow_houses"] = [(k, sign_of(pos(max(s, min(today, e)))[k][0]), house_of(pos(max(s, min(today, e)))[k][0]))
                        for k in ("jupiter", "saturn", "uranus", "neptune", "pluto")]
    return a


# ───────────────────────────── правила: трактування й рекомендації ─────────────────────────────
def describe(ep):
    try:
        import astro
        tp, np_ = PL_UA[ep["t"]], PL_UA[ep["n"]]
        d = astro.get_aspect_description(tp, ASP_NAME[ep["ang"]], np_)
    except Exception:
        d = ""
    return d or ""


def phase_word(ep, today):
    if ep["start"] > today:
        return "попереду"
    if ep["end"] < today:
        return "позаду"
    return "діє зараз"


def window_text(ep):
    f = fmt_y if ep["start"].year != ep["end"].year else fmt
    a = "раніше" if ep["open_s"] else f(ep["start"])
    b = "далі" if ep["open_e"] else f(ep["end"])
    return f"{a}–{b}"


def exact_text(ep, a=None):
    ex = ep["exact"]
    if ex:
        y = a["start"].year if a else ex[0].year
        ds = ", ".join(fmt(d) if d.year == y else fmt_y(d) for d in ex[:4])
        return "точний " + ds + (" (℞-прохід)" if len(ex) > 1 else "")
    if ep["min_dev"] < 0.3:
        return f"майже точний {fmt(ep['peak'])} (орб {ep['min_dev']:.1f}°)"
    return f"пік {fmt(ep['peak'])} (до точного не доходить, мін. орб {ep['min_dev']:.1f}°)"


def block(ep, a, ai_line=None):
    th = THEME[ep["t"]]
    h = house_of(natal()["lons"][ep["n"]])
    ic = NATURE_ICON[ep["nature"]]
    lines = [f"{ic} <b>{K.esc(label(ep))}</b> · {ASP_NAME[ep['ang']].split()[0].lower()} · "
             f"{phase_word(ep, a['today'])}",
             f"   📅 {window_text(ep)} · {exact_text(ep, a)}"]
    d = describe(ep)
    if d:
        lines.append("   " + K.esc(d))
    lines.append(f"   <i>{PL_UA[ep['t']]}: {th} → {PL_UA[ep['n']]}"
                 + (f" (н. {h}-й дім: {HOUSE[h]})" if ep["n"] not in ("asc", "mc") else "") + "</i>")
    return "\n".join(lines)


def rules(a):
    """[(emoji, text)] — рекомендації тільки з порахованого."""
    out = []
    per = a["period"]
    top = a["top"]
    if per != "day" and a["start"] <= a["today"] <= a["end"]:
        live = [x for x in top if x["end"] >= a["today"]]
        top = live or top
    hard = [x for x in top if x["nature"] == HARD][:2]
    soft = [x for x in top if x["nature"] == SOFT][:2]
    for x in hard:
        t = ADVICE.get((x["t"], HARD))
        if t:
            out.append(("🔴", f"{label(x)} ({window_text(x)}): {t}"))
    for x in soft:
        t = ADVICE.get((x["t"], SOFT))
        if t:
            out.append(("🟢", f"{label(x)} ({window_text(x)}): {t}"))
    if per == "day" and a.get("moon"):
        import astro
        tip = astro.MOON_SIGN_TIPS.get(a["moon"]["sign"])
        if tip:
            out.append(("🌙", f"Місяць у знаку {a['moon']['sign']}: {tip}"))
    if a["retro"] and per in ("day", "week"):
        out.append(("℞", "Ретроградні: " + ", ".join(PL_UA[k] for k in a["retro"])
                    + (" — Меркурій ℞: перевіряй документи/угоди й зворотні дзвінки, не запускай нового важливого."
                       if "mercury" in a["retro"] else ".")))
    if a["prev_hard"] is not None and a["prev_hard"] > 0:
        dh = (a["avg_hard"] - a["prev_hard"]) / a["prev_hard"] * 100
        if abs(dh) >= 15:
            out.append(("📊", f"Напруга {'вища' if dh > 0 else 'нижча'} за попередній період на {abs(dh):.0f}%"
                        + (" — закладай більше запасу часу/відновлення." if dh > 0 else " — легше брати складні справи.")))
    if a["tense"] and per != "day":
        out.append(("⚠️", "Найнапруженіші дні: " + ", ".join(fmt(d) for d in a["tense"])
                    + " — без важливих рішень/великих покупок."))
    if a["best"] and per != "day":
        out.append(("✅", "Найсприятливіші дні: " + ", ".join(fmt(d) for d in a["best"])
                    + " — для старту, перемовин, довгого забігу."))
    for ev in a["events"]:
        if ev["kind"] == "station" and ev["planet"] == "mercury" and "ретро" in ev["text"] and per != "day":
            out.append(("℞", f"{fmt(ev['date'])}: Меркурій ℞ — 3 тижні уважності до документів, техніки, крипто-угод."))
            break
    return out


def balance_line(a):
    h, s = a["avg_hard"], a["avg_soft"]
    tot = h + s
    if tot <= 0:
        return "⚖️ Значущих аспектів у періоді майже нема — спокійний фон."
    word = "переважає підтримка" if s > h * 1.25 else ("переважає напруга" if h > s * 1.25 else "баланс приблизно рівний")
    txt = f"⚖️ Баланс: 🟢 підтримка {s:.1f} · 🔴 напруга {h:.1f} → {word}"
    if a["prev_hard"] is not None and a["prev_soft"] is not None and (a["prev_hard"] + a["prev_soft"]) > 0:
        def d(x, y):
            return "—" if y <= 0 else f"{(x - y) / y * 100:+.0f}%"
        txt += f"\n   проти попереднього: 🟢 {d(s, a['prev_soft'])} · 🔴 {d(h, a['prev_hard'])}"
    return txt


def head(a):
    return f"🔮 <b>Астро · {PERIOD_NAME[a['period']]}</b> · {period_title(a['period'], a['start'], a['end'])}"


def _ev_prio(ev):
    if ev["kind"] in ("new_moon", "full_moon"):
        return 0 if ev.get("eclipse") else 3
    if ev["kind"] == "station":
        return 1
    if ev["kind"] == "ingress":
        return 1 if ev["planet"] in ("jupiter", "saturn", "uranus", "neptune", "pluto") else (2 if ev["planet"] in ("mars", "venus", "mercury") else 4)
    return 4


def _prio_events(evs, cap):
    keep = sorted(evs, key=lambda x: (_ev_prio(x), x["date"]))[:cap]
    return sorted(keep, key=lambda x: x["date"])


def _fmt_ev(ev):
    return f"• {fmt(ev['date'])} — {K.esc(ev['text'])}"


def render(a, ai=None):
    """-> [str] (кожне < 3900 символів)."""
    if not a.get("ok"):
        return [head(a) + "\n\n⚠️ Не вдалось порахувати транзити (ефемериди недоступні)."]
    per = a["period"]
    parts = [head(a), ""]
    if per == "day":
        m = a["moon"]
        parts.append(f"{m['phase']} · {m['sign']} {m['deg']}° · освітленість ~{m['ill']:.0f}% · "
                     f"вік {m['age']:.1f} д · {m['house']}-й натальний дім ({HOUSE[m['house']]})")
        if a.get("moon_ing"):
            parts.append(f"🌙 Місяць переходить у {a['moon_ing']['sign']} о {a['moon_ing']['time']}")
        if a["retro"]:
            parts.append("℞ Ретроградні: " + ", ".join(PL_UA[k] for k in a["retro"]))
        parts.append("")
    else:
        parts.append(balance_line(a))
        parts.append("")
    if not a["top"]:
        parts.append("Сильних транзитних аспектів до натальної карти немає — день без «великих тем».")
    else:
        parts.append("<b>Головні аспекти</b>" + (" дня" if per == "day" else ""))
        for ep in a["top"]:
            parts.append(block(ep, a))
    if per == "day" and a.get("moon_asp"):
        parts.append("")
        parts.append("<b>🌙 Місяць сьогодні (швидкі аспекти до натальних)</b>")
        for x in a["moon_asp"][:6]:
            parts.append(f"{NATURE_ICON[x['nature']]} {x['time']} — Місяць {ASP_SYM[x['ang']]} н.{PL_UA[x['n']]}"
                         f" ({THEME['moon'].split(',')[0]} ↔ {THEME[x['n']].split(',')[0]})")
    if a["events"]:
        parts.append("")
        parts.append("<b>Події неба</b>")
        evs = a["events"]
        cap = {"day": 6, "week": 10, "month": 14, "year": 30}[per]
        for ev in _prio_events(evs, cap):
            parts.append(_fmt_ev(ev))
        if len(evs) > cap:
            parts.append(f"… і ще {len(evs) - cap}")
    if per in ("month", "year", "week") and a["slow_houses"]:
        parts.append("")
        parts.append("<b>Повільні планети зараз (натальні будинки)</b>")
        for k, sg, h in a["slow_houses"]:
            parts.append(f"• {PL_UA[k]} у {sg} → {h}-й дім ({HOUSE[h]})")
    rl = rules(a)
    if rl:
        parts.append("")
        parts.append("<b>Рекомендації (за правилами)</b>")
        for ic, t in rl:
            parts.append(f"{ic} {K.esc(t)}")
    if ai:
        parts.append("")
        parts.extend(render_ai_lines(ai))
    parts.append("")
    parts.append("<i>Транзити ≠ вирок: це підказки про фон періоду, рішення — за фактами.</i>")
    return _split("\n".join(parts))


def _split(text, lim=3800):
    msgs, cur = [], ""
    for para in text.split("\n"):
        if len(cur) + len(para) + 1 > lim and cur:
            msgs.append(cur)
            cur = ""
        cur += para + "\n"
    if cur.strip():
        msgs.append(cur)
    return [m.strip() for m in msgs]


def render_ai_lines(ai):
    out = ["🧠 <b>AI-трактування</b>", "📌 " + K.esc(ai["verdict"])]
    for key, ic in (("health", "🏃 Здоровʼя/біг"), ("money", "💰 Гроші/крипто"), ("work", "💼 Робота/зміни")):
        if ai.get(key):
            out.append(f"{ic}: {K.esc(ai[key])}")
    if ai.get("do"):
        out.append("✅ Варто: " + "; ".join(K.esc(x) for x in ai["do"]))
    if ai.get("avoid"):
        out.append("⛔ Краще не: " + "; ".join(K.esc(x) for x in ai["avoid"]))
    return out


# ───────────────────────────── AI ─────────────────────────────
def facts_text(a):
    L = [f"Період: {PERIOD_NAME[a['period']]} {period_title(a['period'], a['start'], a['end'])}; сьогодні {fmt_y(a['today'])}.",
         f"Баланс (код): підтримка {a['avg_soft']:.1f}, напруга {a['avg_hard']:.1f}"
         + ("" if a["prev_hard"] is None else f"; попередній період: підтримка {a['prev_soft']:.1f}, напруга {a['prev_hard']:.1f}")]
    if a.get("moon"):
        m = a["moon"]
        L.append(f"Місяць: {m['phase']}, {m['sign']} {m['deg']}°, {m['house']}-й натальний дім.")
    L.append("Аспекти (транзит→натал; природа обчислена кодом):")
    for x in a["top"]:
        L.append(f"- {label(x)} [{NATURE_WORD[x['nature']]}], діє {window_text(x)}, {exact_text(x, a)}; "
                 f"натальний {PL_UA[x['n']]} у домі {house_of(natal()['lons'][x['n']])} ({HOUSE[house_of(natal()['lons'][x['n']])]})")
    if a["events"]:
        L.append("Події:")
        for ev in _prio_events(a["events"], 25):
            L.append(f"- {fmt(ev['date'])}: {ev['text']}")
    if a["best"]:
        L.append("Найсприятливіші дні (код): " + ", ".join(fmt(d) for d in a["best"]))
    if a["tense"]:
        L.append("Найнапруженіші дні (код): " + ", ".join(fmt(d) for d in a["tense"]))
    if a["retro"]:
        L.append("Ретроградні зараз: " + ", ".join(PL_UA[k] for k in a["retro"]))
    return "\n".join(L)


_PROMPT = """Ти астролог Олега (ДН 22.09.1989 Львів; живе в Кошице; нічні/ранні зміни, біг, ціль 75 кг, інвестує в крипто).
Нижче ПОРАХОВАНІ кодом дати, аспекти і їхня природа — не оскаржуй і не перераховуй.
{facts}

Дай практичне трактування українською без вступу і кліше. СУВОРО: усі дати (дд.мм) — ТІЛЬКИ з тексту вище;
жодних вигаданих чисел, подій, діагнозів, прогнозів цін. Не пиши, що щось «точно станеться» — це тенденції.
Формат — ТІЛЬКИ JSON:
{{"verdict":"2-3 речення: головна тема періоду і як її тримати",
"health":"1-2 речення про енергію/біг/відновлення (без медичних тверджень)",
"money":"1-2 речення про гроші/крипто-дисципліну (без прогнозів цін)",
"work":"1-2 речення про роботу/зміни/спілкування",
"do":["2-3 конкретні дії, до 110 символів, з датою, якщо є в фактах"],
"avoid":["1-2 речі, яких краще уникати, до 110 символів"]}}"""

_DEEP_PROMPT = """Ти астролог Олега (ДН 22.09.1989 Львів; Кошице; нічні/ранні зміни, біг, ціль 75 кг, крипто).
Нижче ПОРАХОВАНІ кодом дати й аспекти — не оскаржуй.
{facts}

Розбери глибоко, українською, без вступу. Дати (дд.мм) — ТІЛЬКИ з тексту вище; нічого не вигадуй.
Формат — ТІЛЬКИ JSON:
{{"summary":"3-4 речення: сюжет періоду по днях/фазах",
"aspects":[{{"label":"точна назва аспекту з тексту","meaning":"2-3 речення: що це за вплив саме для Олега","action":"1 конкретна дія до 120 символів"}}],
"phases":["2-4 пункти: початок / середина / кінець періоду — що змінюється (з датами з фактів)"],
"themes":["3 життєві теми періоду, 1 фраза кожна"],
"practice":["4 конкретні практики на період, до 120 символів"]}}"""

_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{2})\b")


def _dates_ok(text, facts):
    have = set(f"{int(d)}.{m}" for d, m in _DATE_RE.findall(facts))
    for d, m in _DATE_RE.findall(text or ""):
        if f"{int(d)}.{m}" not in have:
            return False
    return True


def _ver(prompt, text, facts, lim):
    text = str(text or "").strip()[:lim]
    if not text:
        return ""
    if not _dates_ok(text, facts):
        _log("AI: дата не з фактів — фрагмент відкинуто: " + text[:80])
        return ""
    try:
        import truth
        text = (truth.verify(prompt, text, "astroreport") or "").strip()
    except Exception as e:
        _log("truth: " + str(e))
    return text


def build_ai(a):
    facts = facts_text(a)
    prompt = _PROMPT.format(facts=facts)
    try:
        d = K.gemini_json(prompt, max_tokens=1100, temperature=0.5, tag="astroreport", want="dict")
    except Exception as e:
        _log("ai: " + str(e))
        return {}
    if not isinstance(d, dict) or not str(d.get("verdict") or "").strip():
        return {}
    out = {"verdict": _ver(prompt, d.get("verdict"), facts, 500)}
    for k in ("health", "money", "work"):
        out[k] = _ver(prompt, d.get(k), facts, 300)
    for k, mx in (("do", 3), ("avoid", 2)):
        v = d.get(k) or []
        v = [v] if isinstance(v, str) else v
        out[k] = [y for y in (_ver(prompt, x, facts, 140) for x in v[:mx]) if y]
    return out if out["verdict"] else {}


def build_deep(a):
    facts = facts_text(a)
    prompt = _DEEP_PROMPT.format(facts=facts)
    try:
        d = K.gemini_json(prompt, max_tokens=2200, temperature=0.5, tag="astroreport_deep", want="dict")
    except Exception as e:
        _log("deep ai: " + str(e))
        return {}
    if not isinstance(d, dict) or not str(d.get("summary") or "").strip():
        return {}
    out = {"summary": _ver(prompt, d.get("summary"), facts, 700), "aspects": [], "phases": [], "themes": [],
           "practice": []}
    labels = {label(x) for x in a["top"]}
    for it in (d.get("aspects") or [])[:6]:
        if not isinstance(it, dict):
            continue
        lb = str(it.get("label") or "").strip()
        if lb not in labels:      # аспект, якого код не рахував — відкидаємо
            continue
        m, ac = _ver(prompt, it.get("meaning"), facts, 420), _ver(prompt, it.get("action"), facts, 160)
        if m:
            out["aspects"].append({"label": lb, "meaning": m, "action": ac})
    for k, mx, lim in (("phases", 4, 260), ("themes", 3, 200), ("practice", 4, 160)):
        v = d.get(k) or []
        v = [v] if isinstance(v, str) else v
        out[k] = [y for y in (_ver(prompt, x, facts, lim) for x in v[:mx]) if y]
    return out if out["summary"] else {}


def render_deep(a, d):
    h = head(a) + " · 🧠 <b>глибокий розбір</b>"
    if not d:
        base = ["⚠️ AI зараз не відповів (або відповідь не пройшла перевірку фактів). Розбір за правилами, без AI:"]
        base += [f"{ic} {K.esc(t)}" for ic, t in rules(a)] or ["Правил-висновків за цей період нема."]
        return _split(h + "\n\n" + "\n".join(base))
    L = [h, "", "📌 " + K.esc(d["summary"])]
    if d["themes"]:
        L += ["", "<b>Теми періоду</b>"] + ["• " + K.esc(x) for x in d["themes"]]
    if d["aspects"]:
        L += ["", "<b>Аспекти докладно</b>"]
        by = {label(x): x for x in a["top"]}
        for it in d["aspects"]:
            x = by.get(it["label"])
            ic = NATURE_ICON[x["nature"]] if x else "•"
            L.append(f"{ic} <b>{K.esc(it['label'])}</b>" + (f" · {window_text(x)}" if x else ""))
            L.append("   " + K.esc(it["meaning"]))
            if it["action"]:
                L.append("   ➜ " + K.esc(it["action"]))
    if d["phases"]:
        L += ["", "<b>По фазах</b>"] + ["• " + K.esc(x) for x in d["phases"]]
    if d["practice"]:
        L += ["", "<b>Практики</b>"] + ["✅ " + K.esc(x) for x in d["practice"]]
    return _split("\n".join(L))


# ───────────────────────────── графіки ─────────────────────────────
_ASP_W = {0: "кон.", 60: "секст.", 90: "кв.", 120: "трин", 180: "опоз."}


def _plain_label(ep):
    """Підпис без астро-символів (їх немає в шрифті matplotlib)."""
    return f"{PL_UA[ep['t']]} {_ASP_W[ep['ang']]} н.{PL_UA[ep['n']]}"


def chart_timeline(a):
    """PNG bytes: таймлайн аспектів (вікна + точні дати) і баланс підтримка/напруга."""
    if not a.get("ok") or not a["top"] or a["period"] == "day":
        return b""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
    except Exception as e:
        _log("matplotlib: " + str(e))
        return b""
    s, e = a["start"], a["end"]
    top = sorted(a["top"], key=lambda x: x["start"])
    col = {SOFT: "#43A047", HARD: "#E53935", NEUT: "#F9A825"}
    fig, (ax, ax2) = plt.subplots(2, 1, figsize=(11, 3.6 + 0.42 * len(top)), sharex=True,
                                  gridspec_kw={"height_ratios": [len(top) * 0.6 + 1, 2.2]}, facecolor="white")
    for i, x in enumerate(top):
        y = len(top) - 1 - i
        a0, a1 = max(x["start"], s), min(x["end"], e)
        for d, v in x["devs"].items():
            if a0 <= d <= a1:
                inten = 0.25 + 0.7 * max(0.0, 1.0 - v / x["orb"])
                ax.bar(mdates.date2num(d), 0.55, bottom=y - 0.275, width=1.0, align="edge",
                       color=col[x["nature"]], alpha=inten, linewidth=0)
        for d in x["exact"]:
            if s <= d <= e:
                ax.plot(mdates.date2num(d) + 0.5, y, marker="D", color="black", ms=6, zorder=5)
        if not x["exact"] and s <= x["peak"] <= e:
            ax.plot(mdates.date2num(x["peak"]) + 0.5, y, marker="o", mfc="white", mec="black", ms=6, zorder=5)
        ax.text(mdates.date2num(s) + 0.2, y + 0.38, _plain_label(x), fontsize=8, va="bottom", color="#222")
    ax.set_yticks([])
    ax.set_ylim(-0.6, len(top) + 0.2)
    ax.set_title(f"Астро: {PERIOD_NAME[a['period']]} {period_title(a['period'], s, e)} — аспекти до натальної карти  "
                 "(◆ точний · ○ пік без точного · яскравість = близькість до точного)", fontsize=10, loc="left")
    days = [mdates.date2num(d) + 0.5 for d in a["days"]]
    ax2.fill_between(days, a["soft"], color="#43A047", alpha=0.45, label="підтримка")
    ax2.fill_between(days, [-v for v in a["hard"]], color="#E53935", alpha=0.45, label="напруга")
    ax2.axhline(0, color="#555", lw=0.8)
    ax2.legend(loc="upper right", fontsize=8, ncol=2, frameon=False)
    ax2.set_ylabel("баланс", fontsize=8)
    for ev in a["events"]:
        if ev["kind"] in ("new_moon", "full_moon") and s <= ev["date"] <= e:
            ax2.text(mdates.date2num(ev["date"]) + 0.5, ax2.get_ylim()[0], "●" if ev["kind"] == "full_moon" else "○",
                     fontsize=8, ha="center", va="bottom", color="#666")
    if s <= a["today"] <= e:
        for axx in (ax, ax2):
            axx.axvline(mdates.date2num(a["today"]) + 0.5, color="#1565C0", lw=1.2, ls="--")
    ax2.xaxis_date()
    ax2.set_xlim(mdates.date2num(s), mdates.date2num(e) + 1)
    loc = mdates.MonthLocator() if a["period"] == "year" else mdates.DayLocator(interval=1 if a["period"] == "week" else 3)
    ax2.xaxis.set_major_locator(loc)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%b" if a["period"] == "year" else "%d.%m"))
    plt.setp(ax2.get_xticklabels(), fontsize=8)
    for axx in (ax, ax2):
        axx.grid(axis="x", alpha=0.25)
        for sp in ("top", "right"):
            axx.spines[sp].set_visible(False)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110)
    plt.close(fig)
    return buf.getvalue()


def chart_wheel(d):
    """PNG bytes: натал+транзити на дату d (12:00 UTC)."""
    try:
        import astro_chart
        fd, path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        when = datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc)
        r = astro_chart.generate_natal_chart(path, when=when)
        if not r or not os.path.exists(path):
            return b""
        with open(path, "rb") as f:
            data = f.read()
        os.remove(path)
        return data
    except Exception as e:
        _log("wheel: " + str(e))
        return b""


# ───────────────────────────── відправка ─────────────────────────────
def keyboard(a):
    period, off = a["period"], a.get("off", 0)

    def cb(p, o=0):
        return f"asr_{p}" + (f"_{o}" if o else "")
    row = [{"text": ("• " if p == period and off == 0 else "") + t, "callback_data": cb(p)}
           for p, t in (("day", "📅 День"), ("week", "🗒 7 днів"), ("month", "🗓 Місяць"), ("year", "📆 Рік"))]
    kb = [row,
          [{"text": "◀ Раніше", "callback_data": cb(period, off - 1)},
           {"text": "Далі ▶", "callback_data": cb(period, off + 1)}],
          [{"text": "🧠 Глибокий розбір", "callback_data": f"asr_deep_{period}_{off}"},
           {"text": "🗺 Карта на дату", "callback_data": "asr_map_" + _map_date(a).strftime("%Y%m%d")}]]
    if period == "day":
        kb.append([{"text": "🎯 Усі аспекти дня — обрати для AI", "callback_data": "asa_open_" + a["start"].strftime("%Y%m%d")}])
    ms = []
    seen = set()
    for x in a.get("top", []):
        d = (x.get("exact_in") or [x["peak"]])[0]
        if d in seen or not (a["start"] <= d <= a["end"]):
            continue
        seen.add(d)
        ms.append({"text": f"🗺 {PL_UA[x['t']]} {ASP_SYM[x['ang']]} {PL_UA[x['n']]} · {fmt(d)}",
                   "callback_data": "asr_map_" + d.strftime("%Y%m%d")})
        if len(ms) >= 3 or a["period"] == "day":
            break
    for b in ms:
        kb.append([b])
    return kb


def _map_date(a):
    if a["period"] == "day":
        return a["start"]
    for x in a.get("top", []):
        d = (x.get("exact_in") or [x["peak"]])[0]
        if a["start"] <= d <= a["end"]:
            return d
    return a["today"] if a["start"] <= a["today"] <= a["end"] else a["start"]


def _photo(png, caption):
    if not png:
        return False
    try:
        import garmin_weekly
        import quiet
        if quiet.blocked("msg"):
            return False
        return garmin_weekly._send_photo(png, caption)
    except Exception as e:
        _log("photo: " + str(e))
        return False


def make(period, today=None, off=0, with_ai=True, with_chart=True):
    a = analyze(period, today=today, off=off)
    ai = build_ai(a) if (with_ai and a.get("ok") and a["top"]) else {}
    png = b""
    if with_chart and a.get("ok"):
        png = chart_wheel(a["start"]) if period == "day" else chart_timeline(a)
    return {"a": a, "ai": ai, "msgs": render(a, ai), "png": png}


def send_report(period, off=0, sender=None):
    rep = make(period, off=off)
    a = rep["a"]
    if rep["png"]:
        _photo(rep["png"], head(a) + (f" · карта на {fmt(a['start'])}" if period == "day" else ""))
    send = sender or (lambda t, kb: K.send_card(t, kb, tag=TAG))
    kb = keyboard(a) if a.get("ok") else None
    ok = True
    for i, m in enumerate(rep["msgs"]):
        last = i == len(rep["msgs"]) - 1
        ok = send(m, kb if last else None) and ok
    return ok


def send_deep(period, off=0):
    a = analyze(period, off=off)
    if not a.get("ok"):
        return False
    d = build_deep(a)
    ok = True
    for m in render_deep(a, d):
        ok = K.send_card(m, None, tag=TAG) and ok
    return ok


def send_map(d):
    a = analyze("day", today=d)
    png = chart_wheel(d)
    if not png:
        return False
    cap = f"🗺 <b>Карта транзитів на {fmt_y(d)}</b>"
    for x in a.get("top", [])[:4] if a.get("ok") else []:
        cap += f"\n{NATURE_ICON[x['nature']]} {label(x)} (орб {x['dev_in']:.1f}°)"
    return _photo(png, cap)


# ───────────────────────────── авто: місяць 1–3, рік 1–3 січня ─────────────────────────────
def _local_now():
    tz = _local_tz()
    try:
        return datetime.now(tz).replace(tzinfo=None) if tz else datetime.utcnow() + timedelta(hours=1)
    except Exception:
        return datetime.utcnow() + timedelta(hours=1)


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


def due(now, st):
    if now.day <= 3 and now.month == 1 and 10 <= now.hour < 20 and st.get("year") != str(now.year):
        return "year", str(now.year)
    if now.day <= 3 and 10 <= now.hour < 20 and st.get("month") != now.strftime("%Y-%m"):
        return "month", now.strftime("%Y-%m")
    return None, "не час / вже надіслано"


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
        if dismissed.is_muted("astro") or dismissed.is_muted("astroreport"):
            _why("заглушено (dismissed: astro)")
            return False
    except Exception:
        pass
    ok = send_report(period)
    if not ok:
        _why(f"{period}: відправка не вдалась / відсіяна outbox")
        return False
    try:
        K.topic_mark("astro")
    except Exception:
        pass
    st[period] = key
    if period == "year":      # у січні не слати ще й окремий місячний звіт
        st["month"] = now.strftime("%Y-%m")
    st["sent_at"] = K.now().isoformat(timespec="seconds")
    _save(st)
    _log(f"✅ астро-звіт {period} {key}")
    return True


def handle(data):
    """asr_<p>[_<off>] | asr_deep_<p>_<off> | asr_map_<YYYYMMDD> -> {'ok','text'}."""
    if data == "asr_full":
        import astrofull
        ok = astrofull.send_full("full")
        return {"ok": bool(ok), "text": "Розбір надіслано" if ok else "Не вдалось надіслати розбір"}
    m = re.match(r"^asr_(day|week|month|year)(?:_(-?\d+))?$", data or "")
    if m:
        ok = send_report(m.group(1), off=int(m.group(2) or 0))
        return {"ok": bool(ok), "text": "Звіт надіслано" if ok else "Не вдалось надіслати звіт"}
    m = re.match(r"^asr_deep_(day|week|month|year)_(-?\d+)$", data or "")
    if m:
        ok = send_deep(m.group(1), off=int(m.group(2)))
        return {"ok": bool(ok), "text": "Розбір надіслано" if ok else "Не вдалось надіслати розбір"}
    m = re.match(r"^asr_map_(\d{8})$", data or "")
    if m:
        try:
            d = datetime.strptime(m.group(1), "%Y%m%d").date()
        except ValueError:
            return {"ok": False, "text": "Невірна дата"}
        ok = send_map(d)
        return {"ok": bool(ok), "text": "Карту надіслано" if ok else "Не вдалось намалювати карту"}
    return {"ok": False, "text": "Невідома дія"}


if __name__ == "__main__":
    import sys
    per = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in PERIODS else "month"
    rep = make(per, with_ai=False)
    for m in rep["msgs"]:
        print(re.sub(r"<[^>]+>", "", m), "\n---")
    if rep["png"]:
        open(f"/tmp/astroreport_{per}.png", "wb").write(rep["png"])
        print("chart:", f"/tmp/astroreport_{per}.png")
