"""Idempotent persistence for normalized market events and lifecycle projections."""

from sqlalchemy import case, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import Outcome, Token, TokenEvent
from pumpfun_intelligence.events import EventType, NormalizedEvent, event_fingerprint


class EventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _record_values(event: NormalizedEvent) -> dict[str, object]:
        return {
            "mint": event.mint,
            "event_type": event.event_type.value,
            "wallet": event.wallet,
            "creator_wallet": event.creator_wallet,
            "token_name": event.name,
            "token_symbol": event.symbol,
            "metadata_uri": event.metadata_uri,
            "side": event.side.value if event.side else None,
            "token_amount": event.token_amount,
            "sol_amount": event.sol_amount,
            "market_cap_sol": event.market_cap_sol,
            "bonding_curve_progress": event.bonding_curve_progress,
            "tx_signature": event.tx_signature,
            "slot": event.slot,
            "source": event.source,
            "event_fingerprint": event_fingerprint(event),
            "event_timestamp": event.chain_timestamp,
            "received_at": event.received_at,
            "raw_payload": event.raw_payload,
        }

    async def add(self, event: NormalizedEvent) -> TokenEvent:
        if event.mint and event.event_type is EventType.NEW_TOKEN:
            await self._upsert_new_token(event)
        elif event.mint and event.event_type is EventType.MIGRATION:
            await self._mark_migrated(event)

        fingerprint = event_fingerprint(event)
        statement = (
            insert(TokenEvent)
            .values(**self._record_values(event))
            .on_conflict_do_nothing(constraint="uq_token_events_event_fingerprint")
            .returning(TokenEvent)
        )
        record = (await self.session.execute(statement)).scalar_one_or_none()
        if record is None:
            record = await self.session.scalar(
                select(TokenEvent).where(TokenEvent.event_fingerprint == fingerprint)
            )
        if record is None:
            raise RuntimeError("event idempotency lookup failed")
        await self.session.commit()
        await self.session.refresh(record)
        return record

    async def add_trade_events(self, events: list[NormalizedEvent]) -> int:
        """Bulk-insert trade events in a single commit.

        Trades carry no token/outcome side effects, so the firehose can be stored
        far more cheaply than one commit per event.
        """
        if not events:
            return 0
        statement = (
            insert(TokenEvent)
            .values([self._record_values(event) for event in events])
            .on_conflict_do_nothing(constraint="uq_token_events_event_fingerprint")
            .returning(TokenEvent.id)
        )
        inserted = (await self.session.scalars(statement)).all()
        await self.session.commit()
        return len(inserted)

    async def _upsert_new_token(self, event: NormalizedEvent) -> None:
        statement = insert(Token).values(
            mint=event.mint,
            name=event.name,
            symbol=event.symbol,
            creator_wallet=event.creator_wallet,
            metadata_uri=event.metadata_uri,
            created_at=event.chain_timestamp,
            first_seen_at=event.received_at,
            bonding_curve_address=event.bonding_curve_address,
            initial_market_cap_sol=event.market_cap_sol,
            current_status="bonding",
            migrated=False,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[Token.mint],
            set_={
                "name": statement.excluded.name,
                "symbol": statement.excluded.symbol,
                "metadata_uri": statement.excluded.metadata_uri,
            },
        )
        await self.session.execute(statement)

    async def _mark_migrated(self, event: NormalizedEvent) -> None:
        migrated_at = event.chain_timestamp or event.received_at
        statement = insert(Token).values(
            mint=event.mint,
            first_seen_at=event.received_at,
            current_status="migrated",
            migrated=True,
            migrated_at=migrated_at,
            amm_pool=event.amm_pool,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[Token.mint],
            set_={
                "current_status": "migrated",
                "migrated": True,
                # Providers may replay migration messages. Preserve the earliest
                # observed migration because experiment labels depend on timing.
                "migrated_at": case(
                    (Token.migrated_at.is_(None), migrated_at),
                    (Token.migrated_at > migrated_at, migrated_at),
                    else_=Token.migrated_at,
                ),
                "amm_pool": event.amm_pool,
            },
        )
        await self.session.execute(statement)
        outcome_statement = insert(Outcome).values(
            mint=event.mint,
            graduated=True,
            graduated_at=migrated_at,
            # The graduation target is known now, but peak/drawdown/return and
            # dev-sell labels are finalized by the outcome scheduler from the
            # token's stored event history.
            label_finalized_at=None,
        )
        outcome_statement = outcome_statement.on_conflict_do_update(
            index_elements=[Outcome.mint],
            set_={
                "graduated": True,
                "graduated_at": case(
                    (Outcome.graduated_at.is_(None), migrated_at),
                    (Outcome.graduated_at > migrated_at, migrated_at),
                    else_=Outcome.graduated_at,
                ),
                # A late migration can overturn an already-finalized negative
                # outcome. Mark that row provisional again so it is enriched.
                # Duplicate migration messages must not invalidate an outcome
                # that the scheduler has already enriched.
                "label_finalized_at": case(
                    (Outcome.graduated.is_(False), None),
                    else_=Outcome.label_finalized_at,
                ),
            },
        )
        await self.session.execute(outcome_statement)
