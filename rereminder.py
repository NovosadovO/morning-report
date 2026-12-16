"""rereminder.py — повторне нагадування, якщо Олег не відповів на нагадування.

Запит 16.12: «якщо я не відповів на нагадування протягом певного часу —
хай бот нагадає повторно, що я пропустив відмітити».

Як працює:
  track(kind, key, text, keyboard)  — викликається при відправці питання
  close(kind, key)                  — викликається, коли Олег натиснув кнопку
  tick()                            — кожну хвилину з monitor_loop

Обмеження (щоб не було спаму):
  • перше повторення — через FIRST_MIN (90 хв) без відповіді;
  • друге — ще через NEXT_MIN (180 хв); більше MAX_REPEATS (2) разів — ніколи;
  • тільки між DAY_FROM (07:00) і DAY_UNTIL (22:30) за місцевим часом;
  • не частіше ніж раз на GAP_MIN (10 хв) на всі нагадування разом;
  • у режимі тиші (/тиша) — мовчить;
  • питання старше 24 год забувається.
Звички мають власний, аналогічний механізм (habits.check_persistent_reminders).
"""
import ai_kit as K
import durable

TAG = "rereminder"
FILE = "rereminder_state.json"

FIRST_MIN = 90
NEXT_MIN = 180
MAX_REPEATS = 2
GAP_MIN = 10
DAY_FROM = 7 * 60
DAY_UNTIL = 22 * 60 + 30
MAX_AGE_H = 24

_CACHE = {"data": None}


def _load():
    if _CACHE["data"] is None:
        d = durable.load(FILE)
        _CACHE["data"] = d if isinstance(d, dict) else {}
        _CACHE["data"].setdefault("items", {})
    return _CACHE["data"]


def _save(d):
    _CACHE["data"] = d
    try:
        durable.save(FILE, d)
    except Exception as e:
        K.log(TAG, f"save error: {e}")


def _ts():
    return int(K.now().timestamp())


def track(kind, key, text, keyboard):
    """Запам'ятати питання, на яке чекаємо відповідь."""
    try:
        if not key or not text:
            return
        d = _load()
        now = _ts()
        d["items"][f"{kind}:{key}"] = {
            "text": text, "kb": keyboard, "t0": now, "last": now, "n": 0,
        }
        _save(d)
    except Exception as e:
        K.log(TAG, f"track error: {e}")


def close(kind, key):
    """Олег відповів — більше не нагадувати."""
    try:
        d = _load()
        if d["items"].pop(f"{kind}:{key}", None) is not None:
            _save(d)
    except Exception as e:
        K.log(TAG, f"close error: {e}")


def _due(it, now):
    wait = FIRST_MIN if it.get("n", 0) == 0 else NEXT_MIN
    return now - it.get("last", 0) >= wait * 60


def tick():
    """Надсилає НЕ БІЛЬШЕ одного повторного нагадування за виклик."""
    try:
        d = _load()
        items = d["items"]
        if not items:
            return False
        loc = K.now()
        now = int(loc.timestamp())

        # прибрати застарілі й вичерпані
        gone = [k for k, it in items.items()
                if now - it.get("t0", now) > MAX_AGE_H * 3600
                or it.get("n", 0) >= MAX_REPEATS]
        for k in gone:
            items.pop(k, None)
        if gone:
            _save(d)

        cur = loc.hour * 60 + loc.minute
        if not (DAY_FROM <= cur <= DAY_UNTIL):
            return False
        if now - d.get("last_any", 0) < GAP_MIN * 60:
            return False
        try:
            import quiet
            if quiet.blocked("msg"):
                return False
        except Exception:
            pass

        due = [(it.get("last", 0), k) for k, it in items.items() if _due(it, now)]
        if not due:
            return False
        due.sort()
        k = due[0][1]
        it = items[k]
        n = it.get("n", 0) + 1
        head = "⏰ <b>Ти пропустив відмітити:</b>"
        if n >= MAX_REPEATS:
            head += " <i>(останнє нагадування)</i>"
        ok = K.send_card(f"{head}\n\n{it['text']}", it.get("kb"), tag="rereminder")
        if ok is False:
            return False
        it["n"] = n
        it["last"] = now
        d["last_any"] = now
        if n >= MAX_REPEATS:
            items.pop(k, None)
        _save(d)
        K.log(TAG, f"повтор #{n}: {k}")
        return True
    except Exception as e:
        K.log(TAG, f"tick error: {e}")
        return False
