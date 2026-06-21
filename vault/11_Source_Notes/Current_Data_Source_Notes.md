# Current Data Source Notes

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
