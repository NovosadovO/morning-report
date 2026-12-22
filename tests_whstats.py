import os, sys, time, json, threading, urllib.request
os.environ.setdefault("TELEGRAM_TOKEN", "x")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
os.environ["PORT"] = "18931"
import whstats
import health_webhook as hw

# 1. лічильники
whstats.note_recv()
whstats.begin(5, "message")
assert whstats.oldest_inflight_age() >= 0
snap = whstats.snapshot()
assert snap["recv_n"] == 1 and "5" in snap["inflight"], snap
whstats.end(5)
assert whstats.snapshot()["inflight"] == {} and whstats.snapshot()["done_n"] == 1
assert "MainThread" in whstats.dump_threads()

# 1b. повільний апдейт: стек потоку зберігається
_ev = threading.Event()
def _slow():
    whstats.begin(11, "message"); _ev.wait(5); whstats.end(11)
_t = threading.Thread(target=_slow); _t.start(); time.sleep(0.2)
whstats.sample_slow(0)
sl = whstats.snapshot().get("slow")
assert sl and sl[0]["uid"] == "11" and "_slow" in sl[0]["stack"], sl
json.dumps(whstats.snapshot())
_ev.set(); _t.join()

# 2. зависання: завислий апдейт → дамп + рестарт (os._exit підмінено)
saved = {}
restarted = []
import types
fake_storage = types.ModuleType("storage")
fake_storage.save = lambda n, d: saved.update({n: d})
sys.modules["storage"] = fake_storage
hw._restart = lambda: restarted.append(1) or (_ for _ in ()).throw(SystemExit)
hw.STUCK_AFTER_S = 0.2
real_sleep = time.sleep
whstats.begin(9, "message")
real_sleep(0.3)
calls = {"n": 0}


def fast_sleep(s):
    calls["n"] += 1
    if calls["n"] > 1:
        raise SystemExit
hw.time.sleep = fast_sleep
try:
    hw._stuck_guard_loop()
except SystemExit:
    pass
hw.time.sleep = real_sleep
assert restarted == [1], restarted
assert hw._STUCK_FILE in saved and "stacks" in saved[hw._STUCK_FILE], saved.keys()
whstats.end(9)

# 3. /threads віддає діагностику, а звичайний GET — OK
th = threading.Thread(target=hw.run_server, daemon=True)
th.start()
real_sleep(0.7)
r = urllib.request.urlopen("http://127.0.0.1:18931/threads", timeout=5).read().decode()
assert '"recv_n"' in r and "MainThread" in r, r[:200]
r = urllib.request.urlopen("http://127.0.0.1:18931/", timeout=5).read()
assert r == b"Health Webhook OK"

# 4. POST /telegram → апдейт пройшов через лічильники
got = []
import types as _t
fb = _t.ModuleType("bot")
fb.process_update = lambda u: got.append(u)
sys.modules["bot"] = fb
req = urllib.request.Request("http://127.0.0.1:18931/telegram",
                             data=json.dumps({"update_id": 77, "message": {}}).encode(),
                             headers={"Content-Type": "application/json"})
assert urllib.request.urlopen(req, timeout=5).status == 200
real_sleep(0.5)
assert got and got[0]["update_id"] == 77
s = whstats.snapshot()
assert s["recv_n"] >= 2 and s["done_n"] >= 2 and s["inflight"] == {}, s
print("OK", flush=True)
os._exit(0)
