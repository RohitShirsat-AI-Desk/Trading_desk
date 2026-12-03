import datetime as dt
import unittest

import insights
import journal_logic as jl


class PreTradeGateInsightTests(unittest.TestCase):
    def test_analysis_flags_underperforming_gate_overrides(self):
        trades = []
        for i in range(6):
            overridden = i < 3
            trades.append({
                "id": i + 1,
                "date": (dt.date(2026, 11, 1) + dt.timedelta(days=i)).isoformat(),
                "instrument": "NIFTY",
                "direction": "Long",
                "qty": 1,
                "entry": 100,
                "stop": 90,
                "target": 120,
                "exit": 90 if overridden else 110,
                "setup": "Breakout",
                "mistake": "None",
                "notes": "",
                "context": {"gate_override": overridden},
            })

        result = insights.analyze(jl.enrich(trades))

        finding = next(
            item for item in result["findings"]
            if item["title"] == "Trades taken against your own pre-trade gate do worse"
        )
        self.assertIn("average -₹10", finding["detail"])
        self.assertEqual(result["focus"]["title"], "Respect your pre-trade gate")


if __name__ == "__main__":
    unittest.main()
