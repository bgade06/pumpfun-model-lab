from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Numeric, String, Text, func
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
    tx_signature: Mapped[Optional[str]] = mapped_column(Text, index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    event_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
