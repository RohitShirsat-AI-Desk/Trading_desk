import datetime as dt
import unittest
from zoneinfo import ZoneInfo

import pandas as pd

import today_logic as tl

IST = ZoneInfo("Asia/Kolkata")


class TodayLogicTests(unittest.TestCase):
    def test_market_state_tracks_weekday_trading_hours(self):
        self.assertEqual(tl.market_state(dt.datetime(2026, 12, 3, 9, 5, tzinfo=IST)), "pre")
        self.assertEqual(tl.market_state(dt.datetime(2026, 12, 3, 10, 0, tzinfo=IST)), "open")
        self.assertEqual(tl.market_state(dt.datetime(2026, 12, 5, 10, 0, tzinfo=IST)), "closed")

    def test_compute_status_closes_gate_for_loss_limit_trade_cap_and_checklist(self):
        today = dt.date(2026, 12, 3)
        trades = pd.DataFrame({
            "date": [pd.Timestamp(today), pd.Timestamp(today)],
            "pnl": [-400.0, -250.0],
        })
        guard = {"loss_limit": 600, "max_trades_normal": 5, "max_trades_caution": 2}

        status = tl.compute_status(
            trades, {"pre0": True}, guard, "MODERATE CAUTION", today.isoformat(), 2
        )

        self.assertTrue(status["blocked"])
        self.assertEqual(status["trades_today"], 2)
        self.assertEqual(status["loss_used"], 650)
        self.assertEqual(status["checklist_done"], 1)
        self.assertEqual(len(status["reasons"]), 3)

    def test_compute_status_clears_gate_when_limits_and_checklist_pass(self):
        today = dt.date(2026, 12, 3)
        trades = pd.DataFrame({"date": [pd.Timestamp(today)], "pnl": [100.0]})
        guard = {"loss_limit": 600, "max_trades_normal": 5, "max_trades_caution": 2}

        status = tl.compute_status(
            trades, {"pre0": True}, guard, "NORMAL", today.isoformat(), 1
        )

        self.assertFalse(status["blocked"])
        self.assertEqual(status["loss_used"], 0)
        self.assertEqual(status["reasons"], [])

    def test_high_caution_caps_trade_count_at_two(self):
        today = dt.date(2026, 12, 3)
        trades = pd.DataFrame({
            "date": [pd.Timestamp(today), pd.Timestamp(today)],
            "pnl": [100.0, 100.0],
        })
        guard = {"loss_limit": 0, "max_trades_normal": 5, "max_trades_caution": 4}

        status = tl.compute_status(
            trades, {"pre0": True}, guard, "HIGH CAUTION", today.isoformat(), 1
        )

        self.assertEqual(status["max_trades"], 2)
        self.assertTrue(status["blocked"])


if __name__ == "__main__":
    unittest.main()
