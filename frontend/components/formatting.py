"""Pure formatting for timestamps, identities, statuses, and exact metrics."""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

EMPTY_VALUE = "—"


def token_age(value: datetime | str | None, *, now: datetime | str | None = None) -> str:
    observed = _utc_datetime(value)
    current = _utc_datetime(now) if now is not None else datetime.now(UTC)
    if observed is None or current is None:
        return EMPTY_VALUE
    seconds = max(0, int((current - observed).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3_600:
        return f"{seconds // 60}m"
    if seconds < 86_400:
        return f"{seconds // 3_600}h"
    return f"{seconds // 86_400}d"


def format_datetime(value: datetime | str | None) -> str:
    parsed = _utc_datetime(value)
    if parsed is None:
        return EMPTY_VALUE
    return parsed.strftime("%Y-%m-%d %H:%M:%S UTC")


def decode_metric(metric: Any) -> float | None:
    """Decode artifact metric hex while tolerating legacy numeric values."""

    value = metric.get("value_hex") if isinstance(metric, Mapping) else metric
    if value is None or isinstance(value, bool):
        return None
    try:
        decoded = float.fromhex(value) if isinstance(value, str) else float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return decoded if math.isfinite(decoded) else None


def metric_reason(metric: Any) -> str | None:
    if not isinstance(metric, Mapping):
        return None
    reason = metric.get("undefined_reason")
    return str(reason) if reason else None


def format_metric(metric: Any, *, digits: int = 3) -> str:
    value = decode_metric(metric)
    if value is not None:
        return f"{value:.{digits}f}"
    reason = metric_reason(metric)
    return status_label(reason) if reason else EMPTY_VALUE


def compact_id(value: Any, *, head: int = 8, tail: int = 4) -> str:
    if value is None:
        return EMPTY_VALUE
    text = str(value)
    if head < 1 or tail < 1:
        raise ValueError("compact ID boundaries must be positive")
    if len(text) <= head + tail + 1:
        return text
    return f"{text[:head]}…{text[-tail:]}"


def short_identifier(value: Any, *, head: int = 8, tail: int = 4) -> str:
    """Compatibility name used by run and artifact tables."""

    return compact_id(value, head=head, tail=tail)


def status_label(value: Any) -> str:
    if value is None or value == "":
        return EMPTY_VALUE
    raw = getattr(value, "value", value)
    return str(raw).replace("_", " ").strip().capitalize()


def _utc_datetime(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = (
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            if isinstance(value, str)
            else value
        )
    except ValueError:
        return None
    if not isinstance(parsed, datetime):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


__all__ = [
    "compact_id",
    "decode_metric",
    "format_datetime",
    "format_metric",
    "metric_reason",
    "short_identifier",
    "status_label",
    "token_age",
]
