"""Automatic trade-log analysis: turns your trades into plain-English findings.
Pure pandas, no UI code. Rule-based and deterministic (no AI service, no cost).
Every finding states its evidence and warns when the sample is small."""
import datetime as dt

import pandas as pd

import journal_logic as jl

RULES = {
    "Moved stop": "Enter the stop as a real order the moment you enter the trade, and never widen it.",
    "FOMO": "Trade only at your setup's trigger. If you missed the entry, skip the trade.",
    "Oversized": "Size every trade with the position-size calculator at a fixed risk % (1% or less).",
    "Revenge trade": "After two losses in a day, stop trading for the day.",
    "Early exit": "Write the exit plan before entering; exit only at target, at stop, or if the thesis breaks.",
    "No setup": "No trade without a named setup from your list. If it has no name, it's not a trade.",
    "Ignored event risk": "Check the events list before entering; skip or halve size around major events.",
}
LEVEL_ORDER = {"alert": 0, "warn": 1, "good": 2, "info": 3}


def inr(x):
    return f"₹{x:,.0f}" if x >= 0 else f"-₹{abs(x):,.0f}"


def _hint(n):
    return "" if n >= 10 else f" (only {n} trades so far, so treat this as a hint, not a fact)"


def _f(level, title, detail, table=None):
    return {"level": level, "title": title, "detail": detail, "table": table}


def _streaks(pnl):
    longest_loss = cur = best_win = cur_w = 0
    for p in pnl:
        cur = cur + 1 if p < 0 else 0
        cur_w = cur_w + 1 if p > 0 else 0
        longest_loss, best_win = max(longest_loss, cur), max(best_win, cur_w)
    cs, kind = 0, None
    for p in reversed(list(pnl)):
        k = "win" if p > 0 else "loss" if p < 0 else None
        if k is None or (kind and k != kind):
            break
        kind, cs = k, cs + 1
    return longest_loss, best_win, kind, cs


def analyze(df):
    out = {"n": 0, "confidence": "none", "findings": [], "focus": None, "summary": {}}
    if df is None or df.empty:
        return out
    c = jl.closed(df)
    findings, focus_candidates = [], []
    open_n = int((df["status"] == "Open").sum())

    if open_n:
        no_stop_open = int(((df["status"] == "Open") & (df["stop"].isna() | (df["stop"] == 0))).sum())
        if no_stop_open:
            findings.append(_f("alert", f"{no_stop_open} open trade(s) have no stop loss",
                               "An open position without a defined stop is uncontrolled risk."))
    if c.empty:
        findings.append(_f("info", "No closed trades yet", "Close a trade to start the analysis."))
        out["findings"] = findings
        return out

    c = c.sort_values(["date", "id"] if "id" in c else ["date"]).reset_index(drop=True)
    n = len(c)
    out["n"] = n
    out["confidence"] = "very low" if n < 10 else "low" if n < 30 else "moderate" if n < 100 else "good"
    st = jl.stats(df)
    out["summary"] = st

    wins, losses = c[c["pnl"] > 0], c[c["pnl"] < 0]
    win_rate = len(wins) / n
    if len(wins) and len(losses):
        aw, al = wins["pnl"].mean(), abs(losses["pnl"].mean())
        needed = al / (aw + al)
        edge = win_rate - needed
        text = (f"You win {win_rate:.0%} of trades. Your average win is {inr(aw)} and average loss {inr(al)}, "
                f"so you need to win {needed:.0%} to break even. Expectancy is {inr(st['expectancy'])} per trade."
                + _hint(n))
        level = "good" if edge > 0.05 else "warn" if edge >= 0 else "alert"
        title = ("Your win rate comfortably beats breakeven" if level == "good" else
                 "Your edge is thin: win rate is only just above breakeven" if level == "warn" else
                 "Your win rate is BELOW the breakeven level for your win/loss sizes")
        findings.append(_f(level, title, text))
        if level == "alert":
            focus_candidates.append((5, "Fix the payoff: cut losses smaller or let winners run",
                                     "Cut the average loss (tighter stops, smaller size) or hold winners to target.",
                                     text))
    elif not len(losses):
        findings.append(_f("info", "No losing trades yet",
                           "Every closed trade is a winner or breakeven. That's too few outcomes to judge your risk control."))

    m = c[c["mistake"] != "None"]
    clean = c[c["mistake"] == "None"]
    if len(m):
        g = m.groupby("mistake").agg(trades=("pnl", "size"), total_pnl=("pnl", "sum"),
                                     avg_pnl=("pnl", "mean"), avg_r=("r", "mean")).round(2).sort_values("total_pnl")
        worst, row = g.index[0], g.iloc[0]
        findings.append(_f(
            "alert" if (row.total_pnl < 0 and row.trades >= 3) else "warn" if row.total_pnl < 0 else "info",
            f"Biggest leak: '{worst}'" if row.total_pnl < 0 else "Mistake tags are not your main problem",
            (f"{int(row.trades)} trades tagged '{worst}' lost {inr(abs(row.total_pnl))} in total. "
             f"Without those trades your total P&L would be {inr(c['pnl'].sum() - row.total_pnl)} "
             f"instead of {inr(c['pnl'].sum())} (simple arithmetic, not a guarantee)." if row.total_pnl < 0 else
             "None of your tagged mistakes has a net loss so far.") + _hint(int(row.trades)), g))
        if row.total_pnl < 0 and row.trades >= 2 and worst in RULES:
            focus_candidates.append((1, f"Eliminate '{worst}'", RULES[worst],
                                     f"{int(row.trades)} trades, {inr(row.total_pnl)} total"))
        findings.append(_f(
            "warn" if m["pnl"].sum() < clean["pnl"].sum() else "info",
            f"{len(m) / n:.0%} of your trades carry a mistake tag",
            f"Tagged trades total {inr(m['pnl'].sum())} (avg {inr(m['pnl'].mean())}); clean trades total "
            f"{inr(clean['pnl'].sum())} (avg {inr(clean['pnl'].mean()) if len(clean) else 'n/a'})."))
    elif n >= 10:
        findings.append(_f("info", "No mistakes tagged yet",
                           "Zero mistakes in 10+ trades is rare. Review your notes honestly: moved stops, "
                           "chasing entries and oversizing usually hide here."))

    rr = c.dropna(subset=["r"])
    if len(rr):
        lose_r = rr[rr["r"] < 0]
        big = lose_r[lose_r["r"] < -1.25]
        if len(big) >= 2 and len(big) / max(len(lose_r), 1) >= 0.15:
            risk = rr.loc[big.index, "pnl"] / rr.loc[big.index, "r"]
            excess = float((big["pnl"] + risk).sum())
            findings.append(_f("alert", f"{len(big)} losses were bigger than your planned risk",
                               f"These lost more than 1.25R, so exits went beyond the stop (stop moved, ignored, or "
                               f"a gap). Estimated extra loss beyond plan: {inr(excess)}." + _hint(len(big))))
            focus_candidates.append((2, "Respect your stop",
                                     "Place the stop as a real order and don't touch it once you're in.",
                                     f"{len(big)} losses exceeded 1.25R"))
        wr, lr = rr[rr["pnl"] > 0]["r"].mean(), rr[rr["pnl"] < 0]["r"].mean()
        if pd.notna(wr) and pd.notna(lr) and wr < abs(lr) * 0.9:
            findings.append(_f("warn", "Winners are smaller than losers in R terms",
                               f"Winners average {wr:.2f}R while losers average {lr:.2f}R. You may be cutting winners "
                               "short or letting losers run." + _hint(n)))
    nostop = int((c["stop"].isna() | (c["stop"] == 0)).sum())
    if nostop:
        findings.append(_f("info", f"{nostop} closed trade(s) have no stop recorded",
                           "R-multiple can't be calculated for them. Record the planned stop on every trade."))

    s = c[c["setup"] != "n/a"].groupby("setup").agg(
        trades=("pnl", "size"), total_pnl=("pnl", "sum"), avg_pnl=("pnl", "mean"),
        win_rate=("pnl", lambda x: (x > 0).mean() * 100), avg_r=("r", "mean")).round(2)
    s = s[s["trades"] >= 3].sort_values("total_pnl", ascending=False)
    if len(s) >= 2:
        best, worst = s.index[0], s.index[-1]
        if s.iloc[0].total_pnl > 0:
            findings.append(_f("good", f"Best setup so far: '{best}'",
                               f"{int(s.iloc[0].trades)} trades, {inr(s.iloc[0].total_pnl)} total, "
                               f"{s.iloc[0].win_rate:.0f}% wins." + _hint(int(s.iloc[0].trades)), s))
        if s.iloc[-1].total_pnl < 0:
            findings.append(_f("warn", f"Weakest setup: '{worst}'",
                               f"{int(s.iloc[-1].trades)} trades, {inr(s.iloc[-1].total_pnl)} total."
                               + _hint(int(s.iloc[-1].trades)), s))
            if s.iloc[-1].trades >= 5:
                focus_candidates.append((4, f"Pause or rethink the '{worst}' setup",
                                         "Stop trading it live (or paper trade it) until you understand why it loses.",
                                         f"{int(s.iloc[-1].trades)} trades, {inr(s.iloc[-1].total_pnl)}"))

    calm = c[c["caution"] == "NORMAL"]
    hot = c[c["caution"].isin(["MODERATE CAUTION", "HIGH CAUTION"])]
    if len(calm) >= 3 and len(hot) >= 3:
        a, b = hot["pnl"].mean(), calm["pnl"].mean()
        tbl = jl.group_table(c, "caution")
        if a < b:
            findings.append(_f("warn" if a < 0 else "info", "You do worse on high-caution days",
                               f"Average P&L is {inr(a)} on caution days vs {inr(b)} on normal days "
                               f"({len(hot)} vs {len(calm)} trades)." + _hint(min(len(hot), len(calm))), tbl))
            if a < 0:
                focus_candidates.append((3, "Trade smaller (or skip) on caution days",
                                         "When the dashboard shows caution, halve your size or sit out.",
                                         f"avg {inr(a)} on caution days vs {inr(b)} normal"))
        else:
            findings.append(_f("good", "You handle caution days fine",
                               f"Average P&L is {inr(a)} on caution days vs {inr(b)} on normal days."
                               + _hint(min(len(hot), len(calm))), tbl))
    wd = c.groupby("weekday").agg(trades=("pnl", "size"), total_pnl=("pnl", "sum"),
                                  avg_pnl=("pnl", "mean")).round(0)
    wd = wd[wd["trades"] >= 3]
    if len(wd) >= 2 and wd["avg_pnl"].min() < 0:
        findings.append(_f("info", f"Weakest weekday: {wd['avg_pnl'].idxmin()}",
                           f"Average {inr(wd['avg_pnl'].min())} per trade there; best is {wd['avg_pnl'].idxmax()} "
                           f"({inr(wd['avg_pnl'].max())})." + _hint(int(wd.loc[wd['avg_pnl'].idxmin(), 'trades'])), wd))
    dr = c.groupby("direction").agg(trades=("pnl", "size"), total_pnl=("pnl", "sum"),
                                    avg_pnl=("pnl", "mean")).round(0)
    if len(dr) == 2 and dr["trades"].min() >= 3:
        findings.append(_f("info", "Long vs short performance",
                           f"Longs: {inr(dr.loc['Long', 'total_pnl'])}; shorts: {inr(dr.loc['Short', 'total_pnl'])}.", dr))

    c["prev_pnl"] = c.groupby("date")["pnl"].shift(1)
    after = c[c["prev_pnl"] < 0]
    other = c[~(c["prev_pnl"] < 0)]
    if len(after) >= 5 and len(other) >= 5:
        a, b = after["pnl"].mean(), other["pnl"].mean()
        if a < b and a < 0:
            findings.append(_f("alert", "Trades right after a loss perform worse",
                               f"Same-day trades following a loss average {inr(a)} vs {inr(b)} otherwise "
                               f"({len(after)} vs {len(other)} trades). Classic revenge/tilt pattern."
                               + _hint(len(after))))
            focus_candidates.append((2, "Stop after two losses in a day",
                                     RULES["Revenge trade"], f"after-loss trades average {inr(a)}"))
    if "override" in c:
        overridden, followed = c[c["override"]], c[~c["override"]]
        if len(overridden) >= 3 and len(followed) >= 3:
            override_pnl = overridden["pnl"].mean()
            followed_pnl = followed["pnl"].mean()
            if override_pnl < followed_pnl:
                findings.append(_f(
                    "alert" if override_pnl < 0 else "warn",
                    "Trades taken against your own pre-trade gate do worse",
                    f"{len(overridden)} trades logged after overriding the gate average "
                    f"{inr(override_pnl)} vs {inr(followed_pnl)} for the rest."
                    + _hint(len(overridden)),
                ))
                focus_candidates.append((
                    2, "Respect your pre-trade gate",
                    "When the gate says stop (checklist, loss limit, trade cap), don't trade.",
                    f"override trades average {inr(override_pnl)}",
                ))
    daily = c.groupby("date").agg(trades=("pnl", "size"), pnl=("pnl", "sum"))
    heavy, light = daily[daily["trades"] >= 4], daily[daily["trades"] < 4]
    if len(heavy) >= 3 and len(light) >= 3 and heavy["pnl"].mean() < light["pnl"].mean():
        findings.append(_f("warn", "Overtrading: busy days earn less",
                           f"Days with 4+ trades average {inr(heavy['pnl'].mean())} vs {inr(light['pnl'].mean())} "
                           f"on lighter days ({len(heavy)} vs {len(light)} days)." + _hint(len(heavy))))
        focus_candidates.append((6, "Cap your trades per day", "Set a maximum number of trades per day (for example 3).",
                                 f"busy days avg {inr(heavy['pnl'].mean())}"))

    ll, bw, kind, cs = _streaks(c["pnl"])
    findings.append(_f("info", "Streaks and drawdown",
                       f"Longest losing streak: {ll} trades. Longest winning streak: {bw}. "
                       f"Current streak: {cs} {('win' if kind == 'win' else 'loss') + ('' if cs == 1 else ('s' if kind == 'win' else 'es')) if kind else 'none'}. "
                       f"Max drawdown: {inr(st['max_drawdown'])}. Plan your risk so a streak like your longest "
                       "losing run doesn't force you to quit."))
    if n >= 20:
        recent, prior = c.tail(10)["pnl"].mean(), c.iloc[:-10]["pnl"].mean()
        findings.append(_f("good" if recent > prior else "warn", "Recent form",
                           f"Last 10 trades average {inr(recent)} vs {inr(prior)} before that. "
                           f"{'You are improving.' if recent > prior else 'Recent results are weaker than your history, so review the last few notes.'}"))

    findings.sort(key=lambda f: LEVEL_ORDER[f["level"]])
    out["findings"] = findings
    if focus_candidates:
        _, title, rule, why = sorted(focus_candidates, key=lambda t: t[0])[0]
        out["focus"] = {"title": title, "rule": rule, "why": why}
    elif n >= 1:
        out["focus"] = {"title": "Keep logging and follow your plan",
                        "rule": "No clear leak stands out yet. Keep tagging mistakes honestly; patterns need ~30 trades.",
                        "why": f"{n} closed trades"}
    return out


def to_markdown(res, title="Trading review"):
    lines = [f"# {title}", f"Generated {dt.date.today():%d %b %Y}. {res['n']} closed trades analysed. "
             f"Confidence in patterns: {res['confidence']}.", ""]
    if res["focus"]:
        f = res["focus"]
        lines += [f"## Focus for the next 20 trades: {f['title']}", f["rule"], f"_Why: {f['why']}_", ""]
    labels = {"alert": "ALERT", "warn": "WATCH", "good": "GOOD", "info": "NOTE"}
    for x in res["findings"]:
        lines += [f"- **[{labels[x['level']]}] {x['title']}**: {x['detail']}"]
    lines += ["", "_Rule-based review of your own log. Small samples mislead. Not financial advice._"]
    return "\n".join(lines)