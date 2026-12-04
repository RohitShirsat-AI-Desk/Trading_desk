"""Options tab: chain context (ATM IV, expected move, OI and OI change, IV smile) and a multi-leg
strategy builder with payoff chart and net Greeks. Black-Scholes based, so a guide, not a quote."""
import datetime as dt
import math

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import contracts
import desk_ui as ui
import greeks as gk
import nifty_daily_brief as nb
import options

BLUE, GRAY = "#4C8DFF", "#98A2B3"
PRESETS = ["Custom (start empty)", "Long straddle", "Short straddle", "Long strangle", "Short strangle",
           "Bull call spread", "Bear put spread", "Iron condor", "Iron butterfly"]


@st.cache_data(ttl=3600, show_spinner=False)
def vix_history():
    h, _ = nb.yahoo_history("^INDIAVIX", "1y", "1d")
    return h["Close"].tolist()


def _bars(fig, x, ys, names, colors):
    for y, n, c in zip(ys, names, colors):
        fig.add_trace(go.Bar(x=x, y=y, name=n, marker_color=c))
    fig.update_layout(barmode="group", height=320, margin=dict(l=10, r=10, t=30, b=10), legend=dict(orientation="h"))
    return fig


def _chain_section(store, rate):
    now = dt.datetime.now(nb.IST)
    try:
        chain, spot, src = ui.option_chain(nb.KITE, now.strftime("%Y%m%d%H%M")[:-1])
    except Exception as e:
        st.warning("Could not load the option chain. NSE often blocks cloud servers; connecting Zerodha Kite "
                   f"fixes this. (Details: {str(e)[:200]})")
        return None
    expiries = sorted(chain["expiry"].unique())
    exp = st.selectbox("Expiry", expiries, format_func=lambda e: e.strftime("%d %b %Y"), key="ol_exp")
    d = options.fill_iv(chain[chain["expiry"] == exp], spot, exp, rate, now)
    try:
        snap = store.setting_get("oi_snapshot", None)
    except Exception:
        snap = None
    d, new_snap, oi_note = options.apply_snapshot(d, snap, now.date().isoformat(), exp.isoformat(), now.strftime("%H:%M"))
    if new_snap:
        try:
            store.setting_set("oi_snapshot", new_snap)
        except Exception:
            pass

    T = gk.time_to_expiry(exp, now)
    atm = d.loc[(d["strike"] - spot).abs().idxmin()]
    ivs = [v for v in (atm.get("ce_iv"), atm.get("pe_iv")) if v is not None and not pd.isna(v) and v > 0]
    atm_iv = float(np.mean(ivs)) if ivs else None
    em = spot * (atm_iv / 100) * math.sqrt(T) if atm_iv else None

    m = st.columns(4)
    m[0].metric("Spot", f"{spot:,.0f}")
    m[1].metric("Days to expiry", f"{T * 365:.1f}")
    m[2].metric("ATM implied vol", f"{atm_iv:.1f}%" if atm_iv else "n/a")
    m[3].metric("Expected move (1σ)", f"±{em:,.0f}" if em else "n/a")
    if em:
        st.caption(f"One standard deviation to expiry implies roughly {spot - em:,.0f} to {spot + em:,.0f}. "
                   "That is about a 68% range under the model, not a prediction.")

    v = st.columns(3)
    try:
        vs = gk.iv_stats(vix_history())
    except Exception:
        vs = None
    if vs:
        v[0].metric("India VIX percentile (1y)", f"{vs['percentile']:.0f}%")
        v[1].metric("India VIX rank (1y range)", f"{vs['rank']:.0f}%")
    else:
        v[0].metric("India VIX percentile (1y)", "n/a")
    if atm_iv and exp == expiries[0]:
        try:
            hist = store.setting_get("atm_iv_hist", {}) or {}
            hist[now.date().isoformat()] = round(atm_iv, 2)
            hist = dict(sorted(hist.items())[-400:])
            store.setting_set("atm_iv_hist", hist)
            own = gk.iv_stats(list(hist.values()), atm_iv)
            v[2].metric("Your ATM IV history", f"{own['percentile']:.0f}th pct" if own else f"{len(hist)} days saved",
                        help="Nearest-expiry ATM IV saved each day you open this tab. Percentile appears after 20 days.")
        except Exception:
            pass

    w = options.oi_window(d, spot, 12)
    lv = options.levels(d, spot)
    if lv:
        st.caption(f"PCR {lv['pcr']:.2f} · call wall {lv['call_wall']:,.0f} · put wall {lv['put_wall']:,.0f} · "
                   f"max pain {lv['max_pain']:,.0f}" if lv["pcr"] else "")
    f1 = _bars(go.Figure(), w["strike"], [w["ce_oi"], w["pe_oi"]], ["Call OI", "Put OI"], [GRAY, BLUE])
    f1.add_vline(x=spot, line_dash="dot", line_color=GRAY)
    f1.update_layout(title="Open interest by strike")
    st.plotly_chart(f1, width="stretch")
    f2 = _bars(go.Figure(), w["strike"], [w["ce_chg"], w["pe_chg"]], ["Call OI change", "Put OI change"], [GRAY, BLUE])
    f2.add_vline(x=spot, line_dash="dot", line_color=GRAY)
    f2.update_layout(title=f"OI change ({oi_note})")
    st.plotly_chart(f2, width="stretch")
    st.caption("Rising OI with rising price often means fresh long positions; rising OI with falling price, fresh "
               "shorts. Falling OI means positions closing. These are tendencies, not signals.")
    f3 = go.Figure()
    f3.add_trace(go.Scatter(x=w["strike"], y=w["ce_iv"], name="Call IV %", mode="lines+markers", line=dict(color=GRAY)))
    f3.add_trace(go.Scatter(x=w["strike"], y=w["pe_iv"], name="Put IV %", mode="lines+markers", line=dict(color=BLUE)))
    f3.add_vline(x=spot, line_dash="dot", line_color=GRAY)
    f3.update_layout(title="IV smile", height=300, margin=dict(l=10, r=10, t=30, b=10), legend=dict(orientation="h"))
    st.plotly_chart(f3, width="stretch")
    st.caption(f"Source: {src}. IV {'from NSE' if src == 'NSE India' else 'computed from option prices with Black-Scholes'}.")
    return {"spot": spot, "expiry": exp, "atm_iv": atm_iv}


def _strategy_section(ctx, spot_default, rate):
    st.subheader("Strategy builder")
    today = dt.datetime.now(nb.IST).date()
    saved = st.session_state.get("lots_saved", {})
    a, b, c = st.columns(3)
    spot = a.number_input("Spot (underlying)", min_value=1.0, step=10.0, key="sb_spot",
                          value=float(ctx.get("spot") or spot_default))
    exp = b.date_input("Expiry", key="sb_exp", value=ctx.get("expiry") or contracts.default_expiry(
        "Options", "NIFTY", today, nb.EXPIRY_WEEKDAY))
    lot = int(c.number_input("Lot size (current NIFTY lot)", min_value=1, step=1, key="sb_lot",
                             value=int(saved.get("NIFTY") or 1)))
    d1, d2, d3 = st.columns(3)
    iv = d1.number_input("Volatility (IV %)", min_value=1.0, max_value=200.0, step=0.5, key="sb_iv",
                         value=float(ctx.get("atm_iv") or 15.0)) / 100
    step = int(d2.number_input("Strike step", min_value=1, step=5, value=50, key="sb_step"))
    width = int(d3.number_input("Width (in strikes)", min_value=1, step=1, value=4, key="sb_w"))
    T = gk.time_to_expiry(exp)
    atm = round(spot / step) * step

    p1, p2 = st.columns([3, 1])
    preset = p1.selectbox("Template", PRESETS, key="sb_preset")
    st.session_state.setdefault("sb_ver", 0)
    if p2.button("Load template", width="stretch"):
        legs0 = gk.preset_legs(preset, atm, step, width, iv, T, rate)
        rows = [{"Side": "Buy" if l["sign"] > 0 else "Sell", "Type": l["kind"], "Strike": l["strike"],
                 "Premium": l["premium"], "Lots": 1} for l in legs0] or [
            {"Side": "Buy", "Type": "CE", "Strike": float(atm), "Premium": 0.0, "Lots": 1}]
        st.session_state["sb_legs"] = pd.DataFrame(rows)
        st.session_state["sb_ver"] += 1
    base = st.session_state.get("sb_legs", pd.DataFrame(
        [{"Side": "Buy", "Type": "CE", "Strike": float(atm), "Premium": 0.0, "Lots": 1}]))
    edited = st.data_editor(
        base, num_rows="dynamic", hide_index=True, width="stretch", key=f"sb_editor_{st.session_state['sb_ver']}",
        column_config={"Side": st.column_config.SelectboxColumn(options=["Buy", "Sell"], required=True),
                       "Type": st.column_config.SelectboxColumn(options=["CE", "PE", "FUT"], required=True),
                       "Strike": st.column_config.NumberColumn(format="%.2f"),
                       "Premium": st.column_config.NumberColumn("Premium / entry", format="%.2f", min_value=0.0),
                       "Lots": st.column_config.NumberColumn(min_value=1, step=1)})
    st.caption("Template premiums are theoretical (Black-Scholes at your IV). Overwrite them with real quotes.")

    legs = []
    for _, r in edited.iterrows():
        if any(pd.isna(r.get(k)) for k in ("Side", "Type", "Strike", "Premium", "Lots")):
            continue
        legs.append({"sign": 1 if r["Side"] == "Buy" else -1, "kind": r["Type"], "strike": float(r["Strike"]),
                     "premium": float(r["Premium"]), "qty": int(r["Lots"]) * lot})
    if not legs or any(l["premium"] <= 0 for l in legs):
        st.info("Add legs and enter a premium for each one to see the payoff.")
        return

    sig = max(iv * math.sqrt(T), 0.02)
    span = max(0.06, 3 * sig)
    spots = np.linspace(spot * (1 - span), spot * (1 + span), 301)
    at_exp, now_c = gk.payoff_expiry(legs, spots), gk.value_now(legs, spots, T, rate, iv)
    sm, net = gk.summarize(legs, spot), gk.net_premium(legs)
    g = gk.net_greeks(legs, spot, T, rate, iv)
    inr = lambda x: f"{'-' if x < 0 else ''}₹{abs(x):,.0f}"

    m = st.columns(4)
    m[0].metric("Net credit" if net >= 0 else "Net debit", inr(abs(net)))
    m[1].metric("Max profit", "Unlimited" if sm["unlimited_profit"] else inr(sm["max_profit"]))
    m[2].metric("Max loss", "Unlimited" if sm["unlimited_loss"] else inr(sm["max_loss"]))
    m[3].metric("Breakeven(s) at expiry", ", ".join(f"{x:,.0f}" for x in sm["breakevens"]) or "none")

    fig = go.Figure()
    fig.add_trace(go.Scatter(x=spots, y=at_exp, name="At expiry", line=dict(color=BLUE, width=2)))
    fig.add_trace(go.Scatter(x=spots, y=now_c, name="Today (model)", line=dict(color=GRAY, dash="dash")))
    fig.add_hline(y=0, line_color=GRAY, line_width=1)
    fig.add_vline(x=spot, line_dash="dot", line_color=GRAY, annotation_text="spot")
    fig.update_layout(height=420, margin=dict(l=10, r=10, t=30, b=10), xaxis_title="Underlying at expiry",
                      yaxis_title="P&L (₹)", legend=dict(orientation="h"))
    st.plotly_chart(fig, width="stretch")

    gt = pd.DataFrame([{"Net delta (units)": f"{g['delta']:,.1f}", "Net gamma": f"{g['gamma']:,.3f}",
                        "Theta (₹/day)": f"{g['theta']:,.0f}", "Vega (₹ per IV point)": f"{g['vega']:,.0f}"}])
    st.dataframe(gt, hide_index=True, width="stretch")
    st.caption("Delta: ₹ change per 1-point move in the underlying. Theta: ₹ gained or lost per day if nothing moves. "
               "Vega: ₹ change per 1-point rise in implied volatility.")
    tag = f"{preset.split(' (')[0]} {exp:%d %b}" if preset != PRESETS[0] else f"Strategy {exp:%d %b}"
    st.markdown("**Log it:** enter each leg in the Trade log tab and paste this into 'Strategy tag' so the legs combine:")
    st.code(tag, language=None)
    st.caption("Black-Scholes with one volatility for every strike, European exercise and no dividends. It ignores "
               "margin, brokerage and taxes, and real fills differ. Sold options can lose far more than the premium: "
               "check your broker's margin before trading anything shown here.")


def render_options_lab(store, spot_default):
    rate = st.number_input("Risk-free rate (%)", min_value=0.0, max_value=15.0, value=6.5, step=0.25, key="ol_rate") / 100
    ctx = {}
    st.subheader("Option chain")
    if st.toggle("Load option chain data (OI, IV, expected move)", key="ol_load"):
        ctx = _chain_section(store, rate) or {}
    else:
        st.caption("Switch on to load the chain. It uses Zerodha when connected, otherwise NSE (often blocked on cloud servers).")
    st.divider()
    _strategy_section(ctx, spot_default, rate)
