import os, json
os.environ.setdefault("TELEGRAM_TOKEN", "x"); os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
import durable
import healthai as H

MEM = {}
durable.load = lambda n, local_path=None: MEM.get(n, {})
durable.save = lambda n, d, local_path=None, keep=400: MEM.__setitem__(n, json.loads(json.dumps(d))) or True

today = H._now().strftime("%Y-%m-%d")
stale = {"weight": {"last_day": "2026-12-10"}}
fresh = {"weight": {"last_day": today}}
w = "Твоя вага 84.8 кг, дані від 10 грудня."

assert H._weight_stale_repeat("HRV 41 мс, відпочинь.", stale) is False       # не про вагу
assert H._weight_stale_repeat(w, stale) is False                              # перший раз — дозволено
assert H._weight_stale_repeat(w, stale) is True                               # вдруге за добу — мовчимо
assert H._weight_stale_repeat("Вага 84.8 кг, так само.", stale) is True
assert H._weight_stale_repeat("HRV 41 мс.", stale) is False                  # інше — не блокуємо
assert H._weight_stale_repeat("Нова вага 84.1 кг!", fresh) is False           # свіжа вага — нова інформація
print("OK weight_repeat")
