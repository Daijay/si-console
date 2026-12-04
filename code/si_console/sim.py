# Paper simulation of the sector rotation strategy on the console.
#
# This is a paper simulation, not trading advice and not live trading.
# No real money moves. The console proposes a sector move, a human
# presses green, and the runner records the paper fill. Nothing here
# places a real order, and nothing here runs on a live model unless
# the operator asks for live mode with --live.
#
# How it works. Each weekly checkpoint is a dated step through the
# bundled price CSVs in data/market/ (2019-2023, price only). At each
# step the runner computes the strategy target, creates an order task
# note, and runs it through coordinator.run_task with a deterministic
# stand-in model. The stand-in plays the signal agent: round 1 calls
# run_python sector_rules for the ranking, round 2 marks the order
# done. Both tools are NEEDS APPROVAL, so each waits for a green
# press through the same _await_approval path a live task uses. Red
# rejects the move, kill freezes the run, and a timeout never runs
# the tool. The coordinator records every validated tool call to the
# JSONL recorder, so a run can be replayed with replay.run_recording.
#
# The stand-in is the default. Live mode (--live) leaves
# models.complete alone, so the real coordinator path runs and the
# existing daily cost cap applies.
#
# The signal step (round 1) runs the sector_rules script through
# run_python, the same target_holdings the proposal uses, with the
# same checkpoint and the same current holdings, so the signal and
# the proposal rank on one 12-month rule. The older rules_engine
# script (60 trading day lookback) is still there for the replay
# scenarios and is not used by this sim. Worker-tier dispatch
# (dispatch_worker) is deliberately not exercised here: it routes
# through the live router and model tiers, which the offline
# deterministic sim does not run. It is covered by the existing
# tests in tests/test_loop3.py, not by this sim.
#
# The strategy target comes from the rules seam below. It calls
# sector_rules.target_holdings when that module exists, and falls
# back to the implementation in this file, which follows the fund
# config (dai_hedge_fund config/fund.yaml, pod sector_momo): 12
# month return, skip 0 months, absolute filter against T-bills,
# enter at rank 3, exit below rank 5, equal weight, one portfolio
# vol target. The T-bill hurdle comes from the bundled DTB3 series
# in both paths. One documented deviation remains: fills happen at
# the next trading day close because only closes are bundled (the
# fund fills at the next open). The fallback is labelled as such in
# every proposal, so the seam can be swapped without changing the
# runner. Checkpoints are weekly: the console task governs
# cadence, and the fund's month-end decision is the one place the
# console differs on purpose.
#
# Lookahead rule: the target for a checkpoint uses only closes on
# or before that checkpoint. Fills use the next trading day close,
# which is execution, not signal. No data before 1999 is ever used:
# _load_history refuses any price row dated before 1999-01-01.
#
# Run: python -m si_console.sim 2023   (all weekly checkpoints of 2023)
#      python -m si_console.sim --start 2023-01-06 --end 2023-12-29
"""Weekly paper simulation of sector rotation through the console."""

from __future__ import annotations

import csv
import json
import logging
import math
import statistics
import threading
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from si_console import approval, config, coordinator, models, outbox, telemetry
from si_console.errors import VaultError
from si_console.guard import GuardState
from si_console.state_store import StateStore

log = logging.getLogger(__name__)
from si_console.vault import (
    TaskNote,
    create_task,
    ensure_vault,
    new_task_body,
    update_status,
)

# The rules seam. The parallel sector_rules module, when it exists,
# owns the strategy. Its function must take (history, checkpoint,
# current_holdings) and return {"holdings": [{"ticker", "weight",
# "reason"}], "ranked": [{"ticker", "return_12m", "rank",
# "has_data"}], "cash_weight": float, "notes": [str]}. History is
# {ticker: [(date, close), ...]} sorted by date. Weights sum to at
# most 1.0 with cash_weight. If the module or the function is absent,
# or its result fails the shape check, the fallback below runs and
# the proposal says so. The coordinator adapts the seam in one place.
SEAM_MODULE = "si_console.sector_rules"
SEAM_FUNCTION = "target_holdings"

# Fund config values, copied here so the fallback matches the source
# without importing a private repo. Source: dai_hedge_fund
# config/fund.yaml, pods.sector_momo.
SECTOR_TICKERS = [
    "XLK", "XLV", "XLE", "XLC", "XLF", "XLY", "XLP", "XLI", "XLB", "XLU", "XLRE",
]
LOOKBACK_MONTHS = 12
SKIP_MONTHS = 0
ENTRY_RANK = 3
EXIT_RANK = 5
COST_BPS_PER_SIDE = 5
VOL_TARGET = 0.12  # One portfolio vol target, 12 percent annualised.
VOL_WINDOW_SHORT_DAYS = 21
VOL_WINDOW_LONG_DAYS = 126
START_NAV = 100.0
EARLIEST_DATE = date(1999, 1, 1)


def _months_ago(day: date, months: int) -> date:
    """The same calendar day N months earlier, clamped to the month."""
    year = day.year
    month = day.month - months
    while month <= 0:
        month += 12
        year -= 1
    last = [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
            31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
    return date(year, month, min(day.day, last))


def _load_history(data_dir: Path | None = None) -> dict[str, list[tuple[date, float]]]:
    """Load the bundled price CSVs. Refuses any row before 1999."""
    root = Path(data_dir or config.DATA_DIR)
    history: dict[str, list[tuple[date, float]]] = {}
    for ticker in SECTOR_TICKERS + ["SPY"]:
        path = root / f"{ticker}.csv"
        rows: list[tuple[date, float]] = []
        if not path.is_file():
            history[ticker] = rows
            continue
        with open(path, newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                try:
                    day = date.fromisoformat(row["date"])
                    close = float(row["close"])
                except (KeyError, ValueError):
                    continue
                if day < EARLIEST_DATE:
                    raise ValueError(
                        f"Price data before 1999 is never used: {ticker} {day}."
                    )
                rows.append((day, close))
        rows.sort()
        history[ticker] = rows
    return history


def _close_on_or_before(rows: list[tuple[date, float]], day: date) -> tuple[date, float] | None:
    """The last close on or before a date. None when there is none."""
    found = None
    for row_day, close in rows:
        if row_day <= day:
            found = (row_day, close)
        else:
            break
    return found


def _return_12m(rows: list[tuple[date, float]], checkpoint: date) -> tuple[float | None, bool]:
    """12 month return at the checkpoint, skip months applied.

    Returns (return, has_data). The start price is the last close on
    or before checkpoint minus 12 months, skipping the latest month
    when SKIP_MONTHS is set. No start price, no signal.
    """
    end_day = _months_ago(checkpoint, SKIP_MONTHS)
    start_day = _months_ago(checkpoint, LOOKBACK_MONTHS + SKIP_MONTHS)
    end = _close_on_or_before(rows, end_day)
    start = _close_on_or_before(rows, start_day)
    if end is None or start is None or start[1] == 0:
        return None, False
    # A start price more than 15 calendar days before the target
    # start means the series has a gap, not history. No data.
    if (start_day - start[0]).days > 15:
        return None, False
    return end[1] / start[1] - 1.0, True


def _tbill_return(checkpoint: date) -> float | None:
    """12 month T-bill return at the checkpoint, or None.

    Reads the bundled DTB3 series and applies the fund's window
    formula from sector_rules when that module is importable.
    None means the hurdle cannot be verified.
    """
    try:
        from si_console.sector_rules import tbill_window_return

        path = Path(config.DATA_DIR) / "DTB3.csv"
        discount = None
        with open(path, newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                day = date.fromisoformat(row["date"])
                if day <= checkpoint:
                    discount = float(row["discount"])
                else:
                    break
        if discount is None:
            return None
        return tbill_window_return(discount, LOOKBACK_MONTHS)
    except Exception as exc:
        log.warning("T-bill lookup failed, no absolute filter: %s", exc)
        return None


def _fallback_target_holdings(
    history: dict[str, list[tuple[date, float]]],
    checkpoint: date,
    current: set[str],
    tbill_return: float | None = None,
) -> dict:
    """Fund.yaml rules, used only when sector_rules is absent.

    Rank by 12 month return. Absolute filter: return above the
    T-bill return over the same window; when the hurdle cannot be
    verified it is 0 percent and the proposal says so. Hysteresis:
    a held sector stays while its rank is 5 or better; a new sector
    enters only at rank 3 or better. Equal weight across the
    target, scaled by the vol target. Reasons are written per pick,
    not invented by a model.
    """
    ranked: list[dict] = []
    for ticker in SECTOR_TICKERS:
        ret, has_data = _return_12m(history.get(ticker, []), checkpoint)
        ranked.append({
            "ticker": ticker,
            "return_12m": round(ret, 4) if ret is not None else None,
            "has_data": has_data,
        })
    ranked.sort(key=lambda r: (r["has_data"], r["return_12m"] if r["return_12m"] is not None else -99.0), reverse=True)
    for i, entry in enumerate(ranked):
        entry["rank"] = i + 1
    hurdle = tbill_return if tbill_return is not None else 0.0
    eligible = [r for r in ranked if r["has_data"] and (r["return_12m"] or 0.0) > hurdle]
    keep = {r["ticker"] for r in eligible if r["ticker"] in current and r["rank"] <= EXIT_RANK}
    target = list(keep)
    for entry in eligible:
        if len(target) >= ENTRY_RANK:
            break
        if entry["rank"] <= ENTRY_RANK and entry["ticker"] not in target:
            target.append(entry["ticker"])
    by_ticker = {r["ticker"]: r for r in ranked}
    if tbill_return is not None:
        notes = [f"Fallback rules (sector_rules not installed): T-bill hurdle is {hurdle:+.1%}."]
    else:
        notes = ["Fallback rules (sector_rules not installed): T-bill hurdle is 0 percent (no T-bill series)."]
    holdings: list[dict] = []
    if target:
        invested = _vol_scale(history, checkpoint, target)
        weight = round(invested / len(target), 4)
        for ticker in target:
            entry = by_ticker[ticker]
            verb = "held" if ticker in current else "entered"
            holdings.append({
                "ticker": ticker,
                "weight": weight,
                "reason": (
                    f"12m {entry['return_12m']:+.1%}, rank {entry['rank']} of 11, "
                    f"above {hurdle:+.1%} hurdle, {verb}"
                ),
            })
        cash = round(1.0 - invested, 4)
    else:
        cash = 1.0
    exited = sorted(current - set(target))
    for ticker in exited:
        entry = by_ticker[ticker]
        notes.append(
            f"Exited {ticker}: rank {entry['rank']}, below exit rank {EXIT_RANK}."
            if entry["has_data"] else f"Exited {ticker}: no data."
        )
    return {"holdings": holdings, "ranked": ranked, "cash_weight": cash, "notes": notes}


def _vol_scale(
    history: dict[str, list[tuple[date, float]]],
    checkpoint: date,
    target: list[str],
) -> float:
    """Invested fraction from the vol target. Mirrors the fund's
    risk.vol_scale: the trailing vol of the equal weight target
    portfolio is the max of the 21 day and 126 day sample standard
    deviations of daily returns, annualised; the scale is
    min(1, 0.12 / vol). When neither window is full there is no
    estimate and the scale is 0.0, fail safe to cash. A flat
    series has zero vol and scales 1.0."""
    rows_by_ticker = {
        t: [c for d, c in history.get(t, []) if d <= checkpoint] for t in target
    }
    shortest = min((len(v) for v in rows_by_ticker.values()), default=0)
    if shortest < 2:
        return 0.0
    series: list[float] = []
    for i in range(1, shortest):
        day_return = sum(
            rows_by_ticker[t][i] / rows_by_ticker[t][i - 1] - 1.0 for t in target
        ) / len(target)
        series.append(day_return)
    vols = []
    if len(series) >= VOL_WINDOW_SHORT_DAYS:
        vols.append(statistics.stdev(series[-VOL_WINDOW_SHORT_DAYS:]))
    if len(series) >= VOL_WINDOW_LONG_DAYS:
        vols.append(statistics.stdev(series[-VOL_WINDOW_LONG_DAYS:]))
    if not vols:
        return 0.0
    annual_vol = max(vols) * math.sqrt(252.0)
    if annual_vol <= 0:
        return 1.0
    return round(min(1.0, VOL_TARGET / annual_vol), 4)


def target_holdings(
    history: dict[str, list[tuple[date, float]]],
    checkpoint: date,
    current: set[str],
) -> tuple[dict, str]:
    """The rules seam. Returns (target, source), where source is
    "sector_rules" or "fallback". The shape check is strict: a
    sector_rules result that does not match the documented shape
    falls back, and the proposal says so. The T-bill return is
    computed once here and passed to the fallback; the real module
    reads the bundled series itself when it needs it."""
    tbill = _tbill_return(checkpoint)
    try:
        import importlib

        module = importlib.import_module(SEAM_MODULE)
        fn = getattr(module, SEAM_FUNCTION, None)
    except ImportError:
        fn = None
    if fn is not None:
        try:
            result = fn(history, checkpoint, current)
            holdings = result["holdings"]
            assert isinstance(holdings, list)
            assert abs(sum(h["weight"] for h in holdings) + float(result["cash_weight"]) - 1.0) < 0.01
            for holding in holdings:
                assert holding["ticker"] in SECTOR_TICKERS
                assert "reason" in holding
            return result, "sector_rules"
        except Exception as exc:
            log.warning("sector_rules target failed, using fallback: %s", exc)
    return _fallback_target_holdings(history, checkpoint, current, tbill), "fallback"


def _judge_numbers(ranked: list[dict]) -> tuple[float, float, float]:
    """Deterministic confidence and entropy for the screen, from the
    ranking spread. Not a model claim: the stand-in computes it from
    the numbers, and the snapshot shows it as a claim."""
    returns = sorted(
        (r["return_12m"] for r in ranked if r["return_12m"] is not None),
        reverse=True,
    )
    if len(returns) < 4:
        return 0.5, 0.0, 0.0
    spread = max(0.0, returns[0] - returns[3])
    confidence = round(min(0.9, 0.5 + spread), 4)
    weights = [math.exp(min(5.0, max(-5.0, r))) for r in returns]
    total = sum(weights)
    probs = [w / total for w in weights]
    bits = round(-sum(p * math.log2(p) for p in probs if p > 0), 4)
    norm = round(bits / math.log2(len(probs)), 4) if len(probs) > 1 else 0.0
    return confidence, bits, norm


@dataclass
class _PaperPortfolio:
    """Paper holdings. Cash plus shares. Long and cash only."""

    cash: float = START_NAV
    shares: dict = field(default_factory=dict)

    def value(self, prices: dict[str, float]) -> float:
        total = self.cash
        for ticker, qty in self.shares.items():
            if ticker in prices:
                total += qty * prices[ticker]
        return total

    def rebalance(
        self,
        target_weights: dict[str, float],
        fill_prices: dict[str, float],
        cost_bps: int = COST_BPS_PER_SIDE,
    ) -> float:
        """Move to the target weights at the fill prices. Returns the
        cost paid. Sells first, then buys, so a rebalance never needs
        more cash than the portfolio holds."""
        value = self.value(fill_prices)
        cost = 0.0
        for ticker, qty in list(self.shares.items()):
            if ticker not in target_weights and ticker in fill_prices:
                proceeds = qty * fill_prices[ticker]
                cost += proceeds * cost_bps / 10000.0
                self.cash += proceeds
                del self.shares[ticker]
        for ticker, weight in target_weights.items():
            if ticker not in fill_prices or fill_prices[ticker] <= 0:
                continue
            wanted = value * weight
            held = self.shares.get(ticker, 0.0) * fill_prices[ticker]
            diff = wanted - held
            if diff > 0:
                spend = min(diff, self.cash)
                cost += spend * cost_bps / 10000.0
                self.cash -= spend
                self.shares[ticker] = self.shares.get(ticker, 0.0) + spend / fill_prices[ticker]
            elif diff < 0:
                proceeds = -diff
                cost += proceeds * cost_bps / 10000.0
                self.cash += proceeds
                self.shares[ticker] = self.shares.get(ticker, 0.0) - proceeds / fill_prices[ticker]
        self.cash -= cost
        return cost


class StandInModel:
    """Deterministic stand-in for models.complete.

    Each reply is fixed before the run: round 1 runs the
    sector_rules script for the checkpoint with the current
    holdings, round 2 marks the order done. Both are NEEDS
    APPROVAL tools, so each waits for a green press. No network,
    no key, no model call, and the cost cap is never touched
    because no slot runs. In live mode this class is not used
    at all.
    """

    def __init__(self, task_id: str, checkpoint: date, current: set[str] | None = None):
        self.task_id = task_id
        self.checkpoint = checkpoint
        self.current = set(current or set())
        self.calls = 0

    def complete(self, *args, **kwargs):
        import json

        self.calls += 1
        if self.calls == 1:
            tool_calls = [{
                "function": {
                    "name": "run_python",
                    "arguments": json.dumps({
                        "script": "sector_rules",
                        "args": {
                            "date": self.checkpoint.isoformat(),
                            "current": sorted(self.current),
                        },
                    }),
                }
            }]
        elif self.calls == 2:
            tool_calls = [{
                "function": {
                    "name": "update_task_status",
                    "arguments": json.dumps({
                        "task_id": self.task_id,
                        "status": "done",
                    }),
                }
            }]
        else:
            tool_calls = []
        return models.ModelReply(
            text="",
            tier="coordinator",
            provider="stand-in",
            model="stand-in",
            input_tokens=0,
            output_tokens=0,
            tool_calls=tool_calls,
        )

    def install(self):
        """Swap models.complete for this stand-in, restore on exit."""
        from contextlib import contextmanager

        @contextmanager
        def _swap():
            original = models.complete
            models.complete = self.complete
            try:
                yield
            finally:
                models.complete = original

        return _swap()


def weekly_checkpoints(
    history: dict[str, list[tuple[date, float]]],
    start: date,
    end: date,
) -> list[date]:
    """One checkpoint per week: the last trading day of each week in
    the SPY series between start and end. Never before 1999."""
    if start < EARLIEST_DATE:
        raise ValueError("Simulation never uses data before 1999.")
    days = [d for d, _ in history.get("SPY", []) if start <= d <= end]
    weeks: dict[tuple[int, int], date] = {}
    for day in days:
        key = day.isocalendar()[:2]
        weeks[key] = day
    return sorted(weeks.values())


def _proposal_text(target: dict, source: str, checkpoint: date) -> str:
    """The move in plain words, for the task note and the screen."""
    lines = [
        f"Paper simulation {checkpoint.isoformat()} ({source} rules).",
        "Paper simulation only, not trading advice.",
    ]
    if target["holdings"]:
        lines.append("Target: " + ", ".join(
            f"{h['ticker']} {h['weight']:.0%}" for h in target["holdings"]
        ) + ".")
        for holding in target["holdings"]:
            lines.append(f"{holding['ticker']}: {holding['reason']}.")
    else:
        lines.append("Target: hold cash. No sector passes the filter.")
    lines.append(f"Cash weight {target['cash_weight']:.0%}.")
    lines.append(
        "Fill at the next trading day close "
        "(the fund fills at the next open)."
    )
    for note in target.get("notes", []):
        lines.append(note)
    return " ".join(lines)


def _mirror_approval(store: StateStore, stop: threading.Event) -> None:
    """Mirror the live approval request into state.json so the
    screens show WAITING even when the bridge is not running. Read
    only: it never writes an approval, it only reports one."""
    while not stop.wait(0.05):
        pending = bool(approval.read_request())
        current = store.read()
        if current.get("approval_pending") != pending:
            store.update(approval_pending=pending)


def run(
    checkpoints: list[date],
    history: dict[str, list[tuple[date, float]]] | None = None,
    store: StateStore | None = None,
    sleep=None,
    ledger_path: Path | None = None,
    live: bool = False,
) -> dict:
    """Run the weekly checkpoints. Returns the summary and ledger.

    Each checkpoint: compute the target, create an order task, run
    it through the coordinator with the stand-in model (or the live
    model when live is True), wait for green, apply the approved
    move at the next trading day close, record the ledger. Red or
    timeout leaves holdings unchanged and the run continues. Kill
    freezes the run at once. The ledger is JSONL, one line per
    checkpoint, next to the recorder file unless ledger_path is set.
    """
    history = history or _load_history()
    store = store or StateStore()
    sleep = sleep if sleep is not None else time.sleep
    ledger_file = Path(ledger_path or Path(config.RECORD_PATH).with_name("sim_ledger.jsonl"))
    ledger_file.parent.mkdir(parents=True, exist_ok=True)

    spy_rows = history.get("SPY", [])
    all_days = sorted({d for rows in history.values() for d, _ in rows})

    def close_on(day: date) -> dict[str, float]:
        return {
            t: dict(rows).get(day, 0.0)
            for t, rows in history.items()
            if dict(rows).get(day) is not None
        }

    def next_trading_day(day: date) -> date | None:
        for candidate in all_days:
            if candidate > day:
                return candidate
        return None

    portfolio = _PaperPortfolio()
    spy_book = _PaperPortfolio()
    ew_book = _PaperPortfolio()
    current: set[str] = set()
    ledger: list[dict] = []
    moves = 0
    rejected = 0
    frozen = False

    stop = threading.Event()
    mirror = threading.Thread(target=_mirror_approval, args=(store, stop), daemon=True)
    mirror.start()
    try:
        for checkpoint in checkpoints:
            if frozen:
                break
            target, source = target_holdings(history, checkpoint, current)
            proposal = _proposal_text(target, source, checkpoint)
            first = target["holdings"][0]["ticker"] if target["holdings"] else ""
            invested = round(1.0 - target["cash_weight"], 4)
            task = TaskNote(
                id=f"sim-{checkpoint.isoformat()}",
                agent="execution",
                status="queued",
                type="order",
                mode="booth",
                replay_date=checkpoint.isoformat(),
                proposal=proposal,
                ticker=first,
                amount=invested,
                lang=config.LANG,
                body=new_task_body(
                    summary=f"Weekly checkpoint {checkpoint.isoformat()}: {proposal}",
                    numbers="; ".join(
                        f"{r['ticker']} 12m {r['return_12m']}"
                        for r in target["ranked"] if r["return_12m"] is not None
                    ),
                    next_step="Press green to approve the move, red to reject it.",
                    deps=[],
                ),
            )
            try:
                create_task(task)
            except VaultError as exc:
                if exc.code != "duplicate_task":
                    raise
                from si_console.vault import delete_note

                delete_note(task.id)
                create_task(task)
            update_status(task.id, "working")
            store.update(
                current_task_id=task.id,
                current_agent="execution",
                current_status="working",
                approval_pending=False,
                mode="sim",
                replay=checkpoint.isoformat(),
                lang=config.LANG,
            )
            outbox.publish("message", "proposal_received", config.LANG)
            confidence, entropy_bits, entropy_norm = _judge_numbers(target["ranked"])
            try:
                telemetry.record(
                    kind="judge", pane=config.COORDINATOR_PANE, tier="coordinator",
                    slot="stand-in", provider="stand-in", model="stand-in",
                    confidence=confidence, judge_entropy_bits=entropy_bits,
                    judge_entropy_norm=entropy_norm, judge_probability_count=11,
                )
            except Exception as exc:
                log.warning("sim telemetry record failed: %s", exc)
            stand_in = StandInModel(task.id, checkpoint, current)
            if live:
                result = coordinator.run_task(task.id, GuardState())
            else:
                with stand_in.install():
                    result = coordinator.run_task(task.id, GuardState())
            fill_day = next_trading_day(checkpoint)
            fill_prices = close_on(fill_day) if fill_day else {}
            mark = close_on(checkpoint)
            executed = False
            cost = 0.0
            if result.done and fill_day is None:
                # Approved, but there is no next trading day in the
                # bundled data to fill at. No trade is recorded.
                rejected += 1
                result = coordinator.LoopResult(
                    task.id, False, result.rounds_used, "NO_FILL",
                    result.log_lines,
                )
            elif result.done:
                weights = {h["ticker"]: h["weight"] for h in target["holdings"]}
                cost = portfolio.rebalance(weights, fill_prices)
                current = set(weights)
                executed = True
                moves += 1
                outbox.publish("message", "portfolio_ready", config.LANG)
            else:
                rejected += 1
                if result.reason_code == "KILL_SWITCH":
                    frozen = True
            # Benchmarks rebalance on the same fill, every week.
            spy_book.rebalance({"SPY": 1.0}, fill_prices, cost_bps=0)
            ew_book.rebalance(
                {t: round(1.0 / len(SECTOR_TICKERS), 4) for t in SECTOR_TICKERS},
                fill_prices,
            )
            row = {
                "date": checkpoint.isoformat(),
                "fill_date": fill_day.isoformat() if fill_day else None,
                "target": [h["ticker"] for h in target["holdings"]],
                "weights": {h["ticker"]: h["weight"] for h in target["holdings"]},
                "source": source,
                "executed": executed,
                "reason": result.reason_code,
                "cost": round(cost, 4),
                "nav": round(portfolio.value(mark), 4),
                "spy_nav": round(spy_book.value(mark), 4),
                "ew_nav": round(ew_book.value(mark), 4),
            }
            ledger.append(row)
            with ledger_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
            store.update(
                current_task_id=task.id,
                current_agent="execution",
                current_status="done" if executed else "blocked",
                approval_pending=False,
                mode="sim",
                replay=checkpoint.isoformat(),
                lang=config.LANG,
            )
            sleep(0.01)
    finally:
        stop.set()
        mirror.join(timeout=2)

    nav = ledger[-1]["nav"] if ledger else START_NAV
    spy_nav = ledger[-1]["spy_nav"] if ledger else START_NAV
    ew_nav = ledger[-1]["ew_nav"] if ledger else START_NAV
    return {
        "checkpoints": len(ledger),
        "moves": moves,
        "rejected": rejected,
        "frozen": frozen,
        "final_nav": nav,
        "spy_nav": spy_nav,
        "ew_nav": ew_nav,
        "strategy_return": round(nav / START_NAV - 1.0, 4),
        "spy_return": round(spy_nav / START_NAV - 1.0, 4),
        "ew_return": round(ew_nav / START_NAV - 1.0, 4),
        "ledger": ledger,
        "ledger_path": str(ledger_file),
    }


def main() -> None:
    """CLI. python -m si_console.sim [YEAR] [--live] [--start DATE --end DATE].

    Offline stand-in by default. --live uses the real model path and
    the daily cost cap. A real green press is required at every
    approval: the runner never presses for the operator.
    """
    import argparse

    parser = argparse.ArgumentParser(description="Paper sector rotation simulation.")
    parser.add_argument("year", nargs="?", default="2023")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--start", default=None)
    parser.add_argument("--end", default=None)
    args = parser.parse_args()
    ensure_vault()
    history = _load_history()
    if args.start and args.end:
        start = date.fromisoformat(args.start)
        end = date.fromisoformat(args.end)
    else:
        year = int(args.year)
        start = date(year, 1, 1)
        end = date(year, 12, 31)
    checkpoints = weekly_checkpoints(history, start, end)
    print(f"Paper simulation, {len(checkpoints)} weekly checkpoints, "
          f"{start} to {end}. Not trading advice, not live trading.")
    summary = run(checkpoints, history=history, live=args.live)
    print(f"Checkpoints {summary['checkpoints']}, moves {summary['moves']}, "
          f"rejected {summary['rejected']}, frozen {summary['frozen']}.")
    print(f"Strategy {summary['strategy_return']:+.1%} "
          f"(NAV {summary['final_nav']:.2f}), "
          f"SPY {summary['spy_return']:+.1%} (NAV {summary['spy_nav']:.2f}), "
          f"equal weight {summary['ew_return']:+.1%} (NAV {summary['ew_nav']:.2f}).")
    print(f"Ledger: {summary['ledger_path']}")


if __name__ == "__main__":
    main()
