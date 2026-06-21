# Data Flow

## Real-Time Flow

```text
WebSocket event received
        |
        v
Normalize event schema
        |
        v
Write raw event to database
        |
        v
Update token state cache
        |
        v
Trigger feature recalculation
        |
        v
Score token
        |
        v
Run risk filters
        |
        v
Emit alert or trade decision
```

## Batch Flow

```text
Historical events
        |
        v
Build token timelines
        |
        v
Label outcomes
        |
        v
Create training dataset
        |
        v
Train model
        |
        v
Backtest
        |
        v
Deploy model if better
```

## Event Types

### New Token Event
Fields:
- mint address.
- creator wallet.
- token name.
- symbol.
- metadata URI.
- created timestamp.
- initial buy amount.
- bonding curve address.
- initial market cap if available.

### Trade Event
Fields:
- mint address.
- trader wallet.
- buy/sell.
- token amount.
- SOL amount.
- market cap.
- bonding curve progress.
- transaction signature.
- timestamp.

### Migration Event
Fields:
- mint address.
- migration timestamp.
- AMM pool.
- pool type.
- liquidity.
- initial AMM price.

### Wallet Event
Fields:
- wallet address.
- transaction type.
- token.
- pnl estimate.
- historical win rate.
- relationship to creator cluster.

## Storage Principle

Never throw away raw data.

Raw data lets you rebuild features later when you discover better signals.

---

## Related Notes

- [[Architecture_Overview]] — Full system module map
- [[Database_Schema]] — How events are stored
- [[API_Options]] — WebSocket data sources
- [[Current_Data_Source_Notes]] — Live source notes
- [[Prompt_01_Data_Ingestion]] — Build prompt for this layer
- [[Model_Strategy]] — How features from this flow feed the model
