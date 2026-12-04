"""Nifty futures open interest (OI) for the Pattern match charts. Pure logic, no Streamlit.

OI is shown beside the price chart and is NEVER used to decide which charts match.

How the series is built (and its limits):
  * Kite serves candle history, including OI, only for contracts that are still listed, so OI exists
    for roughly the last 2-3 months. Older matches simply have no OI panel.
  * For each day we add up the OI of the two nearest-expiry contracts still trading that day (near +
    next month). Adding them avoids the artificial OI drop when positions roll from one month to the next.
  * A bar-to-bar OI change is only computed between bars that include the same set of contracts, so the
    day the set changes (a new contract becomes 'next month') contributes zero, not a fake jump.
"""
import numpy as np
import pandas as pd

LAKH = 1e5            # OI is in units (quantity); 1 lakh = 100,000
MIN_PRICE_MOVE = 0.05   # % below which price is treated as flat
MIN_OI_MOVE = 0.5       # % below which OI is treated as little changed


def combine_contracts(raw):
    """raw: {expiry_date: DataFrame(index = naive IST timestamps, column 'oi')}.
    Returns DataFrame(index=timestamps, columns oi, key, doi) or an empty frame."""
    empty = pd.DataFrame(columns=["oi", "key", "doi"], dtype=float)
    raw = {e: df for e, df in (raw or {}).items() if df is not None and len(df)}
    if not raw:
        return empty
    expiries = sorted(raw)
    by_day = {e: {d: g["oi"] for d, g in df.groupby(df.index.date)} for e, df in raw.items()}
    days = sorted({d for e in expiries for d in by_day[e]})
    parts = []
    for d in days:
        live = [e for e in expiries if e >= d][:2]            # near + next month trading that day
        cols = {str(e): by_day[e][d] for e in live if d in by_day[e]}
        if not cols:
            continue
        wide = pd.DataFrame(cols).sort_index()
        parts.append(pd.DataFrame({"oi": wide.sum(axis=1, min_count=1),
                                   "key": wide.notna().apply(lambda r: ",".join(c for c in wide.columns if r[c]), axis=1)}))
    if not parts:
        return empty
    out = pd.concat(parts).sort_index()
    out = out[~out.index.duplicated(keep="last")]
    out["doi"] = out["oi"].diff()
    out.loc[out["key"] != out["key"].shift(), "doi"] = np.nan   # set of contracts changed: not comparable
    return out


def window_oi(oi_df, sessions, days, limit=None, max_missing=0.05):
    """Cumulative change in futures OI across the given sessions, aligned to their price bars.

    Returns {'cum': array in lakh, 'start': OI level at the start (lakh), 'change': total change (lakh),
    'change_pct': % of the starting level} or None if OI is missing for more than max_missing of the bars.
    limit: use only the first `limit` bars (for a part-day comparison).
    """
    if oi_df is None or len(oi_df) == 0 or not days:
        return None
    idx = pd.DatetimeIndex(np.concatenate([sessions[d].index.values for d in days]))
    if limit is not None:
        idx = idx[:limit]
    lvl = oi_df["oi"].reindex(idx)
    if lvl.isna().mean() > max_missing or lvl.notna().sum() == 0:
        return None
    doi = oi_df["doi"].reindex(idx).fillna(0.0)
    doi.iloc[0] = 0.0                                   # change is measured from the first bar
    cum = doi.cumsum().to_numpy()
    start = float(lvl.dropna().iloc[0])
    return {"cum": cum / LAKH, "start": start / LAKH, "change": float(cum[-1]) / LAKH,
            "change_pct": float(cum[-1]) / start * 100.0 if start else 0.0}


def window_oi_with_after(oi_df, sessions, days, after_days, limit=None):
    """OI for the run plus the sessions that followed; falls back to the run alone if the later days lack OI."""
    full = window_oi(oi_df, sessions, list(days) + list(after_days)) if after_days else None
    if full is not None:
        return full
    return window_oi(oi_df, sessions, days, limit)


def reading(price_pct, oi_pct):
    """Common descriptive label for price vs OI direction. A description of what happened, not a signal."""
    if price_pct is None or oi_pct is None:
        return None
    if abs(price_pct) < MIN_PRICE_MOVE or abs(oi_pct) < MIN_OI_MOVE:
        return "Price or OI barely moved"
    if price_pct > 0 and oi_pct > 0:
        return "Price up, OI up (fresh long positions)"
    if price_pct < 0 and oi_pct > 0:
        return "Price down, OI up (fresh short positions)"
    if price_pct > 0 and oi_pct < 0:
        return "Price up, OI down (short covering)"
    return "Price down, OI down (long unwinding)"
