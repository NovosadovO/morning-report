"""Час реального синку годинника (device_sync_at) + сувора перевірка чисел у truth."""
import os
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
from datetime import datetime, timedelta, timezone
import garmin_sync as GS, garmin_fresh as GF, qwsync, garmin_news, truth

ok = fail = 0
def chk(c, m):
    global ok, fail
    if c: ok += 1
    else: fail += 1; print("FAIL", m)

# ── device_sync_local ─────────────────────────────────────────────────────────
now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
def iso(dt): return dt.strftime("%Y-%m-%dT%H:%M:%S.0")
class C:
    def __init__(s, dev=None, boom=False): s.dev, s.boom = dev, boom
    def get_device_last_used(s):
        if s.boom: raise RuntimeError("x")
        return s.dev
t1 = now_utc - timedelta(hours=3)
r = GS.device_sync_local(C(), {"lastSyncTimestampGMT": iso(t1)})
want = (t1 + GS.local_offset(t1)).strftime("%Y-%m-%d %H:%M")
chk(r == want, "ISO-час з stats %s != %s" % (r, want))
ms = int((now_utc - timedelta(minutes=20)).replace(tzinfo=timezone.utc).timestamp() * 1000)
r = GS.device_sync_local(C({"lastUsedDeviceUploadTime": ms}), {"lastSyncTimestampGMT": iso(t1)})
chk(r and r > want, "бере найсвіжіше з джерел (мс-епоха)")
chk(GS.device_sync_local(C(boom=True), {}) is None, "нема даних -> None")
chk(GS.device_sync_local(C(None), None) is None, "None stats -> None")
fut = now_utc + timedelta(hours=2)
chk(GS.device_sync_local(C(), {"lastSyncTimestampGMT": iso(fut)}) is None, "майбутнє -> None")
chk(GS._parse_garmin_ts("сміття") is None, "сміття -> None")

# ── qwsync.normalize ──────────────────────────────────────────────────────────
rec = qwsync.normalize({"date": "2026-12-16", "steps": 13710, "device_sync_at": "2026-12-16 14:14"})
chk(rec.get("device_sync_at") == "2026-12-16 14:14", "normalize пропускає device_sync_at")
rec = qwsync.normalize({"date": "2026-12-16", "steps": 13710, "device_sync_at": "вчора"})
chk("device_sync_at" not in rec, "normalize відкидає сміття")

# ── garmin_fresh ──────────────────────────────────────────────────────────────
now = GF._local_now()
today = now.strftime("%Y-%m-%d")
def stamp(m): return (now - timedelta(minutes=m)).strftime("%Y-%m-%d %H:%M")
fresh_db = {today: {"steps": 17942, "saved_at": stamp(1), "device_sync_at": stamp(10)}}
stale_db = {today: {"steps": 13710, "saved_at": stamp(1), "device_sync_at": stamp(190)}}
none_db = {today: {"steps": 13710, "saved_at": stamp(1)}}
chk(GF.device_age_min(fresh_db) in (10, 11), "вік синку 10 хв")
chk(GF.partial_note(fresh_db) == "", "свіжий синк -> без підпису")
n = GF.partial_note(stale_db)
chk("станом на " + stamp(190)[-5:] in n and "3 год" in n, "старий синк -> «станом на» " + n)
chk("не повідомив" in GF.partial_note(none_db), "невідомий синк -> чесне «не повідомив»")
chk("⚠️" in GF.sync_line(stale_db) and "⚠️" not in GF.sync_line(fresh_db), "sync_line: попередження лише коли старий")
chk("не повідомив" in GF.sync_line(none_db), "sync_line: невідомо")
GF._db = lambda: stale_db
b = GF.block()
chk("ГОДИННИК не синхронізувався" in b and "НЕ ОКРУГЛЮЙ" in b, "block: старий синк + заборона округлень")
GF._db = lambda: none_db
chk("невідомий" in GF.block(), "block: невідомий синк")
GF._db = lambda: fresh_db
chk("Годинник синкався" in GF.block(), "block: свіжий синк")

# ── garmin_news ───────────────────────────────────────────────────────────────
GF._db = lambda: stale_db
rec = dict(stale_db[today])
news, st = garmin_news.detect(rec, {today: rec}, {}, today)
line = [x for x in news if "Кроки" in x]
chk(line and "станом на" in line[0], "garmin_news: кроки з підписом «станом на» %s" % line)
rec = dict(fresh_db[today]); rec["steps"] = 17942
news, st = garmin_news.detect(rec, {today: rec}, {}, today)
line = [x for x in news if "Кроки" in x]
chk(line and "станом на" not in line[0], "garmin_news: свіжий синк без підпису")

# ── truth ─────────────────────────────────────────────────────────────────────
prompt = "Кроки: 13710 (сьогодні)\n" + "\n".join(str(x) for x in range(100, 1000, 7)) + \
         "\nвага 84.8 кг, HRV 34 мс, ціль 75 кг, сон 6.6 год, кроки вчора 11370"
bad = ["Сьогодні ти пройшов 13 000 кроків, це добре для відновлення.",
       "Сьогодні ти пройшов близько 13 тисяч кроків, це добре.",
       "Сьогодні 13к кроків — добре, продовжуй так само.",
       "HRV 38 мс — нижче за середнє, варто відпочити сьогодні."]
good = ["Сьогодні ти пройшов 13 710 кроків, це добре для відновлення.",
        "Вага 84.8 кг, до цілі 75 кг ще 9.8 кг, це потребує часу.",
        "HRV 34 мс — нижче за середнє, варто відпочити сьогодні.",
        "Сьогодні на 2 340 кроків більше, ніж учора — гарний темп."]
for a in bad: chk(truth.audit(prompt, a), "має бути флаг: " + a)
for a in good: chk(not truth.audit(prompt, a), "не має бути флагу: %s %s" % (a, truth.audit(prompt, a)))

print("syncfresh: ok=%d fail=%d" % (ok, fail))
raise SystemExit(1 if fail else 0)
