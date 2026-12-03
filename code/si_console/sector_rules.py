# Sector rotation rules for the console. Paper simulation, not
# trading advice and not live trading. This module is deterministic
# code, not an LLM: it computes the numbers, the model only explains
# them. It implements the agreed ruleset from the fund source repo
# (Daijay/dai_hedge_fund, config/fund.yaml and
# src/dai_hedge_fund/pods/sector_momo/signal.py, base ruleset v3):
# rank the 11 sector ETFs by trailing 12-month return, enter at rank
# 3 or better, hold until rank 5 or worse, require the return to
# beat the T-bill return over the same window, equal weight, one
# portfolio vol target in the risk layer. Vol targeting is the risk
# layer's job, not the pod's, so it lives in apply_vol_target here.
# Weekly signals choose holdings in the console sim; the fund itself
# decides at month end and checks exits at week end. This module
# takes an explicit checkpoint date, so it works at either cadence.
# The module must never use data after the checkpoint date. It must
# never use sector history before 1999. Prices before 1999 are
# treated as missing, so a checkpoint whose 12-month window reaches
# before 1999 has no momentum and stays in cash.
"""Deterministic sector rotation rules. Price only, no LLM."""

from __future__ import annotations

import bisect
import calendar
import csv
import math
import statistics
from datetime import date
from pathlib import Path

# Universe order is the fund config order (config/fund.yaml,
# universe.sector_etfs). Rank ties break in this order, matching
# pandas rank(method="first") on the fund's price columns.
SECTOR_TICKERS = [
    "XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY",
    "XLRE", "XLC",
]

# First trading dates, from config/fund.yaml universe.inception.
# Eligibility is inception plus MIN_HISTORY_MONTHS.
INCEPTION = {
    "XLB": date(1998, 12, 22),
    "XLE": date(1998, 12, 22),
    "XLF": date(1998, 12, 22),
    "XLI": date(1998, 12, 22),
    "XLK": date(1998, 12, 22),
    "XLP": date(1998, 12, 22),
    "XLU": date(1998, 12, 22),
    "XLV": date(1998, 12, 22),
    "XLY": date(1998, 12, 22),
    "XLRE": date(2015, 10, 8),
    "XLC": date(2018, 6, 19),
}

LOOKBACK_MONTHS = 12
SKIP_MONTHS = 0
ENTRY_RANK = 3
EXIT_RANK = 5
MIN_HISTORY_MONTHS = 13
VOL_TARGET_ANNUAL = 0.12
VOL_WINDOW_SHORT_DAYS = 21
VOL_WINDOW_LONG_DAYS = 126
MAX_WEIGHT_PER_ETF = 0.35
MAX_GROSS_LEVERAGE = 1.0
TRADING_DAYS_PER_YEAR = 252
HISTORY_FLOOR = date(1999, 1, 1)

# RRG quadrants. The quadrant input is a typed dict supplied by the
# caller (sector -> weekly quadrant, daily quadrant). No StockCharts
# content, screenshots, or quadrants.csv is bundled or read here.
RRG_QUADRANTS = {"Leading", "Weakening", "Lagging", "Improving"}


def _shift_months(day: date, months: int) -> date:
    """Shift a date by whole calendar months, clamping the day."""
    total = day.year * 12 + (day.month - 1) - months
    year, month0 = divmod(total, 12)
    month = month0 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def _close_on_or_before(
    rows: list[tuple[date, float]], target: date
) -> float | None:
    """Last close on or before target, ignoring prices before 1999.

    Returns None when there is no usable close. Rows must be sorted
    by date. A price before 1999 is never used, even when the
    lookback window reaches back that far.
    """
    days = [day for day, _ in rows]
    idx = bisect.bisect_right(days, target) - 1
    if idx < 0:
        return None
    day, close = rows[idx]
    if day < HISTORY_FLOOR:
        return None
    return close


def discount_to_holding_return(
    discount_pct: float, term_days: int = 91, day_count: int = 360
) -> float:
    """Bank discount rate (percent) to the return earned over the
    bill's term. Mirrors the fund's data/fred.py: price is
    1 - d * t / day_count, so the holding-period return is
    (1 - price) / price.
    """
    frac = (discount_pct / 100.0) * term_days / day_count
    return frac / (1.0 - frac)


def tbill_window_return(
    discount_pct: float, months: int, term_days: int = 91,
    day_count: int = 360,
) -> float:
    """T-bill return over a window of whole months, from a constant
    discount rate. The fund compounds the per-day equivalent of the
    term return over the elapsed days; with a constant rate this is
    the term return compounded over months * 30.4 / term_days terms.
    """
    term_return = discount_to_holding_return(
        discount_pct, term_days, day_count
    )
    per_day = (1.0 + term_return) ** (1.0 / term_days) - 1.0
    days = months * 365.25 / 12.0
    return (1.0 + per_day) ** days - 1.0


def momentum_for(
    rows: list[tuple[date, float]],
    checkpoint: date,
    lookback_months: int = LOOKBACK_MONTHS,
    skip_months: int | None = None,
) -> float | None:
    """Trailing return from lookback months ago to skip months ago.

    Mirrors the fund's momentum(): price at (checkpoint - skip) over
    price at (checkpoint - lookback), minus 1. With skip 0 the end
    price is the checkpoint close. Returns None when either endpoint
    has no usable close. skip_months must be set explicitly or the
    config default applies; None is an error, as in the fund.
    """
    if skip_months is None:
        raise ValueError("skip_months is unset: pass 0 or 1 explicitly")
    if checkpoint < HISTORY_FLOOR:
        raise ValueError("checkpoint is before 1999: sealed holdout")
    end = _close_on_or_before(rows, _shift_months(checkpoint, skip_months))
    start = _close_on_or_before(
        rows, _shift_months(checkpoint, lookback_months)
    )
    if end is None or start is None or start == 0:
        return None
    return end / start - 1.0


def eligible(
    ticker: str,
    rows: list[tuple[date, float]],
    checkpoint: date,
) -> bool:
    """Point-in-time eligibility: at least MIN_HISTORY_MONTHS of
    history, and the checkpoint is at least that long after the
    sector's inception date. Mirrors config/fund.yaml.
    """
    start = INCEPTION.get(ticker)
    if start is None:
        return False
    if _shift_months(checkpoint, MIN_HISTORY_MONTHS) < start:
        return False
    if not rows:
        return False
    first = rows[0][0]
    return _shift_months(checkpoint, MIN_HISTORY_MONTHS) >= first


def hold_step(
    momentum: dict[str, float | None],
    eligible_tickers: set[str],
    hurdle: float | None,
    prev_held: frozenset[str],
    entry_rank: int = ENTRY_RANK,
    exit_rank: int = EXIT_RANK,
    abs_filter: bool = True,
) -> frozenset[str]:
    """Holdings after one checkpoint decision.

    Mirrors the fund's hold_step exactly. Ranked by momentum,
    best first, ties broken by universe order. A name passes when
    its momentum beats the hurdle; when the hurdle cannot be
    verified (None) nothing passes and the pod stays out. Names
    already held stay while their rank is exit_rank or better and
    they pass; new names enter only at entry_rank or better.
    """
    ranked = [
        (ticker, momentum[ticker])
        for ticker in SECTOR_TICKERS
        if ticker in eligible_tickers and momentum.get(ticker) is not None
    ]
    ranked.sort(key=lambda item: (-item[1], SECTOR_TICKERS.index(item[0])))
    rank = {ticker: i + 1 for i, (ticker, _) in enumerate(ranked)}

    def passes(ticker: str) -> bool:
        if not abs_filter:
            return True
        if hurdle is None:
            return False
        mom = momentum.get(ticker)
        return mom is not None and mom > hurdle

    keep = {
        ticker
        for ticker in prev_held
        if ticker in rank and rank[ticker] <= exit_rank and passes(ticker)
    }
    enter = {
        ticker
        for ticker in rank
        if rank[ticker] <= entry_rank and passes(ticker)
    }
    return frozenset(keep | enter)


def decide(
    price_history: dict[str, list[tuple[date, float]]],
    checkpoint: date,
    prev_held: frozenset[str] | None = None,
    tbill_return: float | None = None,
    skip_months: int | None = SKIP_MONTHS,
    abs_filter: bool = True,
) -> dict:
    """Target holdings at one checkpoint.

    price_history maps each ticker (11 sectors, SPY optional) to a
    sorted list of (date, close). Only closes on or before the
    checkpoint are used. tbill_return is the T-bill return over the
    same trailing window; None means the hurdle cannot be verified
    and the absolute filter keeps everything out. Returns the held
    set with equal weights, one short reason per pick, the full
    ranking, and the cash weight. Weights are 1 / max(n_held,
    entry_rank), so with fewer than entry_rank names the rest is
    cash. The sim runner calls this once per weekly checkpoint and
    passes the returned held set back as prev_held next time.
    """
    if skip_months is None:
        raise ValueError("skip_months is unset: pass 0 or 1 explicitly")
    if checkpoint < HISTORY_FLOOR:
        raise ValueError("checkpoint is before 1999: sealed holdout")
    prev = prev_held or frozenset()
    momentum: dict[str, float | None] = {}
    eligible_tickers: set[str] = set()
    for ticker in SECTOR_TICKERS:
        rows = sorted(price_history.get(ticker, []))
        if eligible(ticker, rows, checkpoint):
            eligible_tickers.add(ticker)
        momentum[ticker] = momentum_for(
            rows, checkpoint, LOOKBACK_MONTHS, skip_months
        )
    held = hold_step(
        momentum, eligible_tickers, tbill_return, prev,
        ENTRY_RANK, EXIT_RANK, abs_filter,
    )
    ranked = sorted(
        (
            (ticker, momentum[ticker])
            for ticker in eligible_tickers
            if momentum[ticker] is not None
        ),
        key=lambda item: (-item[1], SECTOR_TICKERS.index(item[0])),
    )
    rank = {ticker: i + 1 for i, (ticker, _) in enumerate(ranked)}
    weight = 1.0 / max(len(held), ENTRY_RANK) if held else 0.0
    weights = {ticker: weight for ticker in sorted(held)}
    reasons: dict[str, str] = {}
    for ticker in sorted(held):
        mom = momentum[ticker]
        verb = "held" if ticker in prev else "entered"
        reasons[ticker] = (
            f"{verb} at rank {rank[ticker]} of {len(ranked)}, "
            f"12m return {mom:+.1%}, "
            f"beats T-bill {tbill_return:+.1%}"
            if tbill_return is not None
            else f"{verb} at rank {rank[ticker]} of {len(ranked)}, "
            f"12m return {mom:+.1%}, no T-bill hurdle"
        )
    return {
        "checkpoint": checkpoint.isoformat(),
        "held": sorted(held),
        "weights": weights,
        "cash_weight": round(1.0 - sum(weights.values()), 4),
        "ranked": [
            {
                "ticker": ticker,
                "momentum": round(mom, 4),
                "rank": rank[ticker],
                "eligible": True,
            }
            for ticker, mom in ranked
        ],
        "reasons": reasons,
        "skip_months": skip_months,
        "hurdle": tbill_return,
        "rules": {
            "lookback_months": LOOKBACK_MONTHS,
            "entry_rank": ENTRY_RANK,
            "exit_rank": EXIT_RANK,
            "min_history_months": MIN_HISTORY_MONTHS,
            "weighting": "equal",
            "abs_filter": abs_filter,
            "price_only": True,
        },
    }


def vol_scale(
    daily_returns: list[float],
    target_annual: float = VOL_TARGET_ANNUAL,
    short_days: int = VOL_WINDOW_SHORT_DAYS,
    long_days: int = VOL_WINDOW_LONG_DAYS,
) -> float:
    """Vol target scale: min(1, target / trailing annualized vol).

    Mirrors the fund's risk.vol_scale. Vol is the max of the short
    and long window sample standard deviations of daily portfolio
    returns, annualized by sqrt(252), using only returns available
    at or before the decision date (most recent last). When only one
    window is full that window alone is the estimate. When neither
    window is full there is no estimate and the scale is 0.0, fail
    safe. Risk only shrinks weights, never grows them.
    """
    if target_annual <= 0:
        return 0.0
    short_vol = None
    long_vol = None
    if len(daily_returns) >= short_days:
        short_vol = statistics.stdev(daily_returns[-short_days:])
    if len(daily_returns) >= long_days:
        long_vol = statistics.stdev(daily_returns[-long_days:])
    vols = [v for v in (short_vol, long_vol) if v is not None]
    if not vols:
        return 0.0
    annual_vol = max(vols) * math.sqrt(TRADING_DAYS_PER_YEAR)
    if annual_vol <= 0:
        return 1.0
    return min(1.0, target_annual / annual_vol)


def apply_vol_target(
    weights: dict[str, float],
    daily_returns: list[float],
    target_annual: float = VOL_TARGET_ANNUAL,
    max_weight_per_etf: float = MAX_WEIGHT_PER_ETF,
    max_gross_leverage: float = MAX_GROSS_LEVERAGE,
) -> dict:
    """Risk overlay: per-ETF cap, then vol scale, then gross cap.

    Mirrors the fund's risk.apply_risk. The per-ETF cap clips each
    weight and sends the excess to cash (never redistributed). The
    vol scale shrinks the book toward cash when trailing vol is
    above target. The gross cap scales the book down when it would
    exceed max gross leverage. Risk only ever shrinks weights.
    """
    capped = {
        ticker: min(weight, max_weight_per_etf)
        for ticker, weight in weights.items()
    }
    scale = vol_scale(daily_returns, target_annual)
    scaled = {ticker: weight * scale for ticker, weight in capped.items()}
    gross = sum(scaled.values())
    gross_scale = 1.0
    if gross > max_gross_leverage and gross > 0:
        gross_scale = max_gross_leverage / gross
    scaled = {ticker: weight * gross_scale for ticker, weight in scaled.items()}
    return {
        "weights": scaled,
        "cash_weight": round(1.0 - sum(scaled.values()), 4),
        "vol_scale": round(scale, 4),
        "gross_scale": round(gross_scale, 4),
    }


def rrg_agree(weekly: str | None, daily: str | None) -> bool:
    """RRG agreement gate: act only when weekly and daily agree.

    Both quadrants must be known and equal. An unknown or missing
    quadrant never agrees, so the gate blocks. The overnight
    research found this gate does not help on 2026 real RRG data
    (agreement only 24.5% of transitions), but the agreed ruleset
    keeps it as the RRG variant, so the module implements it as
    specified and the sim reports what it actually does.
    """
    if weekly is None or daily is None:
        return False
    if weekly not in RRG_QUADRANTS or daily not in RRG_QUADRANTS:
        return False
    return weekly == daily


def rrg_filter(
    holdings: dict[str, float],
    quadrants: dict[str, tuple[str | None, str | None]],
) -> dict:
    """Keep only holdings whose weekly and daily quadrants agree.

    quadrants maps each ticker to (weekly, daily). A holding with
    no quadrant pair, or with quadrants that disagree, is dropped
    to cash with a reason. Holdings with no entry in quadrants are
    dropped, never assumed to agree.
    """
    kept: dict[str, float] = {}
    blocked: dict[str, str] = {}
    for ticker, weight in holdings.items():
        pair = quadrants.get(ticker)
        if pair is None:
            blocked[ticker] = "no RRG quadrants supplied, blocked"
            continue
        weekly, daily = pair
        if rrg_agree(weekly, daily):
            kept[ticker] = weight
        else:
            blocked[ticker] = (
                f"weekly {weekly} vs daily {daily}, disagree, blocked"
            )
    return {
        "weights": kept,
        "cash_weight": round(1.0 - sum(kept.values()), 4),
        "blocked": blocked,
    }


def load_history(data_dir: str | Path) -> dict[str, list[tuple[date, float]]]:
    """Load the bundled price CSVs: 11 sectors plus SPY.

    Rows are (date, close), sorted, date only. Any row dated
    before 1999 raises ValueError: sector history before 1999 is
    never used. A missing ticker file gives an empty series.
    """
    root = Path(data_dir)
    history: dict[str, list[tuple[date, float]]] = {}
    for ticker in SECTOR_TICKERS + ["SPY"]:
        path = root / f"{ticker}.csv"
        rows: list[tuple[date, float]] = []
        if path.is_file():
            with open(path, newline="", encoding="utf-8") as handle:
                for row in csv.DictReader(handle):
                    try:
                        day = date.fromisoformat(row["date"])
                        close = float(row["close"])
                    except (KeyError, ValueError):
                        continue
                    if day < HISTORY_FLOOR:
                        raise ValueError(
                            f"Price data before 1999 is never used: {ticker} {day}."
                        )
                    rows.append((day, close))
        rows.sort()
        history[ticker] = rows
    return history


def _bundled_tbill_discount(checkpoint: date) -> float | None:
    """Last DTB3 discount rate on or before the checkpoint.

    Reads the bundled FRED series (code/data/market/DTB3.csv,
    public domain, no key). None when the file is missing or has
    no row on or before the checkpoint.
    """
    path = Path(__file__).resolve().parent.parent / "data" / "market" / "DTB3.csv"
    try:
        with open(path, newline="", encoding="utf-8") as handle:
            discount = None
            for row in csv.DictReader(handle):
                day = date.fromisoformat(row["date"])
                if day <= checkpoint:
                    discount = float(row["discount"])
                else:
                    break
            return discount
    except (OSError, ValueError, KeyError):
        return None


def _portfolio_daily_returns(
    history: dict[str, list[tuple[date, float]]],
    held: list[str],
    checkpoint: date,
) -> list[float]:
    """Equal-weight daily returns of the held set, up to checkpoint.

    Aligned on dates common to every held ticker, oldest first.
    Only closes on or before the checkpoint are used.
    """
    if not held:
        return []
    by_date: dict[str, dict[date, float]] = {}
    for ticker in held:
        by_date[ticker] = {
            day: close
            for day, close in sorted(history.get(ticker, []))
            if day <= checkpoint
        }
    common = sorted(set.intersection(*(set(v) for v in by_date.values())))
    if len(common) < 2:
        return []
    returns = []
    for i in range(1, len(common)):
        day_return = sum(
            by_date[ticker][common[i]] / by_date[ticker][common[i - 1]] - 1.0
            for ticker in held
        ) / len(held)
        returns.append(day_return)
    return returns


def target_holdings(
    history: dict[str, list[tuple[date, float]]],
    checkpoint: date,
    current: set[str],
    tbill_return: float | None = None,
) -> dict:
    """The sim seam: target holdings in the runner's shape.

    Calls decide(), then applies the risk layer (apply_vol_target)
    to the equal weights. Returns {"holdings": [{"ticker",
    "weight", "reason"}], "ranked": [{"ticker", "return_12m",
    "rank", "has_data"}], "cash_weight", "notes"}. Ranked lists
    every sector: the decide() ranking first (has_data True), then
    the rest (has_data False, rank continues for display only).
    When tbill_return is None it is read from the bundled DTB3
    series; when that is missing too the hurdle is unverifiable
    and decide() keeps everything in cash, fail safe. The
    checkpoint cadence is weekly: the console task governs, and
    the fund's month-end decision is noted in decide()'s docstring.
    """
    if checkpoint < HISTORY_FLOOR:
        raise ValueError("checkpoint is before 1999: sealed holdout")
    if tbill_return is None:
        discount = _bundled_tbill_discount(checkpoint)
        tbill_return = (
            tbill_window_return(discount, LOOKBACK_MONTHS)
            if discount is not None
            else None
        )
    result = decide(
        history,
        checkpoint,
        prev_held=frozenset(current),
        tbill_return=tbill_return,
        skip_months=SKIP_MONTHS,
        abs_filter=True,
    )
    held = result["held"]
    daily = _portfolio_daily_returns(history, held, checkpoint)
    risk = apply_vol_target(result["weights"], daily)
    scaled = risk["weights"]
    ranked: list[dict] = [
        {
            "ticker": entry["ticker"],
            "return_12m": entry["momentum"],
            "rank": entry["rank"],
            "has_data": True,
        }
        for entry in result["ranked"]
    ]
    seen = {entry["ticker"] for entry in ranked}
    extra: list[tuple[str, float | None]] = []
    for ticker in SECTOR_TICKERS:
        if ticker in seen:
            continue
        extra.append(
            (
                ticker,
                momentum_for(
                    sorted(history.get(ticker, [])),
                    checkpoint,
                    LOOKBACK_MONTHS,
                    SKIP_MONTHS,
                ),
            )
        )
    extra.sort(
        key=lambda item: (
            -(item[1] if item[1] is not None else -99.0),
            SECTOR_TICKERS.index(item[0]),
        )
    )
    for i, (ticker, mom) in enumerate(extra):
        ranked.append(
            {
                "ticker": ticker,
                "return_12m": round(mom, 4) if mom is not None else None,
                "rank": len(result["ranked"]) + i + 1,
                "has_data": False,
            }
        )
    holdings = [
        {
            "ticker": ticker,
            "weight": round(weight, 4),
            "reason": result["reasons"][ticker],
        }
        for ticker, weight in sorted(scaled.items())
    ]
    if tbill_return is not None:
        hurdle_note = f"T-bill hurdle {tbill_return:+.1%} over 12m."
    else:
        hurdle_note = (
            "No T-bill hurdle available, absolute filter kept all out."
        )
    notes = [
        f"sector_rules: {hurdle_note}",
        f"Vol scale {risk['vol_scale']:.2f}, cash {risk['cash_weight']:.0%}.",
        "Weekly checkpoint.",
    ]
    return {
        "holdings": holdings,
        "ranked": ranked,
        "cash_weight": risk["cash_weight"],
        "notes": notes,
    }
