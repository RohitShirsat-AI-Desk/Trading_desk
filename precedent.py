"""'What happened last time': your own closed trades in conditions like today's (no UI code)."""
import pandas as pd

import journal_logic as jl


def vix_band(v, elevated=18.0, high=22.0):
    if v is None or pd.isna(v):
        return "unknown"
    return "low" if v < 13 else "normal" if v < elevated else "elevated" if v < high else "high"


def _stats(g):
    return {"n": int(len(g)), "win_rate": float((g["pnl"] > 0).mean() * 100) if len(g) else 0.0,
            "avg_pnl": float(g["pnl"].mean()) if len(g) else 0.0,
            "avg_r": float(g["r"].mean()) if len(g) and g["r"].notna().any() else None,
            "total_pnl": float(g["pnl"].sum()) if len(g) else 0.0}


def find_precedents(df, ctx, setup, itype, elevated=18.0, high=22.0, min_n=5):
    """Match past closed trades to today's conditions, most specific first."""
    if df is None or df.empty:
        return None
    c = jl.closed(df)
    if c.empty:
        return None
    c = c.copy()
    c["band"] = c["vix"].apply(lambda v: vix_band(v, elevated, high)) if "vix" in c else "unknown"
    caution = (ctx or {}).get("caution")
    band = vix_band((ctx or {}).get("vix"), elevated, high)
    s = c["setup"] == setup
    tiers = [(f"{setup}, on '{caution}' days, same instrument type", s & (c["caution"] == caution) & (c["itype"] == itype)),
             (f"{setup}, on '{caution}' days", s & (c["caution"] == caution)),
             (f"{setup}, with VIX in the '{band}' band", s & (c["band"] == band) if band != "unknown" else s & False),
             (f"{setup}, in any conditions", s),
             (f"any setup, on '{caution}' days", c["caution"] == caution)]
    rows = [{"label": lab, **_stats(c[m])} for lab, m in tiers]
    pick = next((t for t in rows if t["n"] >= min_n), None)
    thin = pick is None
    if thin:
        pick = max(rows, key=lambda t: t["n"])
        if pick["n"] == 0:
            return {"tiers": rows, "headline": None, "overall": _stats(c), "thin": True, "mistake": None}
    mask = dict(tiers)[pick["label"]]
    grp = c[mask]
    losers = grp[grp["pnl"] < 0]
    bad = losers[losers["mistake"] != "None"]["mistake"].value_counts()
    mistake = (bad.index[0], int(bad.iloc[0]), int(len(losers))) if len(bad) else None
    return {"tiers": rows, "headline": pick, "overall": _stats(c), "thin": thin, "mistake": mistake}
