"""
mailctx.py — що AI бачить про пошту Олега (лише заголовки, без тіл листів).

ЧОМУ ЦЕ ІСНУЄ (знайдено 16.12): context._get_recent_emails_context() робив
`monitor.get_emails()[:5]`, а get_emails() давно повертає dict
({"__email_block__": ...}) — зріз падав, і AI у КОЖНОМУ запиті бачив лише
«пошта: недоступна». Тобто AI взагалі не знав про листи Олега.

Тут — окремий легкий запит: лише IMAP-заголовки (From/Subject/Date), без
завантаження тіл і без запису в сховище. Кеш 8 хв; при збої — кеш 3 хв і
чесне «пошта недоступна», щоб AI не вигадував.

API:  block() -> str
"""
import email
import email.utils
import re
import time

TAG = "mailctx"
TTL_OK = 480
TTL_FAIL = 180
MAX_ITEMS = 8
SCAN = 15            # скільки непрочитаних заголовків дивимось (від нових)
STALE_DAYS = 2       # непрочитане старше — позначаємо «висить N дн.»

_CACHE = {"at": 0.0, "ok": False, "data": None, "err": ""}


def _log(m):
    print("[" + TAG + "] " + str(m), flush=True)


def _now_local():
    import ai_kit as K
    return K.now().replace(tzinfo=None)


def _to_local(date_hdr):
    """Date-заголовок -> naive локальний час Олега або None."""
    try:
        d = email.utils.parsedate_to_datetime(date_hdr)
        if d.tzinfo is None:
            return d
        import ai_kit as K
        from datetime import timezone
        u = d.astimezone(timezone.utc)
        return (u + K.local_offset(u)).replace(tzinfo=None)
    except Exception:
        return None


def _fetch():
    """-> {'unread': N, 'items': [{'sender','subject','dt','starred'}], 'checked': dt}.
    Кидає виняток при збої IMAP."""
    import monitor as M
    mail = M._imap_connect()
    try:
        mail.select("INBOX", readonly=True)
        _, un = mail.uid("search", None, 'X-GM-RAW "category:primary is:unread"')
        uids = [u.decode() for u in (un[0] or b"").split()]
        try:
            _, st = mail.uid("search", None, "FLAGGED")
            starred = set(u.decode() for u in (st[0] or b"").split())
        except Exception:
            starred = set()
        uids = sorted(set(uids) | (starred & set(uids)), key=int, reverse=True)
        items = []
        for uid in uids[:SCAN]:
            _, hd = mail.uid("fetch", uid.encode(), "(BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE)])")
            if not hd or not hd[0] or not isinstance(hd[0], tuple):
                continue
            h = email.message_from_bytes(hd[0][1])
            sender = M._imap_decode_header(h.get("From", ""))
            subject = M._imap_decode_header(h.get("Subject", "(без теми)"))
            try:
                if M._classify_email(sender, subject) in ("spam", "promo") and uid not in starred:
                    continue
            except Exception:
                pass
            items.append({"sender": sender, "subject": subject,
                          "dt": _to_local(h.get("Date", "")), "starred": uid in starred})
        return {"unread": len(uids), "items": items, "checked": _now_local()}
    finally:
        try:
            mail.logout()
        except Exception:
            pass


def _name(sender):
    s = re.sub(r"<[^>]*>", "", sender or "").strip().strip('"').strip()
    if not s:
        m = re.search(r"[\w.+%-]+@[\w.-]+", sender or "")
        s = m.group(0) if m else "?"
    return s[:32]


def render(data, now=None):
    """Чистий форматер (тестується без мережі)."""
    now = now or _now_local()
    chk = data.get("checked") or now
    items = data.get("items") or []
    head = ("Пошту перевірено сьогодні о " + chk.strftime("%H:%M") if chk.date() == now.date()
            else "Пошту перевірено " + chk.strftime("%d.%m %H:%M"))
    if not items:
        return head + ": важливих непрочитаних у Primary немає (розсилки/промо не рахуються)."
    lines = [head + ". Непрочитаних у Primary (без розсилок): " + str(len(items))
             + (" (показано найновіші " + str(MAX_ITEMS) + ")" if len(items) > MAX_ITEMS else "")
             + ". Це лише заголовки — вмісту листів AI не бачить:"]
    for it in items[:MAX_ITEMS]:
        dt = it.get("dt")
        when = dt.strftime("%d.%m %H:%M") if dt else "дата невідома"
        age = ""
        if dt:
            days = (now.date() - dt.date()).days
            if days >= STALE_DAYS:
                age = " — висить непрочитаним " + str(days) + " дн."
        lines.append("· " + when + " | " + _name(it.get("sender")) + " | "
                     + " ".join(str(it.get("subject", "")).split())[:80]
                     + (" ⭐" if it.get("starred") else "") + age)
    return "\n".join(lines)


def block():
    now = time.time()
    ttl = TTL_OK if _CACHE["ok"] else TTL_FAIL
    if now - _CACHE["at"] >= ttl:
        try:
            _CACHE.update({"data": _fetch(), "ok": True, "err": "", "at": now})
        except Exception as e:
            _log("fetch error: " + str(e)[:120])
            _CACHE.update({"ok": False, "err": str(e)[:80], "at": now})
    if _CACHE["ok"] and _CACHE["data"]:
        return render(_CACHE["data"])
    return ("Пошта: не вдалося підключитися до Gmail (" + (_CACHE["err"] or "помилка") + "). "
            "Про листи нічого не стверджуй — даних немає.")
