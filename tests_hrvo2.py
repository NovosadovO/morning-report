import os
os.environ.setdefault("TELEGRAM_TOKEN","x"); os.environ.setdefault("TELEGRAM_CHAT_ID","1")
import qwsync, garmin_sync, storage
ok=True
def chk(n,c):
    global ok
    print(("ok  " if c else "FAIL"),n); ok = ok and c
r=qwsync.normalize({"date":"2026-12-16","steps":100,"hr_min":47.0,"hr_max":152})
chk("hr_min/max kept",r.get("hr_min")==47 and r.get("hr_max")==152)
r=qwsync.normalize({"date":"2026-12-16","steps":100,"hr_min":10,"hr_max":300})
chk("garbage dropped","hr_min" not in r and "hr_max" not in r)
r=qwsync.normalize({"date":"2026-12-16","steps":100,"hr_min":90,"hr_max":60})
chk("min>max dropped","hr_min" not in r)
class C:
    def get_stats(s,d): return {"totalSteps":5,"restingHeartRate":50,"minHeartRate":44,"maxHeartRate":131}
    def __getattr__(s,n): raise Exception("x")
p=garmin_sync._fetch_today(C(),"2026-12-16")
chk("fetch has hr_min/max",p.get("hr_min")==44 and p.get("hr_max")==131)
MEM={"2026-12-15":{"vo2max":43.8},"2026-12-16":{"steps":5,"hr_min":44,"hr_max":131}}
storage.load=lambda n,default=None: MEM
t=garmin_sync.format_block(MEM["2026-12-16"],"2026-12-16",live=False)
chk("hr shown","131" in t and "44" in t)
chk("vo2 carried with date","43.8" in t and "15.12" in t and "станом на" in t)
MEM2={"2026-10-01":{"vo2max":40.0},"2026-12-16":{"steps":5}}
storage.load=lambda n,default=None: MEM2
t=garmin_sync.format_block(MEM2["2026-12-16"],"2026-12-16",live=False)
chk("old vo2 (>30d) not carried","40.0" not in t)
import sys; sys.exit(0 if ok else 1)
