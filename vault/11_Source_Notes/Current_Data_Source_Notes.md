# Current Data Source Notes

## Implemented approach (2026-06-21)

What the live system actually uses (see [[Build_Status]]):

- **Launches + migrations:** PumpPortal free WebSocket (`subscribeNewToken`, `subscribeMigration`). No key, no cost.
- **Trades:** decoded **free from on-chain** — `logsSubscribe` to the pump.fun program on a public Solana RPC, decoding the Anchor `TradeEvent` (`ingestion/solana_rpc.py`). PumpPortal's trade stream is metered (costs SOL + key), so we don't use it.
- **Helius — measured NOT viable for free tier:** pump.fun trade volume burns 1M credits in ~5–6 days even with selective per-token streaming, because volume concentrates in the early window. Default stays on the free public RPC; `HELIUS_API_KEY` is supported but left blank.
- **Selective streaming:** only watch each token's first ~8 min (capped concurrency) → bounded volume/cost, plus raw trade payloads are dropped and pruned after 30 days to bound disk.

The provider reference below is kept for context.

## PumpPortal

- Provides WebSocket data streams.
- Supports new token, token trade, account trade, and migration subscriptions.
- Provides local transaction API where the transaction is built externally but signed locally.
- Provides lightning transaction API for direct execution through their infrastructure.
- One WebSocket connection should be reused instead of opening many connections.

## PumpDev

- Provides WebSocket data for Pump.fun and PumpSwap activity.
- Provides trading APIs and token creation APIs.
- Advertises real-time token launches, trades, migrations, wallet movement streams, and quote-mint aware data.

## Helius

- Provides Solana Enhanced WebSockets.
- Supports transactionSubscribe and accountSubscribe.
- Useful for validating events directly from Solana and monitoring accounts/pools.

## Research Notes

Recent academic work on Pump.fun-style tokens suggests graduation prediction is a better initial modeling target than trying to directly predict extreme returns.

## Source Links

- PumpPortal local transaction API: https://pumpportal.fun/local-trading-api/trading-api/
- PumpPortal lightning transaction API: https://pumpportal.fun/trading-api/
- PumpPortal data API: https://pumpportal.io/data-api/bonk-fun-data-api
- PumpDev data API: https://pumpdev.io/data-api/
- PumpDev welcome/API overview: https://pumpdev.io/welcome/
- Helius Enhanced WebSockets: https://www.helius.dev/docs/enhanced-websockets
- Pump.fun graduation prediction paper: https://arxiv.org/abs/2602.14860
- Solana memecoin / Pump.fun study: https://arxiv.org/abs/2512.11850

---

## Related Notes

- [[API_Options]] — Structured comparison of provider options
- [[Data_Flow]] — How events from these sources flow into the system
- [[Prompt_01_Data_Ingestion]] — Build prompt for WebSocket ingestion
- [[Database_Schema]] — Storage for raw payloads from these sources
