"""401 від GitHub не повинен валити бота в цикл «Could not become leader»."""
import os, io, urllib.request, urllib.error
os.environ.setdefault("TELEGRAM_TOKEN", "x")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
import bot

FAILS = []
def check(n, c):
    print(("OK  " if c else "FAIL"), n)
    if not c:
        FAILS.append(n)

def mk(code):
    def _u(req, timeout=8):
        raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(b"{}"))
    return _u

orig = urllib.request.urlopen
try:
    urllib.request.urlopen = mk(401)
    bot._is_leader = False
    check("401 -> стаємо лідером без lock", bot._try_become_leader() is True)
    check("прапорець auth_fail", bot._GH_AUTH_FAIL is True)

    # 500 від GitHub — це НЕ 401: поведінка стара (не лідер)
    urllib.request.urlopen = mk(500)
    bot._is_leader = False
    check("500 -> не лідер (стара поведінка)", bot._try_become_leader() is False)
    check("прапорець скинуто", bot._GH_AUTH_FAIL is False)
finally:
    urllib.request.urlopen = orig
print("FAILS:", FAILS)
raise SystemExit(1 if FAILS else 0)
