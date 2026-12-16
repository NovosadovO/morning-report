import os, sys, types, json
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
import sys
store = {}
fake_storage = types.ModuleType("storage")
fake_storage.load = lambda n, default=None: store.get(n, default)
fake_storage.save = lambda n, d: store.__setitem__(n, d) or True
sys.modules["storage"] = fake_storage

class FakeInner:
    def __init__(self): self.tok = "init"
    def dumps(self): return json.dumps({"t": self.tok})
class FakeGarmin:
    mode = {}
    def __init__(self, email=None, password=None, **kw):
        self.client = FakeInner(); self.email = email
    def login(self, tokenstore=None):
        if tokenstore is not None:
            ok = FakeGarmin.mode.get("token_ok", {}).get(tokenstore, False)
            if not ok: raise RuntimeError("Failed to retrieve social profile")
            self.client.tok = "refreshed"
            return None, None
        FakeGarmin.mode["pw_calls"] = FakeGarmin.mode.get("pw_calls", 0) + 1
        if FakeGarmin.mode.get("pw_fail"): raise RuntimeError("429 Too Many Requests")
        self.client.tok = "pw"
        return None, None
gc = types.ModuleType("garminconnect"); gc.Garmin = FakeGarmin
sys.modules["garminconnect"] = gc

import garmin_sync as g
os.environ["GARMIN_EMAIL"] = "a@b.c"; os.environ["GARMIN_PASSWORD"] = "p"
os.environ.pop("GARMIN_TOKENS", None)

# 1) токен-логін, токени змінились -> збережено
store["garmin_session.json"] = {"tokenstore": "OLD"}
FakeGarmin.mode["token_ok"] = {"OLD": True}
c = g._get_client_inner()
assert c is not None
assert json.loads(store["garmin_session.json"]["tokenstore"]) == {"t": "refreshed"}, store
print("ok 1 refresh persisted")

# 2) зміни токенів ПІСЛЯ логіну (під час роботи з API) теж зберігаються
c.client.tok = "mid-session"
g._persist_active()
assert json.loads(store["garmin_session.json"]["tokenstore"]) == {"t": "mid-session"}
print("ok 2 persist after use")

# 3) env GARMIN_TOKENS, кеш мертвий, пароль не потрібен
store["garmin_session.json"] = {"tokenstore": "DEAD"}
os.environ["GARMIN_TOKENS"] = "ENV"
FakeGarmin.mode.update(token_ok={"ENV": True}, pw_calls=0)
os.environ.pop("GARMIN_PASSWORD")
c = g._get_client_inner()
assert c is not None and FakeGarmin.mode["pw_calls"] == 0
assert json.loads(store["garmin_session.json"]["tokenstore"]) == {"t": "refreshed"}
print("ok 3 env fallback without password")

# 4) пароль падає -> backoff, друга спроба пароль не чіпає
os.environ["GARMIN_PASSWORD"] = "p"; os.environ.pop("GARMIN_TOKENS")
store["garmin_session.json"] = {"tokenstore": "DEAD"}
FakeGarmin.mode.update(token_ok={}, pw_fail=True, pw_calls=0)
g._LOGIN_BACKOFF.update(fails=0, until=0.0)
assert g._get_client_inner() is None
assert FakeGarmin.mode["pw_calls"] == 1
assert "429" in g._LAST_ERROR[0] and "social profile" in g._LAST_ERROR[0], g._LAST_ERROR
assert g._get_client_inner() is None
assert FakeGarmin.mode["pw_calls"] == 1, "backoff must skip password login"
print("ok 4 backoff + error text")

# 5) після backoff пароль працює -> скидання
g._LOGIN_BACKOFF["until"] = 0.0
FakeGarmin.mode["pw_fail"] = False
assert g._get_client_inner() is not None and g._LOGIN_BACKOFF["fails"] == 0
print("ok 5 recovery")

# 6) алерт містить помилку
sent = []
import urllib.request as ur
ur.urlopen = lambda req, timeout=0: sent.append(json.loads(req.data)["text"])
g._LAST_ERROR[0] = "RuntimeError: 429 Too Many Requests"
g._CONSEC_FAILS[0] = 1; g._LAST_FAIL_ALERT[0] = 0.0
g._note_client_result(False)
assert sent and "429 Too Many Requests" in sent[0] and "GARMIN_TOKENS" in sent[0], sent
g._note_client_result(False)
assert len(sent) == 1
g._note_client_result(True); assert g._CONSEC_FAILS[0] == 0 and g._LAST_ERROR[0] == ""
print("ok 6 alert text")
print("ALL OK")
