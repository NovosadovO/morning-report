#!/usr/bin/env python3
"""
recall.py — ПОВНА ПАМ'ЯТЬ: бот пам'ятає ВСЕ, що Олег писав і натискав.

Пише в один журнал `oleh_log.json` (гілка data, переживає редеплой):
  - кожне повідомлення Олега (звичайне І командне);
  - кожне натискання кнопки (callback) з людською назвою;
  - його відповіді на питання бота.

Віддає `block()` — стисла витяжка для будь-якого AI-промпту:
свіже дослівно + старе згруповане. Підключено в `ai_brain.memory_block()`,
тому потрапляє в КОЖЕН не-JSON промпт автоматично.
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ai_kit as K

TAG = "recall"
LOG_FILE = "oleh_log.json"

KEEP = 2400          # скільки записів тримаємо (усе життя переписки в межах розумного)
VERBATIM = 40        # скільки останніх — дослівно в промпт
OLDER_DAYS = 60      # глибина зведеної частини
MAX_CHARS = 4500     # ліміт блоку в промпті


def _log(m):
    K.log(TAG, m)


def _now_iso():
    return K.now().replace(tzinfo=None).isoformat(timespec="seconds")


def _clean(s, n=400) -> str:
    s = " ".join(str(s or "").split())
    return s[:n]


def load() -> list:
    data = K.load(LOG_FILE, default={"items": []}) or {}
    if isinstance(data, list):
        return data
    items = data.get("items")
    return items if isinstance(items, list) else []


def _put(rec: dict):
    items = load()
    items.append(rec)
    K.save(LOG_FILE, {"items": items[-KEEP:]})


def log_message(text: str, kind: str = "msg"):
    """Кожне повідомлення Олега — і команда, і звичайний текст."""
    t = _clean(text, 700)
    if not t:
        return
    _put({"t": "msg", "kind": kind, "text": t, "ts": _now_iso()})
    _log("повідомлення збережено: " + t[:60])


def log_button(data: str, label: str = "", ctx: str = "", asked: str = ""):
    """Кожне натискання кнопки — це теж його відповідь.

    ctx   — текст повідомлення, під яким була кнопка (ПИТАННЯ). Без нього запис
            «✅ Зробив» нічого не каже AI: на що саме була відповідь.
    asked — коли це питання надіслали (ISO, місцевий час)."""
    d = _clean(data, 120)
    if not d:
        return
    rec = {"t": "btn", "data": d, "label": _clean(label, 160), "ts": _now_iso()}
    c = _question_of(ctx)
    if c:
        rec["ctx"] = c
    if asked:
        rec["asked"] = str(asked)[:19]
    _put(rec)
    _log("кнопка збережена: " + d[:50])


def log_answer(question: str, answer: str, topic: str = ""):
    """Пряма відповідь на питання бота."""
    a = _clean(answer, 700)
    if not a:
        return
    _put({"t": "ans", "q": _clean(question, 200), "text": a,
          "topic": _clean(topic, 60), "ts": _now_iso()})
    # дублюємо в старий канал пам'яті, щоб нічого не втратити
    try:
        import ai_brain
        ai_brain.remember_answer(question or "питання бота", a,
                                 topic=topic or "чат", source=TAG)
    except Exception as e:
        _log("ai_brain: " + str(e))


def _question_of(text: str, n: int = 170) -> str:
    """Суть питання з тексту картки: без ліній-розділювачів, 1-2 перші рядки."""
    rows = []
    for ln in str(text or "").splitlines():
        ln = ln.strip()
        if not ln or set(ln) <= set("━─—-=_ •"):
            continue
        rows.append(ln)
        if len(rows) >= 3:
            break
    return _clean(" · ".join(rows), n)


def _dt(rec):
    try:
        return datetime.fromisoformat(str(rec.get("ts")))
    except Exception:
        return None


def _line(rec) -> str:
    d = _dt(rec)
    when = d.strftime("%d.%m %H:%M") if d else "?"
    t = rec.get("t")
    if t == "btn":
        c = rec.get("ctx")
        if c:
            return when + " на «" + c + "» він натиснув: " + (rec.get("label") or rec.get("data", ""))
        return when + " [кнопка] " + (rec.get("label") or rec.get("data", ""))
    if t == "ans":
        q = rec.get("q") or ""
        head = ("на «" + q[:60] + "»: ") if q else ""
        return when + " " + head + rec.get("text", "")
    return when + " " + rec.get("text", "")


def _now_line() -> str:
    try:
        import nowctx
        return nowctx.stamp()
    except Exception:
        return K.now().strftime("%d.%m.%Y %H:%M")


def today_answers(max_items: int = 18, max_chars: int = 1100, items=None) -> list:
    """Усе, на що Олег ВЖЕ відповів/що натиснув СЬОГОДНІ (місцевий день), з часом.
    Те саме питання двічі не показуємо — лишається остання відповідь."""
    items = load() if items is None else items
    today = K.now().replace(tzinfo=None).strftime("%Y-%m-%d")
    seen, rows = set(), []
    for r in reversed(items):
        d = _dt(r)
        if not d or d.strftime("%Y-%m-%d") != today:
            continue
        t = r.get("t")
        if t == "msg" and r.get("kind") == "cmd":
            continue                      # команди — не відповіді на питання
        if t == "btn":
            if str(r.get("data", "")).startswith(("noop", "menu")):
                continue
            ident = (r.get("ctx") or r.get("data", ""))[:60] + "|" + str(r.get("label"))
            q = r.get("ctx")
            line = d.strftime("%H:%M") + (" на «" + q + "» → " if q else " кнопка ") \
                + (r.get("label") or r.get("data", ""))
        else:
            ident = str(r.get("text"))[:60]
            line = d.strftime("%H:%M") + " сказав: " + _clean(r.get("text"), 160)
        if ident in seen:
            continue
        seen.add(ident)
        rows.append(line)
        if len(rows) >= max_items:
            break
    rows.reverse()
    out, used = [], 0
    for ln in reversed(rows):             # при нестачі місця губимо найстаріше
        if used + len(ln) + 3 > max_chars:
            break
        out.append(ln)
        used += len(ln) + 3
    out.reverse()
    return out


def answered_block(max_chars: int = 1300) -> str:
    """Короткий блок для ВСІХ промптів: що зараз і на що Олег уже відповів сьогодні."""
    try:
        rows = today_answers(max_chars=max_chars - 350)
    except Exception:
        rows = []
    head = "ЗАРАЗ (місцевий час): " + _now_line() + ". Усе, що було ДО цього моменту, — минуле: " \
           "події, які вже почались чи закінчились, не «наближаються»; не питай і не нагадуй про те, " \
           "що Олег уже зробив чи на що відповів."
    if not rows:
        return head + " Сьогодні він ще ні на що не відповідав кнопками чи текстом."
    return head + "\nОЛЕГ СЬОГОДНІ ВЖЕ ВІДПОВІВ (час → що → як; не питай цього знову):\n" \
        + "\n".join("• " + x for x in rows)


def block(max_chars: int = MAX_CHARS) -> str:
    """Витяжка для промпту. '' якщо журнал порожній."""
    items = load()
    if not items:
        return ""
    fresh = items[-VERBATIM:]
    older = items[:-VERBATIM]

    head = "ВСЕ, ЩО ОЛЕГ ПИСАВ І НАТИСКАВ (дослівно, найновіше внизу):"
    parts = [head]
    fl = ["• " + _line(r) for r in fresh]
    # Бюджет: «свіже» має лишатись цілим, а обрізатись має СТАРЕ. Раніше весь блок
    # різався з початку ([:max_chars]) — і найновіші повідомлення випадали першими.
    budget = max(400, int(max_chars * 0.75))
    while len(fl) > 3 and sum(len(x) + 1 for x in fl) > budget:
        fl.pop(0)
    if len(fl) < len(fresh):
        parts.append("(показано останні " + str(len(fl)) + " із " + str(len(fresh)) + ")")
    parts.extend(fl)

    older_line = ""
    if older:
        cut = K.now().replace(tzinfo=None) - timedelta(days=OLDER_DAYS)
        texts = []
        for r in reversed(older):
            d = _dt(r)
            if d and d < cut:
                break
            if r.get("t") in ("msg", "ans"):
                texts.append(_clean(r.get("text"), 90))
            if len(texts) >= 60:
                break
        if texts:
            older_line = "РАНІШЕ ВІН ТАКОЖ КАЗАВ: " + " | ".join(reversed(texts))

    tail = []
    try:
        import dismissed as _D
        muted = [v.get("title") or v.get("key") for v in _D._load().values()
                 if str(v.get("kind")) == "mailreply" and str(v.get("key", "")).count("@") == 1]
        muted = sorted({str(m) for m in muted if m})[:15]
        if muted:
            tail.append("ВІН ВІДМОВИВСЯ ВІД НАГАДУВАНЬ ПРО ЛИСТИ ВІД: " + ", ".join(muted))
    except Exception:
        pass
    tail.append("Спирайся на це: посилайся на його слова, не питай те, "
                "на що він уже відповів, не пропонуй те, що він уже відкинув.")

    pre = "\n\n━━━ ПОВНА ПАМ'ЯТЬ ПЕРЕПИСКИ ━━━\n"
    fixed = len(pre) + sum(len(x) + 1 for x in parts) + sum(len(x) + 1 for x in tail)
    room = max_chars - fixed
    if older_line and room > 120:
        # стискається лише зведене СТАРЕ; свіже й висновок лишаються цілими
        parts.append(older_line if len(older_line) <= room else older_line[:room - 1] + "…")
    return pre + "\n".join(parts + tail)


def report(limit: int = 30) -> str:
    """/пам'ять — що саме бот пам'ятає."""
    items = load()
    if not items:
        return "🧠 <b>Пам'ять</b>\n\nЖурнал порожній — ще нічого не записано."
    msgs = sum(1 for r in items if r.get("t") == "msg")
    btns = sum(1 for r in items if r.get("t") == "btn")
    ans = sum(1 for r in items if r.get("t") == "ans")
    first = _dt(items[0])
    lines = ["🧠 <b>Що я пам'ятаю</b>", ""]
    lines.append("Записів: " + str(len(items)) + " (повідомлень " + str(msgs)
                 + ", кнопок " + str(btns) + ", відповідей " + str(ans) + ")")
    if first:
        lines.append("Найстаріший запис: " + first.strftime("%d.%m.%Y"))
    lines.append("")
    lines.append("<b>Останнє:</b>")
    for r in items[-limit:]:
        lines.append("• " + K.esc(_clean(_line(r), 130)))
    return "\n".join(lines)


if __name__ == "__main__":
    print(report())
