"""evstate — ЄДИНИЙ статус події для всіх, хто про неї питає чи нагадує.

Проблема (25.12): про одну «Пробіжку 10 км» питали п'ять різних модулів
(calendar_watch t2h/t30/after, assistant, monitor.check_event_done, proactive_actions),
і кожен не знав, що Garmin уже записав біг, а Олег уже відповів.
Тут — одна спільна пам'ять: що з цією подією сталось і хто вже питав.

Ключ: «назва без прикрас | дата події (місцева)».
Статуси: done | missed | moved | cancelled — подія ЗАКРИТА (не нагадувати, не питати);
         remembered — «пам'ятаю» (пре-нагадування тихішають);
         asked — підсумкове питання вже задано (друге не ставимо).
"""
import re
from datetime import datetime, timedelta

import ai_kit as K

TAG = "evstate"
FILE = "event_status.json"
RESOLVED = ("done", "missed", "moved", "cancelled")
KEEP_DAYS = 10

_RUN_RE = re.compile(r"(?<![\w])(біг|бігу|пробіж\w*|run|running|jog\w*)(?![\w])", re.I)


def norm(title) -> str:
    """Назва без емодзі/відміток/розділових — «🏃 Пробіжка 10 км ✅» == «пробіжка 10 км»."""
    t = re.sub(r"<[^>]+>", "", str(title or ""))
    t = re.sub(r"[^\w\u0400-\u04ff]+", " ", t, flags=re.UNICODE)
    return " ".join(t.split()).lower()


def _day(date=None) -> str:
    if date is None:
        return K.today_str()
    if isinstance(date, datetime):
        return date.strftime("%Y-%m-%d")
    return str(date)[:10]


def _key(title, date=None) -> str:
    return f"{norm(title)}|{_day(date)}"


def _load() -> dict:
    return K.load(FILE, default={}) or {}


def get(title, date=None) -> dict:
    return _load().get(_key(title, date)) or {}


def status(title, date=None) -> str:
    return str(get(title, date).get("status") or "")


def resolved(title, date=None) -> bool:
    return status(title, date) in RESOLVED


def mark(title, st: str, source: str = "", date=None) -> None:
    """Записати статус. Закритий статус (done/missed/…) не затираємо слабшим."""
    if not norm(title) or not st:
        return
    cur = get(title, date)
    if cur.get("status") in RESOLVED and st not in RESOLVED:
        rec = dict(cur)
    else:
        rec = dict(cur)
        rec["status"] = st
    rec["src"] = source or rec.get("src", "")
    rec["ts"] = K.now().isoformat()
    if st == "asked":
        rec["asked"] = True
    K.update_key(FILE, _key(title, date), rec)


def mark_asked(title, source: str = "", date=None) -> None:
    cur = get(title, date)
    rec = dict(cur)
    rec["asked"] = True
    rec["asked_by"] = source
    rec["asked_ts"] = K.now().isoformat()
    K.update_key(FILE, _key(title, date), rec)


def was_asked(title, date=None) -> bool:
    return bool(get(title, date).get("asked"))


def remembered_recently(title, date=None, hours: float = 3.0) -> bool:
    """Олег тиснув «Пам'ятаю» за останні `hours` годин — пре-нагадування зайві."""
    r = get(title, date)
    if r.get("status") != "remembered":
        return False
    try:
        ts = datetime.fromisoformat(str(r.get("ts")))
        return (K.now().replace(tzinfo=None) - ts.replace(tzinfo=None)) <= timedelta(hours=hours)
    except Exception:
        return False


def is_run_event(title) -> bool:
    return bool(_RUN_RE.search(str(title or "")))


def garmin_run_for(start, end=None):
    """Garmin вже записав біг у межах події? start/end — місцеві naive datetime.
    Вікно: від старту −90 хв до кінця +3 год. Повертає запис пробіжки або None.
    Дані — ЛИШЕ з Garmin (running.get_runs бере тільки source=garmin)."""
    try:
        import running
        runs = running.get_runs(days=3)
    except Exception as e:
        K.log(TAG, f"running недоступний: {e}")
        return None
    try:
        s = start.replace(tzinfo=None)
        e = (end or start + timedelta(hours=1)).replace(tzinfo=None)
    except Exception:
        return None
    lo, hi = s - timedelta(minutes=90), e + timedelta(hours=3)
    for r in runs:
        d = r.get("date")
        if d and lo <= d.replace(tzinfo=None) <= hi:
            return r
    return None


def auto_done_by_garmin(title, start, end=None) -> bool:
    """Для бігових подій: якщо Garmin уже записав біг — позначаємо done і повертаємо True."""
    if not is_run_event(title):
        return False
    if resolved(title, start):
        return True
    r = garmin_run_for(start, end)
    if not r:
        return False
    mark(title, "done", "garmin", start)
    K.log(TAG, f"✅ «{title}» — Garmin уже записав біг, не питаю")
    return True


def gc():
    try:
        data = _load()
        cut = (K.now() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
        for k in list(data):
            if k.rsplit("|", 1)[-1] < cut:
                K.remove_key(FILE, k)
    except Exception:
        pass
