# Architecture

The system follows an explainable, paper-trading-first pipeline:

```text
Pump.fun / Solana events
  -> real-time ingestion
  -> immutable raw-event storage
  -> live token state
  -> feature and wallet intelligence
  -> explainable scoring
  -> risk filters
  -> alerts and paper trades
  -> outcome labels and model improvement
```

PostgreSQL is the durable source of truth. Redis will hold hot token state, feed status, and
rate-control data. FastAPI exposes backend APIs; the first dashboard will remain independently
deployable from the ingestion service.

Detailed design notes live in [`vault/01_System_Architecture`](../vault/01_System_Architecture/).
