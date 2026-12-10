"""Sector ETF vs holdings correlation report."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from poly_bot.analytics.correlation import PORTFOLIO, correlation_report


def _prices(rets: np.ndarray, idx: pd.DatetimeIndex) -> pd.Series:
    return pd.Series(100 * np.cumprod(1 + rets), index=idx)


@pytest.fixture
def closes() -> dict[str, pd.Series]:
    rng = np.random.default_rng(7)
    us = pd.bdate_range("2026-01-01", periods=200)
    chips = rng.normal(0, 0.02, len(us))
    other = rng.normal(0, 0.01, len(us))
    crypto_days = pd.date_range(us[0], us[-1])  # 7 days a week: must be aligned, not dropped
    return {
        "SOXX": _prices(chips, us),
        "SMH": _prices(chips + rng.normal(0, 0.002, len(us)), us),
        "QQQ": _prices(0.8 * chips + rng.normal(0, 0.006, len(us)), us),
        "BND": _prices(other, us),
        "BTC-USD": _prices(rng.normal(0, 0.03, len(crypto_days)), crypto_days),
    }


def test_flags_holdings_that_move_with_the_sector(closes):
    r = correlation_report(closes, ["SOXX", "SMH"], {"BND": 0.2, "QQQ": 0.5, "BTC-USD": 0.05})
    assert r["ready"] and r["window_days"] == 126
    assert r["columns"] == ["QQQ", "BND", "BTC-USD", PORTFOLIO]  # heaviest first, then portfolio
    soxx = r["rows"][0]
    assert soxx["peers"]["SMH"] > 0.95
    assert soxx["vs"]["QQQ"] > 0.7 and abs(soxx["vs"]["BND"]) < 0.3
    assert soxx["high"] == ["QQQ"] and soxx["closest"]["ticker"] == "QQQ"
    assert soxx["vs"]["BTC-USD"] is not None
    assert 0.3 < soxx["vs"][PORTFOLIO] < 1


def test_no_positions_or_no_data(closes):
    r = correlation_report(closes, ["SOXX", "SMH"], {})
    assert r["ready"] and r["columns"] == [] and r["rows"][0]["vs"] == {}
    assert correlation_report(closes, ["ROBO"], {"QQQ": 1.0})["ready"] is False


def test_short_history_gives_none_not_noise(closes):
    short = {t: s.tail(10) for t, s in closes.items()}
    r = correlation_report(short, ["SOXX"], {"QQQ": 1.0})
    assert r["rows"][0]["vs"]["QQQ"] is None
