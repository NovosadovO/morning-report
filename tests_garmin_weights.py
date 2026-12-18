"""Тест: вага з Garmin підбирається діапазоном (а не лише «сьогодні»)."""
import os
os.environ.setdefault("TELEGRAM_TOKEN", "x")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
import storage
import qwsync
import garmin_sync as G

fails = []


def check(name, cond):
    if not cond:
        fails.append(name)
    print(("OK   " if cond else "FAIL ") + name)


MEM = {"qwatch_data.json": {
    "2026-12-10": {"date": "2026-12-10", "weight_kg": 84.8, "steps": 5000},
    "2026-12-17": {"date": "2026-12-17", "steps": 9000},
}}
storage.load = lambda name, default=None: MEM.get(name, default)
storage.save = lambda name, data: MEM.__setitem__(name, data)
qwsync.mirror_weight = lambda db: None

RESP = {"dailyWeightSummaries": [
    {"summaryDate": "2026-12-10", "latestWeight": {"weight": 84800.0, "calendarDate": "2026-12-10"}},
    {"summaryDate": "2026-12-14", "latestWeight": {"weight": 84300.0, "calendarDate": "2026-12-14"}},
    {"summaryDate": "2026-12-17", "allWeightMetrics": [{"weight": 83900.0}], "latestWeight": {}},
], "dateWeightList": [{"calendarDate": "2026-12-18", "weight": 83700.0}]}


class FakeClient:
    calls = []

    def get_weigh_ins(self, a, b):
        self.calls.append((a, b))
        return RESP


w = G._weights_from_resp(RESP)
check("парсер: 4 дні", w == {"2026-12-10": 84.8, "2026-12-14": 84.3, "2026-12-17": 83.9, "2026-12-18": 83.7})
check("парсер: сміття", G._weights_from_resp(None) == {} and G._weights_from_resp({"x": 1}) == {})
check("парсер: нереальна вага відсіяна",
      G._weights_from_resp({"dateWeightList": [{"calendarDate": "2026-12-18", "weight": 8.0}]}) == {})

c = FakeClient()
done = G.sync_weights(c, "2026-12-18", days=30)
check("діапазон 30 днів", c.calls == [("2026-11-18", "2026-12-18")])
check("нові дні збережено", done == ["2026-12-14", "2026-12-17", "2026-12-18"])
db = MEM["qwatch_data.json"]
check("14.12", db["2026-12-14"]["weight_kg"] == 84.3)
check("17.12 доповнено, кроки лишились", db["2026-12-17"]["weight_kg"] == 83.9 and db["2026-12-17"]["steps"] == 9000)
check("10.12 не чіпали", db["2026-12-10"]["weight_kg"] == 84.8 and db["2026-12-10"]["steps"] == 5000)
check("повторно нічого", G.sync_weights(FakeClient(), "2026-12-18") == [])


class Broken:
    def get_weigh_ins(self, a, b):
        raise RuntimeError("api down")


check("збій API не кидає виняток", G.sync_weights(Broken(), "2026-12-18") == [])
print("FAILS:", fails)
raise SystemExit(1 if fails else 0)
