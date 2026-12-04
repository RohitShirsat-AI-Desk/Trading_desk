"""Logic behind the Today screen (no UI code): market state, guardrail status, suggestion text."""
import datetime as dt

GUARD_DEFAULTS = {"loss_limit": 0.0, "max_trades_normal": 5, "max_trades_caution": 3}


def market_state(now):
    """'open' / 'pre' / 'closed' by clock only. NSE holidays are not detected."""
    if now.weekday() >= 5:
        return "closed"
    t = now.time()
    if dt.time(9, 0) <= t < dt.time(9, 15):
        return "pre"
    return "open" if dt.time(9, 15) <= t <= dt.time(15, 30) else "closed"


def compute_status(trades_df, checklist, guard, label, today_iso, n_items):
    """Today's trade count, realised P&L, loss-limit use, checklist progress and gate reasons.
    P&L counts closed trades dated today (the log stores the trade date, not the exit date)."""
    n_today, pnl_today = 0, 0.0
    if trades_df is not None and len(trades_df) and "date" in trades_df:
        td = trades_df[trades_df["date"].dt.strftime("%Y-%m-%d") == today_iso]
        n_today = len(td)
        closed = td.dropna(subset=["pnl"])
        pnl_today = float(closed["pnl"].sum()) if len(closed) else 0.0
    done = sum(1 for i in range(n_items) if (checklist or {}).get(f"pre{i}"))
    limit = float(guard.get("loss_limit") or 0)
    if label == "NORMAL":
        max_trades = int(guard["max_trades_normal"])
    else:
        max_trades = int(guard["max_trades_caution"])
        if label == "HIGH CAUTION":
            max_trades = min(max_trades, 2)
    used = max(0.0, -pnl_today)
    reasons = []
    if limit and used >= limit:
        reasons.append("Daily loss limit reached")
    if n_today >= max_trades:
        reasons.append(f"Max trades for today reached ({max_trades})")
    if done < n_items:
        reasons.append(f"Pre-trade checklist incomplete ({done} of {n_items})")
    return {"trades_today": n_today, "pnl_today": pnl_today, "loss_used": used, "loss_limit": limit,
            "max_trades": max_trades, "checklist_done": done, "checklist_total": n_items,
            "reasons": reasons, "blocked": bool(reasons)}


def suggestion(label, guard):
    mtn, mtc = int(guard["max_trades_normal"]), int(guard["max_trades_caution"])
    if label == "NORMAL":
        return f"Normal size, up to {mtn} trades. Follow your plan."
    if label == "MODERATE CAUTION":
        return f"Suggested: half size, max {mtc} trades."
    return f"Suggested: quarter size or sit out; if you trade, max {min(mtc, 2)} trades."


def manual_fii_dict(m, today, max_age_days=4):
    """Turn manually entered FII/DII flows into the same shape the NSE fetch returns.
    Returns None if nothing usable or the entry is older than max_age_days."""
    if not m:
        return None
    try:
        d = dt.date.fromisoformat(m["date"])
        if (today - d).days > max_age_days or d > today:
            return None
        label = f"{d:%d-%b-%Y}"
        return {"FII/FPI": {"date": label, "net": float(m["fii"])}, "DII": {"date": label, "net": float(m["dii"])}}
    except (KeyError, TypeError, ValueError):
        return None
