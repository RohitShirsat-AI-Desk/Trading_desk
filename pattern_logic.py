"""Pattern matching for Nifty charts (pure logic, no Streamlit, no network).

Two searches:
  * Intraday: today's 5-minute chart so far vs the same stretch of every older session.
  * Weekly:   the last N weekly closes vs every older N-week window.

Similarity (0-100%), explained in plain words:
  Shape % : how closely the two price paths move together once both are put on the same scale
            (each path is centred and stretched to the same spread, so only the *shape* counts).
            Computed as 100 * (1 - RMSE/2) on those normalised paths; RMSE = sqrt(2 * (1 - correlation)).
            Correlation 0.875 is about 75%, 0.95 is about 84%, 1.0 is 100%, 0 is about 29%.
  Size %  : how similar the total up-down range is (smaller range / larger range).
  Overall : 80% shape + 20% size. A calm drift and a violent swing with the same outline score
            high on shape but are pulled down by size.

Matches describe what the market did before. They do not predict what it will do next.
"""
import numpy as np
import pandas as pd

SHAPE_WEIGHT = 0.8
SESSION_BARS = 75            # 09:15-15:30 in 5-minute bars
MIN_QUERY_BARS = 6           # 30 minutes; shorter than this is mostly noise
OPEN_T, CLOSE_T = "09:15", "15:29"


# ------------------------------ similarity -------------------------------
def _znorm(a):
    a = np.asarray(a, dtype=float)
    sd = a.std()
    if not np.isfinite(sd) or sd < 1e-12:
        return None
    return (a - a.mean()) / sd


def shape_similarity(a, b):
    """0-100. 100 = identical outline. Returns 0 if either path is perfectly flat."""
    za, zb = _znorm(a), _znorm(b)
    if za is None or zb is None or len(za) != len(zb):
        return 0.0
    rmse = float(np.sqrt(np.mean((za - zb) ** 2)))
    return float(np.clip(100.0 * (1.0 - rmse / 2.0), 0.0, 100.0))


def size_similarity(a, b):
    """0-100. Ratio of the two paths' high-to-low ranges."""
    ra, rb = float(np.ptp(a)), float(np.ptp(b))
    hi = max(ra, rb)
    if hi < 1e-12:
        return 100.0
    return 100.0 * min(ra, rb) / hi


def overall_similarity(a, b):
    sh, sz = shape_similarity(a, b), size_similarity(a, b)
    return SHAPE_WEIGHT * sh + (1 - SHAPE_WEIGHT) * sz, sh, sz


def rebase_pct(series, base):
    """Percent change from a base price."""
    return (np.asarray(series, dtype=float) / float(base) - 1.0) * 100.0


# ------------------------------ intraday ---------------------------------
def to_ist_naive(df):
    """Index in IST wall-clock time, no timezone (works for Yahoo and Kite output)."""
    df = df.copy()
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
    df.index = idx
    return df[~df.index.duplicated(keep="last")].sort_index()


def split_sessions(df):
    """{date: DataFrame(Open, Close)} for regular-hours bars, one entry per trading day."""
    if df is None or df.empty:
        return {}
    df = to_ist_naive(df).between_time(OPEN_T, CLOSE_T)
    out = {}
    for day, g in df.groupby(df.index.date):
        g = g.dropna(subset=["Close"])
        if len(g) >= MIN_QUERY_BARS:
            out[day] = g[["Open", "Close"]].astype(float)
    return out


def _session_path(g, k):
    """Percent path of the first k closes, measured from the session's opening price."""
    base = g["Open"].iloc[0]
    return rebase_pct(g["Close"].iloc[:k].to_numpy(), base), base


def is_complete(g):
    """A full regular session (09:15-15:30) has 75 five-minute bars."""
    return len(g) >= SESSION_BARS


def _next_day_change(sessions, order, day):
    """Next session's close vs this session's close, in percent (None for the latest day)."""
    i = order.index(day)
    if i + 1 >= len(order):
        return None
    return float((sessions[order[i + 1]]["Close"].iloc[-1] / sessions[day]["Close"].iloc[-1] - 1) * 100)


def match_intraday(sessions, query_day, threshold=75.0, top=5, bars=None):
    """Compare the first `bars` bars of query_day with the same bars of every other day.

    sessions: output of split_sessions. bars: how many bars to use (default: all the query day has,
    capped at a full session). Returns a dict with the query and the ranked matches (>= threshold)
    and the closest few below it, so the screen can say how near it got.
    """
    if query_day not in sessions:
        raise KeyError("Query day not in loaded data")
    q = sessions[query_day]
    k = min(len(q), SESSION_BARS) if bars is None else min(bars, len(q))
    if k < MIN_QUERY_BARS:
        return {"ok": False, "reason": f"Only {k} five-minute bars so far; need at least {MIN_QUERY_BARS} "
                                       f"({MIN_QUERY_BARS * 5} minutes) for a meaningful shape.", "k": k}
    qpath, qbase = _session_path(q, k)
    order = sorted(sessions)
    scored = []
    for day, g in sessions.items():
        if day == query_day or len(g) < k:
            continue
        path, base = _session_path(g, k)
        ov, sh, sz = overall_similarity(qpath, path)
        full = rebase_pct(g["Close"].to_numpy(), base)
        scored.append({
            "day": day, "overall": ov, "shape": sh, "size": sz, "path": full, "k": k,
            "move_so_far": float(full[k - 1]),
            "rest_of_day": float((g["Close"].iloc[-1] / g["Close"].iloc[k - 1] - 1) * 100) if len(g) > k else None,
            "day_change": float(full[-1]),
            "bars_total": len(g),
            "next_day_change": _next_day_change(sessions, order, day),
        })
    scored.sort(key=lambda r: r["overall"], reverse=True)
    hits = [r for r in scored if r["overall"] >= threshold][:top]
    return {"ok": True, "k": k, "query_day": query_day, "query_path": qpath, "query_base": qbase,
            "matches": hits, "closest": scored[:3], "n_compared": len(scored),
            "n_above": sum(1 for r in scored if r["overall"] >= threshold)}


def to_weekly(daily_or_weekly, already_weekly=True):
    """Weekly closes. If given daily data, resample to weeks ending Friday."""
    s = daily_or_weekly["Close"].dropna()
    s.index = pd.to_datetime(s.index)
    if getattr(s.index, "tz", None) is not None:
        s.index = s.index.tz_localize(None)
    if not already_weekly:
        s = s.resample("W-FRI").last().dropna()
    return s[~s.index.duplicated(keep="last")].sort_index()


def match_windows(close, window=26, threshold=75.0, top=5, horizon=12, min_gap=None):
    """Find older `window`-bar stretches that look like the latest `window` bars.

    close: pd.Series of closes (weekly). Windows overlapping the latest one are excluded; chosen
    matches are kept at least `min_gap` bars apart (default window/2) so you don't get five
    near-identical windows from the same episode. `horizon` bars after each match are returned
    ("what happened next"), fewer if the match is recent.
    """
    c = close.dropna()
    n = len(c)
    if n < window * 2 + 1:
        return {"ok": False, "reason": f"Need at least {window * 2 + 1} weekly bars; only {n} loaded."}
    min_gap = max(1, window // 2) if min_gap is None else min_gap
    vals = c.to_numpy(dtype=float)
    qpath = rebase_pct(vals[n - window:], vals[n - window])
    cands = []
    for s in range(0, n - window * 2 + 1):      # windows that end before the query window starts
        e = s + window
        path = rebase_pct(vals[s:e], vals[s])
        ov, sh, sz = overall_similarity(qpath, path)
        cands.append((ov, sh, sz, s, e))
    cands.sort(reverse=True)
    chosen, below = [], []
    for ov, sh, sz, s, e in cands:
        if any(abs(s - cs) < min_gap for _, _, _, cs, _ in chosen + below):
            continue
        (chosen if ov >= threshold else below).append((ov, sh, sz, s, e))
        if len(chosen) >= top and len(below) >= 3:
            break

    def pack(t):
        ov, sh, sz, s, e = t
        after_vals = vals[e - 1:e + horizon]    # starts at the window's last bar
        after = rebase_pct(after_vals, vals[e - 1])
        return {"start": c.index[s], "end": c.index[e - 1], "overall": ov, "shape": sh, "size": sz,
                "path": rebase_pct(vals[s:e], vals[s]), "after": after,
                "after_bars": len(after) - 1,
                "window_change": float((vals[e - 1] / vals[s] - 1) * 100),
                "after_change": float(after[-1]) if len(after) > 1 else None}

    return {"ok": True, "window": window, "horizon": horizon,
            "query_path": qpath, "query_start": c.index[n - window], "query_end": c.index[-1],
            "matches": [pack(t) for t in chosen[:top]], "closest": [pack(t) for t in below[:3]],
            "n_compared": len(cands), "n_above": sum(1 for t in cands if t[0] >= threshold)}


def summarize_after(matches, key):
    """Plain counts of what followed the matches. key: 'rest_of_day' or 'after_change'."""
    vals = [m[key] for m in matches if m.get(key) is not None]
    if not vals:
        return None
    up = sum(1 for v in vals if v > 0)
    return {"n": len(vals), "up": up, "down": len(vals) - up,
            "avg": float(np.mean(vals)), "median": float(np.median(vals))}


# --------------------- several consecutive sessions ------------------------
MAX_CALENDAR_GAP = 6


def bars_per_session(sessions):
    """The usual number of bars in a full session (75 for 5-minute, 7 for 1-hour)."""
    counts = pd.Series([len(g) for g in sessions.values()])
    return int(counts.mode().iloc[0]) if len(counts) else 0


def complete_days(sessions):
    """(sorted list of full sessions, bars per full session)."""
    bps = bars_per_session(sessions)
    return sorted(d for d, g in sessions.items() if len(g) == bps), bps


def _consecutive(days, pos, ok_gap=MAX_CALENDAR_GAP):
    for a, b in zip(days, days[1:]):
        if pos[b] - pos[a] != 1 or (b - a).days > ok_gap:
            return False
    return True


def _window_path(sessions, days):
    closes = np.concatenate([sessions[d]["Close"].to_numpy() for d in days])
    base = float(sessions[days[0]]["Open"].iloc[0])
    return rebase_pct(closes, base), base


def match_days(sessions, end_day, n_days=3, follow=2, threshold=75.0, top=5):
    """Find older runs of `n_days` consecutive full sessions that look like the run ending on end_day.

    The whole run is one continuous path (overnight gaps included), measured from the run's first
    open. Chosen matches never overlap the query run and are kept at least n_days apart.
    For each match, the next `follow` full sessions are returned (fewer if the match is recent).
    """
    cd, bps = complete_days(sessions)
    alld = sorted(sessions)
    pos = {d: i for i, d in enumerate(alld)}
    if end_day not in cd:
        return {"ok": False, "reason": "That day is not a full session."}
    i0 = cd.index(end_day) - n_days + 1
    if i0 < 0 or not _consecutive(cd[i0:i0 + n_days], pos):
        return {"ok": False, "reason": f"No {n_days} consecutive full sessions end on that day in the loaded data."}
    qdays = cd[i0:i0 + n_days]
    qpath, _ = _window_path(sessions, qdays)
    cands = []
    for i in range(0, len(cd) - n_days + 1):
        if i + n_days <= i0 or i >= i0 + n_days:
            days = cd[i:i + n_days]
            if not _consecutive(days, pos):
                continue
            path, base = _window_path(sessions, days)
            ov, sh, sz = overall_similarity(qpath, path)
            cands.append((ov, sh, sz, i, days, path, base))
    cands.sort(key=lambda t: t[0], reverse=True)
    chosen, below = [], []
    for t in cands:
        if any(abs(t[3] - u[3]) < n_days for u in chosen + below):
            continue
        (chosen if t[0] >= threshold else below).append(t)
        if len(chosen) >= top and len(below) >= 3:
            break

    def pack(t):
        ov, sh, sz, _, days, path, base = t
        last_close = float(sessions[days[-1]]["Close"].iloc[-1])
        nxt, p = [], pos[days[-1]]
        while len(nxt) < follow and p + 1 < len(alld):
            d, prev = alld[p + 1], alld[p]
            if len(sessions[d]) != bps or (d - prev).days > MAX_CALENDAR_GAP:
                break
            nxt.append(d)
            p += 1
        closes = [float(sessions[d]["Close"].iloc[-1]) for d in nxt]
        cum = [(c / last_close - 1) * 100 for c in closes]
        step = [(c / q - 1) * 100 for c, q in zip(closes, [last_close] + closes[:-1])]
        after_path = np.concatenate([sessions[d]["Close"].to_numpy() for d in nxt]) if nxt else np.array([])
        return {"days": days, "start": days[0], "end": days[-1], "overall": ov, "shape": sh, "size": sz,
                "path": path, "full": np.concatenate([path, rebase_pct(after_path, base)]),
                "after_days": nxt, "after_step": step, "after_cum": cum,
                "window_change": float(path[-1])}

    return {"ok": True, "n_days": n_days, "follow": follow, "bps": bps, "query_days": qdays,
            "query_path": qpath, "matches": [pack(t) for t in chosen[:top]],
            "closest": [pack(t) for t in below[:3]], "n_compared": len(cands),
            "n_above": sum(1 for t in cands if t[0] >= threshold)}


def summarize_days(matches, follow):
    """Per look-ahead day: how many matches had data, how many closed above the end of the run,
    and the average close-to-close move that day. Describes the past only."""
    rows = []
    for i in range(follow):
        steps = [m["after_step"][i] for m in matches if len(m["after_step"]) > i]
        cums = [m["after_cum"][i] for m in matches if len(m["after_cum"]) > i]
        if not steps:
            continue
        rows.append({"day": i + 1, "n": len(steps), "up": sum(1 for c in cums if c > 0),
                     "avg_step": float(np.mean(steps)), "avg_cum": float(np.mean(cums)),
                     "lo_cum": float(min(cums)), "hi_cum": float(max(cums))})
    return rows


def baseline_forward_days(sessions, follow):
    """Change over the next `follow` full sessions, for every full session (the usual rate)."""
    cd, bps = complete_days(sessions)
    alld = sorted(sessions)
    pos = {d: i for i, d in enumerate(alld)}
    out = []
    for day in cd:
        p, last = pos[day], day
        for _ in range(follow):
            if p + 1 >= len(alld):
                break
            next_day = alld[p + 1]
            if len(sessions[next_day]) != bps or (next_day - last).days > MAX_CALENDAR_GAP:
                break
            p, last = p + 1, next_day
        else:
            out.append(
                (float(sessions[alld[p]]["Close"].iloc[-1])
                 / float(sessions[day]["Close"].iloc[-1]) - 1) * 100
            )
    return out


def baseline_forward_bars(close, bars):
    """Change over the next `bars` bars for every bar of a weekly (or other) close series."""
    c = close.dropna()
    return list(((c.shift(-bars) / c - 1) * 100).dropna())


def outlook(outcomes, baseline=None):
    """Summarize what followed historical matches relative to the usual rate, not as a forecast."""
    values = np.asarray([x for x in outcomes if x is not None and np.isfinite(x)], dtype=float)
    n = len(values)
    if n == 0:
        return None
    up = int((values > 0).sum())
    result = {
        "n": n,
        "up": up,
        "share_up": up / n,
        "median": float(np.median(values)),
        "mean": float(values.mean()),
        "lo": float(values.min()),
        "hi": float(values.max()),
        "q25": float(np.percentile(values, 25)) if n >= 4 else None,
        "q75": float(np.percentile(values, 75)) if n >= 4 else None,
    }
    result["confidence"] = (
        "Very low (fewer than 5 cases)" if n < 5
        else "Low (5 to 9 cases)" if n < 10
        else "Moderate (10 or more cases)"
    )
    base_values = baseline if baseline is not None else []
    base = np.asarray([x for x in base_values if x is not None and np.isfinite(x)], dtype=float)
    result["base_n"] = len(base)
    result["base_up"] = float((base > 0).mean()) if len(base) else None
    result["base_median"] = float(np.median(base)) if len(base) else None
    if n < 5 or result["base_up"] is None:
        result["lean"] = "unclear"
    elif result["share_up"] - result["base_up"] >= 0.2:
        result["lean"] = "higher"
    elif result["base_up"] - result["share_up"] >= 0.2:
        result["lean"] = "lower"
    else:
        result["lean"] = "similar"
    return result
