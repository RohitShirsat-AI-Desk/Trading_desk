"""Live Nifty pre-trade dashboard (Streamlit). Reuses logic from nifty_daily_brief.py.
Run locally:  streamlit run dashboard.py
Not financial advice. Data is from free public sources and may be delayed."""
import datetime as dt
import os

import pandas as pd
import streamlit as st

import nifty_daily_brief as nb
import desk_ui as ui
import options_lab as olab
import pattern_screen as pscreen
import journal_logic as jl
import today_logic as tl
import today_screen as ts
import storage

st.set_page_config(page_title="Nifty Pre-Trade Dashboard", page_icon="📈", layout="wide")


@st.cache_data(ttl=300)
def get_market():
    return nb.market_data()  # (india, glob, heavy, tech, source)


@st.cache_data(ttl=600)
def get_fii_live():
    return nb.fii_dii()


@st.cache_data(ttl=60)
def _manual_raw():
    try:
        return get_store().setting_get("fii_dii_manual", None)
    except Exception:
        return None


def get_fii():
    """NSE data when reachable, otherwise the flows you entered by hand (up to 4 days old)."""
    return get_fii_live() or tl.manual_fii_dict(_manual_raw(), dt.datetime.now(nb.IST).date())


@st.cache_data(ttl=600)
def get_news():
    return nb.fetch_news()


def secret(name):
    """Read from Streamlit secrets (cloud) or environment variables (local)."""
    try:
        v = st.secrets.get(name)
    except Exception:
        v = None
    return v or os.getenv(name)


@st.cache_resource
def token_store():
    return {}  # holds today's Kite access token in server memory


def gate():
    """Password gate. Kite data must not be shown to other people, so keep this private."""
    pw = secret("APP_PASSWORD")
    if not pw or st.session_state.get("authed"):
        return
    entered = st.text_input("Password", type="password")
    if entered and entered == pw:
        st.session_state["authed"] = True
        st.rerun()
    elif entered:
        st.error("Wrong password")
    st.stop()


def setup_kite():
    """Zerodha daily login: Kite tokens expire every day, so log in once each morning."""
    api_key, api_secret = secret("KITE_API_KEY"), secret("KITE_API_SECRET")
    if not (api_key and api_secret):
        return  # Kite not configured: Yahoo Finance is used
    from kiteconnect import KiteConnect
    from kite_source import KiteData
    store = token_store()
    today = dt.datetime.now(nb.IST).date().isoformat()
    rt = st.query_params.get("request_token")
    if rt and store.get("date") != today:
        try:
            sess = KiteConnect(api_key=api_key).generate_session(rt, api_secret=api_secret)
            store.update(date=today, token=sess["access_token"])
            st.cache_data.clear()
        except Exception as e:
            st.error(f"Zerodha login failed: {e}")
        st.query_params.clear()
    if store.get("date") == today and store.get("token"):
        k = KiteConnect(api_key=api_key)
        k.set_access_token(store["token"])
        nb.KITE = KiteData(k)
        return
    nb.KITE = None
    st.warning("Not logged in to Zerodha yet. Showing Yahoo Finance data. "
               "Log in once per day to switch to Kite data.")
    st.link_button("Log in to Zerodha", KiteConnect(api_key=api_key).login_url())


@st.cache_resource
def get_store():
    return storage.make_store(secret("SUPABASE_URL"), secret("SUPABASE_SERVICE_KEY"))


def trade_context():
    """Snapshot of market conditions, saved with each trade for later analysis."""
    india, glob, heavy, tech, source = get_market()
    fii, events, now = get_fii(), nb.load_events(), dt.datetime.now(nb.IST)
    flags = nb.build_flags(india, glob, fii, now.date(), events)
    vix, nifty = india.get("India VIX"), india.get("Nifty 50")
    fii_net = next((v["net"] for k, v in (fii or {}).items()
                    if "FII" in k.upper() or "FPI" in k.upper()), None)
    return {"caution": nb.caution_level(flags)[0],
            "vix": round(vix["last"], 2) if vix else None,
            "nifty": round(nifty["last"], 2) if nifty else None,
            "fii_net": fii_net, "event": events.get(now.date().isoformat()),
            "source": source, "captured_at": now.isoformat(timespec="minutes")}


def show_table(title, d):
    st.subheader(title)
    rows = []
    for n, q in d.items():
        if q:
            arrow = "▲" if q["chg"] >= 0 else "▼"
            rows.append({"Instrument": n, "Last": f"{q['last']:,.2f}",
                         "Change": f"{arrow} {q['chg']:+.2f}%",
                         "As of (IST)": q.get("asof", "")})
        else:
            rows.append({"Instrument": n, "Last": "n/a", "Change": "n/a", "As of (IST)": ""})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def metric(col, label, q, inverse=False):
    if q:
        col.metric(label, f"{q['last']:,.2f}", f"{q['chg']:+.2f}%",
                   delta_color="inverse" if inverse else "normal")
    else:
        col.metric(label, "n/a")


@st.fragment(run_every="5m")  # auto-refresh every 5 minutes
def dashboard():
    now = dt.datetime.now(nb.IST)
    india, glob, heavy, tech, source = get_market()
    fii, news, events = get_fii(), get_news(), nb.load_events()
    flags = nb.build_flags(india, glob, fii, now.date(), events)
    label, _ = nb.caution_level(flags)

    st.caption(f"Page refreshed {now:%A %d %b %Y, %H:%M:%S} IST (every 5 min). NSE hours: 9:15-15:30 IST, Mon-Fri. Each row shows its own data time under As of.")
    st.caption(f"Data source: {source}")
    if nb.LAST_KITE_ERROR:
        st.warning(f"Kite problem (fell back to Yahoo where needed): {nb.LAST_KITE_ERROR}")
        if "TokenException" in nb.LAST_KITE_ERROR:
            token_store().clear()
            st.info("Zerodha session expired. Reload this page and log in again.")
    banner = {"NORMAL": st.success, "MODERATE CAUTION": st.warning, "HIGH CAUTION": st.error}[label]
    banner(f"Overall: {label}")

    cols = st.columns(6)
    metric(cols[0], "Nifty 50", india.get("Nifty 50"))
    metric(cols[1], "Bank Nifty", india.get("Bank Nifty"))
    metric(cols[2], "India VIX", india.get("India VIX"), inverse=True)
    metric(cols[3], "USD/INR", glob.get("USD/INR"), inverse=True)
    metric(cols[4], "Brent", glob.get("Brent Crude"), inverse=True)
    metric(cols[5], "S&P 500 Fut", glob.get("S&P 500 Futures"))

    st.subheader("Auto-checked flags")
    icon = {"warn": "⚠️", "ok": "✅", "info": "ℹ️"}
    for lvl, text in flags:
        st.markdown(f"{icon[lvl]} {text}")

    t1, t2, t3 = st.tabs(["Markets", "Nifty levels", "News"])

    with t1:
        c1, c2 = st.columns(2)
        with c1:
            show_table("India", india)
            show_table("Nifty heavyweights", heavy)
        with c2:
            show_table("Global cues", glob)

    with t2:
        if tech:
            st.write(f"Last session: {tech['date']}  |  H {tech['H']:,.0f}  L {tech['L']:,.0f}  C {tech['C']:,.0f}")
            lv = pd.DataFrame([{k: round(tech[k]) for k in ("S2", "S1", "pivot", "R1", "R2")}])
            st.dataframe(lv, hide_index=True, use_container_width=True)
            st.write(f"20DMA {tech['dma20']:,.0f} | 50DMA {tech['dma50']:,.0f} | "
                     f"200DMA {tech['dma200']:,.0f} | RSI(14) {tech['rsi']:.0f}")
            st.write(f"5-day range {tech['wk_low']:,.0f} to {tech['wk_high']:,.0f} | "
                     f"52-week range {tech['lo52']:,.0f} to {tech['hi52']:,.0f}")
            st.write(f"**Trend:** {tech['trend']}")
        else:
            st.info("Technical data unavailable right now.")
        live = get_fii_live()
        if fii:
            st.subheader("FII / DII net flows (Rs crore)")
            st.dataframe(pd.DataFrame([{"Category": k, "Date": v["date"], "Net": v["net"]}
                                       for k, v in fii.items()]),
                         hide_index=True, use_container_width=True)
            if not live:
                st.caption("Entered by hand: NSE can't be reached from this server.")
        else:
            st.info("FII/DII data unavailable (NSE often blocks cloud servers). Enter the latest numbers below, "
                    "or check nseindia.com.")
        if not live:
            with st.expander("Enter FII/DII net flows by hand"):
                with st.form("fii_manual"):
                    c1, c2, c3 = st.columns(3)
                    fd = c1.date_input("Date of the data", dt.datetime.now(nb.IST).date())
                    fv = c2.number_input("FII/FPI net (₹ crore, negative = selling)", value=0.0, step=100.0, format="%.2f")
                    dv = c3.number_input("DII net (₹ crore)", value=0.0, step=100.0, format="%.2f")
                    if st.form_submit_button("Save"):
                        try:
                            get_store().setting_set("fii_dii_manual", {"date": fd.isoformat(), "fii": fv, "dii": dv})
                            _manual_raw.clear()
                            st.rerun()
                        except Exception as ex:
                            st.error(f"Could not save: {ex}")
                st.caption("Take the net figures from NSE's FII/DII page or a market report. Used for up to 4 days, "
                           "then the section asks for fresh numbers.")

    with t3:
        hot = [n for n in news if n["hot"]][:20]
        st.subheader("Flagged as market-relevant")
        for n in hot:
            st.markdown(f"- [{n['title'].replace('[', '(').replace(']', ')')}]({n['link']}) "
                        f"*({n['source']})*")
        with st.expander("Other headlines"):
            for n in [x for x in news if not x["hot"]][:20]:
                st.markdown(f"- [{n['title'].replace('[', '(').replace(']', ')')}]({n['link']}) "
                            f"*({n['source']})*")


st.title("📈 Nifty 50 Pre-Trade Dashboard")
st.caption("Build v14 · Light or dark: ⋮ menu (top right) → Settings → Theme")
gate()
setup_kite()
if st.button("🔄 Refresh now"):
    st.cache_data.clear()
    st.rerun()
store = get_store()
ui.apply_thresholds(store)
guard = ui.load_guardrails(store)
market = get_market()
fii, events, now = get_fii(), nb.load_events(), dt.datetime.now(nb.IST)
today_iso = now.date().isoformat()
try:
    trades_df = jl.enrich(store.trades_list())
except Exception as ex:
    trades_df = pd.DataFrame()
    st.warning(f"Trade log unavailable: {ex}")
try:
    saved_journal = store.journal_get(today_iso)
except Exception:
    saved_journal = {}
flags = nb.build_flags(market[0], market[1], fii, now.date(), events)
label = nb.caution_level(flags)[0]
status = tl.compute_status(trades_df, (saved_journal or {}).get("checklist", {}), guard, label,
                           today_iso, len(nb.MANUAL_PRETRADE))

ts.live_ticker(market[1].get("USD/INR"))
tab_today, tab_mkt, tab_chart, tab_pat, tab_opt, tab_log, tab_ins, tab_jr, tab_tools = st.tabs(
    ["🏠 Today", "📊 Market", "📈 Chart", "🔎 Pattern match", "🧮 Options", "📝 Trade log", "🔍 Insights", "📓 Journal", "🧰 Tools"])
with tab_today:
    ts.render_today(store, market, fii, events, status, trades_df, saved_journal, flags, label, now)
with tab_mkt:
    dashboard()
with tab_chart:
    ui.render_chart(market[3])
with tab_pat:
    pscreen.render_pattern_match(nb.KITE)
with tab_opt:
    olab.render_options_lab(store, float((market[0].get("Nifty 50") or {}).get("last") or 25000.0))
with tab_log:
    ui.render_trade_log(store, trade_context, status)
with tab_ins:
    ui.render_insights(store)
with tab_jr:
    ui.render_journal(store, events)
with tab_tools:
    ui.render_tools(store)
    ui.render_guardrails(store)
st.caption("Automated summary from Zerodha Kite / Yahoo Finance / NSE / RSS. May be delayed or "
           "inaccurate. For your personal use only. Not financial advice.")
