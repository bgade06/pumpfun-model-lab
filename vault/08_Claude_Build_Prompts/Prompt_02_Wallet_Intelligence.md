# Claude Prompt 02 — Wallet Intelligence

```text
Build the wallet intelligence module.

Requirements:
- Track creator wallets.
- Track early buyer wallets.
- Compute wallet historical stats:
  - number of tokens traded
  - number of tokens created
  - graduation hit rate
  - estimated realized PnL
  - average entry time after launch
  - average sell time
  - rug exposure
  - smart wallet score
  - suspicious wallet score
- Build tables if needed.
- Include update jobs that recalculate wallet scores from historical events.
- Expose FastAPI endpoints:
  - GET /wallet/{address}
  - GET /wallet/{address}/tokens
  - GET /wallet/top-smart
  - GET /wallet/top-risk
- Add tests.

Do not use private APIs or private keys.
```
