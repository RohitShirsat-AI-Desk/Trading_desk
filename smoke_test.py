"""Pre-commit smoke test: loads the whole dashboard headlessly with FAKE data and a temporary
database, and fails if any tab raises an error. Does not touch Yahoo, NSE, Kite or Supabase.

Run:  python smoke_test.py      (after: pip install -r requirements.txt)
"""
import os
import sys
import tempfile
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent.resolve()
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import nifty_daily_brief as nb  # noqa: E402
import storage  # noqa: E402


class FakeTicker:
    def __init__(self, symbol):
        self.symbol = symbol

    def history(self, period="5d", interval="1d", **kwargs):
        now = pd.Timestamp.now(tz="Asia/Kolkata")
        if interval == "1d":
            idx = pd.date_range(end=now.floor("D"), periods=300, freq="B")
        else:
            idx = pd.date_range(end=now, periods=400, freq="5min")
        base = pd.Series(range(len(idx)), index=idx, dtype=float) * 0.5 + 100
        return pd.DataFrame({"Open": base, "High": base + 1, "Low": base - 1,
                             "Close": base + 0.3, "Volume": 1}, index=idx)


nb.yf.Ticker = FakeTicker
nb.fetch_news = lambda per_feed=6: [
    {"source": "Test", "title": "RBI policy test headline", "link": "https://example.com", "hot": True},
    {"source": "Test", "title": "Other test headline", "link": "https://example.com", "hot": False}]
nb.fii_dii = lambda: {"FII/FPI": {"date": "01-Dec-2026", "net": -2500.0},
                      "DII": {"date": "01-Dec-2026", "net": 1800.0}}

db_path = os.path.join(tempfile.mkdtemp(), "smoke.db")
seed = storage.SQLiteStore(db_path)
for i, (direction, entry, stop, exit_px, setup, mistake) in enumerate([
        ("Long", 100.0, 95.0, 108.0, "Breakout", "None"),
        ("Short", 100.0, 104.0, 105.0, "Reversal", "Moved stop"),
        ("Long", 100.0, 96.0, None, "Pullback", "None")]):
    seed.trade_add({"date": f"2026-11-{20 + i}", "instrument": "NIFTY", "direction": direction,
                    "qty": 50, "entry": entry, "stop": stop, "target": None, "exit": exit_px,
                    "setup": setup, "mistake": mistake, "notes": "smoke",
                    "context": {"caution": "MODERATE CAUTION", "vix": 16.2}})
storage.make_store = lambda *a, **k: storage.SQLiteStore(db_path)

from streamlit.testing.v1 import AppTest  # noqa: E402

at = AppTest.from_file(str(HERE / "dashboard.py"), default_timeout=90).run()

exceptions = [str(e.value) for e in at.exception]
errors = [str(e.value) for e in at.error]
print(f"Tabs rendered: {len(at.tabs)} (expected at least 8)")
print(f"Titles: {[t.value for t in at.title]}")

for msg in errors:
    print("WARNING (st.error shown on page):", msg[:200])
if exceptions or len(at.tabs) < 8:
    for msg in exceptions:
        print("FAIL (exception):", msg[:500])
    sys.exit("SMOKE TEST FAILED: fix the problems above before committing.")
print("SMOKE TEST PASSED: all tabs loaded without exceptions.")
