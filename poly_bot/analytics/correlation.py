"""
Sector ETFs vs current positions: daily-return correlations, to spot concentrated risk.

Example: NVIDIA sits in SOXX, SMH and BOTZ, and the core holds QQQ (also NVIDIA-heavy). If those
ETFs move with what the portfolio already owns, buying them adds little diversification.

Returns are in each asset's own currency (COP for BVC, USD for the rest), over the trading days
of the sector ETFs (US calendar); other series are forward-filled onto that calendar, so a BVC
holiday or a crypto weekend doesn't drop the day. Read-only: nothing here trades.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

WINDOW_DAYS = 126      # ≈ 6 months of trading days
HIGH_CORRELATION = 0.7
PORTFOLIO = "Cartera"


def _daily(s: pd.Series) -> pd.Series:
    s = s.dropna()
    idx = pd.DatetimeIndex(s.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return pd.Series(s.to_numpy(dtype=float), index=idx.normalize()).groupby(level=0).last()


def correlation_report(closes: dict[str, pd.Series], focus: list[str],
                       holdings: dict[str, float], window: int = WINDOW_DAYS,
                       threshold: float = HIGH_CORRELATION) -> dict[str, Any]:
    """
    focus: sector ETF tickers (rows). holdings: ticker → weight in the whole portfolio.
    Columns are the holdings (heaviest first) plus PORTFOLIO, the holdings' weighted return.
    """
    focus = [t for t in focus if t in closes and not closes[t].dropna().empty]
    held = [t for t, _ in sorted(holdings.items(), key=lambda kv: -kv[1])
            if t in closes and not closes[t].dropna().empty]
    if not focus:
        return {"ready": False, "reason": "sin precios de los ETFs sectoriales todavía"}

    series = {t: _daily(closes[t]) for t in dict.fromkeys(focus + held)}
    calendar = series[focus[0]].index
    for t in focus[1:]:
        calendar = calendar.union(series[t].index)
    frame = pd.DataFrame(series).sort_index().ffill().reindex(calendar)
    rets = frame.pct_change(fill_method=None).iloc[1:].tail(window)
    min_periods = max(20, window // 2)

    if held:
        w = pd.Series({t: holdings[t] for t in held})
        w = w / w.sum()
        valid = rets[held].notna()
        port = (rets[held].fillna(0) * w).sum(axis=1) / (valid * w).sum(axis=1)
        rets[PORTFOLIO] = port.where(valid.any(axis=1))
    columns = held + ([PORTFOLIO] if held else [])
    corr = rets.corr(min_periods=min_periods)

    def rho(a: str, b: str) -> float | None:
        v = corr.at[a, b] if a in corr.index and b in corr.columns else float("nan")
        return None if pd.isna(v) else round(float(v), 3)

    rows = []
    for t in focus:
        vs = {c: rho(t, c) for c in columns}
        top = [(c, r) for c, r in vs.items() if c not in (PORTFOLIO, t) and r is not None]
        top.sort(key=lambda cr: -cr[1])
        rows.append({
            "ticker": t,
            "vs": vs,
            "peers": {o: rho(t, o) for o in focus if o != t},
            "high": [c for c, r in top if r >= threshold],
            "closest": {"ticker": top[0][0], "rho": top[0][1]} if top else None,
        })
    return {
        "ready": True,
        "window_days": int(len(rets)),
        "as_of": str(rets.index[-1].date()) if len(rets) else None,
        "threshold": threshold,
        "columns": columns,
        "weights": {t: holdings[t] for t in held},
        "rows": rows,
    }
