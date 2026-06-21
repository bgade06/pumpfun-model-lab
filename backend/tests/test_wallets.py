from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from pumpfun_intelligence.api.routes import creator_summary
from pumpfun_intelligence.wallets import score_creator_wallet, score_trader_wallet


def make_row(launches: int, graduates: int) -> SimpleNamespace:
    now = datetime(2026, 6, 20, tzinfo=timezone.utc)
    return SimpleNamespace(
        creator_wallet="creator",
        launch_count=launches,
        graduated_count=graduates,
        average_initial_market_cap_sol=Decimal("30.5"),
        first_seen_at=now,
        last_seen_at=now,
    )


def test_creator_summary_computes_observed_rate() -> None:
    summary = creator_summary(make_row(4, 1))

    assert summary["observed_graduation_rate"] == 0.25
    assert summary["data_maturity"] == "observed"


def test_creator_summary_marks_small_samples() -> None:
    summary = creator_summary(make_row(1, 0))

    assert summary["observed_graduation_rate"] == 0
    assert summary["data_maturity"] == "insufficient_sample"


def test_creator_summary_includes_reputation() -> None:
    summary = creator_summary(make_row(4, 1))

    assert summary["rugged_count"] == 0
    assert summary["reputation_band"] == "proven"  # 25% graduation rate over 4 launches
    assert summary["reputation_score"] > 50


# --- creator reputation scorer ---


def test_small_sample_creator_is_limited_evidence() -> None:
    rep = score_creator_wallet(launch_count=2, graduated_count=0)
    assert rep.band == "limited_evidence"
    assert rep.score == 50


def test_serial_launcher_with_no_graduations_scores_below_neutral() -> None:
    rep = score_creator_wallet(launch_count=8, graduated_count=0)
    assert rep.band == "serial_launcher"
    assert rep.score < 50


def test_serial_rugger_is_flagged() -> None:
    rep = score_creator_wallet(launch_count=10, graduated_count=1, rugged_count=4)
    assert rep.band == "serial_rugger"
    assert rep.rug_rate == 0.4


def test_proven_creator_scores_high() -> None:
    rep = score_creator_wallet(launch_count=5, graduated_count=3)
    assert rep.band == "proven"
    assert rep.score > 70


def test_high_velocity_serial_launcher_penalized() -> None:
    fast = score_creator_wallet(
        launch_count=6, graduated_count=0, activity_span_seconds=600
    )
    slow = score_creator_wallet(
        launch_count=6, graduated_count=0, activity_span_seconds=timedelta(days=3).total_seconds()
    )
    assert fast.score < slow.score


# --- trader reputation scorer ---


def test_small_sample_trader_is_limited_evidence() -> None:
    rep = score_trader_wallet(tokens_traded=3, winners_bought=1, early_entries=1, dumps=0)
    assert rep.band == "limited_evidence"


def test_smart_money_trader() -> None:
    rep = score_trader_wallet(tokens_traded=10, winners_bought=4, early_entries=5, dumps=0)
    assert rep.band == "smart_money"
    assert rep.smart_money_score > 50
    assert rep.rug_score == 0


def test_dumper_trader() -> None:
    rep = score_trader_wallet(tokens_traded=10, winners_bought=0, early_entries=1, dumps=7)
    assert rep.band == "dumper"
    assert rep.rug_score == 70
