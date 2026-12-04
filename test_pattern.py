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

    def test_multiday_match_finds_planted_run_and_returns_following_sessions(self):
        rng = np.random.default_rng(11)
        days = pd.bdate_range(end="2026-12-04", periods=30)
        bars_per_day = 7
        n_days, follow, planted_start = 3, 2, 5
        values = np.cumsum(rng.normal(0, 0.04, len(days) * bars_per_day))
        query_start = len(values) - n_days * bars_per_day
        values[planted_start * bars_per_day:(planted_start + n_days) * bars_per_day] = (
            values[query_start:query_start + n_days * bars_per_day]
        )

        frames = []
        for i, day in enumerate(days):
            idx = pd.date_range(f"{day:%Y-%m-%d} 09:15", periods=bars_per_day,
                                freq="60min", tz="Asia/Kolkata")
            closes = 25000 * (1 + values[i * bars_per_day:(i + 1) * bars_per_day] / 100)
            frames.append(pd.DataFrame({"Open": np.r_[25000, closes[:-1]], "Close": closes}, index=idx))
        sessions = pl.split_sessions(pd.concat(frames))

        result = pl.match_days(sessions, days[-1].date(), n_days, follow, threshold=75)

        self.assertTrue(result["ok"])
        self.assertEqual(result["bps"], bars_per_day)
        self.assertEqual(result["matches"][0]["start"], days[planted_start].date())
        self.assertEqual(len(result["matches"][0]["after_days"]), follow)
        self.assertEqual(len(result["matches"][0]["full"]), (n_days + follow) * bars_per_day)
        self.assertEqual(len(pl.summarize_days(result["matches"], follow)), follow)

    def test_multiday_search_ignores_partial_sessions(self):
        rng = np.random.default_rng(12)
        days = pd.bdate_range(end="2026-12-04", periods=15)
        frames = []
        for day in days:
            idx = pd.date_range(f"{day:%Y-%m-%d} 09:15", periods=7, freq="60min", tz="Asia/Kolkata")
            closes = 25000 * (1 + np.cumsum(rng.normal(0, 0.04, len(idx))) / 100)
            frames.append(pd.DataFrame({"Open": np.r_[25000, closes[:-1]], "Close": closes}, index=idx))
        sessions = pl.split_sessions(pd.concat(frames))
        partial_day = (days[-1] + pd.offsets.BDay(1)).date()
        sessions[partial_day] = sessions[days[-1].date()].iloc[:3]

        complete, bars_per_session = pl.complete_days(sessions)

        self.assertEqual(bars_per_session, 7)
        self.assertNotIn(partial_day, complete)
        self.assertEqual(len(complete), len(days))

    def test_outlook_compares_matches_with_baseline_and_marks_small_samples_unclear(self):
        result = pl.outlook([1.0, 2.0, -0.5, 1.5, 0.7], [1, -1, 1, -1, 1, -1, 1, -1, 1, -1])

        self.assertEqual(result["n"], 5)
        self.assertEqual(result["up"], 4)
        self.assertEqual(result["lean"], "higher")
        self.assertEqual(result["confidence"], "Low (5 to 9 cases)")
        self.assertEqual(pl.outlook([1, 2], [1, -1])["lean"], "unclear")
        self.assertIsNone(pl.outlook([], [1, 2]))

    def test_forward_baselines_skip_incomplete_horizons(self):
        days = pd.bdate_range(end="2026-12-04", periods=12)
        sessions = {}
        for i, day in enumerate(days):
            close = 100.0 + i
            sessions[day.date()] = pd.DataFrame({"Open": [close] * 7, "Close": [close] * 7})
        sessions[(days[-1] + pd.offsets.BDay(1)).date()] = sessions[days[-1].date()].iloc[:3]
        weekly = pd.Series(range(1, 21), dtype=float)

        day_baseline = pl.baseline_forward_days(sessions, 2)
        bar_baseline = pl.baseline_forward_bars(weekly, 3)

        self.assertEqual(len(day_baseline), 10)
        self.assertEqual(len(bar_baseline), len(weekly) - 3)
