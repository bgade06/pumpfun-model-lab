# Risk Rules

## Core Rule

The system survives by avoiding catastrophic losses, not by catching every winner.

## Position Sizing

Start tiny.

Suggested progression:
- Paper trading only.
- Then 0.01 SOL test trades.
- Then 0.025 SOL.
- Then 0.05 SOL.
- Increase only after statistically meaningful positive expectancy.

## Max Exposure

Hard limits:
- Max per trade: configurable.
- Max open positions: configurable.
- Max daily loss: configurable.
- Max weekly loss: configurable.
- Stop trading after repeated execution errors.

## Entry Filters

Do not enter if:
- Dev sold early.
- Top holder concentration is too high.
- Creator linked to known rugs.
- Wallet cluster looks coordinated.
- No liquidity path.
- Slippage too high.
- Data feed unstable.
- Market cap already ran too far without confirmation.
- Token has fake social links.
- Smart wallet signal is absent or negative.

## Exit Rules

Use staged exits.

Example:
- Sell 25% at 2x.
- Sell 25% at 3x.
- Sell 25% at 5x.
- Let 25% ride with trailing stop.

For Pump.fun tokens, exits must account for:
- Thin liquidity.
- Slippage.
- Fast reversals.
- Dev dumps.
- Failed migrations.

## Kill Switches

The bot must stop if:
- Daily loss limit hit.
- RPC/WebSocket is unstable.
- Database is down.
- Slippage exceeds threshold.
- Transaction failure rate exceeds threshold.
- Model output missing required fields.
- Wallet balance below threshold.
- Unexpected API response.

## Security

- Never store private key in repo.
- Use environment variables.
- Use hardware wallet or isolated hot wallet when possible.
- Use a dedicated low-balance trading wallet.
- Rotate API keys.
- Log transaction signatures, not secrets.

---

## Related Notes

- [[Execution_Engine]] — How risk rules are enforced at trade time
- [[Security_Checklist]] — Detailed security checklist
- [[Architecture_Overview]] — Risk filter in the full system
- [[MVP_Spec]] — MVP alert thresholds
- [[Prompt_05_Paper_Trading]] — Paper trading applies these rules first
- [[Trade_Log_Template]] — Checklist that enforces these rules per trade
