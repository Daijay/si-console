"""Tests for si_console.sector_rules.

Cases mirror the fund source repo's known-answer tests
(Daijay/dai_hedge_fund tests/unit/test_sector_momo_signal.py and
src/dai_hedge_fund/risk/risk.py), translated to this module's
stdlib-only API. Expected values below come from the fund's tests
and from the fund's documented formulas, not from this module.
Paper simulation, not trading advice.
"""

from __future__ import annotations

import math
from datetime import date

import pytest

from si_console import sector_rules as sr

# Map the fund test's A..G names onto real tickers.
A, B, C, D, E, F, G = "XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU"


def _mom(order: str) -> dict[str, float]:
    """Momentum with the given tickers ranked best-first, as in the fund test."""
    names = {"A": A, "B": B, "C": C, "D": D, "E": E, "F": F, "G": G}
    return {names[n]: 0.5 - 0.05 * i for i, n in enumerate(order)}


def _step(order, prev=(), hurdle=0.0, abs_filter=True):
    mom = _mom(order)
    elig = set(mom)
    return sr.hold_step(mom, elig, hurdle, frozenset(prev), 3, 5, abs_filter)


def test_hysteresis_holds_rank4():
    held = _step("BCDAEFG", prev={A})  # A slipped to rank 4: entry says no, hysteresis holds
    assert held == {A, B, C, D}
    fresh = _step("BCDAEFG", prev=())  # same ranks, no prior position: A is not entered
    assert fresh == {B, C, D}


def test_exits_above_rank5():
    held = _step("BCDEFAG", prev={A})  # A now rank 6
    assert A not in held
    assert held == {B, C, D}


def test_new_names_enter_only_at_top_rank():
    assert _step("ABCDEFG") == {A, B, C}  # rank 4 is not an entry


def test_abs_filter_moves_to_cash():
    mom = {k: v - 10.0 for k, v in _mom("ABCDEFG").items()}  # everything below the hurdle
    held = sr.hold_step(mom, set(mom), 0.0, frozenset({A}), 3, 5, True)
    assert held == frozenset()
    off = sr.hold_step(mom, set(mom), 0.0, frozenset(), 3, 5, False)  # filter off: ranks only
    assert off == {A, B, C}


def test_hurdle_unknown_stays_out():
    held = sr.hold_step(_mom("ABCDEFG"), set(_mom("ABCDEFG")), None, frozenset(), 3, 5, True)
    assert held == frozenset()  # cannot verify the filter: stay out


def _monthly_series(start: date, values: list[float]) -> list[tuple[date, float]]:
    """Month-end rows starting at start, one per month."""
    rows = []
    year, month = start.year, start.month
    for value in values:
        rows.append((date(year, month, 28), value))
        month += 1
        if month > 12:
            month, year = 1, year + 1
    return rows


def test_momentum_skip_values_match_fund():
    # Fund known answer: linear prices 100..113 over 14 month-ends.
    rows = _monthly_series(date(2021, 5, 28), [100.0 + i for i in range(14)])
    checkpoint = date(2022, 6, 28)
    assert sr.momentum_for(rows, checkpoint, 12, 0) == pytest.approx(113 / 101 - 1)
    assert sr.momentum_for(rows, checkpoint, 12, 1) == pytest.approx(112 / 101 - 1)


def test_momentum_skip_unset_is_an_error():
    rows = _monthly_series(date(2021, 5, 28), [100.0 + i for i in range(14)])
    with pytest.raises(ValueError):
        sr.momentum_for(rows, date(2022, 6, 28), 12, None)
    with pytest.raises(ValueError):
        sr.decide({A: rows}, date(2022, 6, 28), skip_months=None)


def _decide_history() -> dict[str, list[tuple[date, float]]]:
    """Three tickers with distinct 12m returns at 2022-06-28."""
    base = _monthly_series(date(2021, 5, 28), [100.0] * 14)
    history = {}
    for ticker, end in ((A, 130.0), (B, 120.0), (C, 110.0)):
        rows = list(base)
        rows[-1] = (rows[-1][0], end)
        rows[-2] = (rows[-2][0], end)  # skip-1 end price is the same
        history[ticker] = rows
    return history


def test_decide_ranks_and_weights():
    result = sr.decide(_decide_history(), date(2022, 6, 28), tbill_return=0.05)
    assert result["held"] == [A, B, C]
    assert result["weights"] == {A: pytest.approx(1 / 3), B: pytest.approx(1 / 3), C: pytest.approx(1 / 3)}
    assert result["cash_weight"] == pytest.approx(0.0)
    assert [row["ticker"] for row in result["ranked"]] == [A, B, C]
    assert "rank 1" in result["reasons"][A] and "30.0%" in result["reasons"][A]


def test_decide_fewer_than_three_is_cash():
    history = _decide_history()
    two = {t: history[t] for t in (A, B)}  # only two eligible
    result = sr.decide(two, date(2022, 6, 28), tbill_return=0.05)
    assert result["weights"] == {A: pytest.approx(1 / 3), B: pytest.approx(1 / 3)}
    assert result["cash_weight"] == pytest.approx(1 / 3, abs=1e-4)  # rounded to 4 decimals


def test_decide_hysteresis_across_checkpoints():
    history = _decide_history()
    base = _monthly_series(date(2021, 5, 28), [100.0] * 14)
    rows_d = list(base)
    rows_d[-1] = (rows_d[-1][0], 115.0)
    rows_d[-2] = (rows_d[-2][0], 115.0)
    history[D] = rows_d  # D at +15%: ranking B 20%, D 15%, C 10%, A 5% after A falls
    first = sr.decide(history, date(2022, 6, 28), tbill_return=0.05)
    assert first["held"] == [A, B, D]  # A entered at rank 1 on +30%
    fallen = dict(history)
    rows_a = list(history[A])
    rows_a[-1] = (rows_a[-1][0], 105.0)
    fallen[A] = rows_a  # A now rank 4 of 4
    second = sr.decide(fallen, date(2022, 6, 28), prev_held=frozenset(first["held"]), tbill_return=0.05)
    assert A in second["held"]  # rank 4, hysteresis holds
    assert second["held"] == [A, B, C, D]  # keep A, enter B, D, C
    assert second["weights"][A] == pytest.approx(1 / 4)
    fresh = sr.decide(fallen, date(2022, 6, 28), tbill_return=0.05)
    assert A not in fresh["held"]  # same ranks, no prior position: A is not entered
    assert fresh["held"] == [B, C, D]


def test_decide_weights_never_exceed_one():
    history = _decide_history()
    result = sr.decide(history, date(2022, 6, 28), tbill_return=0.05)
    assert sum(result["weights"].values()) <= 1.0 + 1e-12
    assert all(w >= 0 for w in result["weights"].values())


def test_decide_ignores_future_prices():
    history = _decide_history()
    checkpoint = date(2022, 6, 28)
    base = sr.decide(history, checkpoint, tbill_return=0.05)
    poisoned = {}
    for ticker, rows in history.items():
        poisoned[ticker] = rows + [(date(2022, 7, 28), 999.0), (date(2022, 8, 28), 0.01)]
    assert sr.decide(poisoned, checkpoint, tbill_return=0.05) == base


def test_checkpoint_before_1999_is_refused():
    rows = _monthly_series(date(1998, 1, 28), [100.0] * 14)
    with pytest.raises(ValueError):
        sr.decide({A: rows}, date(1998, 6, 28), tbill_return=0.0)
    with pytest.raises(ValueError):
        sr.momentum_for(rows, date(1998, 6, 28), 12, 0)


def test_momentum_window_reaching_before_1999_is_missing():
    rows = _monthly_series(date(1998, 1, 28), [100.0] * 14)
    # Checkpoint 1999-06-28 needs a start price from 1998-06-28.
    assert sr.momentum_for(rows, date(1999, 6, 28), 12, 0) is None


def test_vol_scale_warmup_is_zero():
    assert sr.vol_scale([0.01] * 10) == 0.0  # neither window is full


def test_vol_scale_known_value():
    # Alternating +1% / -1% for 22 days (mean exactly 0). Sample std
    # of +-a is a * sqrt(n / (n - 1)); annual vol is that times sqrt(252).
    returns = [0.01 if i % 2 == 0 else -0.01 for i in range(22)]
    expected = 0.12 / (0.01 * math.sqrt(22 / 21) * math.sqrt(252))
    assert sr.vol_scale(returns) == pytest.approx(expected)
    assert sr.vol_scale(returns) < 1.0


def test_vol_scale_flat_returns_is_one():
    assert sr.vol_scale([0.001] * 30) == 1.0  # zero vol, no shrink


def test_apply_vol_target_caps_and_shrinks_only():
    weights = {A: 0.5, B: 0.3}
    out = sr.apply_vol_target(weights, [0.001] * 30)
    assert out["weights"][A] == pytest.approx(0.35)  # per-ETF cap, excess to cash
    assert out["weights"][B] == pytest.approx(0.3)
    assert out["cash_weight"] == pytest.approx(0.35)
    volatile = sr.apply_vol_target(weights, [0.05 if i % 2 == 0 else -0.05 for i in range(30)])
    assert volatile["weights"][A] <= out["weights"][A]
    assert volatile["weights"][B] <= out["weights"][B]
    assert volatile["vol_scale"] < 1.0


def test_rrg_gate():
    assert sr.rrg_agree("Improving", "Improving") is True
    assert sr.rrg_agree("Improving", "Leading") is False
    assert sr.rrg_agree(None, "Improving") is False
    assert sr.rrg_agree("Improving", "Unknown") is False


def test_rrg_filter_blocks_disagreement():
    holdings = {A: 1 / 3, B: 1 / 3, C: 1 / 3}
    quadrants = {A: ("Improving", "Improving"), B: ("Improving", "Leading"), C: ("Lagging", "Lagging")}
    out = sr.rrg_filter(holdings, quadrants)
    assert out["weights"] == {A: pytest.approx(1 / 3), C: pytest.approx(1 / 3)}
    assert B in out["blocked"]
    assert "disagree" in out["blocked"][B]
    missing = sr.rrg_filter(holdings, {})
    assert missing["weights"] == {}  # no quadrants supplied: nothing is assumed to agree


def test_tbill_formula():
    assert sr.discount_to_holding_return(0.0) == 0.0
    frac = 0.04 * 91 / 360
    assert sr.discount_to_holding_return(4.0) == pytest.approx(frac / (1 - frac))
    assert sr.tbill_window_return(0.0, 12) == 0.0
    assert sr.tbill_window_return(4.0, 12) > 0.04  # a year of bills beats the 91-day term return


def _daily_history(drifts, days=600, start=date(2020, 1, 1)):
    """Daily closes: each ticker compounds a fixed daily return."""
    from datetime import timedelta

    history = {}
    for ticker, drift in drifts.items():
        rows = []
        price = 100.0
        for i in range(days):
            rows.append((start + timedelta(days=i), price))
            price *= 1.0 + drift
        history[ticker] = rows
    return history


_TOP3 = {A: 0.0015, B: 0.0012, C: 0.0009, D: 0.0, E: -0.0005, F: 0.0, G: -0.0002,
         "XLV": 0.0, "XLY": -0.0003, "XLRE": 0.0, "XLC": 0.0}


def test_target_holdings_seam_shape():
    history = _daily_history(_TOP3)
    result = sr.target_holdings(history, date(2021, 6, 30), set(), tbill_return=0.02)
    assert [h["ticker"] for h in result["holdings"]] == [A, B, C]
    assert result["holdings"][0]["weight"] == pytest.approx(1 / 3, abs=1e-4)
    assert result["cash_weight"] == pytest.approx(0.0)
    assert len(result["ranked"]) == 11
    assert all(row["has_data"] for row in result["ranked"])
    assert result["ranked"][0]["ticker"] == A
    assert result["ranked"][0]["return_12m"] > result["ranked"][1]["return_12m"] > 0.0
    assert all("reason" in h and h["reason"] for h in result["holdings"])
    assert any("sector_rules" in note for note in result["notes"])
    weights = sum(h["weight"] for h in result["holdings"]) + result["cash_weight"]
    assert weights == pytest.approx(1.0, abs=0.01)


def test_target_holdings_tbill_hurdle_blocks_all():
    history = _daily_history(_TOP3)
    result = sr.target_holdings(history, date(2021, 6, 30), set(), tbill_return=5.0)
    assert result["holdings"] == []
    assert result["cash_weight"] == pytest.approx(1.0)


def test_target_holdings_vol_scales_high_vol():
    # Log returns alternate drift +5% / drift -5%: strong 12m
    # momentum (the swings cancel in pairs), but the trailing vol
    # is about 79% annualised, so the 12% target shrinks the book
    # to roughly 15% invested.
    import math
    from datetime import timedelta

    history = {}
    for ticker, drift in _TOP3.items():
        rows = []
        log_price = math.log(100.0)
        for i in range(600):
            rows.append((date(2020, 1, 1) + timedelta(days=i), math.exp(log_price)))
            log_price += drift + (0.05 if i % 2 == 0 else -0.05)
        history[ticker] = rows
    result = sr.target_holdings(history, date(2021, 6, 30), set(), tbill_return=0.02)
    assert [h["ticker"] for h in result["holdings"]] == [A, B, C]
    assert result["cash_weight"] > 0.5
    assert sum(h["weight"] for h in result["holdings"]) < 0.5


def test_target_holdings_reads_bundled_tbill():
    # No hurdle passed: the wrapper reads DTB3.csv itself. Mid-2021
    # bills were near zero, so the top 3 still pass.
    history = _daily_history(_TOP3)
    result = sr.target_holdings(history, date(2021, 6, 30), set())
    assert [h["ticker"] for h in result["holdings"]] == [A, B, C]
    discount = sr._bundled_tbill_discount(date(2023, 6, 30))
    assert discount is not None
    assert 3.0 < discount < 7.0  # bundled DTB3, mid-2023


def test_target_holdings_ignores_future_prices():
    history = _daily_history(_TOP3)
    checkpoint = date(2021, 6, 30)
    base = sr.target_holdings(history, checkpoint, set(), tbill_return=0.02)
    poisoned = {
        ticker: rows + [(date(2021, 7, 1), 99999.0)]
        for ticker, rows in history.items()
    }
    assert sr.target_holdings(poisoned, checkpoint, set(), tbill_return=0.02) == base
