"""Nifty option-chain snapshots and basic open-interest levels from Kite."""
import datetime as dt
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
MAX_EXPIRIES = 3
STRIKES_EACH_SIDE = 15
QUOTE_BATCH_SIZE = 200


def get_chain(kite_data):
    spot_quotes = kite_data.quote(["NSE:NIFTY 50"])
    spot_quote = spot_quotes.get("NSE:NIFTY 50")
    if not spot_quote or not spot_quote.get("last_price"):
        raise RuntimeError("Kite did not return a Nifty 50 spot price.")
    spot = float(spot_quote["last_price"])

    today = dt.datetime.now(IST).date()
    contracts = [
        item for item in kite_data.instruments("NFO")
        if item.get("name") == "NIFTY"
        and item.get("instrument_type") in {"CE", "PE"}
        and item.get("expiry") and item["expiry"] >= today
    ]
    expiries = sorted({item["expiry"] for item in contracts})[:MAX_EXPIRIES]
    if not expiries:
        raise RuntimeError("Kite returned no upcoming Nifty option expiries.")

    selected = []
    for expiry in expiries:
        by_strike = {}
        for item in contracts:
            if item["expiry"] == expiry:
                by_strike.setdefault(float(item["strike"]), []).append(item)
        strikes = sorted(by_strike)
        nearest = min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))
        lo = max(0, nearest - STRIKES_EACH_SIDE)
        hi = min(len(strikes), nearest + STRIKES_EACH_SIDE + 1)
        selected.extend(item for strike in strikes[lo:hi] for item in by_strike[strike])

    symbols = [f"NFO:{item['tradingsymbol']}" for item in selected]
    quotes = {}
    for start in range(0, len(symbols), QUOTE_BATCH_SIZE):
        quotes.update(kite_data.quote(symbols[start:start + QUOTE_BATCH_SIZE]))

    rows = []
    for item in selected:
        symbol = f"NFO:{item['tradingsymbol']}"
        quote = quotes.get(symbol) or {}
        rows.append({
            "expiry": item["expiry"],
            "strike": float(item["strike"]),
            "instrument_type": item["instrument_type"],
            "open_interest": int(quote.get("oi") or 0),
            "last_price": float(quote.get("last_price") or 0),
            "tradingsymbol": item["tradingsymbol"],
        })
    return pd.DataFrame(rows), spot, "Zerodha Kite"


def levels(chain, spot):
    if chain.empty:
        return None

    data = chain.copy()
    data["open_interest"] = pd.to_numeric(data["open_interest"], errors="coerce").fillna(0)
    calls = data[data["instrument_type"] == "CE"]
    puts = data[data["instrument_type"] == "PE"]
    call_oi, put_oi = calls["open_interest"].sum(), puts["open_interest"].sum()
    pcr = float(put_oi / call_oi) if call_oi else None

    above = calls[calls["strike"] >= spot]
    below = puts[puts["strike"] <= spot]
    call_candidates = above if not above.empty else calls
    put_candidates = below if not below.empty else puts
    if call_candidates.empty or put_candidates.empty:
        return None
    call_wall = float(call_candidates.loc[call_candidates["open_interest"].idxmax(), "strike"])
    put_wall = float(put_candidates.loc[put_candidates["open_interest"].idxmax(), "strike"])

    call_by_strike = calls.groupby("strike")["open_interest"].sum()
    put_by_strike = puts.groupby("strike")["open_interest"].sum()
    strikes = sorted(set(call_by_strike.index) | set(put_by_strike.index))
    max_pain = min(
        strikes,
        key=lambda settlement: sum(
            oi * max(0, settlement - strike)
            for strike, oi in call_by_strike.items()
        ) + sum(
            oi * max(0, strike - settlement)
            for strike, oi in put_by_strike.items()
        ),
    )
    top_calls = calls.nlargest(10, "open_interest")[["strike", "open_interest"]].rename(
        columns={"strike": "Strike", "open_interest": "Open interest"}
    )
    top_puts = puts.nlargest(10, "open_interest")[["strike", "open_interest"]].rename(
        columns={"strike": "Strike", "open_interest": "Open interest"}
    )
    return {
        "pcr": pcr,
        "call_wall": call_wall,
        "put_wall": put_wall,
        "max_pain": float(max_pain),
        "top_calls": top_calls,
        "top_puts": top_puts,
    }
