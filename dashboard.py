"""Live Nifty pre-trade dashboard (Streamlit). Reuses logic from nifty_daily_brief.py.
Run locally:  streamlit run app.py
Not financial advice. Data is from free public sources and may be delayed."""
import datetime as dt

import pandas as pd
import streamlit as st

import nifty_daily_brief as nb

st.set_page_config(page_title="Nifty Pre-Trade Dashboard", page_icon="📈", layout="wide")


@st.cache_data(ttl=120)
def get_market():
    return (nb.quotes(nb.INDIA), nb.quotes(nb.GLOBAL),
            nb.quotes(nb.HEAVYWEIGHTS), nb.nifty_technicals())


@st.cache_data(ttl=600)
def get_fii():
    return nb.fii_dii()


@st.cache_data(ttl=600)
def get_news():
    return nb.fetch_news()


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
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)


def metric(col, label, q, inverse=False):
    if q:
        col.metric(label, f"{q['last']:,.2f}", f"{q['chg']:+.2f}%",
                   delta_color="inverse" if inverse else "normal")
    else:
        col.metric(label, "n/a")


@st.fragment(run_every="5m")  # auto-refresh every 5 minutes
def dashboard():
    now = dt.datetime.now(nb.IST)
    india, glob, heavy, tech = get_market()
    fii, news, events = get_fii(), get_news(), nb.load_events()
    flags = nb.build_flags(india, glob, fii, now.date(), events)
    label, _ = nb.caution_level(flags)

    st.caption(f"Page refreshed {now:%A %d %b %Y, %H:%M:%S} IST (every 5 min). NSE hours: 9:15-15:30 IST, Mon-Fri. Yahoo prices can lag ~15 min; each row shows its own data time under As of.")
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

    t1, t2, t3, t4 = st.tabs(["Markets", "Nifty levels", "News", "Checklist"])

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
        if fii:
            st.subheader("FII / DII net flows (Rs crore)")
            st.dataframe(pd.DataFrame([{"Category": k, "Date": v["date"], "Net": v["net"]}
                                       for k, v in fii.items()]),
                         hide_index=True, use_container_width=True)
        else:
            st.info("FII/DII data unavailable (NSE often blocks cloud servers). Check nseindia.com.")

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

    with t4:
        st.caption("Ticks reset if you reload the page.")
        st.subheader("Pre-trade")
        for i, item in enumerate(nb.MANUAL_PRETRADE):
            st.checkbox(item, key=f"pre{i}")
        st.subheader("Post-market")
        for i, item in enumerate(nb.MANUAL_POST):
            st.checkbox(item, key=f"post{i}")
        st.info("Go / No-Go: if you can't tick setup, stop-loss, position size and event risk, skip the trade.")

        ups = sorted((d, e) for d, e in events.items()
                     if now.date() <= dt.date.fromisoformat(d) <= now.date() + dt.timedelta(days=7))
        st.subheader("Events in the next 7 days")
        if ups:
            for d, e in ups:
                st.markdown(f"- **{d}**: {e}")
        else:
            st.write("None listed. Add dates to events.json.")


st.title("📈 Nifty 50 Pre-Trade Dashboard")
st.caption("Build v4 - dashboard.py (intraday prices + as-of times)")
if st.button("🔄 Refresh now"):
    st.cache_data.clear()
    st.rerun()
dashboard()
st.caption("Automated summary from public data (Yahoo Finance, NSE, RSS). May be delayed or "
           "inaccurate. Not financial advice.")
