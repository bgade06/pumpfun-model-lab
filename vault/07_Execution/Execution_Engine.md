# Execution Engine

## Modes

### 1. Alert Mode
System sends signal to Telegram/Discord.

No trade placed.

### 2. Paper Mode
System records simulated trades using live prices.

Required before live trading.

### 3. Live Mode
System places real trades with strict limits.

## Trade Decision Flow

```text
Token score generated
        |
        v
Risk filters
        |
        v
Position sizing
        |
        v
Execution route selection
        |
        v
Pre-trade simulation/check
        |
        v
Submit transaction
        |
        v
Confirm transaction
        |
        v
Start position monitor
```

## Execution Routes

### Local Signing
Best for security.

Flow:
1. Request serialized transaction.
2. Sign locally.
3. Send with chosen RPC.
4. Confirm.

### Lightning API
Best for simplicity and speed, but requires more trust in provider.

Use only with small wallet balances and clear limits.

### Direct Solana Program Interaction
Most control, most complexity.

Later-stage option.

## Slippage

Pump.fun tokens can move extremely fast.

Rules:
- Slippage must be configurable.
- Never use unlimited slippage.
- Log quoted price and executed price.
- Reject if price impact too high.

## Priority Fees

Track:
- Current Solana congestion.
- Recent successful priority fee levels.
- Failed transactions from underpaying.
- Cost of priority fees vs expected edge.

## Position Monitor

After entry, monitor:
- Current price.
- Bonding curve progress.
- Dev wallet selling.
- Smart wallet selling.
- Holder concentration changes.
- Sell pressure.
- Migration status.
- Stop-loss conditions.

---

## Related Notes

- [[Risk_Rules]] — Hard limits this engine enforces
- [[Architecture_Overview]] — Execution module in full system
- [[Data_Flow]] — Real-time data this engine consumes
- [[Prompt_05_Paper_Trading]] — Build prompt for paper trading mode
- [[Database_Schema]] — trade_decisions table
- [[Security_Checklist]] — Key and wallet safety during execution
- [[MVP_Spec]] — Alert format for alert-only mode
