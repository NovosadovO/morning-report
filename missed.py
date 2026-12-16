"""
missed.py — «що ти міг пропустити», АВТОМАТИЧНО в розмові з AI (без команд).

Коли Олег пише боту звичайний текст, під відповіддю AI детерміновано (БЕЗ AI,
тільки реальні дані) дописується 1–2 рядки «👀 До речі, ти міг пропустити…»:
  • лист у Primary, що висить непрочитаним ≥2 днів, або ⭐ непрочитаний;
  • лист без відповіді (openloop, ≤7 днів, не закритий кнопкою);
  • подія календаря, що почнеться протягом 90 хв.
Нічого не шлеться саме: тільки коли Олег сам пише. Анти-спам: кожен пункт —
не частіше разу на 24 год і не більше 3 разів загалом; взагалі дописка не
частіше разу на 3 год (крім явного запиту «що я пропустив»).

API: footer(user_text) -> str ("" якщо нічого);  items() -> list;  is_ask(text)
"""
import hashlib
import re
import time

import ai_kit as K

TAG = "missed"
STATE = "missed_shown.json"
MAX_SHOW = 2
REPEAT_H = 24
MAX_TIMES = 3
GAP_H = 3
SOON_MIN = 90

_ASK = re.compile(r"(що\s+(я\s+)?(ти\s+)?(пропустив|пропуст|прогавив)|що\s+нового|"
                  r"що\s+(там\s+)?важлив|чи\s+я\s+щось\s+(пропустив|забув)|що\s+я\s+забув)", re.I)
_ACK = re.compile(r"^\W*(ок|окей|ok|дякую|дяк|спс|добре|ага|угу|так|ні|привіт|👍|\+)\W*$", re.I)


def _log(m):
    print("[" + TAG + "] " + str(m), flush=True)


def is_ask(text):
    return bool(_ASK.search(text or ""))


def _id(*parts):
    return hashlib.md5("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]


def _mail_items():
    out = []
    import mailctx
    mailctx.block()                       # оновить кеш, якщо протух
    d = mailctx._CACHE.get("data") if mailctx._CACHE.get("ok") else None
    if not d:
        return out
    now = mailctx._now_local()
    for it in d.get("items") or []:
        dt = it.get("dt")
        days = (now.date() - dt.date()).days if dt else 0
        if not (it.get("starred") or days >= mailctx.STALE_DAYS):
            continue
        subj = " ".join(str(it.get("subject", "")).split())[:70]
        who = mailctx._name(it.get("sender"))
        age = (" — " + str(days) + " дн. непрочитаний") if days >= 1 else ""
        out.append({"id": "m" + _id(who, subj), "pri": 1 if it.get("starred") else 2,
                    "text": "📧 " + K.esc(who) + ": «" + K.esc(subj) + "»" + (" ⭐" if it.get("starred") else "") + age})
    return out


def _loop_items():
    out = []
    import openloop
    from datetime import timedelta
    data = K.load(openloop.FILE, default={}) or {}
    now = K.now().replace(tzinfo=None)
    for rk, r in data.items():
        if r.get("src") != "email":
            continue
        ts = openloop._dt(r.get("ts"))
        if not ts or now - ts > timedelta(days=7):
            continue
        if openloop._closed("email", str(r.get("key") or ""), str(r.get("title") or "")):
            continue
        title = " ".join(str(r.get("title", "")).split())[:70]
        out.append({"id": "l" + _id(rk), "pri": 2,
                    "text": "↩️ Лист без відповіді: «" + K.esc(title) + "»"
                            + ((" (" + K.esc(str(r.get("who"))[:30]) + ")") if r.get("who") else "")})
    return out


def _soon_items():
    out = []
    import calendar_watch as CW
    from datetime import timedelta
    evs = CW._raw_events(hours_ahead=3, hours_back=0)
    if not evs:
        return out
    n = K.now().replace(tzinfo=None)
    for e in evs:
        if e.get("routine") or e.get("shift") or e.get("allday"):
            continue
        mins = int((e["start"] - n).total_seconds() // 60)
        if 0 <= mins <= SOON_MIN:
            out.append({"id": "c" + _id(e["title"], e["start"].isoformat()), "pri": 0, "once": True,
                        "text": "📅 Скоро (" + e["start"].strftime("%H:%M") + ", через " + str(mins)
                                + " хв): " + K.esc(str(e["title"])[:70])})
    return out


def items():
    out = []
    for fn in (_soon_items, _mail_items, _loop_items):
        try:
            out.extend(fn())
        except Exception as e:
            _log(fn.__name__ + " error: " + str(e)[:100])
    out.sort(key=lambda x: x["pri"])
    return out


def footer(user_text, now_ts=None):
    """Рядки для дописування під відповідь. Стан — durable (переживає деплой)."""
    try:
        t = (user_text or "").strip()
        asked = is_ask(t)
        if not asked and (len(t) < 4 or _ACK.match(t)):
            return ""
        now_ts = now_ts or time.time()
        import durable
        st = durable.load(STATE) or {}
        shown = st.get("shown") or {}
        if not asked and now_ts - float(st.get("last", 0) or 0) < GAP_H * 3600:
            return ""
        its = items()
        pick = []
        for it in its:
            rec = shown.get(it["id"]) or {}
            if not asked:
                if rec.get("n", 0) >= (1 if it.get("once") else MAX_TIMES):
                    continue
                if now_ts - float(rec.get("at", 0) or 0) < REPEAT_H * 3600:
                    continue
            pick.append(it)
            if len(pick) >= (6 if asked else MAX_SHOW):
                break
        if not pick:
            if asked:
                return ("\n\n👀 Перевірив пошту, календар і незакриті справи: нічого "
                        "термінового, що ти б пропустив, не бачу.")
            return ""
        if not asked:
            for it in pick:
                rec = shown.get(it["id"]) or {}
                shown[it["id"]] = {"n": rec.get("n", 0) + 1, "at": now_ts}
            # чистимо старе
            shown = {k: v for k, v in shown.items() if now_ts - float(v.get("at", 0) or 0) < 14 * 86400}
            durable.save(STATE, {"shown": shown, "last": now_ts})
        head = "👀 <b>Ти міг пропустити</b>" if asked else "👀 <b>До речі</b>"
        return "\n\n" + head + "\n" + "\n".join(it["text"] for it in pick)
    except Exception as e:
        _log("footer error: " + str(e)[:120])
        return ""
