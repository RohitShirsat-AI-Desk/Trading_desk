"""Adapters for Zerodha Kite quotes and historical candles."""
import datetime as dt
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
INTERVALS = {"5m": "5minute", "15m": "15minute", "1h": "60minute", "1d": "day"}


class KiteData:
    def __init__(self, kite):
        self.kite = kite
        self._instrument_tokens = {}
        self._instruments = {}

    def quote(self, symbols):
        symbols = list(symbols)
        quotes = {}
        for start in range(0, len(symbols), 200):
            quotes.update(self.kite.quote(symbols[start:start + 200]))
        return quotes

    def fetch(self, mapping):
        return self.quote(mapping.values())

    @staticmethod
    def pick(raw, mapping):
        picked = {}
        for name, symbol in mapping.items():
            quote = raw.get(symbol)
            if not quote:
                picked[name] = None
                continue
            last = float(quote.get("last_price") or 0)
            previous = float((quote.get("ohlc") or {}).get("close") or 0)
            changed_at = quote.get("timestamp") or quote.get("last_trade_time")
            asof = ""
            if changed_at:
                changed_at = pd.Timestamp(changed_at)
                if changed_at.tzinfo is None:
                    changed_at = changed_at.tz_localize(IST)
                else:
                    changed_at = changed_at.tz_convert(IST)
                asof = changed_at.strftime("%d %b %H:%M")
            picked[name] = {
                "last": last,
                "chg": (last / previous - 1) * 100 if previous else 0.0,
                "asof": asof,
                "open": float((quote.get("ohlc") or {}).get("open") or 0) or None,
            }
        return picked

    def instruments(self, exchange):
        if exchange not in self._instruments:
            self._instruments[exchange] = self.kite.instruments(exchange)
        return self._instruments[exchange]

    def _instrument_token(self, exchange, tradingsymbol):
        key = (exchange, tradingsymbol)
        if key not in self._instrument_tokens:
            match = next(
                (item for item in self.instruments(exchange)
                 if item["tradingsymbol"] == tradingsymbol),
                None,
            )
            if match is None:
                raise LookupError(f"Kite instrument not found: {exchange}:{tradingsymbol}")
            self._instrument_tokens[key] = match["instrument_token"]
        return self._instrument_tokens[key]

    def _historical_data(self, token, interval, days):
        end = dt.datetime.now(IST)
        start = end - dt.timedelta(days=days)
        rows = self.kite.historical_data(
            token, start, end, interval, continuous=False, oi=False
        )
        frame = pd.DataFrame(rows)
        if frame.empty:
            return frame
        frame["date"] = pd.to_datetime(frame["date"])
        frame = frame.set_index("date").rename(
            columns={"open": "Open", "high": "High", "low": "Low",
                     "close": "Close", "volume": "Volume"}
        )
        return frame

    def daily_history(self, token):
        return self._historical_data(token, "day", 430)

    def candles(self, kite_symbol, interval, days):
        try:
            exchange, tradingsymbol = kite_symbol.split(":", 1)
            kite_interval = INTERVALS[interval]
        except (ValueError, KeyError) as exc:
            raise ValueError(f"Unsupported Kite chart symbol or interval: {kite_symbol}, {interval}") from exc
        token = self._instrument_token(exchange, tradingsymbol)
        return self._historical_data(token, kite_interval, days)
