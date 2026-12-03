"""Interactive screens: chart, trade log + analytics, daily journal, tools."""
import datetime as dt
import math
import os

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import insights as ins
import options
import journal_logic as jl
import nifty_daily_brief as nb
import today_logic as tl

SETUPS = ["Breakout", "Pullback", "Reversal", "Range fade", "Gap play", "News / event", "Other"]
MISTAKES = ["None", "FOMO", "Moved stop", "Oversized", "Revenge trade", "Early exit",
            "No setup", "Ignored event risk"]
THR_KEYS = ["VIX_ELEVATED", "VIX_HIGH", "DXY_MOVE", "CRUDE_MOVE", "INR_MOVE", "US10Y_MOVE"]
THR_DEFAULTS = {k: getattr(nb, k) for k in THR_KEYS}
TIMEFRAMES = {"5 min (5 days)": ("5d", "5m"), "15 min (1 month)": ("1mo", "15m"),
              "1 hour (3 months)": ("3mo", "1h"), "Daily (1 year)": ("1y", "1d"),
              "Daily (3 years)": ("3y", "1d")}
CHART_SYMBOLS = {"Nifty 50": "^NSEI", "Bank Nifty": "^NSEBANK", "India VIX": "^INDIAVIX"}


def today():
    return dt.datetime.now(nb.IST).date()


# ------------------------------ settings ----------------------------------
def apply_thresholds(store):
    """Load saved alert thresholds once per session and apply them to the flag logic."""
    if "thr" not in st.session_state:
        try:
            saved = store.setting_get("thresholds", {}) or {}
        except Exception:
            saved = {}
        st.session_state["thr"] = {k: saved.get(k, THR_DEFAULTS[k]) for k in THR_KEYS}
    for k, v in st.session_state["thr"].items():
        setattr(nb, k, v)


# -------------------------------- chart -----------------------------------
KITE_CHART = {"Nifty 50": "NSE:NIFTY 50", "Bank Nifty": "NSE:NIFTY BANK", "India VIX": "NSE:INDIA VIX"}
KITE_DAYS = {"5d": 5, "1mo": 30, "3mo": 90, "1y": 365, "3y": 1095}


@st.cache_data(ttl=300, show_spinner="Loading chart...")
def history(symbol, period, interval):
    return nb.yahoo_history(symbol, period, interval)  # (df, is_stale)


@st.cache_data(ttl=300, show_spinner="Loading option chain...")
def option_chain(_kite, _bucket):
    return options.get_chain(_kite)


@st.cache_data(ttl=120, show_spinner="Loading chart from Zerodha...")
def kite_history(_kite, kite_symbol, interval, days, _bucket):
    return _kite.candles(kite_symbol, interval, days)


def render_chart(tech):
    c1, c2, c3 = st.columns([2, 2, 3])
    name = c1.selectbox("Instrument", list(CHART_SYMBOLS))
    tf = c2.selectbox("Timeframe", list(TIMEFRAMES), index=3)
    show_ma = c3.checkbox("20 / 50 moving averages", True)
    is_nifty = name == "Nifty 50"
    show_piv = c3.checkbox("Pivot levels", True) and is_nifty
    show_oi = c3.checkbox(
        "Option-chain levels (OI walls, max pain)", False,
        disabled=nb.KITE is None,
        help="Connect Zerodha Kite to load option-chain open interest.",
    ) and is_nifty
    if is_nifty and nb.KITE is None:
        st.caption("Connect Zerodha Kite to enable option-chain levels.")
    method, ptf, ptf_label = "Classic", "day", "Daily"
    if show_piv:
        p1, p2 = st.columns(2)
        method = p1.selectbox("Pivot method", nb.PIVOT_METHODS)
        ptf_label = p2.selectbox("Pivot period", ["Daily", "Weekly", "Monthly"])
        ptf = {"Daily": "day", "Weekly": "week", "Monthly": "month"}[ptf_label]
    oi = None
    if show_oi:
        try:
            bucket = dt.datetime.now(nb.IST).strftime("%Y%m%d%H%M")[:-1]
            chain, spot, osrc = option_chain(nb.KITE, bucket)
            expiries = sorted(chain["expiry"].unique())
            exp = st.selectbox("Option expiry", expiries, format_func=lambda e: e.strftime("%d %b %Y"))
            lv = options.levels(chain[chain["expiry"] == exp], spot)
            oi = (lv, osrc, exp) if lv else None
            if not lv:
                st.info("Option chain loaded but has no open interest yet.")
        except Exception as e:
            st.warning("Could not load the option chain. NSE often blocks cloud servers; connecting "
                       f"Zerodha Kite fixes this. (Details: {str(e)[:200]})")
    period, interval = TIMEFRAMES[tf]
    h, stale, src = None, False, "Yahoo Finance"
    if nb.KITE is not None:
        try:
            bucket = dt.datetime.now(nb.IST).strftime("%Y%m%d%H%M")[:-1]  # refresh every ~10 min
            h = kite_history(nb.KITE, KITE_CHART[name], interval, KITE_DAYS[period], bucket)
            src = "Zerodha Kite"
        except Exception as e:
            st.warning(f"Kite chart data failed ({type(e).__name__}); trying Yahoo Finance.")
            h = None
    if h is None:
        try:
            h, stale = history(CHART_SYMBOLS[name], period, interval)
        except Exception as e:
            st.warning("Yahoo Finance is rate-limiting this server, so the chart can't load right now. "
                       "Wait a few minutes and press 'Refresh now'. This goes away with a Zerodha "
                       f"subscription. (Details: {e})")
            return
    if stale:
        st.info("Showing the last chart that loaded; Yahoo is rate-limiting right now.")
    if h.empty:
        st.info("No data for this selection right now (market closed or feed unavailable).")
        return
    fig = go.Figure(go.Candlestick(x=h.index, open=h["Open"], high=h["High"], low=h["Low"],
                                   close=h["Close"], name=name))
    if show_ma:
        for n, col in ((20, "#e67e22"), (50, "#2980b9")):
            fig.add_trace(go.Scatter(x=h.index, y=h["Close"].rolling(n).mean(),
                                     name=f"MA{n}", line=dict(width=1.2, color=col)))
    if show_piv:
        ohlc = (tech or {}).get("ohlc", {}).get(ptf)
        if ohlc:
            for k, v in nb.pivot_levels(*ohlc, method).items():
                fig.add_hline(y=v, line_dash="dot", line_width=1,
                              line_color="#4C8DFF" if k == "Pivot" else "#98A2B3",
                              annotation_text=f"{k} {v:,.0f}", annotation_position="right")
        else:
            st.info(f"Not enough history to compute {ptf_label.lower()} pivots yet.")
    if oi:
        lv = oi[0]
        for label, key in (("Call wall", "call_wall"), ("Put wall", "put_wall"), ("Max pain", "max_pain")):
            fig.add_hline(y=lv[key], line_dash="dashdot", line_width=1.5, line_color="#E8B04A",
                          annotation_text=f"{label} {lv[key]:,.0f}", annotation_position="left")
    breaks = [dict(bounds=["sat", "mon"])]
    if interval != "1d":
        breaks.append(dict(bounds=[15.5, 9.25], pattern="hour"))
    fig.update_xaxes(rangebreaks=breaks, rangeslider_visible=False)
    fig.update_layout(height=560, margin=dict(l=10, r=60, t=30, b=10), legend=dict(orientation="h"))
    st.plotly_chart(fig, use_container_width=True)
    st.caption(f"Chart data: {src}. Yahoo data can lag ~15 min. Moving averages are of the bars shown.")
    if show_piv and (tech or {}).get("ohlc", {}).get(ptf):
        H, L, C = tech["ohlc"][ptf]
        st.caption(f"{method} {ptf_label.lower()} pivots from the previous period: "
                   f"high {H:,.0f}, low {L:,.0f}, close {C:,.0f}. They are reference zones, not predictions.")
    if oi:
        lv, osrc, exp = oi
        m = st.columns(4)
        m[0].metric("PCR (put/call OI)", f"{lv['pcr']:.2f}" if lv["pcr"] else "n/a")
        m[1].metric("Call wall (resistance)", f"{lv['call_wall']:,.0f}")
        m[2].metric("Put wall (support)", f"{lv['put_wall']:,.0f}")
        m[3].metric("Max pain", f"{lv['max_pain']:,.0f}")
        with st.expander("Top open-interest strikes"):
            a, b = st.columns(2)
            a.markdown("**Calls**")
            a.dataframe(lv["top_calls"], hide_index=True, use_container_width=True)
            b.markdown("**Puts**")
            b.dataframe(lv["top_puts"], hide_index=True, use_container_width=True)
        st.caption(f"Option data: {osrc}, expiry {exp:%d %b %Y}, refreshed about every 5 minutes. Call wall = "
                   "highest call OI at or above spot; put wall = highest put OI at or below spot. Heavy OI "
                   "often marks where prices stall, but walls break, especially near expiry and on news. "
                   "Max pain is computed on the strikes loaded.")


# ------------------------------- trade log --------------------------------
def render_trade_log(store, get_context, status=None):
    if getattr(store, "ephemeral_on_cloud", False) and os.path.exists("/mount/src"):
        st.error("Trades are being saved to a temporary file that is WIPED when the app reboots. "
                 "Add your Supabase details in Secrets (see setup notes) before logging real trades.")

    with st.expander("➕ Log a trade"):
        override = False
        with st.form("add_trade", clear_on_submit=True):
            a, b, c = st.columns(3)
            d = a.date_input("Date", today())
            if status and status["blocked"] and d == today():
                st.warning("Pre-trade gate: " + "; ".join(status["reasons"]))
                override = st.checkbox("I'm logging a trade for today anyway (tag as gate override)")
            inst = b.text_input("Instrument", "NIFTY")
            direction = c.selectbox("Direction", ["Long", "Short"])
            q, e, s_, t = st.columns(4)
            qty = q.number_input("Quantity", min_value=1, value=1, step=1)
            entry = e.number_input("Entry price", min_value=0.0, format="%.2f")
            stop = s_.number_input("Stop loss", min_value=0.0, format="%.2f")
            target = t.number_input("Target", min_value=0.0, format="%.2f")
            closed = st.checkbox("Trade is already closed")
            exit_px = st.number_input("Exit price (only if closed)", min_value=0.0, format="%.2f")
            m1, m2 = st.columns(2)
            setup = m1.selectbox("Setup", SETUPS)
            mistake = m2.selectbox("Mistake (be honest)", MISTAKES)
            notes = st.text_area("Notes: why you took it, how you felt")
            if st.form_submit_button("Save trade"):
                if entry <= 0:
                    st.error("Enter the entry price.")
                elif stop > 0 and ((direction == "Long" and stop >= entry) or
                                   (direction == "Short" and stop <= entry)):
                    st.error("Stop loss is on the wrong side of the entry for this direction.")
                elif status and status["blocked"] and d == today() and not override:
                    st.error("The pre-trade gate is closed. Tick the override box to log this trade.")
                elif closed and exit_px <= 0:
                    st.error("Enter the exit price, or untick 'already closed'.")
                else:
                    try:
                        context = get_context()
                        if status and status["blocked"] and d == today():
                            context.update(gate_override=True, gate_reasons=status["reasons"])
                        store.trade_add({
                            "date": d.isoformat(), "instrument": inst.strip().upper() or "NIFTY",
                            "direction": direction, "qty": qty, "entry": entry,
                            "stop": stop or None, "target": target or None,
                            "exit": exit_px if closed else None, "setup": setup,
                            "mistake": mistake, "notes": notes, "context": context})
                        st.success("Saved, with today's market context attached.")
                    except Exception as ex:
                        st.error(f"Could not save: {ex}")

    try:
        df = jl.enrich(store.trades_list())
    except Exception as ex:
        st.error(f"Could not load trades: {ex}")
        return
    if df.empty:
        st.info("No trades yet. Log your first one above.")
        return

    for _, r in df[df["status"] == "Open"].iterrows():
        with st.expander(f"Open: {r.instrument} {r.direction} x{r.qty:g} @ {r.entry:g} ({r.date:%d %b})"):
            with st.form(f"close_{int(r.id)}"):
                px = st.number_input("Exit price", min_value=0.0, format="%.2f", key=f"px_{int(r.id)}")
                if st.form_submit_button("Close trade") and px > 0:
                    store.trade_update(int(r.id), {"exit": px})
                    st.rerun()

    stt = jl.stats(df)
    st.subheader("Performance")
    if stt:
        m = st.columns(5)
        m[0].metric("Closed trades", stt["trades"])
        m[1].metric("Win rate", f"{stt['win_rate']:.0f}%")
        m[2].metric("Total P&L", f"{stt['total_pnl']:,.0f}")
        m[3].metric("Avg R", f"{stt['avg_r']:.2f}" if pd.notna(stt["avg_r"]) else "n/a")
        m[4].metric("Profit factor", f"{stt['profit_factor']:.2f}" if stt["profit_factor"] else "n/a")
        m = st.columns(4)
        m[0].metric("Avg win", f"{stt['avg_win']:,.0f}")
        m[1].metric("Avg loss", f"{stt['avg_loss']:,.0f}")
        m[2].metric("Expectancy / trade", f"{stt['expectancy']:,.0f}")
        m[3].metric("Max drawdown", f"{stt['max_drawdown']:,.0f}")
        st.line_chart(jl.equity_curve(df))
        st.caption("P&L excludes brokerage, taxes and charges. Small samples (under ~30 trades) "
                   "tell you little; treat the breakdowns below as clues, not conclusions.")
        g1, g2 = st.columns(2)
        for col, label, target in (("setup", "By setup", g1), ("mistake", "By mistake", g2),
                                   ("caution", "By market caution level", g1),
                                   ("weekday", "By weekday", g2)):
            with target:
                st.markdown(f"**{label}**")
                st.dataframe(jl.group_table(df, col), use_container_width=True)
    else:
        st.info("Close a trade to see performance stats.")

    st.subheader("All trades")
    show = df[["id", "date", "instrument", "direction", "qty", "entry", "stop", "exit",
               "pnl", "r", "setup", "mistake", "caution", "status", "notes"]].copy()
    show["date"] = show["date"].dt.strftime("%Y-%m-%d")
    st.dataframe(show.round(2), hide_index=True, use_container_width=True)
    st.download_button("⬇️ Download CSV", show.to_csv(index=False), "trades.csv", "text/csv")
    with st.expander("🗑️ Delete a trade"):
        did = st.selectbox("Trade id", show["id"].astype(int).tolist())
        if st.button("Delete this trade permanently"):
            store.trade_delete(int(did))
            st.rerun()


# -------------------------------- journal ---------------------------------
def render_journal(store, events):
    d = st.date_input("Journal date", today(), key="jdate")
    iso = d.isoformat()
    try:
        saved = store.journal_get(iso)
    except Exception as ex:
        st.error(f"Could not load journal: {ex}")
        saved = {}
    ticks = saved.get("checklist", {}) or {}

    ups = sorted((k, v) for k, v in events.items()
                 if d <= dt.date.fromisoformat(k) <= d + dt.timedelta(days=7))
    if ups:
        st.markdown("**Events in the next 7 days:** " + "; ".join(f"{k}: {v}" for k, v in ups))

    with st.form(f"journal_{iso}"):
        st.markdown("**Pre-trade checklist**")
        new_ticks = {}
        for i, item in enumerate(nb.MANUAL_PRETRADE):
            new_ticks[f"pre{i}"] = st.checkbox(item, value=bool(ticks.get(f"pre{i}")), key=f"c_{iso}_pre{i}")
        plan = st.text_area("Morning plan: levels, bias, what you will and won't trade",
                            value=saved.get("plan") or "", key=f"p_{iso}")
        st.markdown("**Post-market**")
        for i, item in enumerate(nb.MANUAL_POST):
            new_ticks[f"post{i}"] = st.checkbox(item, value=bool(ticks.get(f"post{i}")), key=f"c_{iso}_post{i}")
        review = st.text_area("Evening review: what went well, mistakes, lesson for tomorrow",
                              value=saved.get("review") or "", key=f"r_{iso}")
        if st.form_submit_button("Save day"):
            try:
                store.journal_save(iso, plan, review, new_ticks)
                st.success("Saved.")
            except Exception as ex:
                st.error(f"Could not save: {ex}")


# --------------------------------- tools ----------------------------------
@st.cache_data(ttl=120)
def watch_quotes(symbols):
    return {s: nb.quote(s + ".NS") for s in symbols}


def render_tools(store):
    st.subheader("Position size calculator")
    a, b, c = st.columns(3)
    capital = a.number_input("Capital", min_value=0.0, value=500000.0, step=10000.0)
    risk_pct = b.number_input("Risk per trade (%)", min_value=0.1, max_value=10.0, value=1.0, step=0.1)
    lot = c.number_input("Lot size (1 for stocks)", min_value=1, value=1, step=1)
    d, e, f = st.columns(3)
    entry = d.number_input("Entry", min_value=0.0, format="%.2f", key="rc_entry")
    stop = e.number_input("Stop loss", min_value=0.0, format="%.2f", key="rc_stop")
    target = f.number_input("Target (optional)", min_value=0.0, format="%.2f", key="rc_target")
    if entry > 0 and stop > 0 and entry != stop:
        risk_amt = capital * risk_pct / 100
        per_unit = abs(entry - stop)
        qty = int(math.floor(risk_amt / per_unit / lot) * lot)
        m = st.columns(4)
        m[0].metric("Risk amount", f"{risk_amt:,.0f}")
        m[1].metric("Quantity", f"{qty:,}")
        m[2].metric("Position value", f"{qty * entry:,.0f}")
        if target > 0:
            m[3].metric("Reward : Risk", f"{abs(target - entry) / per_unit:.2f}")
        if qty == 0:
            st.warning("Risk budget is smaller than one lot at this stop distance.")
        elif qty * entry > capital:
            st.warning("Position value exceeds your capital, so this needs leverage or margin.")

    st.divider()
    st.subheader("Watchlist (NSE symbols)")
    if "watchlist" not in st.session_state:
        try:
            st.session_state["watchlist"] = store.setting_get("watchlist", ["SBIN", "AXISBANK"]) or []
        except Exception:
            st.session_state["watchlist"] = []
    txt = st.text_input("Comma-separated symbols, e.g. SBIN, AXISBANK, MARUTI",
                        ", ".join(st.session_state["watchlist"]))
    if st.button("Save watchlist"):
        syms = [s.strip().upper() for s in txt.split(",") if s.strip()][:25]
        st.session_state["watchlist"] = syms
        try:
            store.setting_set("watchlist", syms)
        except Exception as ex:
            st.error(f"Could not save: {ex}")
    if st.session_state["watchlist"]:
        qs = watch_quotes(tuple(st.session_state["watchlist"]))
        rows = []
        for s, q in qs.items():
            rows.append({"Symbol": s, "Last": f"{q['last']:,.2f}" if q else "n/a",
                         "Change": f"{'▲' if q['chg'] >= 0 else '▼'} {q['chg']:+.2f}%" if q else "n/a",
                         "As of (IST)": q.get("asof", "") if q else ""})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
        st.caption("Watchlist prices come from Yahoo Finance.")

    st.divider()
    st.subheader("Caution-flag thresholds")
    thr = dict(st.session_state["thr"])
    x, y = st.columns(2)
    thr["VIX_ELEVATED"] = x.slider("India VIX: elevated at", 10.0, 30.0, float(thr["VIX_ELEVATED"]), 0.5)
    thr["VIX_HIGH"] = y.slider("India VIX: high at", 12.0, 40.0, float(thr["VIX_HIGH"]), 0.5)
    x, y = st.columns(2)
    thr["DXY_MOVE"] = x.slider("Dollar index move (%) that warns", 0.1, 2.0, float(thr["DXY_MOVE"]), 0.1)
    thr["CRUDE_MOVE"] = y.slider("Brent crude move (%) that warns", 0.5, 6.0, float(thr["CRUDE_MOVE"]), 0.5)
    x, y = st.columns(2)
    thr["INR_MOVE"] = x.slider("USD/INR move (%) that warns", 0.1, 2.0, float(thr["INR_MOVE"]), 0.1)
    thr["US10Y_MOVE"] = y.slider("US 10Y yield move (%) that warns", 0.5, 6.0, float(thr["US10Y_MOVE"]), 0.5)
    if st.button("Save thresholds"):
        st.session_state["thr"] = thr
        try:
            store.setting_set("thresholds", thr)
            st.success("Saved. The Market tab uses these on its next refresh.")
        except Exception as ex:
            st.error(f"Could not save: {ex}")


# --------------------------- guardrail settings ----------------------------
def load_guardrails(store):
    if "guard" not in st.session_state:
        try:
            saved = store.setting_get("guardrails", {}) or {}
        except Exception as ex:
            st.warning(f"Could not load risk rules: {ex}")
            saved = {}
        st.session_state["guard"] = {**tl.GUARD_DEFAULTS, **saved}
    return st.session_state["guard"]


def render_guardrails(store):
    st.divider()
    st.subheader("Daily risk rules")
    current = load_guardrails(store)
    guard = dict(current)
    a, b, c = st.columns(3)
    guard["loss_limit"] = a.number_input(
        "Daily loss limit (₹, 0 = none)", min_value=0.0, step=500.0,
        value=float(guard["loss_limit"])
    )
    guard["max_trades_normal"] = int(b.number_input(
        "Max trades, normal day", min_value=1, step=1,
        value=int(guard["max_trades_normal"])
    ))
    guard["max_trades_caution"] = int(c.number_input(
        "Max trades, caution day", min_value=1, step=1,
        value=int(guard["max_trades_caution"])
    ))
    if st.button("Save risk rules"):
        try:
            store.setting_set("guardrails", guard)
            st.session_state["guard"] = guard
            st.success("Saved. The Today screen uses these now.")
        except Exception as ex:
            st.error(f"Could not save: {ex}")
    st.caption("These are your own rules for staying disciplined, not recommendations. "
               "Pick numbers you can actually follow.")


# ------------------------------- insights ---------------------------------
def render_insights(store):
    try:
        df = jl.enrich(store.trades_list())
    except Exception as ex:
        st.error(f"Could not load trades: {ex}")
        return
    if df.empty:
        st.info("Log some trades first. The analysis runs automatically on your trade log.")
        return
    scope = st.radio("Analyse", ["All time", "Last 90 days", "Last 30 days", "Last 20 trades"],
                     horizontal=True)
    d = df
    if scope == "Last 90 days":
        d = df[df["date"] >= pd.Timestamp(today()) - pd.Timedelta(days=90)]
    elif scope == "Last 30 days":
        d = df[df["date"] >= pd.Timestamp(today()) - pd.Timedelta(days=30)]
    elif scope == "Last 20 trades":
        d = df.sort_values(["date", "id"]).tail(20)
    res = ins.analyze(d)
    if not res["n"] and not res["findings"]:
        st.info("No trades in this range.")
        return
    st.caption(f"{res['n']} closed trades analysed. Confidence in the patterns: **{res['confidence']}**. "
               "Below ~30 trades, treat findings as hints.")
    if res["focus"]:
        st.success(f"**🎯 Focus for your next 20 trades: {res['focus']['title']}**\n\n"
                   f"{res['focus']['rule']}\n\n*Why: {res['focus']['why']}*")
    icons = {"alert": "🔴", "warn": "🟠", "good": "🟢", "info": "🔵"}
    for f in res["findings"]:
        with st.expander(f"{icons[f['level']]} {f['title']}", expanded=f["level"] == "alert"):
            st.write(f["detail"])
            if f["table"] is not None and len(f["table"]):
                st.dataframe(f["table"], use_container_width=True)
    st.download_button("⬇️ Download review (Markdown)", ins.to_markdown(res), "trading_review.md",
                       "text/markdown")
    st.caption("Rule-based review of your own log. It spots patterns; it can't tell you why they happen "
               "or guarantee they continue. Not financial advice.")
