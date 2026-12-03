"""P&L, R-multiple and performance statistics for the trade log (no UI code)."""
import pandas as pd


def enrich(trades):
    df = pd.DataFrame(trades)
    if df.empty:
        return df
    for c in ("qty", "entry", "stop", "target", "exit"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    sign = df["direction"].map({"Long": 1, "Short": -1})
    df["pnl"] = (df["exit"] - df["entry"]) * df["qty"] * sign
    risk = (df["entry"] - df["stop"]).abs() * df["qty"]
    df["r"] = df["pnl"] / risk.where(risk > 0)
    df["status"] = df["exit"].notna().map({True: "Closed", False: "Open"})
    df["date"] = pd.to_datetime(df["date"])
    ctx = df["context"].apply(lambda c: c if isinstance(c, dict) else {})
    df["caution"] = ctx.apply(lambda c: c.get("caution") or "n/a")
    df["weekday"] = df["date"].dt.day_name()
    df["override"] = ctx.apply(lambda c: bool(c.get("gate_override")))
    df["setup"] = df["setup"].fillna("n/a")
    df["mistake"] = df["mistake"].fillna("None")
    return df


def closed(df):
    if df.empty:
        return df
    return df[(df["status"] == "Closed")].dropna(subset=["pnl"])


def stats(df):
    c = closed(df)
    if c.empty:
        return None
    wins, losses = c[c["pnl"] > 0], c[c["pnl"] < 0]
    loss_sum = losses["pnl"].sum()
    return {
        "trades": len(c),
        "win_rate": len(wins) / len(c) * 100,
        "total_pnl": c["pnl"].sum(),
        "avg_win": wins["pnl"].mean() if len(wins) else 0.0,
        "avg_loss": losses["pnl"].mean() if len(losses) else 0.0,
        "expectancy": c["pnl"].mean(),
        "avg_r": c["r"].mean(),
        "profit_factor": (wins["pnl"].sum() / abs(loss_sum)) if loss_sum else None,
        "max_drawdown": max_drawdown(c),
    }


def equity_curve(df):
    c = closed(df)
    if c.empty:
        return pd.Series(dtype=float)
    c = c.sort_values(["date", "id"]) if "id" in c else c.sort_values("date")
    return pd.Series(c["pnl"].cumsum().values, index=range(1, len(c) + 1), name="Cumulative P&L")


def max_drawdown(c):
    eq = c.sort_values("date")["pnl"].cumsum()
    return float((eq - eq.cummax()).min()) if len(eq) else 0.0


def group_table(df, col):
    c = closed(df)
    if c.empty:
        return pd.DataFrame()
    g = c.groupby(col).agg(trades=("pnl", "size"),
                           win_rate=("pnl", lambda s: (s > 0).mean() * 100),
                           total_pnl=("pnl", "sum"), avg_r=("r", "mean")).round(2)
    return g.sort_values("total_pnl", ascending=False)
