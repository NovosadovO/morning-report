"""Біг: у звіти потрапляють лише записи з Garmin; ручні (manual*) ігноруються."""
import os
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
from datetime import datetime, timedelta
import running
ok = fail = 0
def chk(c, m):
    global ok, fail
    if c: ok += 1
    else: fail += 1; print("FAIL", m)
d = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%dT07:00:00")
d2 = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%dT07:00:00")
db = {"garmin_1": {"type": "Run", "distance": 10020.0, "moving_time": 3000, "start_date_local": d, "source": "garmin"},
      d2: {"type": "Run", "distance": 5200.0, "moving_time": 1700, "start_date_local": d2, "source": "manual_ai"},
      "x": {"type": "Run", "distance": 1000.0, "moving_time": 300, "start_date_local": d2}}
running._load = lambda: db
runs = running.get_runs(7)
chk(len(runs) == 1 and abs(runs[0]["dist_km"] - 10.02) < 0.01, "лише Garmin-запис: %s" % runs)
chk(len(running.get_activities(7)) == 1, "get_activities теж")
print("garmin_only_runs: ok=%d fail=%d" % (ok, fail))
raise SystemExit(1 if fail else 0)
