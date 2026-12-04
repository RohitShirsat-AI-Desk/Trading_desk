"""Black-Scholes pricing, Greeks, implied volatility and multi-leg strategy maths (no UI code).
Simplifications: European options, constant volatility, no dividend yield. Good for orientation,
not for exact broker margins or fills."""
import datetime as dt
import math
from zoneinfo import ZoneInfo

import numpy as np

IST = ZoneInfo("Asia/Kolkata")


def _cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _pdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def time_to_expiry(expiry, now=None):
    """Years from now to 15:30 IST on the expiry date (calendar-day convention), never negative."""
    now = now or dt.datetime.now(IST)
    end = dt.datetime.combine(expiry, dt.time(15, 30), tzinfo=IST)
    return max((end - now).total_seconds(), 0.0) / (365 * 86400)


def bs_price(S, K, T, r, sigma, kind):
    intrinsic = max(S - K, 0.0) if kind == "CE" else max(K - S, 0.0)
    if T <= 0 or sigma <= 0:
        return intrinsic
    sq = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / sq
    d2 = d1 - sq
    if kind == "CE":
        return S * _cdf(d1) - K * math.exp(-r * T) * _cdf(d2)
    return K * math.exp(-r * T) * _cdf(-d2) - S * _cdf(-d1)


def greeks(S, K, T, r, sigma, kind):
    """delta, gamma, theta per calendar day, vega per 1 volatility point (per option unit)."""
    if T <= 0 or sigma <= 0:
        delta = (1.0 if S > K else 0.0) if kind == "CE" else (-1.0 if S < K else 0.0)
        return {"delta": delta, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    sqT = math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * sqT)
    d2 = d1 - sigma * sqT
    common = -S * _pdf(d1) * sigma / (2 * sqT)
    if kind == "CE":
        delta, theta = _cdf(d1), common - r * K * math.exp(-r * T) * _cdf(d2)
    else:
        delta, theta = _cdf(d1) - 1, common + r * K * math.exp(-r * T) * _cdf(-d2)
    return {"delta": delta, "gamma": _pdf(d1) / (S * sigma * sqT),
            "theta": theta / 365, "vega": S * _pdf(d1) * sqT / 100}


def implied_vol(price, S, K, T, r, kind):
    """Annualised IV as a fraction (0.15 = 15%), by bisection. None if the price is impossible."""
    if price is None or price <= 0 or T <= 0 or S <= 0 or K <= 0:
        return None
    lo, hi = 0.005, 5.0
    if price < bs_price(S, K, T, r, lo, kind) - 1e-6 or price > bs_price(S, K, T, r, hi, kind):
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if bs_price(S, K, T, r, mid, kind) < price:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ------------------------------ strategies -------------------------------
# A leg: {"sign": +1 buy / -1 sell, "kind": "CE"|"PE"|"FUT", "strike": float,
#         "premium": entry price, "qty": units (lots x lot size), "iv": optional fraction}

def payoff_expiry(legs, spots):
    spots = np.asarray(spots, dtype=float)
    total = np.zeros_like(spots)
    for l in legs:
        if l["kind"] == "FUT":
            v = spots - l["premium"]
        elif l["kind"] == "CE":
            v = np.maximum(spots - l["strike"], 0) - l["premium"]
        else:
            v = np.maximum(l["strike"] - spots, 0) - l["premium"]
        total += l["sign"] * l["qty"] * v
    return total


def value_now(legs, spots, T, r, default_iv):
    out = []
    for s in np.asarray(spots, dtype=float):
        tot = 0.0
        for l in legs:
            if l["kind"] == "FUT":
                tot += l["sign"] * l["qty"] * (s - l["premium"])
            else:
                tot += l["sign"] * l["qty"] * (bs_price(s, l["strike"], T, r, l.get("iv") or default_iv, l["kind"]) - l["premium"])
        out.append(tot)
    return np.array(out)


def net_greeks(legs, S, T, r, default_iv):
    g = {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    for l in legs:
        if l["kind"] == "FUT":
            g["delta"] += l["sign"] * l["qty"]
            continue
        one = greeks(S, l["strike"], T, r, l.get("iv") or default_iv, l["kind"])
        for k in g:
            g[k] += l["sign"] * l["qty"] * one[k]
    return g


def net_premium(legs):
    """Positive = net credit received, negative = net debit paid (options only)."""
    return sum(-l["sign"] * l["premium"] * l["qty"] for l in legs if l["kind"] != "FUT")


def breakevens(spots, pnl):
    out = []
    for i in range(1, len(spots)):
        a, b = pnl[i - 1], pnl[i]
        if a == 0:
            out.append(float(spots[i - 1]))
        elif a * b < 0:
            out.append(float(spots[i - 1] + (spots[i] - spots[i - 1]) * (-a) / (b - a)))
    return sorted(set(round(x, 2) for x in out))


def summarize(legs, ref_spot):
    """Max profit / loss over spot 0..2x reference, flagging unlimited tails. Returns dict."""
    spots = np.linspace(0, 2 * ref_spot, 4001)
    pnl = payoff_expiry(legs, spots)
    tail = pnl[-1] - pnl[-2]
    return {"max_profit": None if tail > 1e-9 else float(pnl.max()),
            "max_loss": None if tail < -1e-9 else float(pnl.min()),
            "unlimited_profit": tail > 1e-9, "unlimited_loss": tail < -1e-9,
            "breakevens": breakevens(spots, pnl)}


def preset_legs(name, atm, step, width_steps, iv, T, r):
    """Template legs (1 lot each) around the ATM strike, priced with Black-Scholes at the given IV."""
    w = step * max(int(width_steps), 1)
    templates = {
        "Long straddle": [(+1, "CE", 0), (+1, "PE", 0)],
        "Short straddle": [(-1, "CE", 0), (-1, "PE", 0)],
        "Long strangle": [(+1, "CE", w), (+1, "PE", -w)],
        "Short strangle": [(-1, "CE", w), (-1, "PE", -w)],
        "Bull call spread": [(+1, "CE", 0), (-1, "CE", w)],
        "Bear put spread": [(+1, "PE", 0), (-1, "PE", -w)],
        "Iron condor": [(-1, "PE", -w), (+1, "PE", -2 * w), (-1, "CE", w), (+1, "CE", 2 * w)],
        "Iron butterfly": [(-1, "CE", 0), (-1, "PE", 0), (+1, "CE", w), (+1, "PE", -w)],
    }
    legs = []
    for sign, kind, off in templates.get(name, []):
        k = float(atm + off)
        prem = round(bs_price(atm, k, T, r, iv, kind) / 0.05) * 0.05
        legs.append({"sign": sign, "kind": kind, "strike": k, "premium": round(prem, 2), "qty": 1})
    return legs


def iv_stats(series, current=None):
    """Percentile and rank of the current level within a history (e.g. India VIX closes)."""
    s = np.asarray([x for x in series if x == x], dtype=float)
    if len(s) < 20:
        return None
    cur = float(s[-1] if current is None else current)
    lo, hi = float(s.min()), float(s.max())
    return {"percentile": float((s < cur).mean() * 100), "rank": (cur - lo) / (hi - lo) * 100 if hi > lo else 50.0,
            "low": lo, "high": hi, "current": cur, "n": len(s)}
