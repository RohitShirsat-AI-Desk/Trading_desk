"""Checks for pattern_oi.py (futures OI logic) with made-up contracts. Run: python test_pattern_oi.py"""
import datetime as dt
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pattern_oi as po  # noqa: E402


d1, d2, d3 = dt.date(2026, 11, 23), dt.date(2026, 11, 24), dt.date(2026, 11, 25)


def day(d, n=3, start=100.0, step=1.0):
    idx = pd.date_range(f"{d} 09:15", periods=n, freq="5min")
    return pd.DataFrame({"oi": start + np.arange(n) * step}, index=idx)


raw = {d2: pd.concat([day(d1, start=1000), day(d2, start=1010)]),
       dt.date(2026, 12, 29): pd.concat([day(d1, start=500, step=2), day(d2, start=520, step=2), day(d3, start=540, step=2)]),
       dt.date(2027, 1, 26): pd.concat([day(d2, start=50), day(d3, start=60)])}
o = po.combine_contracts(raw)
assert o.loc["2026-11-23 09:15", "key"].count(",") == 1
assert np.isnan(o.loc["2026-11-25 09:15", "doi"])
assert not np.isnan(o.loc["2026-11-25 09:20", "doi"])
assert o.loc["2026-11-24 09:15", "doi"] == (1010 + 520) - (1002 + 504)
sess = {d: pd.DataFrame({"Close": [1, 2, 3.]}, index=day(d).index) for d in (d1, d2, d3)}
w = po.window_oi(o, sess, [d1, d2, d3])
assert w["cum"][0] == 0 and abs(w["cum"][-1] - w["change"]) < 1e-12
assert po.window_oi(o, sess, [d1], limit=2)["cum"].shape == (2,)
old = dt.date(2026, 10, 1)
sess[old] = pd.DataFrame({"Close": [1, 2, 3.]}, index=day(old).index)
assert po.window_oi(o, sess, [old]) is None
assert po.window_oi_with_after(o, sess, [d1], [old]) is not None
assert po.reading(0.4, 2.0).startswith("Price up, OI up") and po.reading(-0.4, -2.0).endswith("long unwinding)")
assert po.reading(0.01, 3) == "Price or OI barely moved" and po.combine_contracts({}).empty
print("OK")
