import os, json, io
os.environ["TELEGRAM_TOKEN"] = "x"
os.environ["TELEGRAM_CHAT_ID"] = "1"
os.environ["TELEGRAM_WEBHOOK_SECRET"] = "s"
os.environ["WEBHOOK_URL"] = "https://h.example/telegram"
import urllib.request
import watchdog as W
import ai_kit as K

MEM = {}
K.load = lambda n, default=None: MEM.get(n, default)
K.save = lambda n, d: MEM.__setitem__(n, json.loads(json.dumps(d)))
cards = []
K.send_card = lambda m, **kw: cards.append(m) or True
K.log = lambda *a, **k: None
W._tg_token = lambda: "x"
exits = []
W._restart_process = lambda: exits.append(1)

calls = []
INFO = {}
SET_OK = [True]


class R:
    def __init__(self, d): self.d = d
    def read(self): return json.dumps(self.d).encode()
    def __enter__(self): return self
    def __exit__(self, *a): return False


def fake(req, timeout=0):
    m = req.full_url.rsplit("/", 1)[-1]
    calls.append(m)
    if m == "getWebhookInfo":
        return R({"ok": True, "result": INFO})
    return R({"ok": SET_OK[0]})
urllib.request.urlopen = fake


def run():
    MEM.pop(W._WH_FILE, None) if False else None
    st = MEM.get(W._WH_FILE) or {}
    st.pop("checked_at", None)
    MEM[W._WH_FILE] = st
    calls.clear(); cards.clear(); exits.clear()
    return W._webhook_guard()

# 1. усе гаразд — нічого не робимо
INFO.update(url="https://h.example/telegram", pending_update_count=0)
assert run() == "" and calls == ["getWebhookInfo"] and not cards
assert MEM[W._WH_FILE]["state"] == "ok"

# 2. URL інший → перевстановили МОВЧКИ, подію записали
INFO.update(url="")
assert run() == "webhook" and "setWebhook" in calls
assert cards == [], cards
ev = MEM[W._WH_FILE]["events"]
assert ev[-1]["fixed"] is True and ev[-1]["cur_url"] == "" and ev[-1]["want_url"].endswith("/telegram")
assert not exits

# 3. не вдалось перевстановити → картка
SET_OK[0] = False
assert run() == "webhook" and len(cards) == 1 and "Перевстановити не вдалось" in cards[0]
SET_OK[0] = True

# 4. черга не тане → рестарт один раз, другий раз у межах 3 год — ні
INFO.update(url="https://h.example/telegram", pending_update_count=9)
run(); assert exits == [1] and cards == []
run(); assert exits == [], exits
print("OK", flush=True)
