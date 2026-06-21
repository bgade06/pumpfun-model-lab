# Claude Prompt 05 — Paper Trading

```text
Build the paper trading engine.

Requirements:
- Simulate entries from model signals.
- Use live or historical prices.
- Include slippage assumptions.
- Include priority fee assumptions.
- Support staged exits:
  - 25% at 2x
  - 25% at 3x
  - 25% at 5x
  - 25% trailing
- Support stop-loss.
- Track:
  - entry time
  - exit time
  - PnL
  - max drawdown
  - max unrealized gain
  - whether token graduated
  - whether thesis was correct
- Store simulated trades in database.
- Generate daily performance report.
```

---

## Related Notes

- [[Execution_Engine]] — Real execution this paper mode mirrors
- [[Risk_Rules]] — Exit rules and stop-loss logic
- [[Database_Schema]] — trade_decisions and outcomes tables
- [[Model_Strategy]] — Scoring that triggers simulated entries
- [[Roadmap]] — Phase 7 (paper trading)
- [[Claude_Master_Prompt]] — Master build context
