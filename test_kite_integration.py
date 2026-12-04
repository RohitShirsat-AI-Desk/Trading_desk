import datetime as dt
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

import pandas as pd

import nifty_daily_brief as nb
import options
from kite_source import KiteData

IST = ZoneInfo("Asia/Kolkata")


class FakeKite:
    def __init__(self):
        expiry = dt.datetime.now(IST).date() + dt.timedelta(days=7)
        next_expiry = expiry + dt.timedelta(days=7)
        self.contracts = []
        self.oi = {}
        for date in (expiry, next_expiry):
            for strike in (22400, 22500, 22600):
                for kind in ("CE", "PE"):
                    symbol = f"NIFTY{date:%y%m%d}{strike}{kind}"
                    self.contracts.append({
                        "name": "NIFTY", "expiry": date, "instrument_type": kind,
                        "strike": strike, "tradingsymbol": symbol,
                        "instrument_token": len(self.contracts) + 1,
                    })
                    self.oi[f"NFO:{symbol}"] = (
                        {22400: 100, 22500: 30, 22600: 10}[strike]
                        if kind == "CE" else
                        {22400: 20, 22500: 40, 22600: 120}[strike]
                    )
        self.contracts.append({
            "name": "NIFTY", "expiry": dt.date.today() - dt.timedelta(days=1),
            "instrument_type": "CE", "strike": 22500,
            "tradingsymbol": "EXPIRED", "instrument_token": 999,
        })
        self.history_request = None

    def quote(self, symbols):
        return {
            symbol: {
                "last_price": 22500 if symbol == "NSE:NIFTY 50" else 100,
                "ohlc": {"close": 20000},
                "oi": self.oi.get(symbol, 0),
                "instrument_token": 1 if symbol == "NSE:NIFTY 50" else 2,
            }
            for symbol in symbols
        }

    def instruments(self, exchange):
        if exchange == "NFO":
            return self.contracts
        return [{"tradingsymbol": "NIFTY 50", "instrument_token": 1}]

    def historical_data(self, token, start, end, interval, continuous=False, oi=False):
        self.history_request = (token, interval, continuous, oi)
        return [{
            "date": dt.datetime(2026, 12, 1, tzinfo=IST),
            "open": 22000, "high": 22600, "low": 21900,
            "close": 22500, "volume": 100,
        }]


class KiteIntegrationTests(unittest.TestCase):
    def test_pick_converts_kite_quote_to_dashboard_shape(self):
        quote = KiteData.pick(
            {"NSE:NIFTY 50": {
                "last_price": 22000,
                "ohlc": {"open": 21000, "close": 20000},
            }},
            {"Nifty 50": "NSE:NIFTY 50"},
        )["Nifty 50"]
        self.assertEqual(quote["last"], 22000)
        self.assertAlmostEqual(quote["chg"], 10)
        self.assertEqual(quote["open"], 21000)

    def test_candles_resolve_symbol_and_map_interval(self):
        fake = FakeKite()
        history = KiteData(fake).candles("NSE:NIFTY 50", "1h", 90)
        self.assertEqual(fake.history_request[:2], (1, "60minute"))
        self.assertEqual(float(history.iloc[0]["Close"]), 22500)

    def test_market_data_uses_kite_and_keeps_yahoo_for_global_quotes(self):
        old_kite = nb.KITE
        try:
            nb.KITE = KiteData(FakeKite())
            with mock.patch.object(nb, "quotes", return_value={}):
                india, global_quotes, heavy, tech, source = nb.market_data()
        finally:
            nb.KITE = old_kite
        self.assertIn("Zerodha Kite", source)
        self.assertEqual(india["Nifty 50"]["last"], 22500)
        self.assertEqual(global_quotes, {})
        self.assertIn("HDFC Bank", heavy)
        self.assertIsNotNone(tech)

    def test_chain_excludes_expired_contracts_and_computes_levels(self):
        fake = FakeKite()
        chain, spot, source = options.get_chain(KiteData(fake))
        self.assertEqual(source, "Zerodha Kite")
        self.assertEqual(spot, 22500)
        expected_expiry = min(item["expiry"] for item in fake.contracts
                              if item["expiry"] >= dt.datetime.now(IST).date())
        self.assertEqual(chain["expiry"].unique().tolist(), [expected_expiry])

        levels = options.levels(chain[chain["expiry"] == chain["expiry"].min()], spot)
        self.assertEqual(levels["call_wall"], 22500)
        self.assertEqual(levels["put_wall"], 22500)
        self.assertIsNotNone(levels["pcr"])
        self.assertIn(levels["max_pain"], (22400, 22500, 22600))
        self.assertIsInstance(levels["top_calls"], pd.DataFrame)


if __name__ == "__main__":
    unittest.main()
