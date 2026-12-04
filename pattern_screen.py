"""Pattern Match tab: finds older Nifty charts that look like the current one.
Intraday (5-minute) and weekly. Describes history only; gives no buy/sell signals."""
import datetime as dt
import time

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

import nifty_daily_brief as nb
import pattern_logic as pl
import pattern_oi as po

BLUE, GREY, AMBER = "#4C8DFF", "#98A2B3", "#E8B04A"
KITE_SYMBOL = "NSE:NIFTY 50"
YAHOO_SYMBOL = "^NSEI"


def _kite_chunks(kite_data, interval, start, end, step_days, sleep=0.4):
    """Kite limits how many days one historical call can return, so fetch in pieces."""
    token = kite_data.kite.quote([KITE_SYMBOL])[KITE_SYMBOL]["instrument_token"]
    frames, cur = [], start
    while cur < end:
        nxt = min(cur + dt.timedelta(days=step_days), end)
        rows = kite_data.kite.historical_data(token, cur, nxt, interval)
        if rows:
            frames.append(pd.DataFrame(rows))
        cur = nxt + dt.timedelta(seconds=1)
        time.sleep(sleep)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames)
    df.index = pd.to_datetime(df["date"])
    df = df.rename(columns={"open": "Open", "high": "High", "low": "Low", "close": "Close"})
    return df[["Open", "High", "Low", "Close"]]


@st.cache_data(ttl=600, show_spinner="Loading 5-minute history...")
def load_intraday(_kite, years, bucket):
    """(DataFrame, source_label, note). Kite when logged in (years of history), else Yahoo (~60 days)."""
    if _kite is not None:
        try:
            end = dt.datetime.now()
            df = _kite_chunks(_kite, "5minute", end - dt.timedelta(days=int(365 * years)), end, 90)
            if len(df):
                return df, "Zerodha Kite", ""
        except Exception as e:
            note = f"Kite history failed ({type(e).__name__}); used Yahoo (about 60 days)."
            h, _ = nb.yahoo_history(YAHOO_SYMBOL, "60d", "5m")
            return h, "Yahoo Finance", note
    h, _ = nb.yahoo_history(YAHOO_SYMBOL, "60d", "5m")
    return h, "Yahoo Finance", "Yahoo keeps only about 60 days of 5-minute candles, so matches come from a small pool."


@st.cache_data(ttl=900, show_spinner="Loading 1-hour history...")
def load_hourly(_kite, years, bucket):
    """(DataFrame, source_label, note). Kite 1-hour candles, else Yahoo (up to ~2 years)."""
    note = ""
    if _kite is not None:
        try:
            end = dt.datetime.now()
            df = _kite_chunks(_kite, "60minute", end - dt.timedelta(days=int(365 * years)), end, 360)
            if len(df):
                return df, "Zerodha Kite", ""
        except Exception as e:
            note = f"Kite history failed ({type(e).__name__}); used Yahoo (about 2 years)."
    try:
        h, _ = nb.yahoo_history(YAHOO_SYMBOL, "730d", "1h")
    except Exception:
        h, _ = nb.yahoo_history(YAHOO_SYMBOL, "2y", "1h")
    return h, "Yahoo Finance", note or "Yahoo keeps about 2 years of 1-hour candles."


@st.cache_data(ttl=3600, show_spinner=False)
def nifty_futures(_kite):
    """[(expiry_date, instrument_token)] for the three listed Nifty futures contracts, nearest first."""
    rows = [i for i in _kite.kite.instruments("NFO")
            if i.get("name") == "NIFTY" and i.get("instrument_type") == "FUT"]
    rows.sort(key=lambda r: r["expiry"])
    return [(pd.Timestamp(r["expiry"]).date(), r["instrument_token"]) for r in rows[:3]]


@st.cache_data(ttl=900, show_spinner="Loading futures open interest...")
def load_oi(_kite, interval, bucket):
    """Combined near+next-month Nifty futures OI at the given Kite interval."""
    raw, errs, now = {}, [], dt.datetime.now()
    for exp, token in nifty_futures(_kite):
        frames, cur = [], now - dt.timedelta(days=150)
        while cur < now:
            nxt = min(cur + dt.timedelta(days=90), now)
            try:
                rows = _kite.kite.historical_data(token, cur, nxt, interval, oi=True)
                if rows:
                    frames.append(pd.DataFrame(rows))
            except Exception as e:
                errs.append(f"{type(e).__name__}: {e}")
            cur = nxt + dt.timedelta(seconds=1)
            time.sleep(0.4)
        if frames:
            df = pd.concat(frames)
            if "oi" in df:
                df.index = pd.to_datetime(df["date"])
                raw[exp] = pl.to_ist_naive(df[["oi"]])
    if not raw and errs:
        raise RuntimeError(errs[0][:200])
    return po.combine_contracts(raw)


def _oi_status(kite_data, interval, bucket):
    """Load OI for the charts, with a plain-English note when it is unavailable."""
    if kite_data is None:
        st.caption("Futures OI needs Zerodha Kite (log in at the top). Showing price only.")
        return None
    try:
        oi_df = load_oi(kite_data, interval, bucket)
    except Exception as e:
        st.warning(f"Futures OI could not be loaded ({str(e)[:160]}). Showing price only.")
        return None
    if oi_df is None or oi_df.empty:
        st.caption("Kite returned no futures OI. Showing price only.")
        return None
    st.caption(f"Futures OI: Nifty near + next month contracts combined, {oi_df.index[0]:%d %b %Y} to "
               f"{oi_df.index[-1]:%d %b %Y}. Kite only serves contracts that are still listed, so older matches "
               "have no OI panel. OI is shown beside the chart and is not used to pick matches.")
    return oi_df


@st.cache_data(ttl=3600, show_spinner="Loading weekly history...")
def load_weekly(_kite, years, bucket):
    """(weekly Close Series, source_label, note)."""
    if _kite is not None:
        try:
            end = dt.datetime.now()
            d = _kite_chunks(_kite, "day", end - dt.timedelta(days=int(365 * years)), end, 1500, sleep=0.4)
            if len(d):
                return pl.to_weekly(d, already_weekly=False), "Zerodha Kite (daily, resampled)", ""
        except Exception as e:
            note = f"Kite history failed ({type(e).__name__}); used Yahoo."
            h, _ = nb.yahoo_history(YAHOO_SYMBOL, "max", "1wk")
            return pl.to_weekly(h), "Yahoo Finance", note
    h, _ = nb.yahoo_history(YAHOO_SYMBOL, "max", "1wk")
    return pl.to_weekly(h), "Yahoo Finance", ""


def _fmt_pct(v):
    return "n/a" if v is None else f"{v:+.2f}%"


def _intraday_fig(res, m, oi_q=None, oi_m=None):
    k = res["k"]
    has_oi = oi_q is not None or oi_m is not None
    x_all = list(range(len(m["path"])))
    fig = make_subplots(rows=2 if has_oi else 1, cols=1, shared_xaxes=True,
                        row_heights=[0.7, 0.3] if has_oi else [1.0], vertical_spacing=0.04)
    fig.add_trace(go.Scatter(x=x_all[:k], y=m["path"][:k], name=f"{m['day']:%d %b %Y}",
                             line=dict(color=GREY, width=2)), row=1, col=1)
    if len(m["path"]) > k:
        fig.add_trace(go.Scatter(x=x_all[k - 1:], y=m["path"][k - 1:], name="Rest of that day",
                                 line=dict(color=GREY, width=2, dash="dot")), row=1, col=1)
    fig.add_trace(go.Scatter(x=list(range(k)), y=res["query_path"], name=f"{res['query_day']:%d %b %Y}",
                             line=dict(color=BLUE, width=2.5)), row=1, col=1)
    if oi_m is not None:
        n = len(oi_m["cum"])
        fig.add_trace(go.Scatter(x=list(range(min(k, n))), y=oi_m["cum"][:k], name="OI change (match)",
                                 line=dict(color=GREY, width=1.5)), row=2, col=1)
        if n > k:
            fig.add_trace(go.Scatter(x=list(range(k - 1, n)), y=oi_m["cum"][k - 1:], showlegend=False,
                                     line=dict(color=GREY, width=1.5, dash="dot")), row=2, col=1)
    if oi_q is not None:
        fig.add_trace(go.Scatter(x=list(range(len(oi_q["cum"]))), y=oi_q["cum"], name="OI change (current)",
                                 line=dict(color=AMBER, width=2)), row=2, col=1)
    fig.add_vline(x=k - 1, line_dash="dot", line_width=1, line_color=GREY, row="all", col="all")
    ticks = list(range(0, pl.SESSION_BARS + 1, 12))
    labels = [(dt.datetime(2000, 1, 1, 9, 15) + dt.timedelta(minutes=5 * t)).strftime("%H:%M") for t in ticks]
    fig.update_xaxes(tickmode="array", tickvals=ticks, ticktext=labels)
    fig.update_yaxes(title="% from open", row=1, col=1)
    if has_oi:
        fig.update_yaxes(title="OI change (lakh)", row=2, col=1)
    fig.update_layout(height=420 if has_oi else 300, margin=dict(l=10, r=10, t=10, b=10),
                      legend=dict(orientation="h"))
    return fig


def _weekly_fig(res, m):
    w = res["window"]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=list(range(w)), y=m["path"],
                             name=f"{m['start']:%b %Y} to {m['end']:%b %Y}", line=dict(color=GREY, width=2)))
    if m["after_bars"] > 0:
        fig.add_trace(go.Scatter(x=list(range(w - 1, w + m["after_bars"])), y=m["after"] + m["path"][-1],
                                 name=f"Next {m['after_bars']} weeks", line=dict(color=GREY, width=2, dash="dot")))
    fig.add_trace(go.Scatter(x=list(range(w)), y=res["query_path"], name="Latest weeks",
                             line=dict(color=BLUE, width=2.5)))
    fig.add_vline(x=w - 1, line_dash="dot", line_width=1, line_color=GREY)
    fig.update_xaxes(title="Weeks from window start")
    fig.update_yaxes(title="% from window start")
    fig.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h"))
    return fig


def _scores(col, m):
    col.metric("Overall similarity", f"{m['overall']:.0f}%")
    col.caption(f"Shape {m['shape']:.0f}% · Size {m['size']:.0f}%")


def _oi_at(o, i):
    """(change in lakh, change %) at bar index i of an OI dict from pattern_oi.window_oi."""
    chg = float(o["cum"][min(i, len(o["cum"]) - 1)])
    return chg, (chg / o["start"] * 100.0 if o["start"] else 0.0)


def _oi_caption(col, o, i, price_pct):
    if o is None:
        col.caption("No futures OI for these dates.")
        return
    chg, pct = _oi_at(o, i)
    col.metric("Futures OI change", f"{chg:+.1f} lakh", f"{pct:+.2f}%", delta_color="off")
    reading = po.reading(price_pct, pct)
    if reading:
        col.caption(f"{reading}. A description of what happened, not a signal.")


def render_pattern_match(kite_data):
    st.subheader("Pattern match")
    st.caption("Finds older Nifty charts that look like the current one, then shows what that older chart did "
               "next. It describes history; similar-looking charts often end differently. "
               "Not a buy/sell signal.")
    with st.expander("How similarity is scored"):
        st.markdown(
            "Both paths are put on one scale (percent from the start), then compared two ways:\n"
            "- **Shape %**: how closely the outlines move together, ignoring size. About 75% corresponds to a "
            "correlation near 0.88.\n"
            "- **Size %**: how close the total high-to-low range is.\n"
            "- **Overall** = 80% shape + 20% size. Only matches at or above your threshold are shown.")
    mode = st.radio("Search", ["1 day · 5 min", "3 days · 5 min", "1 week · 1 hour", "Multi-week · weekly bars"],
                    horizontal=True)
    c1, c2, c3 = st.columns(3)
    threshold = c1.slider("Minimum similarity %", 50, 95, 75, 1)
    top = c2.slider("Max matches to show", 1, 10, 5)
    bucket = dt.datetime.now(nb.IST).strftime("%Y%m%d%H")
    show_oi = st.checkbox("Show Nifty futures open interest (OI) under the charts (needs Zerodha Kite)", True)
    if mode.startswith("1 day"):
        years = c3.slider("History to search (years, Kite only)", 1, 5, 2)
        _intraday_tab(kite_data, years, threshold, top, bucket, show_oi)
    elif mode.startswith(("3 days", "1 week")):
        years = c3.slider("History to search (years, Kite only)", 1, 5, 2)
        _multiday_tab(kite_data, years, threshold, top, bucket, show_oi, hourly=mode.startswith("1 week"))
    else:
        years = c3.slider("History to search (years, Kite only)", 5, 20, 15)
        if show_oi:
            st.caption("Weekly-bar mode has no OI panel: Kite does not provide OI for expired contracts, so "
                       "years of weekly futures OI cannot be built from it.")
        _weekly_tab(kite_data, years, threshold, top, bucket)


def _intraday_tab(kite_data, years, threshold, top, bucket, show_oi=False):
    try:
        df, src, note = load_intraday(kite_data, years, bucket)
    except Exception as e:
        st.warning(f"Could not load 5-minute history ({type(e).__name__}). If Yahoo is rate-limiting, wait a few "
                   f"minutes and press Refresh now. Details: {str(e)[:200]}")
        return
    sessions = pl.split_sessions(df)
    if len(sessions) < 3:
        st.info("Not enough 5-minute sessions loaded to compare.")
        return
    days = sorted(sessions, reverse=True)
    st.caption(f"Data: {src} · {len(sessions)} sessions, {days[-1]:%d %b %Y} to {days[0]:%d %b %Y}. {note}")
    whole = st.radio("Compare", ["Whole day (09:15 to 15:30)", "Part of the day (for a live, unfinished day)"],
                     horizontal=True).startswith("Whole")
    if whole:
        complete = [d for d in days if pl.is_complete(sessions[d])]
        if not complete:
            st.info("No complete 5-minute session in the loaded data.")
            return
        day = st.selectbox("Day to match", complete, format_func=lambda d: f"{d:%a %d %b %Y}"
                           + (" (latest complete day)" if d == complete[0] else ""))
        if days[0] != complete[0]:
            st.caption(f"{days[0]:%d %b} is still in progress, so the latest complete day is used. "
                       "Switch to 'Part of the day' to match it so far.")
        bars = pl.SESSION_BARS
        st.caption("Each full day is compared with every other full day. Short or half-day sessions are skipped.")
    else:
        a, b = st.columns(2)
        day = a.selectbox("Day to match", days, format_func=lambda d: f"{d:%a %d %b %Y}"
                          + (" (latest)" if d == days[0] else ""))
        full = len(sessions[day])
        bars = b.slider("Bars to compare (5 min each)", pl.MIN_QUERY_BARS, min(full, pl.SESSION_BARS),
                        min(full, pl.SESSION_BARS))
        t_end = (dt.datetime(2000, 1, 1, 9, 15) + dt.timedelta(minutes=5 * bars)).strftime("%H:%M")
        b.caption(f"Compares 09:15 to about {t_end} on each day.")
    res = pl.match_intraday(sessions, day, threshold, top, bars)
    if not res["ok"]:
        st.info(res["reason"])
        return
    oi_df = _oi_status(kite_data, "5minute", bucket) if show_oi else None
    _show_intraday(res, threshold, pl.baseline_forward_days(sessions, 1)
                   if res["k"] >= pl.SESSION_BARS else None, sessions, oi_df)


def _show_intraday(res, threshold, baseline=None, sessions=None, oi_df=None):
    ms = res["matches"]
    st.markdown(f"**{res['n_above']} of {res['n_compared']} earlier sessions** scored {threshold}% or more.")
    if not ms:
        cl = res["closest"][0] if res["closest"] else None
        st.info("No earlier session cleared the threshold."
                + (f" Closest: {cl['day']:%d %b %Y} at {cl['overall']:.0f}%. Lower the threshold to see it."
                   if cl else ""))
        return
    whole = res["k"] >= pl.SESSION_BARS
    oi_q = po.window_oi(oi_df, sessions, [res["query_day"]], limit=res["k"]) if oi_df is not None else None
    if oi_q is not None:
        chg, pct = _oi_at(oi_q, res["k"] - 1)
        st.caption(f"Current chart: futures OI {chg:+.1f} lakh ({pct:+.2f}%). "
                   + (po.reading(float(res["query_path"][-1]), pct) or ""))
    s = pl.summarize_after(ms, "next_day_change" if whole else "rest_of_day")
    if s:
        when = "the next session" if whole else "the rest of that day"
        st.info(f"Over {when}, {s['up']} of {s['n']} matches rose and {s['down']} fell "
                f"(average {s['avg']:+.2f}%). A small sample describing the past only.")
    for m in ms:
        with st.container(border=True):
            left, right = st.columns([1, 3])
            oi_m = po.window_oi(oi_df, sessions, [m["day"]]) if oi_df is not None else None
            left.markdown(f"**{m['day']:%A, %d %b %Y}**")
            _scores(left, m)
            if whole:
                left.metric("That day (open to close)", _fmt_pct(m["day_change"]))
                left.metric("Next session", _fmt_pct(m["next_day_change"]))
            else:
                left.metric("Move so far", _fmt_pct(m["move_so_far"]))
                left.metric("Rest of that day", _fmt_pct(m["rest_of_day"]))
            if oi_df is not None:
                _oi_caption(left, oi_m, res["k"] - 1, m["move_so_far"])
            right.plotly_chart(_intraday_fig(res, m, oi_q, oi_m), width="stretch")
    _outlook_box("1-day pattern", [
        ("by the next session" if whole else "by the end of that day",
         [m["next_day_change"] if whole else m["rest_of_day"] for m in ms], baseline)
    ])


def _weekly_tab(kite_data, years, threshold, top, bucket):
    try:
        close, src, note = load_weekly(kite_data, years, bucket)
    except Exception as e:
        st.warning(f"Could not load weekly history ({type(e).__name__}). Details: {str(e)[:200]}")
        return
    if close.empty:
        st.info("No weekly history loaded to compare.")
        return
    st.caption(f"Data: {src} · {len(close)} weekly bars, {close.index[0]:%b %Y} to {close.index[-1]:%d %b %Y}. {note}")
    a, b = st.columns(2)
    window = a.slider("Weeks to compare", 8, 52, 26)
    horizon = b.slider("Show what happened next (weeks)", 4, 26, 12)
    res = pl.match_windows(close, window, threshold, top, horizon)
    if not res["ok"]:
        st.info(res["reason"])
        return
    st.caption("The latest bar may be a week still in progress.")
    ms = res["matches"]
    st.markdown(f"**{res['n_above']} of {res['n_compared']} earlier {window}-week windows** scored "
                f"{threshold}% or more (matches shown are kept apart so they come from different episodes).")
    if not ms:
        cl = res["closest"][0] if res["closest"] else None
        st.info("No earlier window cleared the threshold."
                + (f" Closest: {cl['start']:%b %Y} to {cl['end']:%b %Y} at {cl['overall']:.0f}%." if cl else ""))
        return
    s = pl.summarize_after(ms, "after_change")
    if s:
        st.info(f"Over the weeks that followed, {s['up']} of {s['n']} matches finished higher and {s['down']} lower "
                f"(median {s['median']:+.1f}%). A small sample describing the past only.")
    for m in ms:
        with st.container(border=True):
            left, right = st.columns([1, 3])
            left.markdown(f"**{m['start']:%d %b %Y} to {m['end']:%d %b %Y}**")
            _scores(left, m)
            left.metric("Window move", _fmt_pct(m["window_change"]))
            left.metric(f"Next {m['after_bars']} weeks" if m["after_bars"] else "Next weeks",
                        _fmt_pct(m["after_change"]) if m["after_bars"] else "not yet")
            right.plotly_chart(_weekly_fig(res, m), width="stretch")
    full = [m["after_change"] for m in ms if m["after_bars"] == horizon]
    _outlook_box("Weekly pattern", [
        ("over the next week", [m["after"][1] for m in ms if m["after_bars"] >= 1],
         pl.baseline_forward_bars(close, 1)),
        (f"over the next {horizon} weeks", full, pl.baseline_forward_bars(close, horizon)),
    ])


def _multiday_fig(res, m, oi_q=None, oi_m=None):
    bps, n = res["bps"], res["n_days"]
    w = n * bps
    has_oi = oi_q is not None or oi_m is not None
    fig = make_subplots(rows=2 if has_oi else 1, cols=1, shared_xaxes=True,
                        row_heights=[0.7, 0.3] if has_oi else [1.0], vertical_spacing=0.04)
    fig.add_trace(go.Scatter(x=list(range(w)), y=m["path"], name=f"{m['start']:%d %b %Y} to {m['end']:%d %b %Y}",
                             line=dict(color=GREY, width=2)), row=1, col=1)
    if len(m["full"]) > w:
        fig.add_trace(go.Scatter(x=list(range(w - 1, len(m["full"]))), y=m["full"][w - 1:],
                                 name="Days that followed", line=dict(color=GREY, width=2, dash="dot")),
                      row=1, col=1)
    fig.add_trace(go.Scatter(x=list(range(w)), y=res["query_path"], name="Current chart",
                             line=dict(color=BLUE, width=2.5)), row=1, col=1)
    if oi_m is not None:
        c = oi_m["cum"]
        fig.add_trace(go.Scatter(x=list(range(min(w, len(c)))), y=c[:w], name="OI change (match)",
                                 line=dict(color=GREY, width=1.5)), row=2, col=1)
        if len(c) > w:
            fig.add_trace(go.Scatter(x=list(range(w - 1, len(c))), y=c[w - 1:], showlegend=False,
                                     line=dict(color=GREY, width=1.5, dash="dot")), row=2, col=1)
    if oi_q is not None:
        fig.add_trace(go.Scatter(x=list(range(len(oi_q["cum"]))), y=oi_q["cum"], name="OI change (current)",
                                 line=dict(color=AMBER, width=2)), row=2, col=1)
    total_days = n + len(m["after_days"])
    for d in range(1, total_days):
        fig.add_vline(x=d * bps - 0.5, line_dash="dot", line_width=1,
                      line_color=BLUE if d == n else "rgba(152,162,179,0.4)", row="all", col="all")
    labels = [f"Day {d + 1}" if d < n else f"+{d - n + 1}" for d in range(total_days)]
    fig.update_xaxes(tickmode="array", tickvals=[d * bps + bps / 2 for d in range(total_days)], ticktext=labels)
    fig.update_yaxes(title="% from first open", row=1, col=1)
    if has_oi:
        fig.update_yaxes(title="OI change (lakh)", row=2, col=1)
    fig.update_layout(height=440 if has_oi else 320, margin=dict(l=10, r=10, t=10, b=10),
                      legend=dict(orientation="h"))
    return fig


def _multiday_tab(kite_data, years, threshold, top, bucket, show_oi, hourly):
    loader = load_hourly if hourly else load_intraday
    try:
        df, src, note = loader(kite_data, years, bucket)
    except Exception as e:
        st.warning(f"Could not load history ({type(e).__name__}). If Yahoo is rate-limiting, wait a few minutes "
                   f"and press Refresh now. Details: {str(e)[:200]}")
        return
    sessions = pl.split_sessions(df)
    cd, bps = pl.complete_days(sessions)
    if len(cd) < 12:
        st.info("Not enough full sessions loaded to compare.")
        return
    unit = "1-hour" if hourly else "5-minute"
    st.caption(f"Data: {src} · {len(cd)} full sessions of {unit} bars ({bps} per day), "
               f"{cd[0]:%d %b %Y} to {cd[-1]:%d %b %Y}. {note}")
    a, b, c = st.columns(3)
    if hourly:
        n_days = 5
        a.markdown("**Window: 1 week** (5 consecutive sessions)")
    else:
        n_days = a.slider("Consecutive days to match", 2, 5, 3)
    follow = b.slider("Days to look ahead", 1, 10 if hourly else 5, 5 if hourly else 2)
    ends = [d for d in reversed(cd) if cd.index(d) >= n_days - 1]
    end_day = c.selectbox("Window ends on", ends, format_func=lambda d: f"{d:%a %d %b %Y}"
                          + (" (latest full day)" if d == cd[-1] else ""))
    if sessions and max(sessions) != cd[-1]:
        st.caption(f"{max(sessions):%d %b} is still in progress, so only full sessions are used.")
    res = pl.match_days(sessions, end_day, n_days, follow, threshold, top)
    if not res["ok"]:
        st.info(res["reason"])
        return
    ms = res["matches"]
    qd = res["query_days"]
    oi_df = _oi_status(kite_data, "60minute" if hourly else "5minute", bucket) if show_oi else None
    oi_q = po.window_oi(oi_df, sessions, qd) if oi_df is not None else None
    if oi_q is not None:
        chg, pct = _oi_at(oi_q, len(oi_q["cum"]) - 1)
        st.caption(f"Current chart: futures OI {chg:+.1f} lakh ({pct:+.2f}%). "
                   + (po.reading(float(res["query_path"][-1]), pct) or ""))
    st.markdown(f"Current chart: **{qd[0]:%d %b} to {qd[-1]:%d %b %Y}** ({n_days} sessions, {unit}). "
                f"**{res['n_above']} of {res['n_compared']} earlier runs** scored {threshold}% or more "
                "(matches shown never overlap and come from different periods).")
    if not ms:
        cl = res["closest"][0] if res["closest"] else None
        st.info("No earlier run cleared the threshold."
                + (f" Closest: {cl['start']:%d %b %Y} to {cl['end']:%d %b %Y} at {cl['overall']:.0f}%. "
                   "Lower the threshold to see it." if cl else ""))
        return
    rows = pl.summarize_days(ms, follow)
    if rows:
        st.markdown(f"**What followed similar charts** ({len(ms)} matches)")
        st.dataframe(pd.DataFrame([{
            "Day after": f"+{r['day']}", "Matches with data": r["n"],
            "Closed above where the run ended": f"{r['up']} of {r['n']}",
            "Average move that day": f"{r['avg_step']:+.2f}%",
            "Average move from run end": f"{r['avg_cum']:+.2f}%",
            "Range from run end": f"{r['lo_cum']:+.2f}% to {r['hi_cum']:+.2f}%"} for r in rows]),
            hide_index=True, width="stretch")
        st.caption("This is what happened after similar-looking charts. It is an average of a few past cases, "
                   "not a forecast, and individual cases often differ widely.")
    for m in ms:
        with st.container(border=True):
            left, right = st.columns([1, 3])
            oi_m = po.window_oi_with_after(oi_df, sessions, m["days"], m["after_days"]) \
                if oi_df is not None else None
            left.markdown(f"**{m['start']:%d %b %Y} to {m['end']:%d %b %Y}**")
            _scores(left, m)
            left.metric("Move over the run", _fmt_pct(m["window_change"]))
            if oi_df is not None:
                _oi_caption(left, oi_m, n_days * res["bps"] - 1, m["window_change"])
            if m["after_step"]:
                left.caption("Next sessions (close to close): " + " · ".join(
                    f"+{i + 1}: {v:+.2f}%" for i, v in enumerate(m["after_step"])))
            else:
                left.caption("No later sessions yet for this match.")
            right.plotly_chart(_multiday_fig(res, m, oi_q, oi_m), width="stretch")
    label = ("over the next week (5 sessions)" if follow == 5 else
             f"over the next {follow} session{'s' if follow > 1 else ''}")
    _outlook_box("1-week pattern" if hourly else f"{n_days}-day pattern", [
        (label, [m["after_cum"][follow - 1] for m in ms if len(m["after_cum"]) >= follow],
         pl.baseline_forward_days(sessions, follow))
    ])


DISCLAIMER = (
    "**For educational purposes only. This is not investment advice, a recommendation or a prediction "
    "to buy, sell or hold anything.** It only shows what happened after charts that looked similar. "
    "Similar-looking charts often end differently, and markets are shaped by news and events that no chart "
    "contains. Futures and options can lose more than you put in."
)


def _outlook_box(title, rows):
    """Render historical outcomes beside a baseline, with explicit sample-size context."""
    blocks = [(label, pl.outlook(outcomes, baseline))
              for label, outcomes, baseline in rows]
    blocks = [(label, result) for label, result in blocks if result]
    st.divider()
    st.subheader("Summary and pattern-based outlook")
    with st.container(border=True):
        if not blocks:
            st.write("No outlook: there were no matches with later data to look at.")
        for label, result in blocks:
            st.markdown(f"**{title}: {label}**")
            metrics = st.columns(4)
            metrics[0].metric("Similar charts", result["n"])
            metrics[1].metric("Closed higher", f"{result['up']} of {result['n']}")
            metrics[2].metric("Median move", _fmt_pct(result["median"]))
            move_range = (
                f"{result['q25']:+.2f}% to {result['q75']:+.2f}%"
                if result["q25"] is not None
                else f"{result['lo']:+.2f}% to {result['hi']:+.2f}%"
            )
            metrics[3].metric(
                "Middle half of cases" if result["q25"] is not None else "Range of cases",
                move_range,
            )
            baseline_text = (
                f"Across {result['base_n']} comparable periods, "
                f"{result['base_up'] * 100:.0f}% closed higher. "
                if result["base_up"] is not None else ""
            )
            lean_text = {
                "higher": "Matches leaned higher than that usual rate.",
                "lower": "Matches leaned lower than that usual rate.",
                "similar": "Matches did not differ clearly from that usual rate.",
                "unclear": "The sample is too small to compare with the usual rate.",
            }[result["lean"]]
            st.write(
                f"Of {result['n']} similar charts, {result['up']} ended higher {label} "
                f"(median move {result['median']:+.2f}%). {baseline_text}{lean_text} "
                f"Confidence in any pattern: **{result['confidence']}**."
            )
        st.caption(DISCLAIMER)
