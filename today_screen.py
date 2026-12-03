"""The Today screen: live ticker, verdict, guardrails, key numbers, levels, events, plan, focus.
Built from Streamlit's own components so it follows whichever theme (dark/light) is active.
Green/red appear only on price movements; risk indicators (VIX, FII, USD/INR) stay neutral."""
import datetime as dt

import streamlit as st

import insights as ins
import nifty_daily_brief as nb
import today_logic as tl

LABELS = {"NORMAL": "NORMAL", "MODERATE CAUTION": "CAUTION", "HIGH CAUTION": "HIGH CAUTION"}
COLORS = {"NORMAL": "blue", "MODERATE CAUTION": "orange", "HIGH CAUTION": "orange"}
YAHOO_TICKER = {"Nifty 50": "^NSEI", "Bank Nifty": "^NSEBANK", "India VIX": "^INDIAVIX"}


@st.cache_data(ttl=3)
def _kite_ticker(_kd):
    return _kd.pick(_kd.fetch(nb.KITE_INDIA), nb.KITE_INDIA)


@st.cache_data(ttl=60)
def _yahoo_ticker():
    return nb.quotes(YAHOO_TICKER)


def _metric(col, label, q, color=True):
    if not q:
        col.metric(label, "n/a")
        return
    chg_abs = q["last"] - q["last"] / (1 + q["chg"] / 100)
    col.metric(label, f"{q['last']:,.2f}", f"{chg_abs:+,.2f} ({q['chg']:+.2f}%)",
               delta_color="normal" if color else "off")


def live_ticker(usdinr=None):
    """Strip above the tabs. Refreshes every 5 s on Kite, every 60 s on Yahoo (to avoid rate limits)."""
    kite_on = nb.KITE is not None

    @st.fragment(run_every=5 if kite_on else 60)
    def _render():
        now = dt.datetime.now(nb.IST)
        source, note, q = "Yahoo Finance, delayed ~15 min", "", None
        if kite_on:
            try:
                q, source = _kite_ticker(nb.KITE), "Zerodha Kite"
            except Exception as e:
                note = f" · Kite failed ({type(e).__name__}), showing Yahoo"
        if q is None:
            q = _yahoo_ticker()
        state = tl.market_state(now)
        status = (":blue[●] **LIVE**" if (state == "open" and source == "Zerodha Kite")
                  else "**Delayed**" if state == "open" else "**Pre-open**" if state == "pre"
                  else "**Market closed**, showing last close")
        with st.container(border=True):
            c = st.columns(4)
            _metric(c[0], "NIFTY 50", q.get("Nifty 50"))
            _metric(c[1], "BANK NIFTY", q.get("Bank Nifty"))
            _metric(c[2], "INDIA VIX", q.get("India VIX"), color=False)
            _metric(c[3], "USD/INR", usdinr, color=False)
            asof = (q.get("Nifty 50") or {}).get("asof", "n/a")
            st.caption(f"{status} · Data time {asof} · Source: {source}{note} · Page time {now:%H:%M:%S} IST")

    _render()


def _fii_net(fii):
    return next((v["net"] for k, v in (fii or {}).items() if "FII" in k.upper() or "FPI" in k.upper()), None)


def render_today(store, market, fii, events, status, trades_df, saved_journal, flags, label, now):
    india, glob, heavy, tech, source = market
    today = now.date()
    iso = today.isoformat()

    # ---- Verdict --------------------------------------------------------------
    with st.container(border=True):
        st.caption("VERDICT")
        st.markdown(f"## :{COLORS[label]}[{LABELS[label]}]")
        reasons = [t for lvl, t in flags if lvl == "warn"][:3]
        for r in reasons or ["No warning flags right now."]:
            st.markdown(f"- {r}")
        st.info(tl.suggestion(label, st.session_state["guard"]) + " (Your limits: Tools tab.)")

    # ---- Guardrails ---------------------------------------------------------------
    with st.container(border=True):
        st.caption("YOUR GUARDRAILS")
        g1, g2 = st.columns(2)
        if status["loss_limit"]:
            g1.markdown(f"Daily loss limit ₹{status['loss_limit']:,.0f}: **₹{status['loss_used']:,.0f} used**")
            g1.progress(min(status["loss_used"] / status["loss_limit"], 1.0))
        else:
            g1.markdown("No daily loss limit set. Set one in the Tools tab.")
        g2.markdown(f"Trades today: **{status['trades_today']} of {status['max_trades']}**")
        g2.progress(min(status["trades_today"] / max(status["max_trades"], 1), 1.0))
        if status["loss_limit"] and status["loss_used"] >= status["loss_limit"]:
            st.error("Daily loss limit reached. Done for today.")
        st.caption("Today's P&L counts closed trades dated today, before brokerage and charges.")

    # ---- Key numbers --------------------------------------------------------------
    nq = india.get("Nifty 50")
    t1, t2, t3, t4 = st.columns(4)
    if tech:
        day_chg = tech.get("day_chg")
        t1.metric("Nifty prev close", f"{tech['C']:,.0f}", f"{day_chg:+.2f}%" if day_chg is not None else None)
    else:
        t1.metric("Nifty prev close", "n/a")
    gap = None
    if nq and nq.get("open"):
        gap = (nq["open"] / (nq["last"] / (1 + nq["chg"] / 100)) - 1) * 100
    if gap is not None:
        t2.metric("Gap at open", "Gap-up" if gap > 0.05 else "Gap-down" if gap < -0.05 else "Flat", f"{gap:+.2f}%")
    else:
        t2.metric("Gap at open", "n/a")
    vq = india.get("India VIX")
    t3.metric("India VIX", f"{vq['last']:.2f}" if vq else "n/a",
              f"{vq['chg']:+.1f}%" if vq else None, delta_color="off")
    net = _fii_net(fii)
    t4.metric("FII net flow", "n/a" if net is None else f"{'-' if net < 0 else ''}₹{abs(net):,.0f} cr")
    if net is not None:
        t4.caption("selling" if net < 0 else "buying")

    # ---- Levels ----------------------------------------------------------------------
    with st.container(border=True):
        st.caption("KEY LEVELS (classic daily pivots; other methods on the Chart tab)")
        ohlc = (tech or {}).get("ohlc", {}).get("day")
        if ohlc:
            lv = nb.pivot_levels(*ohlc, "Classic")
            cols = st.columns(len(lv))
            for col, (k, v) in zip(cols, lv.items()):
                col.metric(k, f"{v:,.0f}")
            st.caption(f"Previous day high {ohlc[0]:,.0f} · low {ohlc[1]:,.0f} · close {ohlc[2]:,.0f}")
            if nq:
                side = "above" if nq["last"] > lv["Pivot"] else "below"
                st.caption(f"Nifty is trading {side} the pivot ({lv['Pivot']:,.0f}).")
        else:
            st.write("Levels unavailable right now.")

    # ---- Events --------------------------------------------------------------------
    with st.container(border=True):
        st.caption("EVENTS")
        weekly = nb.next_weekday(today, nb.EXPIRY_WEEKDAY)
        monthly = nb.last_weekday_of_month(today.year, today.month, nb.EXPIRY_WEEKDAY)
        if today == monthly:
            st.markdown("- **Monthly expiry today**")
        elif today == weekly:
            st.markdown("- **Weekly expiry today**")
        else:
            st.markdown(f"- Next weekly expiry: {weekly:%a %d %b}")
        for k, v in sorted(events.items()):
            try:
                d = dt.date.fromisoformat(k)
            except ValueError:
                continue
            if today <= d <= today + dt.timedelta(days=7):
                st.markdown(f"- **{'Today' if d == today else f'{d:%a %d %b}'}**: {v}")

    # ---- Plan + checklist -----------------------------------------------------
    with st.container(border=True):
        st.caption("YOUR PLAN")
        plan = (saved_journal or {}).get("plan")
        st.write(plan if plan else "No plan written yet. Add one in the Journal tab.")
        done, total = status["checklist_done"], status["checklist_total"]
        st.markdown(f"Pre-trade checklist: **{done} of {total}**")
        st.progress(done / max(total, 1))
        with st.expander("Tick your pre-trade checklist"):
            ticks = dict((saved_journal or {}).get("checklist") or {})
            with st.form(f"today_check_{iso}"):
                new = {f"pre{i}": st.checkbox(item, value=bool(ticks.get(f"pre{i}")), key=f"tf_{iso}_pre{i}")
                       for i, item in enumerate(nb.MANUAL_PRETRADE)}
                if st.form_submit_button("Save checklist"):
                    ticks.update(new)
                    try:
                        store.journal_save(iso, plan or "", (saved_journal or {}).get("review") or "", ticks)
                        st.rerun()
                    except Exception as ex:
                        st.error(f"Could not save: {ex}")

    # ---- Focus + gate summary ----------------------------------------------------------
    with st.container(border=True):
        st.caption("FOCUS FROM YOUR LAST 20 TRADES")
        res = ins.analyze(trades_df.sort_values(["date", "id"]).tail(20)) if (
            trades_df is not None and len(trades_df)) else None
        if res and res["focus"]:
            st.markdown(f"**{res['focus']['title']}**")
            st.write(res["focus"]["rule"])
        else:
            st.write("Log and close some trades and your top focus will appear here.")
    if status["blocked"]:
        st.warning("Pre-trade gate: " + "; ".join(status["reasons"]) +
                   ". You can still log trades, but the form will ask you to confirm an override.")
    else:
        st.success("Pre-trade gate clear: checklist done, within your limits.")
