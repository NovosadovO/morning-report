"""
aigate.py — ЄДИНІ ВОРОТА ПРАВДИ для ВСІХ AI-відповідей (запит Олега 17.12).

Проблема: ~70 місць у коді викликають Gemini, і частина з них (прямі urllib-виклики)
йшла повз truth.verify — тому бот міг сказати «завтра автосервіс», коли той був
сьогодні. Латати кожне місце окремо — означає колись пропустити.

Рішення: один перехоплювач на найнижчому рівні — urllib.request.urlopen.
Будь-який запит до generativelanguage.googleapis.com :generateContent проходить:

  ДО ЗАПИТУ (AI «спершу перевіряє»):
    • у промпт додається блок ПЕРЕВІРЕНИХ ФАКТІВ про дні (що завтра, що вже минуло
      сьогодні, чи є зміна) з реального календаря + правило «звір кожне твердження
      про події/дати/зміну з блоком; немає в даних — не пиши»;
  ПІСЛЯ ВІДПОВІДІ (перед тим як текст дійде до будь-якого модуля / Telegram):
    • truth.verify — числа, дати, дні тижня, свіжість, посилання, зміна;
    • tomorrow.strip_lies — речення про сьогодні/вчора/завтра/післязавтра, що
      суперечать календарю, видаляються (краще коротше, ніж неправда).

Не чіпає: запити з аудіо/зображеннями (транскрипція), відповіді-JSON (парсери),
повторні виклики самої перевірки (захист від рекурсії). Збій воріт НІКОЛИ не
ламає відповідь — віддається оригінал. Лічильники — truth_stats.json (тег gate).
"""

import io
import json
import re
import threading
import urllib.request

TAG = "aigate"
MARK = "⁣FACTGATE⁣"
_tls = threading.local()
_installed = False
_orig_urlopen = None

RULE = (
    "\n\n[ПЕРЕВІРКА ПРАВДИ — обов'язково] Перед тим як писати, звір кожне твердження про "
    "події, час, дати, дні тижня і зміну (рання/нічна) з даними вище. Якщо чогось немає в "
    "даних — не пиши цього і не здогадуйся. Подія, що вже минула сьогодні, — це минуле, "
    "не «завтра». Про зміну на певний день пиши лише якщо вона є в даних; профіль "
    "користувача — не розклад. Краще коротше, ніж неправда.\n"
)


class _Resp(io.BytesIO):
    """Мінімальна заміна http-відповіді (read/with/status/headers)."""
    status = 200
    code = 200

    def __init__(self, data, orig=None):
        super().__init__(data)
        self.headers = getattr(orig, "headers", {}) or {}
        self.url = getattr(orig, "url", "")
        self.status = getattr(orig, "status", 200)
        self.code = self.status

    def getcode(self):
        return self.status

    def info(self):
        return self.headers

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _log(msg):
    print(f"[{TAG}] {msg}", flush=True)


def _is_gemini(req):
    try:
        url = req.full_url if hasattr(req, "full_url") else str(req)
        return ("generativelanguage.googleapis.com" in url
                and ":generateContent" in url
                and getattr(req, "data", None))
    except Exception:
        return False


def _prompt_of(body):
    parts = []
    for c in body.get("contents") or []:
        for p in c.get("parts") or []:
            if isinstance(p, dict) and p.get("text"):
                parts.append(p["text"])
    return "\n".join(parts)


def _has_media(body):
    for c in body.get("contents") or []:
        for p in c.get("parts") or []:
            if isinstance(p, dict) and any(k in p for k in
                                           ("inline_data", "inlineData", "file_data", "fileData")):
                return True
    return False


def _wants_json(body, prompt):
    gc = body.get("generationConfig") or {}
    if "json" in str(gc.get("responseMimeType", "")).lower() or gc.get("responseSchema"):
        return True
    try:
        import ai_brain
        return bool(ai_brain.is_json_prompt(prompt))
    except Exception:
        return False


def _looks_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?", "", t).strip()
    return t[:1] in ("{", "[")


def prepare(body_bytes):
    """Додає ПЕРЕВІРЕНІ ФАКТИ + правило правди у не-JSON текстовий промпт.
    Повертає нові байти (або ті самі)."""
    try:
        body = json.loads(body_bytes.decode())
        prompt = _prompt_of(body)
        if not prompt or MARK in prompt or _has_media(body) or _wants_json(body, prompt):
            return body_bytes
        try:
            import tomorrow
            facts = tomorrow.facts_text()
        except Exception as e:
            facts = ""
            _log("facts skip: " + str(e)[:80])
        add = "\n\n[ПЕРЕВІРЕНІ ФАКТИ ПРО ДНІ] " + facts if facts else ""
        try:
            import nowctx
            if nowctx.MARK not in prompt:
                import recall
                ab = recall.answered_block()
                if ab:
                    add += "\n\n[ЧАС І ВІДПОВІДІ ОЛЕГА] " + ab
        except Exception as e:
            _log("answered skip: " + str(e)[:80])
        add += RULE + MARK
        # додаємо до ОСТАННЬОЇ текстової частини першого повідомлення
        c0 = body["contents"][0]
        for p in reversed(c0.get("parts") or []):
            if isinstance(p, dict) and p.get("text"):
                p["text"] += add
                break
        else:
            return body_bytes
        return json.dumps(body).encode()
    except Exception as e:
        _log("prepare error: " + str(e)[:100])
        return body_bytes


def check_text(prompt, text, tag="gate"):
    """Перевірка одного тексту: truth.verify + жорсткий фільтр про дні."""
    if not text or len(text.strip()) < 20:
        return text
    out = text
    try:
        import truth
        out = truth.verify(prompt, out, tag) or out
    except Exception as e:
        _log("verify error: " + str(e)[:100])
    try:
        import tomorrow
        out, cut = tomorrow.strip_lies(out)
        if cut:
            _log(f"прибрано {cut} реч. про дні, що суперечать календарю")
            try:
                import truth as _t
                _t._bump("gate", "cut")
            except Exception:
                pass
    except Exception as e:
        _log("strip error: " + str(e)[:100])
    return out


def process(req_body_bytes, resp_bytes):
    """Перевіряє відповідь Gemini. Повертає нові байти відповіді."""
    try:
        body = json.loads(req_body_bytes.decode())
        prompt = _prompt_of(body)
        if _has_media(body) or _wants_json(body, prompt):
            return resp_bytes
        data = json.loads(resp_bytes.decode())
        changed = False
        for cand in data.get("candidates") or []:
            for p in (cand.get("content") or {}).get("parts") or []:
                t = p.get("text") if isinstance(p, dict) else None
                if not t or p.get("thought") or _looks_json(t):
                    continue
                new = check_text(prompt, t, "gate")
                if new != t:
                    p["text"] = new
                    changed = True
        return json.dumps(data).encode() if changed else resp_bytes
    except Exception as e:
        _log("process error: " + str(e)[:100])
        return resp_bytes


def _gated_urlopen(req, *args, **kwargs):
    if getattr(_tls, "busy", False) or not _is_gemini(req):
        return _orig_urlopen(req, *args, **kwargs)
    _tls.busy = True
    try:
        try:
            req.data = prepare(req.data)
            for h in ("Content-length", "Content-Length"):
                req.headers.pop(h, None)
                getattr(req, "unredirected_hdrs", {}).pop(h, None)
        except Exception as e:
            _log("prepare skip: " + str(e)[:80])
        resp = _orig_urlopen(req, *args, **kwargs)
        raw = resp.read()
        try:
            new = process(req.data, raw)
        except Exception as e:
            _log("gate skip: " + str(e)[:80])
            new = raw
        return _Resp(new, resp)
    finally:
        _tls.busy = False


def install():
    """Ідемпотентно вмикає ворота. Викликається при імпорті monitor/ai_kit/bot."""
    global _installed, _orig_urlopen
    if _installed:
        return True
    _orig_urlopen = urllib.request.urlopen
    urllib.request.urlopen = _gated_urlopen
    _installed = True
    _log("ворота правди ввімкнено: усі відповіді Gemini проходять перевірку")
    return True
