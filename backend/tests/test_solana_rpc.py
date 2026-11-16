import base64
import struct
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from pumpfun_intelligence.events import EventType, TradeSide
from pumpfun_intelligence.ingestion.solana_rpc import (
    TRADE_EVENT_DISCRIMINATOR,
    b58encode,
    decode_trade_event,
    parse_trade_events,
    plan_subscriptions,
    should_flush,
    trade_event_to_normalized,
)


def make_trade_payload(
    *,
    mint: bytes = bytes(range(32)),
    sol_lamports: int = 2_000_000_000,
    token_raw: int = 100_000_000,
    is_buy: bool = True,
    user: bytes = bytes(range(32, 64)),
    timestamp: int = 1_781_000_000,
    virtual_sol: int = 30_000_000_000,
    virtual_token: int = 1_073_000_000_000_000,
    real_sol: int = 0,
    real_token: int = 793_100_000_000_000,
    trailing: bytes = b"\x00" * 16,
) -> bytes:
    body = (
        mint
        + struct.pack("<QQ", sol_lamports, token_raw)
        + bytes([1 if is_buy else 0])
        + user
        + struct.pack("<q", timestamp)
        + struct.pack("<QQQQ", virtual_sol, virtual_token, real_sol, real_token)
        + trailing
    )
    return TRADE_EVENT_DISCRIMINATOR + body


def test_discriminator_matches_anchor_convention() -> None:
    # sha256("event:TradeEvent")[:8], verified against on-chain bytes BD DB 7F D3...
    assert TRADE_EVENT_DISCRIMINATOR == bytes([0xBD, 0xDB, 0x7F, 0xD3, 0x4E, 0xE6, 0x61, 0xEE])


def test_b58encode_known_vector() -> None:
    assert b58encode(bytes([0])) == "1"
    assert b58encode(b"hello world") == "StV1DL6CwTryKyV"


def test_decode_trade_event_round_trip() -> None:
    payload = make_trade_payload()
    decoded = decode_trade_event(payload)

    assert decoded is not None
    assert decoded["is_buy"] is True
    assert decoded["sol_amount"] == Decimal(2)  # 2e9 lamports
    assert decoded["token_amount"] == Decimal(100)  # 1e8 raw / 1e6
    assert decoded["mint"] == b58encode(bytes(range(32)))
    # Initial pump.fun market cap is ~28 SOL.
    assert Decimal("27") < decoded["market_cap_sol"] < Decimal("29")
    # Curve untouched -> progress ~0.
    assert decoded["bonding_curve_progress"] == Decimal(0)


def test_progress_rises_as_curve_is_bought() -> None:
    half = make_trade_payload(real_token=793_100_000_000_000 // 2)
    decoded = decode_trade_event(half)
    assert decoded is not None
    assert abs(decoded["bonding_curve_progress"] - Decimal("0.5")) < Decimal("0.001")


def test_decode_rejects_non_trade_payload() -> None:
    assert decode_trade_event(b"\x00" * 200) is None
    assert decode_trade_event(TRADE_EVENT_DISCRIMINATOR + b"\x00" * 4) is None  # too short


def test_parse_trade_events_filters_program_data() -> None:
    payload = base64.b64encode(make_trade_payload(is_buy=False)).decode()
    logs = [
        "Program log: Instruction: Sell",
        f"Program data: {payload}",
        "Program data: bm90LWEtdHJhZGU=",  # not a trade event
        "Program log: success",
    ]
    events = parse_trade_events(logs)
    assert len(events) == 1
    assert events[0]["is_buy"] is False


def test_should_flush_on_batch_size_or_interval() -> None:
    assert should_flush(100, 0.0, batch_size=100, interval=2.0) is True
    assert should_flush(5, 3.0, batch_size=100, interval=2.0) is True  # time elapsed
    assert should_flush(5, 0.5, batch_size=100, interval=2.0) is False
    assert should_flush(0, 100.0, batch_size=100, interval=2.0) is False  # empty buffer


def test_plan_subscriptions_fills_free_slots() -> None:
    now = datetime(2026, 6, 20, 12, 0, tzinfo=timezone.utc)
    later = now + timedelta(minutes=5)
    subscribed: dict = {}
    candidates = [("a", later), ("b", later), ("c", later)]

    to_sub, to_unsub = plan_subscriptions(now, subscribed, candidates, max_watched=2)

    assert [m for m, _ in to_sub] == ["a", "b"]  # capped at 2
    assert to_unsub == []


def test_plan_subscriptions_drops_expired_and_skips_active() -> None:
    now = datetime(2026, 6, 20, 12, 0, tzinfo=timezone.utc)
    past = now - timedelta(seconds=1)
    future = now + timedelta(minutes=5)
    subscribed = {"old": past, "active": future}
    candidates = [("active", future), ("new", future)]

    to_sub, to_unsub = plan_subscriptions(now, subscribed, candidates, max_watched=2)

    assert to_unsub == ["old"]
    # "active" already watched (skipped); "old" freed a slot for "new".
    assert [m for m, _ in to_sub] == ["new"]


def test_plan_subscriptions_skips_already_expired_candidates() -> None:
    now = datetime(2026, 6, 20, 12, 0, tzinfo=timezone.utc)
    expired = now - timedelta(seconds=1)
    to_sub, _ = plan_subscriptions(now, {}, [("dead", expired)], max_watched=5)
    assert to_sub == []


def test_trade_event_to_normalized() -> None:
    decoded = decode_trade_event(make_trade_payload(is_buy=True))
    assert decoded is not None
    event = trade_event_to_normalized(decoded, "sig123", datetime.now(timezone.utc))

    assert event.event_type is EventType.TRADE
    assert event.source == "solana_rpc"
    assert event.side is TradeSide.BUY
    assert event.tx_signature == "sig123"
    assert event.bonding_curve_progress is not None


def test_decoder_rejects_payloads_with_implausible_timestamps() -> None:
    # A same-discriminator payload with another layout decodes to garbage in the
    # timestamp slot. It used to raise OSError inside datetime.fromtimestamp and
    # drop the whole subscription connection.
    for timestamp in (2**62, -(2**62), 0, 4_102_444_801):
        assert decode_trade_event(make_trade_payload(timestamp=timestamp)) is None


def test_one_malformed_event_does_not_discard_valid_events_in_the_same_logs() -> None:
    def line(payload: bytes) -> str:
        return "Program data: " + base64.b64encode(payload).decode()

    events = parse_trade_events(
        [
            line(make_trade_payload(timestamp=2**62)),
            line(make_trade_payload(timestamp=1_781_000_000)),
        ]
    )

    assert len(events) == 1
    normalized = trade_event_to_normalized(events[0], "sig", datetime.now(timezone.utc))
    assert normalized.chain_timestamp == datetime.fromtimestamp(1_781_000_000, tz=timezone.utc)
