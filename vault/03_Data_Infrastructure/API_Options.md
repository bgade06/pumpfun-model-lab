# API and Data Options

## PumpPortal

Useful for:
- WebSocket real-time token creation/trades/migrations.
- Local transaction API.
- Lightning transaction API.

Important notes:
- Local API returns serialized transactions for local signing.
- Lightning API can execute with an API key.
- WebSocket supports subscribing to new token, token trade, account trade, and migration streams.
- Use one WebSocket connection and multiplex subscriptions instead of creating many connections.

## PumpDev

Useful for:
- WebSocket data.
- Trading APIs.
- Token creation endpoints.
- Quote-mint aware data.
- Pump.fun and PumpSwap activity.

## Helius

Useful for:
- Direct Solana chain monitoring.
- Enhanced WebSockets.
- Transaction subscriptions.
- Account subscriptions.
- Lower-level verification of events from third-party feeds.
- Direct pool reserve monitoring after migration.

## Recommended Setup

Use two data paths:

### Fast path
PumpPortal or PumpDev WebSocket for immediate token/trade events.

### Verification path
Helius Enhanced WebSockets / RPC for direct Solana validation.

This avoids relying fully on one third-party data vendor.

## Why Not Only Use Website API?

Pump.fun frontend/backend endpoints can change without warning. Use them only as supplemental sources, not as the core system dependency.

## Data Reliability Ranking

1. Direct Solana data through high-quality RPC.
2. Dedicated WebSocket providers.
3. Third-party APIs.
4. Reverse-engineered frontend endpoints.
5. Scraping.

## Implementation Rule

Every event should have:
- source.
- received_at timestamp.
- chain_timestamp if available.
- transaction signature if available.
- raw payload stored.

---

## Related Notes

- [[Current_Data_Source_Notes]] — Live notes on each provider
- [[Data_Flow]] — How events flow once received
- [[Database_Schema]] — Where raw payloads are stored
- [[Prompt_01_Data_Ingestion]] — Build prompt for WebSocket ingestion
- [[Architecture_Overview]] — Data layer in full system context
