import unittest

import numpy as np
import pandas as pd

import pattern_logic as pl


class PatternLogicTests(unittest.TestCase):
    def test_intraday_finds_planted_lookalike(self):
        rng = np.random.default_rng(7)
        days = pd.bdate_range(end="2026-12-04", periods=20)

        def day_frame(day, path):
            idx = pd.date_range(f"{day:%Y-%m-%d} 09:15", periods=75, freq="5min", tz="Asia/Kolkata")
            close = 25000 * (1 + path / 100)
            return pd.DataFrame({"Open": np.r_[25000, close[:-1]], "Close": close}, index=idx)

        paths = [np.cumsum(rng.normal(0, 0.04, 75)) for _ in days]
        paths[-1] = np.cumsum(rng.normal(0, 0.04, 75))
        paths[5] = paths[-1] * 1.1 + rng.normal(0, 0.01, 75)
        sessions = pl.split_sessions(pd.concat(day_frame(day, path) for day, path in zip(days, paths)))

        result = pl.match_intraday(sessions, days[-1].date(), bars=40)

        self.assertEqual(result["matches"][0]["day"], days[5].date())

    def test_short_intraday_query_returns_reason(self):
        day = pd.Timestamp("2026-12-04").date()
        sessions = {day: pd.DataFrame({"Open": [100] * 5, "Close": [101] * 5})}

        result = pl.match_intraday(sessions, day)

        self.assertFalse(result["ok"])
        self.assertIn("need at least", result["reason"])

    def test_window_match_identifies_planted_weekly_pattern(self):
        rng = np.random.default_rng(7)
        values = 100 * np.exp(np.cumsum(rng.normal(0.002, 0.02, 200)))
        pattern = values[-26:] / values[-26]
        values[80:106] = values[80] * pattern * (1 + rng.normal(0, 0.002, 26))
        close = pd.Series(values, index=pd.date_range(end="2026-12-04", periods=200, freq="W-FRI"))

        result = pl.match_windows(close, window=26, threshold=75, top=5)

        self.assertEqual(result["matches"][0]["start"], close.index[80])
