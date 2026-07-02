from decimal import Decimal

from pumpfun_intelligence.ingestion.graduated_prices import (
    SOL_MINT,
    TOTAL_SUPPLY,
    parse_market_caps,
)

MINT = "6tB26HNi2YZUSsc3rAL2HuGJeM5cg53Yuc6gs1xNpump"


def _payload(sol_usd: float, token_usd: float) -> dict:
    return {
        SOL_MINT: {"usdPrice": sol_usd, "decimals": 9},
        MINT: {"usdPrice": token_usd, "decimals": 6},
    }


def test_market_cap_is_sol_denominated() -> None:
    caps = parse_market_caps(_payload(80.0, 0.00002), [MINT])

    # (2e-5 / 80) * 1e9 = 250 SOL
    assert caps.keys() == {MINT}
    assert abs(caps[MINT] - Decimal(250)) < Decimal("0.001")
    assert caps[MINT] * 80 / TOTAL_SUPPLY == Decimal("0.00002")


def test_missing_sol_price_yields_nothing() -> None:
    payload = {MINT: {"usdPrice": 0.00002}}
    assert parse_market_caps(payload, [MINT]) == {}


def test_unindexed_or_zero_priced_mints_are_skipped() -> None:
    payload = {
        SOL_MINT: {"usdPrice": 80.0},
        MINT: {"usdPrice": 0},
    }
    assert parse_market_caps(payload, [MINT, "NotIndexedMint"]) == {}


def test_null_entries_do_not_raise() -> None:
    payload = {SOL_MINT: {"usdPrice": 80.0}, MINT: None}
    assert parse_market_caps(payload, [MINT]) == {}
