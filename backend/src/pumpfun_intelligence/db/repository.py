from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import Token, TokenEvent
from pumpfun_intelligence.events import EventType, NormalizedEvent


class EventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, event: NormalizedEvent) -> TokenEvent:
        if event.mint and event.event_type is EventType.NEW_TOKEN:
            await self._upsert_new_token(event)
        elif event.mint and event.event_type is EventType.MIGRATION:
            await self._mark_migrated(event)

        record = TokenEvent(
            mint=event.mint,
            event_type=event.event_type.value,
            wallet=event.wallet,
            side=event.side.value if event.side else None,
            token_amount=event.token_amount,
            sol_amount=event.sol_amount,
            market_cap_sol=event.market_cap_sol,
            tx_signature=event.tx_signature,
            source=event.source,
            event_timestamp=event.chain_timestamp,
            received_at=event.received_at,
            raw_payload=event.raw_payload,
        )
        self.session.add(record)
        await self.session.commit()
        await self.session.refresh(record)
        return record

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
        statement = insert(Token).values(
            mint=event.mint,
            first_seen_at=event.received_at,
            current_status="migrated",
            migrated=True,
            migrated_at=event.chain_timestamp or event.received_at,
            amm_pool=event.amm_pool,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[Token.mint],
            set_={
                "current_status": "migrated",
                "migrated": True,
                "migrated_at": event.chain_timestamp or event.received_at,
                "amm_pool": event.amm_pool,
            },
        )
        await self.session.execute(statement)
