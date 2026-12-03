"""Instrument/contract helpers for the trade log (no UI code): names, validation, default expiries."""
import calendar
import datetime as dt

INSTRUMENT_TYPES = ["Equity / cash", "Futures", "Options"]
INDEX_UNDERLYINGS = ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX"]


def contract_name(itype, underlying, expiry=None, strike=None, option_type=None):
    u = underlying.strip().upper()
    if itype == "Futures":
        return f"{u} FUT {expiry:%d%b%y}".upper()
    if itype == "Options":
        return f"{u} {strike:g} {option_type} {expiry:%d%b%y}".upper()
    return u


def build_contract(itype, underlying, expiry=None, strike=None, option_type=None, lots=None, lot_size=None):
    d = {"type": itype, "underlying": underlying.strip().upper()}
    if expiry:
        d["expiry"] = expiry.isoformat()
    if itype == "Options":
        d["strike"], d["option_type"] = float(strike), option_type
    if lots:
        d["lots"], d["lot_size"] = int(lots), int(lot_size)
    return d


def validate(itype, direction, stop, underlying, trade_date, expiry=None, strike=None):
    """Return an error message, or None if the contract details are fine."""
    if not underlying.strip():
        return "Enter the symbol or underlying."
    if itype != "Equity / cash" and expiry and expiry < trade_date:
        return "The expiry is before the trade date."
    if itype == "Options":
        if not strike or strike <= 0:
            return "Enter the strike price."
        if direction == "Short" and not stop:
            return ("Selling options can lose far more than the premium. Enter a stop loss "
                    "(a premium level at which you will exit).")
    return None


def _last_weekday(year, month, wd):
    d = dt.date(year, month, calendar.monthrange(year, month)[1])
    while d.weekday() != wd:
        d -= dt.timedelta(days=1)
    return d


def default_expiry(itype, underlying, today, wd):
    """A prefill only: weekly for NIFTY options, otherwise the month's last expiry weekday.
    Always check the actual contract; exchanges change expiry days and holiday shifts apply."""
    if itype == "Options" and underlying.strip().upper() == "NIFTY":
        return today + dt.timedelta(days=(wd - today.weekday()) % 7)
    d = _last_weekday(today.year, today.month, wd)
    if d < today:
        y, m = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
        d = _last_weekday(y, m, wd)
    return d


def itype_of(ctx):
    return ((ctx or {}).get("contract") or {}).get("type") or "Unspecified"
