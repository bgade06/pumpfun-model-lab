from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pumpfun_intelligence.db.base import Base


class Token(Base):
    __tablename__ = "tokens"

    mint: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[Optional[str]] = mapped_column(Text)
    symbol: Mapped[Optional[str]] = mapped_column(Text)
    creator_wallet: Mapped[Optional[str]] = mapped_column(Text, index=True)
    metadata_uri: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    bonding_curve_address: Mapped[Optional[str]] = mapped_column(Text)
    initial_market_cap_sol: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    current_status: Mapped[str] = mapped_column(String(32), default="bonding", nullable=False)
    migrated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    migrated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    amm_pool: Mapped[Optional[str]] = mapped_column(Text)


class TokenEvent(Base):
    __tablename__ = "token_events"
    __table_args__ = (
        Index("ix_token_events_mint_time", "mint", "event_timestamp"),
        Index("ix_token_events_wallet_time", "wallet", "event_timestamp"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    mint: Mapped[Optional[str]] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    wallet: Mapped[Optional[str]] = mapped_column(Text)
    side: Mapped[Optional[str]] = mapped_column(String(8))
    token_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    sol_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    market_cap_sol: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    bonding_curve_progress: Mapped[Optional[Decimal]] = mapped_column(Numeric(9, 6))
    tx_signature: Mapped[Optional[str]] = mapped_column(Text, index=True)
    slot: Mapped[Optional[int]] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    event_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class TokenFeature(Base):
    __tablename__ = "token_features"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    mint: Mapped[str] = mapped_column(Text, index=True)
    feature_window_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    model_version: Mapped[Optional[str]] = mapped_column(Text)
    graduation_probability: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    rug_probability: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    expected_return_score: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    final_alpha_score: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6), index=True)


class Outcome(Base):
    __tablename__ = "outcomes"

    mint: Mapped[str] = mapped_column(Text, primary_key=True)
    graduated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    graduated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    peak_market_cap_sol: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    peak_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    rugged: Mapped[Optional[bool]] = mapped_column(Boolean)
    dev_sold_early: Mapped[Optional[bool]] = mapped_column(Boolean)
    max_drawdown: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    return_2x: Mapped[Optional[bool]] = mapped_column(Boolean)
    return_5x: Mapped[Optional[bool]] = mapped_column(Boolean)
    return_10x: Mapped[Optional[bool]] = mapped_column(Boolean)
    label_finalized_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ModelEvaluation(Base):
    """A periodic snapshot of the graduation model's measured edge over time."""

    __tablename__ = "model_evaluations"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    model_version: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    samples: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    train_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    test_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    positive_labels: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    test_base_rate: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    test_auc: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    top_bucket_lift: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6))
    report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class PaperTrade(Base):
    """A simulated position opened when a token cleared the alpha alert bar.

    No real money — mirrors the execution path so strategy expectancy can be
    measured before any live trading. One position per mint.
    """

    __tablename__ = "paper_trades"

    mint: Mapped[str] = mapped_column(Text, primary_key=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    entry_market_cap_sol: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    entry_alpha_score: Mapped[int] = mapped_column(Integer, nullable=False)
    position_sol: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False, index=True)
    fraction_sold: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=0, nullable=False)
    realized_pnl_sol: Mapped[Optional[Decimal]] = mapped_column(Numeric(38, 18))
    realized_multiple: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6))
    max_unrealized_multiple: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6))
    max_drawdown: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 10))
    exits: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    reasons: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class WalletLineage(Base):
    """Who funded a wallet — one resolved edge of the funding graph.

    status: resolved (funded_by set) | cex (parent is a known exchange) |
    deep (history too long to walk cheaply; infra/CEX-like) | unresolved
    (no history found) | error. Terminal states are stored so a wallet is
    never re-fetched.
    """

    __tablename__ = "wallet_lineage"

    wallet: Mapped[str] = mapped_column(Text, primary_key=True)
    funded_by: Mapped[Optional[str]] = mapped_column(Text, index=True)
    funded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    tx_signature: Mapped[Optional[str]] = mapped_column(Text)
    depth: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
