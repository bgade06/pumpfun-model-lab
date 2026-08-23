from datetime import UTC, datetime, timedelta

import pytest

from components.formatting import (
    compact_id,
    decode_metric,
    format_datetime,
    format_metric,
    metric_reason,
    short_identifier,
    status_label,
    token_age,
)


def test_token_age_uses_utc_and_scales_units() -> None:
    now = datetime(2026, 8, 21, 12, 0, tzinfo=UTC)

    assert token_age(now - timedelta(seconds=12), now=now) == "12s"
    assert token_age(now - timedelta(minutes=8), now=now) == "8m"
    assert token_age(now - timedelta(hours=5), now=now) == "5h"
    assert token_age(now - timedelta(days=3), now=now) == "3d"
    assert token_age("2026-08-21T08:00:00-04:00", now=now) == "0s"


def test_datetime_formatting_normalizes_offsets_and_handles_invalid_input() -> None:
    assert format_datetime("2026-08-21T08:30:00-04:00") == "2026-08-21 12:30:00 UTC"
    assert format_datetime("not-a-date") == "—"
    assert format_datetime(None) == "—"


def test_exact_metric_decoding_retains_undefined_reasons() -> None:
    defined = {"value_hex": (0.875).hex(), "undefined_reason": None}
    undefined = {"value_hex": None, "undefined_reason": "no_positive_labels"}

    assert decode_metric(defined) == pytest.approx(0.875)
    assert decode_metric(0.5) == pytest.approx(0.5)
    assert decode_metric({"value_hex": "nan", "undefined_reason": None}) is None
    assert decode_metric(undefined) is None
    assert metric_reason(undefined) == "no_positive_labels"
    assert format_metric(defined, digits=2) == "0.88"
    assert format_metric(undefined) == "No positive labels"


def test_compact_identity_and_status_labels_are_stable() -> None:
    assert compact_id("12345678-1234-5678-9012-abcdefabcdef") == "12345678…cdef"
    assert short_identifier("12345678-1234-5678-9012-abcdefabcdef") == "12345678…cdef"
    assert compact_id("short") == "short"
    assert status_label("persisting_artifact") == "Persisting artifact"
    with pytest.raises(ValueError):
        compact_id("long-identifier", head=0)
