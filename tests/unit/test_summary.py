"""Since-start return split into holdings (in USD) and the USD/COP move."""

import pytest

from poly_bot.market_data.universe import Universe
from poly_bot.notify.summary import SummaryInput, build_daily_summary, fx_attribution, since_start_return
from poly_bot.portfolio.models import PortfolioSnapshot


def _inp(cash: dict[str, float], usdcop: float, fx0: float = 4000.0, base: str = "COP") -> SummaryInput:
    snap = PortfolioSnapshot(
        cash=cash, usdcop=usdcop, base_currency=base,
        deposits={"COP": 10_000_000.0, "USD": 5_000.0},
    )
    return SummaryInput(snap=snap, quotes={}, universe=Universe([]),
                        first_snapshot={"usdcop": fx0, "benchmarks": {}})


def test_flat_holdings_peso_appreciation_is_all_fx_effect() -> None:
    # Nothing traded; the peso strengthens 10% (4000 → 3600).
    inp = _inp({"COP": 10_000_000.0, "USD": 5_000.0}, usdcop=3600.0)
    # Start 30M COP; now 10M + 18M = 28M COP → -6.67% in COP.
    assert since_start_return(inp) == pytest.approx(28 / 30 - 1)
    # In USD: start 7,500; now 10M/3600 + 5,000 = 7,777.78 → +3.7% (the COP cash gained in USD).
    fx = fx_attribution(inp)
    assert fx is not None
    assert fx["return_usd"] == pytest.approx((10_000_000 / 3600 + 5000) / 7500 - 1)
    assert fx["return_usd"] + fx["fx_effect"] == pytest.approx(since_start_return(inp))


def test_no_fx_move_means_zero_fx_effect() -> None:
    inp = _inp({"COP": 11_000_000.0, "USD": 5_000.0}, usdcop=4000.0)
    fx = fx_attribution(inp)
    assert fx is not None
    assert fx["fx_effect"] == pytest.approx(0.0)
    assert fx["return_usd"] == pytest.approx(31 / 30 - 1)


def test_no_attribution_without_first_snapshot_or_for_usd_base() -> None:
    inp = _inp({"COP": 10_000_000.0, "USD": 5_000.0}, usdcop=3600.0)
    inp.first_snapshot = None
    assert fx_attribution(inp) is None
    assert fx_attribution(_inp({"USD": 7_500.0}, usdcop=3600.0, base="USD")) is None


def test_daily_summary_shows_usd_return_and_fx_effect() -> None:
    inp = _inp({"COP": 10_000_000.0, "USD": 5_000.0}, usdcop=3600.0)
    _, body, _ = build_daily_summary(inp)
    assert "💱 En USD +3.7% · efecto dólar -10.4%" in body
