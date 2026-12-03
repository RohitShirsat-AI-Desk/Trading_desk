#!/usr/bin/env python3
"""
Nifty 50 pre-trade brief: auto-checks what can be automated, lists the rest
as manual checkboxes, and delivers the result by email / Telegram / HTML file.

Usage:
    python nifty_daily_brief.py            # daily brief
    python nifty_daily_brief.py --weekly   # weekly planning brief
    python nifty_daily_brief.py --no-send  # only save HTML locally

NOT financial advice. Data comes from free public sources and can be delayed,
wrong or temporarily unavailable. Always verify on your broker/NSE.
"""
import os
import sys
import json
import smtplib
import argparse
import calendar
import datetime as dt
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import requests
import feedparser
import pandas as pd
import yfinance as yf

IST = ZoneInfo("Asia/Kolkata")
BASE = Path(__file__).parent
REPORT_DIR = BASE / "reports"

# ----------------------------- CONFIG ------------------------------------
# Nifty weekly/monthly expiry weekday: Monday=0 ... Tuesday=1 ... Thursday=3.
# NSE has changed this before. VERIFY on nseindia.com and edit if needed.
EXPIRY_WEEKDAY = 1

# Ticker map (Yahoo Finance symbols)
GLOBAL = {
    "S&P 500": "^GSPC", "Nasdaq": "^IXIC", "Dow Jones": "^DJI",
    "S&P 500 Futures": "ES=F",
    "Nikkei 225": "^N225", "Hang Seng": "^HSI", "Kospi": "^KS11",
    "US 10Y Yield": "^TNX", "Dollar Index (DXY)": "DX-Y.NYB",
    "USD/INR": "INR=X", "Brent Crude": "BZ=F", "Gold": "GC=F",
}
INDIA = {"Nifty 50": "^NSEI", "Bank Nifty": "^NSEBANK", "India VIX": "^INDIAVIX"}
HEAVYWEIGHTS = {
    "HDFC Bank": "HDFCBANK.NS", "Reliance": "RELIANCE.NS",
    "ICICI Bank": "ICICIBANK.NS", "Infosys": "INFY.NS", "TCS": "TCS.NS",
    "Bharti Airtel": "BHARTIARTL.NS", "L&T": "LT.NS", "ITC": "ITC.NS",
}

# News sources (RSS)
NEWS_FEEDS = {
    "ET Markets": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "Moneycontrol": "https://www.moneycontrol.com/rss/marketreports.xml",
    "Mint Markets": "https://www.livemint.com/rss/markets",
}
GOOGLE_NEWS_TOPICS = {
    "Nifty / Sensex": "Nifty Sensex",
    "RBI / rates": "RBI repo rate policy",
    "FII / FPI flows": "FII FPI India equities",
    "US Fed / yields": "Federal Reserve rate yields",
    "Crude / rupee": "Brent crude rupee India",
    "Geopolitics / tariffs": "tariffs geopolitics markets India",
    "SEBI / F&O rules": "SEBI F&O rules",
}
# Words that flag a headline as potentially market-moving
KEYWORDS = ["rbi", "repo", "fed", "fomc", "inflation", "cpi", "gdp", "fii",
            "fpi", "crude", "tariff", "sebi", "budget", "election", "war",
            "sanction", "results", "q2", "q3", "q4", "block deal", "ipo",
            "rate cut", "rate hike", "nifty", "sensex", "rupee", "yield"]

# Thresholds for automatic warning flags
VIX_ELEVATED, VIX_HIGH = 18, 22
DXY_MOVE, CRUDE_MOVE, INR_MOVE, US10Y_MOVE = 0.5, 2.0, 0.4, 2.0  # in %

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/120 Safari/537.36"}


# ----------------------------- DATA --------------------------------------
def _quote_fetch(symbol: str, intraday: bool = True):
    """Latest price and % change vs previous close, plus an 'as of' time (IST)."""
    try:
        t = yf.Ticker(symbol)
        daily_history = t.history(period="10d", interval="1d").dropna(subset=["Close"])
        daily = daily_history["Close"]
        intra_history = None
        intra = None
        if intraday:
            try:
                intra_history = t.history(period="5d", interval="5m").dropna(subset=["Close"])
                intra = intra_history["Close"]
            except Exception:
                intra = None
        if intra is not None and len(intra):
            ts = intra.index[-1]
            prior = daily[[d.date() < ts.date() for d in daily.index]]
            if len(prior):
                last, prev = float(intra.iloc[-1]), float(prior.iloc[-1])
                day = intra_history[[d.date() == ts.date() for d in intra_history.index]]
                open_price = float(day["Open"].iloc[0]) if len(day) and "Open" in day else None
                return {"last": last, "chg": (last / prev - 1) * 100,
                        "asof": ts.tz_convert(IST).strftime("%d %b %H:%M"),
                        "open": open_price}
        if len(daily) >= 2:  # fallback: daily closes only
            last, prev = float(daily.iloc[-1]), float(daily.iloc[-2])
            return {"last": last, "chg": (last / prev - 1) * 100,
                    "asof": daily.index[-1].strftime("%d %b") + " (close)",
                    "open": float(daily_history["Open"].iloc[-1])
                    if "Open" in daily_history and pd.notna(daily_history["Open"].iloc[-1]) else None}
        return None
    except Exception:
        return None


_QUOTE_CACHE = {}   # last good quote per symbol, shown (marked stale) if Yahoo throttles us
_HIST_CACHE = {}
# Instruments where a daily close is enough: saves one Yahoo request each
DAILY_ONLY = {"GC=F", "^DJI", "^IXIC", "^GSPC"}


def quote(symbol: str, intraday: bool = True):
    """Latest quote; on failure (e.g. Yahoo rate limit) returns the last good one, marked stale."""
    r = _quote_fetch(symbol, intraday)
    if r:
        _QUOTE_CACHE[symbol] = r
        return r
    old = _QUOTE_CACHE.get(symbol)
    if old:
        return {**old, "asof": old["asof"].replace(" (stale)", "") + " (stale)"}
    return None


def quotes(mapping: dict) -> dict:
    return {name: quote(sym, intraday=not (sym in DAILY_ONLY or sym.endswith(".NS")))
            for name, sym in mapping.items()}


def yahoo_history(symbol, period, interval):
    """Chart data with one retry. Returns (DataFrame, is_stale). Falls back to the last good copy."""
    import time
    key, err = (symbol, period, interval), None
    for attempt in range(2):
        try:
            h = yf.Ticker(symbol).history(period=period, interval=interval).dropna(subset=["Close"])
            if len(h):
                _HIST_CACHE[key] = h
                return h, False
            err = RuntimeError("Yahoo returned no data (it may be rate limiting this server)")
        except Exception as e:
            err = e
        if attempt == 0:
            time.sleep(1.5)
    if key in _HIST_CACHE:
        return _HIST_CACHE[key], True
    raise err


PIVOT_METHODS = ["Classic", "Fibonacci", "Camarilla", "Woodie"]


def pivot_levels(H, L, C, method="Classic"):
    """Ordered {name: price}, highest first. H/L/C = previous period's high, low, close."""
    rng = H - L
    p = (H + L + C) / 3
    if method == "Woodie":
        p = (H + L + 2 * C) / 4
        return {"R2": p + rng, "R1": 2 * p - L, "Pivot": p, "S1": 2 * p - H, "S2": p - rng}
    if method == "Fibonacci":
        return {"R3": p + rng, "R2": p + 0.618 * rng, "R1": p + 0.382 * rng, "Pivot": p,
                "S1": p - 0.382 * rng, "S2": p - 0.618 * rng, "S3": p - rng}
    if method == "Camarilla":  # R3/S3 = reversal zones, R4/S4 = breakout levels
        k = 1.1
        return {"R4": C + rng * k / 2, "R3": C + rng * k / 4, "R2": C + rng * k / 6, "R1": C + rng * k / 12,
                "Pivot": p, "S1": C - rng * k / 12, "S2": C - rng * k / 6, "S3": C - rng * k / 4,
                "S4": C - rng * k / 2}
    return {"R2": p + rng, "R1": 2 * p - L, "Pivot": p, "S1": 2 * p - H, "S2": p - rng}


def _ohlc_periods(h):
    """High/low/close of the last completed day, week and month (for pivot periods)."""
    out = {"day": (float(h["High"].iloc[-1]), float(h["Low"].iloc[-1]), float(h["Close"].iloc[-1]))}
    idx = h.index.tz_localize(None) if getattr(h.index, "tz", None) is not None else h.index
    today = pd.Timestamp(dt.datetime.now(IST).date())
    for key, freq in (("week", "W"), ("month", "M")):
        try:
            g = h.assign(_p=idx.to_period(freq)).groupby("_p").agg(
                High=("High", "max"), Low=("Low", "min"), Close=("Close", "last"))
            g = g[g.index < today.to_period(freq)]
            if len(g):
                r = g.iloc[-1]
                out[key] = (float(r["High"]), float(r["Low"]), float(r["Close"]))
        except Exception:
            pass
    return out


def tech_from_df(h):
    """h: DataFrame with High/Low/Close and a date index, oldest first."""
    h = h.dropna(subset=["High", "Low", "Close"])
    now = dt.datetime.now(IST)
    if h.index[-1].date() == now.date() and now.time() < dt.time(15, 35):
        h = h.iloc[:-1]  # today's candle is still forming; use completed sessions
    c, hi, lo = h["Close"], h["High"], h["Low"]
    last = h.iloc[-1]
    H, L, C = float(last["High"]), float(last["Low"]), float(last["Close"])
    p = (H + L + C) / 3
    delta = c.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = 100.0 if loss.iloc[-1] == 0 else float(100 - 100 / (1 + gain.iloc[-1] / loss.iloc[-1]))
    d20, d50, d200 = (float(c.rolling(n).mean().iloc[-1]) for n in (20, 50, 200))
    if C > d20 > d50:
        trend = "Uptrend (close > 20DMA > 50DMA)"
    elif C < d20 < d50:
        trend = "Downtrend (close < 20DMA < 50DMA)"
    else:
        trend = "Mixed / sideways"
    wk = h.tail(5)
    return {
        "ohlc": _ohlc_periods(h),
        "day_chg": (float(c.iloc[-1]) / float(c.iloc[-2]) - 1) * 100 if len(c) > 1 else None,
        "date": h.index[-1].strftime("%d %b %Y"),
        "H": H, "L": L, "C": C, "pivot": p,
        "R1": 2 * p - L, "R2": p + (H - L), "S1": 2 * p - H, "S2": p - (H - L),
        "dma20": d20, "dma50": d50, "dma200": d200, "rsi": rsi,
        "trend": trend,
        "wk_high": float(wk["High"].max()), "wk_low": float(wk["Low"].min()),
        "hi52": float(hi.tail(252).max()), "lo52": float(lo.tail(252).min()),
    }


def nifty_technicals():
    try:
        return tech_from_df(yf.Ticker("^NSEI").history(period="14mo"))
    except Exception:
        return None


# ---- Zerodha Kite (optional). Set KITE to a kite_source.KiteData to use it. ----
KITE = None
LAST_KITE_ERROR = None
KITE_INDIA = {"Nifty 50": "NSE:NIFTY 50", "Bank Nifty": "NSE:NIFTY BANK",
              "India VIX": "NSE:INDIA VIX"}
KITE_HEAVY = {"HDFC Bank": "NSE:HDFCBANK", "Reliance": "NSE:RELIANCE",
              "ICICI Bank": "NSE:ICICIBANK", "Infosys": "NSE:INFY", "TCS": "NSE:TCS",
              "Bharti Airtel": "NSE:BHARTIARTL", "L&T": "NSE:LT", "ITC": "NSE:ITC"}


def market_data():
    """Return (india, glob, heavy, tech, source). Indian data from Kite when KITE is set
    (falls back to Yahoo if Kite fails); global cues always come from Yahoo."""
    global LAST_KITE_ERROR
    glob = quotes(GLOBAL)
    india = heavy = tech = None
    source = "Yahoo Finance"
    if KITE is not None:
        errors = []
        try:
            raw = KITE.fetch({**KITE_INDIA, **KITE_HEAVY})
            india, heavy = KITE.pick(raw, KITE_INDIA), KITE.pick(raw, KITE_HEAVY)
            source = "Zerodha Kite (India) + Yahoo Finance (global)"
            try:
                token = raw[KITE_INDIA["Nifty 50"]]["instrument_token"]
                tech = tech_from_df(KITE.daily_history(token))
            except Exception as e:
                errors.append(f"history: {type(e).__name__}: {e}")
        except Exception as e:
            errors.append(f"quotes: {type(e).__name__}: {e}")
            india = heavy = None
            source = "Yahoo Finance (Kite failed)"
        LAST_KITE_ERROR = "; ".join(errors) or None
    india = india or quotes(INDIA)
    heavy = heavy or quotes(HEAVYWEIGHTS)
    tech = tech or nifty_technicals()
    return india, glob, heavy, tech, source


def fii_dii():
    """NSE's endpoint needs browser-like headers + cookies; it can break."""
    try:
        s = requests.Session()
        s.headers.update(HEADERS)
        s.get("https://www.nseindia.com", timeout=10)
        r = s.get("https://www.nseindia.com/api/fiidiiTradeReact", timeout=10)
        r.raise_for_status()
        out = {}
        for row in r.json():
            out[row["category"]] = {
                "date": row.get("date"),
                "net": float(str(row["netValue"]).replace(",", "")),
            }
        return out
    except Exception:
        return None


def fetch_news(per_feed=6):
    items = []
    urls = dict(NEWS_FEEDS)
    for label, q in GOOGLE_NEWS_TOPICS.items():
        urls[label] = ("https://news.google.com/rss/search?q="
                       + requests.utils.quote(q + " when:1d")
                       + "&hl=en-IN&gl=IN&ceid=IN:en")
    for source, url in urls.items():
        try:
            feed = feedparser.parse(url, request_headers=HEADERS)
            for e in feed.entries[:per_feed]:
                title = e.get("title", "").strip()
                items.append({
                    "source": source, "title": title, "link": e.get("link", ""),
                    "hot": any(k in title.lower() for k in KEYWORDS),
                })
        except Exception:
            continue
    seen, uniq = set(), []
    for it in items:  # de-duplicate by title
        key = it["title"].lower()[:70]
        if key not in seen:
            seen.add(key)
            uniq.append(it)
    return uniq


def load_events():
    """events.json format: {"2026-12-05": "RBI MPC decision", ...}"""
    f = BASE / "events.json"
    if f.exists():
        try:
            return json.loads(f.read_text())
        except Exception:
            return {}
    return {}


def last_weekday_of_month(year, month, weekday):
    last = calendar.monthrange(year, month)[1]
    d = dt.date(year, month, last)
    while d.weekday() != weekday:
        d -= dt.timedelta(days=1)
    return d


def next_weekday(d, weekday):
    return d + dt.timedelta(days=(weekday - d.weekday()) % 7)


# ----------------------------- ANALYSIS ----------------------------------
def build_flags(india, glob, fii, today, events):
    """Return list of (level, text). level: 'warn' | 'ok' | 'info'."""
    flags = []
    vix = india.get("India VIX")
    if vix:
        v = vix["last"]
        if v >= VIX_HIGH:
            flags.append(("warn", f"India VIX {v:.1f} is HIGH: expect wide swings, cut position size."))
        elif v >= VIX_ELEVATED:
            flags.append(("warn", f"India VIX {v:.1f} is elevated: size down, widen stops."))
        else:
            flags.append(("ok", f"India VIX {v:.1f} is in a normal/low range."))
        if vix["chg"] > 5:
            flags.append(("warn", f"VIX jumped {vix['chg']:.1f}% in the last session."))

    def chk(name, thr, bad_if_up=True, label=None):
        q = glob.get(name)
        if not q:
            return
        label = label or name
        if bad_if_up and q["chg"] >= thr:
            flags.append(("warn", f"{label} up {q['chg']:.2f}%: usually a headwind for Indian equities."))
        elif (not bad_if_up) and q["chg"] <= -thr:
            flags.append(("warn", f"{label} down {abs(q['chg']):.2f}%: negative global cue."))

    chk("Dollar Index (DXY)", DXY_MOVE)
    chk("USD/INR", INR_MOVE, label="USD/INR (rupee weaker)")
    chk("Brent Crude", CRUDE_MOVE)
    chk("US 10Y Yield", US10Y_MOVE, label="US 10Y yield")
    for idx in ("S&P 500", "Nasdaq"):
        chk(idx, 1.0, bad_if_up=False)

    # Rough gap indication (proxy, since GIFT Nifty isn't on free APIs)
    pts = [glob[k]["chg"] for k in ("S&P 500 Futures", "Nikkei 225", "Hang Seng", "Kospi")
           if glob.get(k)]
    if pts:
        avg = sum(pts) / len(pts)
        bias = "gap-up bias" if avg > 0.4 else "gap-down bias" if avg < -0.4 else "flat open bias"
        flags.append(("info", f"Global proxy (US futures + Asia avg {avg:+.2f}%): {bias}. "
                              "Confirm with GIFT Nifty on NSE IX / your broker."))

    if fii:
        for k, v in fii.items():
            if "FII" in k.upper() or "FPI" in k.upper():
                if v["net"] < -2000:
                    flags.append(("warn", f"FII net SELLING {v['net']:,.0f} Cr on {v['date']}."))
                elif v["net"] > 2000:
                    flags.append(("ok", f"FII net BUYING {v['net']:,.0f} Cr on {v['date']}."))
                else:
                    flags.append(("info", f"FII net {v['net']:,.0f} Cr on {v['date']} (modest)."))
            if "DII" in k.upper():
                flags.append(("info", f"DII net {v['net']:,.0f} Cr on {v['date']}."))

    # Expiry
    weekly = next_weekday(today, EXPIRY_WEEKDAY)
    monthly = last_weekday_of_month(today.year, today.month, EXPIRY_WEEKDAY)
    if today == monthly:
        flags.append(("warn", "MONTHLY expiry day: expect extra volatility and pinning."))
    elif today == weekly:
        flags.append(("warn", "WEEKLY expiry day: expect extra volatility."))
    else:
        flags.append(("info", f"Next weekly expiry: {weekly:%a %d %b}; monthly: {monthly:%a %d %b} "
                              "(holiday shifts not auto-detected)."))

    # Events from events.json
    ev = events.get(today.isoformat())
    if ev:
        flags.append(("warn", f"EVENT TODAY: {ev}"))
    if today.weekday() == 4:
        flags.append(("info", "Friday: decide on weekend gap risk before holding positions."))
    return flags


def caution_level(flags):
    n = sum(1 for lvl, _ in flags if lvl == "warn")
    return ("HIGH CAUTION", "#c0392b") if n >= 4 else \
           ("MODERATE CAUTION", "#e67e22") if n >= 2 else ("NORMAL", "#27ae60")


# ----------------------------- RENDER ------------------------------------
def fmt(q, dec=2):
    if not q:
        return "<td>n/a</td><td>n/a</td>"
    color = "#27ae60" if q["chg"] >= 0 else "#c0392b"
    return (f"<td>{q['last']:,.{dec}f}</td>"
            f"<td style='color:{color}'>{q['chg']:+.2f}%</td>")


def table(title, data):
    rows = "".join(f"<tr><td>{escape(n)}</td>{fmt(q)}</tr>" for n, q in data.items())
    return (f"<h3>{title}</h3><table><tr><th>Instrument</th><th>Last</th>"
            f"<th>Chg</th></tr>{rows}</table>")


MANUAL_PRETRADE = [
    "Clear setup matching my strategy (not FOMO / revenge trade)",
    "Entry, stop-loss and target defined BEFORE entering",
    "Risk:reward at least 1:2 (or my own rule)",
    "Risk per trade within 1-2% of capital; size calculated from stop distance",
    "No major event inside my trade window (or I sized for it)",
    "Daily max-loss limit set; I will stop if hit",
    "Checked GIFT Nifty and open interest / PCR on NSE option chain",
    "Checked results / block deals / rating changes for Nifty heavyweights",
]
MANUAL_POST = [
    "Final FII/DII flows noted", "Trade journal updated (reason, outcome, emotions)",
    "Next-day levels marked; next-day calendar checked",
]
MANUAL_WEEKLY = [
    "Reviewed last week's trades (win rate, avg R:R, repeated mistakes)",
    "Weekly chart trend and key levels marked",
    "High-impact events for the week added to events.json",
    "Heavyweight earnings dates for the week checked",
    "Set weekly goals: max trades and max weekly loss",
    "Checked SEBI / regulatory changes affecting F&O, margins or tax",
]


def checklist(items):
    return "<ul class='cb'>" + "".join(f"<li>&#9744; {escape(i)}</li>" for i in items) + "</ul>"


def build_html(mode, now, india, glob, heavy, tech, fii, news, flags, events):
    label, color = caution_level(flags)
    icon = {"warn": "&#9888;&#65039;", "ok": "&#9989;", "info": "&#8505;&#65039;"}
    flag_html = "".join(f"<li>{icon[l]} {escape(t)}</li>" for l, t in flags)

    tech_html = "<p>Technical data unavailable.</p>"
    if tech:
        t = tech
        tech_html = f"""
        <p>Last session ({t['date']}): H {t['H']:,.0f} / L {t['L']:,.0f} / C {t['C']:,.0f}</p>
        <table>
        <tr><th>S2</th><th>S1</th><th>Pivot</th><th>R1</th><th>R2</th></tr>
        <tr><td>{t['S2']:,.0f}</td><td>{t['S1']:,.0f}</td><td>{t['pivot']:,.0f}</td>
            <td>{t['R1']:,.0f}</td><td>{t['R2']:,.0f}</td></tr></table>
        <p>20DMA {t['dma20']:,.0f} | 50DMA {t['dma50']:,.0f} | 200DMA {t['dma200']:,.0f}
           | RSI(14) {t['rsi']:.0f}<br>
           5-day range {t['wk_low']:,.0f} - {t['wk_high']:,.0f} |
           52-wk range {t['lo52']:,.0f} - {t['hi52']:,.0f}<br>
           <b>Trend:</b> {escape(t['trend'])}</p>"""

    hot = [n for n in news if n["hot"]][:15]
    rest = [n for n in news if not n["hot"]][:10]

    def news_li(n):
        return (f"<li><a href='{escape(n['link'])}'>{escape(n['title'])}</a> "
                f"<small>({escape(n['source'])})</small></li>")

    news_html = ("<h3>Headlines flagged as market-relevant</h3><ul>"
                 + "".join(map(news_li, hot)) + "</ul>"
                 + "<h3>Other headlines</h3><ul>" + "".join(map(news_li, rest)) + "</ul>")

    upcoming = ""
    today = now.date()
    ups = sorted((d, e) for d, e in events.items()
                 if today <= dt.date.fromisoformat(d) <= today + dt.timedelta(days=7))
    if ups:
        upcoming = "<h3>Events in the next 7 days (events.json)</h3><ul>" + "".join(
            f"<li><b>{d}</b>: {escape(e)}</li>" for d, e in ups) + "</ul>"
    else:
        upcoming = ("<p><i>No events found in events.json for the next 7 days. Add RBI/Fed/CPI/"
                    "earnings dates there.</i></p>")

    title = "Weekly Nifty Planning Brief" if mode == "weekly" else "Daily Nifty Pre-Trade Brief"
    manual = MANUAL_WEEKLY if mode == "weekly" else MANUAL_PRETRADE
    return f"""<html><head><meta charset="utf-8"><style>
    body{{font-family:Arial,sans-serif;max-width:820px;margin:auto;color:#222}}
    table{{border-collapse:collapse;margin:6px 0}} td,th{{border:1px solid #ddd;padding:4px 10px;text-align:right}}
    td:first-child,th:first-child{{text-align:left}} th{{background:#f4f4f4}}
    .banner{{padding:10px;color:#fff;background:{color};border-radius:6px;font-weight:bold}}
    ul.cb{{list-style:none;padding-left:4px}} small{{color:#777}}
    </style></head><body>
    <h2>{title}</h2><p>{now:%A, %d %b %Y %H:%M} IST</p>
    <div class="banner">Overall: {label} ({sum(1 for l, _ in flags if l == 'warn')} warning flags)</div>
    <h3>Auto-checked flags</h3><ul>{flag_html}</ul>
    {table("India", india)}{table("Global cues", glob)}{table("Nifty heavyweights", heavy)}
    <h3>Nifty levels and trend</h3>{tech_html}
    <h3>Upcoming events</h3>{upcoming}
    {news_html}
    <h3>Manual checklist (tick yourself)</h3>{checklist(manual)}
    <h3>Post-market</h3>{checklist(MANUAL_POST)}
    <p><b>Go / No-Go:</b> if you can't tick setup, stop-loss, position size and event risk, skip the trade.</p>
    <hr><small>Automated summary from public data (Yahoo Finance, NSE, RSS feeds). May be delayed
    or inaccurate. Not financial advice.</small></body></html>"""


def build_text(mode, now, flags, tech):
    label, _ = caution_level(flags)
    lines = [f"{'WEEKLY' if mode == 'weekly' else 'DAILY'} NIFTY BRIEF - {now:%d %b %Y}",
             f"Overall: {label}", ""]
    for lvl, t in flags:
        lines.append({"warn": "! ", "ok": "+ ", "info": "- "}[lvl] + t)
    if tech:
        lines += ["", f"S2 {tech['S2']:,.0f} | S1 {tech['S1']:,.0f} | Pivot {tech['pivot']:,.0f} | "
                      f"R1 {tech['R1']:,.0f} | R2 {tech['R2']:,.0f}",
                  f"Trend: {tech['trend']} | RSI {tech['rsi']:.0f}"]
    lines += ["", "Full report sent by email / saved as HTML."]
    return "\n".join(lines)


# ----------------------------- DELIVERY ----------------------------------
def send_email(subject, html_body):
    user, pwd, to = (os.getenv(k) for k in ("SMTP_USER", "SMTP_PASS", "MAIL_TO"))
    if not (user and pwd and to):
        return False
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.attach(MIMEText(html_body, "html"))
    with smtplib.SMTP_SSL(os.getenv("SMTP_HOST", "smtp.gmail.com"),
                          int(os.getenv("SMTP_PORT", "465"))) as s:
        s.login(user, pwd)
        s.sendmail(user, [x.strip() for x in to.split(",")], msg.as_string())
    return True


def send_telegram(text):
    token, chat = os.getenv("TG_TOKEN"), os.getenv("TG_CHAT_ID")
    if not (token and chat):
        return False
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": text[:4000]}, timeout=15)
    return r.ok


# ----------------------------- MAIN --------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weekly", action="store_true")
    ap.add_argument("--no-send", action="store_true")
    args = ap.parse_args()
    mode = "weekly" if args.weekly else "daily"
    now = dt.datetime.now(IST)

    print("Fetching market data...")
    global KITE
    if os.getenv("KITE_API_KEY") and os.getenv("KITE_ACCESS_TOKEN"):
        from kiteconnect import KiteConnect
        from kite_source import KiteData
        k = KiteConnect(api_key=os.getenv("KITE_API_KEY"))
        k.set_access_token(os.getenv("KITE_ACCESS_TOKEN"))
        KITE = KiteData(k)
    india, glob, heavy, tech, source = market_data()
    print("Data source:", source, "|", LAST_KITE_ERROR or "ok")
    fii = fii_dii()
    print("Fetching news...")
    news = fetch_news()
    events = load_events()
    flags = build_flags(india, glob, fii, now.date(), events)

    html = build_html(mode, now, india, glob, heavy, tech, fii, news, flags, events)
    REPORT_DIR.mkdir(exist_ok=True)
    out = REPORT_DIR / f"nifty_{mode}_{now:%Y%m%d}.html"
    out.write_text(html, encoding="utf-8")
    print(f"Saved {out}")

    if args.no_send:
        return
    subject = f"Nifty {mode} brief {now:%d %b}: {caution_level(flags)[0]}"
    try:
        print("Email sent." if send_email(subject, html) else "Email not configured; skipped.")
    except Exception as e:
        print(f"Email failed: {e}")
    try:
        print("Telegram sent." if send_telegram(build_text(mode, now, flags, tech))
              else "Telegram not configured; skipped.")
    except Exception as e:
        print(f"Telegram failed: {e}")


if __name__ == "__main__":
    sys.exit(main())
