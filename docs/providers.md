# External data providers

Verified against provider documentation on 2026-08-22. Provider contracts and fees can change;
re-check these links before enabling sustained ingestion.

## PumpPortal launch lifecycle

PumpPortal is a third-party Pump.fun data service, not an official Pump.fun API.

- [Real-time Pump.fun and PumpSwap WebSocket documentation](https://pumpportal.fun/data-api/real-time/)
- [Current PumpPortal data fees](https://pumpportal.fun/fees/)

The ingestor opens one WebSocket and subscribes to `subscribeNewToken` and
`subscribeMigration`. If `TRADE_INGESTION_ENABLED=true`, it also subscribes to
`subscribeTokenTrade` for newly observed mints. Launch and migration streams are currently free;
trade messages are metered and require a funded API-key account.

Provider limitations:

- Messages can be duplicated, malformed, late, or absent during disconnects.
- The provider does not offer a historical replay guarantee used by this application.
- One connection should carry all subscriptions; connection-per-token behavior can be banned.
- `received_at` is therefore the system availability time. Provider timestamps are provenance,
  never permission to use information before the collector saw it.

Implementation: `backend/src/pumpfun_intelligence/ingestion/pumpportal.py` and
`backend/src/pumpfun_intelligence/events.py`.

## Solana RPC trade logs

- [Solana `logsSubscribe` reference](https://solana.com/docs/rpc/websocket/logssubscribe)
- [Helius `logsSubscribe` reference](https://www.helius.dev/docs/api-reference/rpc/websocket/logssubscribe)
- [Helius RPC and WebSocket endpoints](https://www.helius.dev/docs/api-reference/endpoints)
- [Official Pump.fun program docs and IDLs](https://github.com/pump-fun/pump-public-docs)
- [Current Pump program IDL](https://github.com/pump-fun/pump-public-docs/blob/main/idl/pump.json)

The selective RPC ingestor subscribes with `logsSubscribe`, one recent mint per subscription,
using `confirmed` commitment. It extracts Anchor `TradeEvent` data emitted by the Pump program and
stores normalized trades. `HELIUS_API_KEY` switches the endpoint from the public Solana RPC to
Helius; custom WebSocket and HTTP endpoints are also configurable.

Provider and decoder limitations:

- Public endpoints are rate-limited and may omit history; the ingestor reconnects but cannot
  invent missed events.
- Solana's `mentions` filter accepts one public key per subscription.
- The decoder intentionally consumes the stable prefix of the official `TradeEvent` layout.
  Upstream IDL changes require fixture and decoder review.
- MVP features are SOL-denominated. Pump.fun now supports other quote assets; non-SOL pairs are
  not a supported experiment universe until quote-mint identity is persisted and validated.
- Observed holders and concentration are reconstructed from captured flow. They are not canonical
  SPL account snapshots.

Implementation: `backend/src/pumpfun_intelligence/ingestion/solana_rpc.py`.

## Jupiter post-graduation prices

- [Jupiter Price v3 API reference](https://developers.jup.ag/docs/api-reference/price)
- [Jupiter Price v3 methodology and limitations](https://developers.jup.ag/docs/price)
- [Jupiter developer-key setup](https://developers.jup.ag/docs/portal/setup)

Jupiter is polled only for migrated mints with open forward paper positions. The adapter requests
SOL plus at most 49 token IDs, converts USD token and SOL prices into a SOL-denominated fixed-supply
market-cap observation, and appends a `price_snapshot` event. Set `JUPITER_API_KEY` for normal
production limits; current keyless access is intended only for low-rate prototyping.

Limitations:

- Jupiter may return no price for unindexed, inactive, suspicious, or illiquid tokens.
- A price observation is not an executable quote and carries no depth guarantee.
- The paper engine applies explicit latency, fee, priority-fee, and adverse-slippage assumptions,
  but it still cannot recreate real routing or market impact from this price alone.

Implementation: `backend/src/pumpfun_intelligence/ingestion/graduated_prices.py`.

## Normalized event boundary

All providers enter the same append-only `token_events` log.

| Normalized event | Primary source | Important fields |
|---|---|---|
| `new_token` | PumpPortal | mint, creator, metadata, initial market cap |
| `migration` | PumpPortal | mint, observed/provider time, AMM pool when present |
| `trade` | Solana RPC or optional PumpPortal stream | mint, wallet, side, amount, market cap, signature |
| `price_snapshot` | Jupiter | mint, observed time, derived SOL market cap |

Transaction-backed events use a cross-provider fingerprint so a PumpPortal/RPC duplicate is stored
once. Events without a transaction signature use source, value, timestamp, and raw payload in the
fingerprint. Coverage intervals are persisted separately because absence of an event is a valid
negative label only when the lifecycle feed covered the entire label horizon.
