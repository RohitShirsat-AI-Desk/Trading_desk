"""Nifty option-chain levels: call/put OI walls, max pain and PCR.
Data: Zerodha Kite when connected (reliable), else NSE India's public endpoint (often blocked
from cloud servers). No UI code here. OI-based levels are context, not guarantees."""
import datetime as dt
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

import greeks as gk

IST = ZoneInfo("Asia/Kolkata")
NSE_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/120 Safari/537.36",
               "Accept": "application/json", "Accept-Language": "en-US,en;q=0.9",
               "Referer": "https://www.nseindia.com/option-chain"}
_LOTS = {}   # underlying name -> lot size, from the same download
_INSTR = {}  # (date) -> DataFrame of NIFTY option contracts, refreshed once a day


def fetch_nse(symbol="NIFTY"):
    s = requests.Session()
    s.headers.update(NSE_HEADERS)
    s.get("https://www.nseindia.com/option-chain", timeout=10)
    r = s.get(f"https://www.nseindia.com/api/option-chain-indices?symbol={symbol}", timeout=15)
    r.raise_for_status()
    rec = r.json()["records"]
    rows = []
    for d in rec["data"]:
        ce, pe = d.get("CE") or {}, d.get("PE") or {}
        rows.append({"expiry": dt.datetime.strptime(d["expiryDate"], "%d-%b-%Y").date(),
                     "strike": float(d["strikePrice"]),
                     "ce_oi": float(ce.get("openInterest", 0) or 0),
                     "pe_oi": float(pe.get("openInterest", 0) or 0),
                     "ce_ltp": ce.get("lastPrice"), "pe_ltp": pe.get("lastPrice"),
                     "ce_iv": ce.get("impliedVolatility"), "pe_iv": pe.get("impliedVolatility"),
                     "ce_chg": ce.get("changeinOpenInterest"), "pe_chg": pe.get("changeinOpenInterest")})
    return pd.DataFrame(rows), float(rec.get("underlyingValue") or 0), "NSE India"


def _instruments(kite):
    today = dt.datetime.now(IST).date()
    if today not in _INSTR:
        df = pd.DataFrame(kite.instruments("NFO"))
        _LOTS.clear()
        if {"name", "lot_size"}.issubset(df.columns):
            for name, lot in df[["name", "lot_size"]].dropna().drop_duplicates("name").itertuples(index=False):
                _LOTS[name] = int(lot)
        df = df[(df["name"] == "NIFTY") & (df["instrument_type"].isin(["CE", "PE"]))]
        _INSTR.clear()
        _INSTR[today] = df[["tradingsymbol", "expiry", "strike", "instrument_type"]].copy()
    return _INSTR[today]


def fetch_kite(kite, width=1500):
    """Nearest-expiry chain within +/- width points of spot, using Kite quotes (OI)."""
    spot = float(kite.quote(["NSE:NIFTY 50"])["NSE:NIFTY 50"]["last_price"])
    inst = _instruments(kite)
    today = dt.datetime.now(IST).date()
    expiry = min(e for e in inst["expiry"].unique() if e >= today)
    sel = inst[(inst["expiry"] == expiry) & ((inst["strike"] - spot).abs() <= width)]
    syms = ["NFO:" + t for t in sel["tradingsymbol"]]
    q = {}
    for i in range(0, len(syms), 400):
        q.update(kite.quote(syms[i:i + 400]))
    rows = {}
    nan = float("nan")
    for r in sel.itertuples():
        d = rows.setdefault(r.strike, {"expiry": expiry, "strike": float(r.strike), "ce_oi": 0.0, "pe_oi": 0.0,
                                       "ce_ltp": nan, "pe_ltp": nan, "ce_iv": nan, "pe_iv": nan,
                                       "ce_chg": nan, "pe_chg": nan})
        side = "ce" if r.instrument_type == "CE" else "pe"
        qd = q.get("NFO:" + r.tradingsymbol) or {}
        d[side + "_oi"] = float(qd.get("oi", 0) or 0)
        d[side + "_ltp"] = float(qd.get("last_price", nan) or nan)
    return pd.DataFrame(rows.values()), spot, "Zerodha Kite"


def get_chain(kite_data=None):
    """Returns (DataFrame[expiry,strike,ce_oi,pe_oi], spot, source). Kite first, then NSE."""
    errors = []
    if kite_data is not None:
        try:
            return fetch_kite(kite_data.kite)
        except Exception as e:
            errors.append(f"Kite: {type(e).__name__}: {e}")
    try:
        return fetch_nse()
    except Exception as e:
        errors.append(f"NSE: {type(e).__name__}: {e}")
    raise RuntimeError("; ".join(errors))


def levels(df, spot):
    """Walls, max pain and PCR for ONE expiry's rows."""
    d = df[(df["ce_oi"] + df["pe_oi"]) > 0].sort_values("strike")
    if d.empty:
        return None
    above, below = d[d["strike"] >= spot], d[d["strike"] <= spot]
    call_pool = above if len(above) and above["ce_oi"].sum() > 0 else d
    put_pool = below if len(below) and below["pe_oi"].sum() > 0 else d
    k, ce, pe = d["strike"].to_numpy(), d["ce_oi"].to_numpy(), d["pe_oi"].to_numpy()
    pain = [(ce * np.maximum(0, K - k)).sum() + (pe * np.maximum(0, k - K)).sum() for K in k]
    ce_sum = d["ce_oi"].sum()
    return {"call_wall": float(call_pool.loc[call_pool["ce_oi"].idxmax(), "strike"]),
            "put_wall": float(put_pool.loc[put_pool["pe_oi"].idxmax(), "strike"]),
            "max_pain": float(k[int(np.argmin(pain))]),
            "pcr": float(d["pe_oi"].sum() / ce_sum) if ce_sum else None,
            "top_calls": d.nlargest(3, "ce_oi")[["strike", "ce_oi"]].reset_index(drop=True),
            "top_puts": d.nlargest(3, "pe_oi")[["strike", "pe_oi"]].reset_index(drop=True),
            "spot": float(spot)}


def lot_sizes(kite):
    """{underlying: lot size} for every F&O underlying, from Kite's instrument list (cached daily)."""
    _instruments(kite)
    return dict(_LOTS)


def fill_iv(df, spot, expiry, rate=0.065, now=None):
    """Fill missing implied vols (in %) from option prices using Black-Scholes."""
    d = df.copy()
    T = gk.time_to_expiry(expiry, now)
    for side, kind in (("ce", "CE"), ("pe", "PE")):
        for i, row in d.iterrows():
            cur = row.get(side + "_iv")
            ltp = row.get(side + "_ltp")
            if (cur is None or pd.isna(cur) or cur == 0) and ltp and not pd.isna(ltp):
                iv = gk.implied_vol(float(ltp), spot, float(row["strike"]), T, rate, kind)
                d.loc[i, side + "_iv"] = iv * 100 if iv else float("nan")
    return d


def apply_snapshot(df, snap, today_iso, expiry_iso, hm):
    """OI change. NSE gives it vs the previous close; for Kite we compare with the first snapshot
    taken today. Returns (df_with_changes, new_snapshot_or_None, note)."""
    d = df.copy()
    for c in ("ce_chg", "pe_chg"):
        if c not in d:
            d[c] = float("nan")
    if d["ce_chg"].notna().any() or d["pe_chg"].notna().any():
        return d, None, "vs previous close (NSE)"
    key = lambda s: f"{s:g}"
    cur = {key(s): [float(a), float(b)] for s, a, b in zip(d["strike"], d["ce_oi"], d["pe_oi"])}
    if snap and snap.get("date") == today_iso and snap.get("expiry") == expiry_iso:
        base = snap["oi"]
        d["ce_chg"] = [cur[key(s)][0] - base[key(s)][0] if key(s) in base else float("nan") for s in d["strike"]]
        d["pe_chg"] = [cur[key(s)][1] - base[key(s)][1] if key(s) in base else float("nan") for s in d["strike"]]
        return d, None, f"since the {snap['time']} snapshot taken today"
    return d, {"date": today_iso, "expiry": expiry_iso, "time": hm, "oi": cur}, \
        "snapshot saved now; OI change appears from the next refresh"


def oi_window(df, spot, n=12):
    """Rows for the n strikes either side of the strike nearest to spot."""
    d = df.sort_values("strike").reset_index(drop=True)
    i = int((d["strike"] - spot).abs().idxmin())
    return d.iloc[max(i - n, 0): i + n + 1]
