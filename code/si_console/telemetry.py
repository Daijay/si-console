# Telemetry to SQLite, per MODEL_TIERS.md selection rule 5: every model
# selection is logged with route, pane, tier, slot, model, tokens,
# latency, cost and error code, so cost and failures can be traced.
# The vault records what happened; this records how it ran.
# Never stored: prompt text, replies, keys, personal data.
# A telemetry failure never breaks a model call. It is logged, then swallowed.
"""SQLite telemetry for routing and model calls."""

from __future__ import annotations

import logging
import math
import sqlite3
import threading
import time
from pathlib import Path

from si_console import config

log = logging.getLogger(__name__)

# Upper-bound USD per 1M tokens (input, output), from the accepted
# roster in docs/MODEL_TIERS.md. Used for the cost column only. Update
# from the provider pricing pages; never used to make a decision.
PRICES_PER_M = {
    "deepseek-v4.1-flash": (0.30, 1.20),
    "hy4": (0.83, 2.50),
    "glm-5.3-flash": (0.15, 0.50),  # MODEL_TIERS.md culled table
    "qwen4-max": (1.50, 4.50),
    "mimo-2.6-flash": (0.14, 0.28),
    "jev": (0.042, 0.0),
    # Small Qwen judge backup on Bailian: ceiling estimate, not a quote.
    "qwen-judge": (0.30, 1.20),
    # Bailian decision model: "limited-time free" on its model page; this
    # ceiling assumes Jev-like input pricing once that ends. Not a quote.
    "bailian-decision": (0.10, 0.0),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    pane TEXT,
    tier TEXT,
    slot TEXT,
    provider TEXT,
    model TEXT,
    route_reason TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    latency_ms INTEGER,
    cost_usd REAL,
    ok INTEGER NOT NULL,
    error_code TEXT,
    confidence REAL,
    judge_entropy_bits REAL,
    judge_entropy_norm REAL,
    judge_probability_count INTEGER
)
"""

_MIGRATIONS = {
    "confidence": "REAL",
    "judge_entropy_bits": "REAL",
    "judge_entropy_norm": "REAL",
    "judge_probability_count": "INTEGER",
}

_lock = threading.Lock()


def estimate_cost(slot: str, input_tokens: int, output_tokens: int) -> float:
    """Upper-bound cost of a call, from the price table. An unpriced
    slot raises instead of returning $0: a future or renamed slot
    used to be silently free in the cap accounting. record() catches
    this and stores the row with a NULL cost, so the call is still
    logged with its token counts."""
    if slot not in PRICES_PER_M:
        raise ValueError(f"No price for slot: {slot!r}.")
    price_in, price_out = PRICES_PER_M[slot]
    return round((input_tokens * price_in + output_tokens * price_out) / 1_000_000, 8)


def probability_metrics(probabilities: dict) -> dict | None:
    """Return normalized Shannon entropy for a complete probability map.

    Small rounding errors are normalized; a total probability mass more than
    0.05 away from one is treated as incomplete. Diagnostic only.
    """
    if not isinstance(probabilities, dict) or len(probabilities) < 2:
        return None
    values = []
    for raw in probabilities.values():
        if isinstance(raw, bool):
            return None
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value) or value < 0:
            return None
        values.append(value)
    try:
        total = math.fsum(values)
    except OverflowError:
        return None
    if total <= 0 or not math.isclose(total, 1.0, rel_tol=0.0, abs_tol=0.05):
        return None
    distribution = [value / total for value in values]
    entropy_bits = -math.fsum(p * math.log2(p) for p in distribution if p > 0)
    entropy_norm = min(1.0, max(0.0, entropy_bits / math.log2(len(distribution))))
    return {
        "entropy_bits": round(entropy_bits, 6),
        "entropy_norm": round(entropy_norm, 6),
        "probability_count": len(distribution),
    }


def _connect() -> sqlite3.Connection:
    path = Path(config.TELEMETRY_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=2)
    conn.execute(_SCHEMA)
    # The Pi may already have a database from an earlier build. SQLite
    # cannot add a column inside CREATE TABLE IF NOT EXISTS, so check
    # and migrate here. A failed migration must never break a call:
    # _connect callers already swallow errors, and the UI treats a
    # missing score as "no judge", not as a fault.
    try:
        existing = {row[1] for row in conn.execute("PRAGMA table_info(model_calls)")}
        for name, sql_type in _MIGRATIONS.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE model_calls ADD COLUMN {name} {sql_type}")
        conn.commit()
    except sqlite3.Error:
        pass
    return conn


def record(
    *,
    kind: str,
    pane: str = "",
    tier: str = "",
    slot: str = "",
    provider: str = "",
    model: str = "",
    route_reason: str = "",
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: int = 0,
    ok: bool = True,
    error_code: str = "",
    confidence: float | None = None,
    judge_entropy_bits: float | None = None,
    judge_entropy_norm: float | None = None,
    judge_probability_count: int | None = None,
) -> None:
    """Write one row. kind is "chat", "judge" or "route"."""
    try:
        try:
            cost: float | None = estimate_cost(slot, input_tokens, output_tokens)
        except ValueError:
            # Unpriced slot: keep the row (tokens, latency, error)
            # with a NULL cost instead of logging a silent $0.
            cost = None
        with _lock:
            conn = _connect()
            try:
                conn.execute(
                    "INSERT INTO model_calls (ts, kind, pane, tier, slot, provider, model,"
                    " route_reason, input_tokens, output_tokens, latency_ms, cost_usd, ok, error_code,"
                    " confidence, judge_entropy_bits, judge_entropy_norm, judge_probability_count)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        kind,
                        pane,
                        tier,
                        slot,
                        provider,
                        model,
                        route_reason[:200],
                        int(input_tokens or 0),
                        int(output_tokens or 0),
                        int(latency_ms or 0),
                        cost,
                        1 if ok else 0,
                        error_code[:80],
                        float(confidence) if confidence is not None else None,
                        judge_entropy_bits,
                        judge_entropy_norm,
                        judge_probability_count,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
    except Exception as exc:  # noqa: BLE001 - telemetry must never break a call
        log.warning("telemetry record failed: %s", exc)


def rows(limit: int = 100) -> list[dict]:
    """Newest rows first, for the dashboard and for tests."""
    try:
        conn = _connect()
    except Exception as exc:  # noqa: BLE001
        log.warning("telemetry read failed: %s", exc)
        return []
    try:
        conn.row_factory = sqlite3.Row
        cur = conn.execute("SELECT * FROM model_calls ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def _today_window_utc() -> tuple[str, str]:
    """UTC window for the current local day, as ISO strings with a Z
    suffix. record() stamps ts in UTC, but the cap is a local-day
    budget, so the window is local midnight to local midnight,
    converted to UTC. A string prefix match on the local date would
    miss every call after 16:00 local (UTC-8), when the UTC date has
    already rolled over."""
    import datetime as dt

    now_local = dt.datetime.now().astimezone()
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + dt.timedelta(days=1)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return (
        start_local.astimezone(dt.timezone.utc).strftime(fmt),
        end_local.astimezone(dt.timezone.utc).strftime(fmt),
    )


def daily_spend() -> dict:
    """Today's model spend (local day): total USD and call count, from
    one SQL aggregate. No row limit, so a busy day cannot undercount
    past 500 rows, and the screen and the cap enforcement read the
    same number. Returns {"usd": float, "calls": int}."""
    start, end = _today_window_utc()
    try:
        conn = _connect()
    except Exception as exc:  # noqa: BLE001 - telemetry must never break a call
        log.warning("telemetry spend unavailable: %s", exc)
        return {"usd": 0.0, "calls": 0}
    try:
        cur = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0), COUNT(*) FROM model_calls"
            " WHERE ts >= ? AND ts < ?",
            (start, end),
        )
        total, count = cur.fetchone()
        return {"usd": round(float(total or 0), 6), "calls": int(count or 0)}
    except Exception as exc:  # noqa: BLE001
        log.warning("telemetry spend query failed: %s", exc)
        return {"usd": 0.0, "calls": 0}
    finally:
        conn.close()


def daily_cost_usd() -> float:
    """Today's total model spend in USD (local day). The same total
    the screen shows (ui_snapshot._cost reads daily_spend). The cost
    cap is enforced against this number. The cap is a 'stop starting
    new calls' gate, not a hard spend ceiling: a single call can
    overshoot it by its own cost, and slot fallback can spend several
    calls before the next check."""
    return daily_spend()["usd"]


def daily_cost_usd_strict() -> float:
    """Like daily_cost_usd, but fail closed: a telemetry database
    that cannot be read raises instead of returning $0. The lenient
    daily_spend() returns 0.0 on any error, so enforcing the cap
    against it meant a corrupt, locked or full-disk telemetry DB
    silently disabled the daily cost cap (fail open). Cap
    enforcement and the judge tie-break use this; the screen keeps
    the lenient read, so a broken telemetry DB shows $0 instead of
    taking the screens down."""
    from si_console.errors import SourceError

    start, end = _today_window_utc()
    try:
        conn = _connect()
    except Exception as exc:  # noqa: BLE001 - re-raised as a typed error
        raise SourceError("telemetry", f"Cannot read telemetry database: {exc}") from None
    try:
        cur = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0), COUNT(*) FROM model_calls"
            " WHERE ts >= ? AND ts < ?",
            (start, end),
        )
        total, _count = cur.fetchone()
        return round(float(total or 0), 6)
    except Exception as exc:  # noqa: BLE001 - re-raised as a typed error
        raise SourceError("telemetry", f"Cannot read today's spend: {exc}") from None
    finally:
        conn.close()
