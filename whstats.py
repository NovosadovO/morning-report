"""Лічильники вебхука Telegram + дамп стеків потоків (діагностика зависання).

Навіщо: бот кілька годин «мовчить» на команди й кнопки, хоча сам пише.
Логів Railway я не бачу, тому процес сам рахує: скільки апдейтів прийшло,
скільки оброблено, які зараз «висять» і де саме стоять потоки.
Дивитись: GET /threads на публічному URL, а також файл data/webhook_stuck.json.
"""
import sys
import threading
import time
import traceback

_LOCK = threading.Lock()
_S = {"recv_n": 0, "recv_ts": 0.0, "done_n": 0, "done_ts": 0.0,
      "err_n": 0, "last_err": "", "inflight": {}, "started": time.time()}


def note_recv():
    with _LOCK:
        _S["recv_n"] += 1
        _S["recv_ts"] = time.time()


def begin(uid, kind):
    with _LOCK:
        _S["inflight"][str(uid)] = (time.time(), kind)


def end(uid, err=None):
    with _LOCK:
        _S["inflight"].pop(str(uid), None)
        _S["done_n"] += 1
        _S["done_ts"] = time.time()
        if err:
            _S["err_n"] += 1
            _S["last_err"] = str(err)[:300]


def oldest_inflight_age():
    with _LOCK:
        if not _S["inflight"]:
            return 0.0
        return time.time() - min(v[0] for v in _S["inflight"].values())


def snapshot():
    now = time.time()
    with _LOCK:
        infl = {k: {"age_s": round(now - v[0]), "kind": v[1]}
                for k, v in _S["inflight"].items()}
        out = {k: v for k, v in _S.items() if k != "inflight"}
    out["inflight"] = infl
    out["uptime_s"] = round(now - out.pop("started"))
    for k in ("recv_ts", "done_ts"):
        out[k + "_ago_s"] = round(now - out[k]) if out[k] else None
        out.pop(k)
    out["threads"] = threading.active_count()
    return out


def dump_threads(max_chars=12000):
    names = {t.ident: t.name for t in threading.enumerate()}
    parts = []
    for ident, frame in sys._current_frames().items():
        stack = "".join(traceback.format_stack(frame)[-6:])
        parts.append("--- " + str(names.get(ident, ident)) + "\n" + stack)
    txt = "\n".join(parts)
    return txt[:max_chars]
