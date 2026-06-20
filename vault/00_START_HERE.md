# Pump.fun AI Alpha Vault — Start Here

## Mission

Build an AI-assisted Pump.fun / Solana memecoin intelligence system that can:

1. Detect new Pump.fun token launches in real time.
2. Score each token based on creator wallet history, early buyer quality, holder distribution, social/narrative strength, bonding curve progress, and rug risk.
3. Alert or execute trades only when the opportunity passes strict filters.
4. Track every decision, outcome, and model error.
5. Improve over time through backtesting, labeling, and wallet graph intelligence.

## Core Thesis

The edge is not simply “buy fast.” The edge is:

> Identify which launches are statistically different from the thousands of garbage launches before the broader market sees it.

The system should behave like an intelligence engine, not a gambling bot.

## Primary Targets

### Best initial target
Predict whether a token will **graduate** from Pump.fun bonding curve to AMM/DEX trading.

Why:
- It is a cleaner supervised learning target than “will 100x.”
- It happens frequently enough to collect labels.
- It can be predicted from early behavioral and structural signals.

### Secondary targets
- Probability of 2x from entry.
- Probability of 5x from entry.
- Probability of rug/dev dump.
- Expected time-to-peak.
- Expected downside before upside.
- Ideal entry zone.
- Ideal exit zone.

## Vault Workflow

Use this vault as the command center.

Daily:
1. Review `02_Research/Market_Notes.md`.
2. Add token observations to `05_Trading_Logs/`.
3. Review failed calls.
4. Update feature ideas.
5. Give Claude one implementation task from `08_Claude_Build_Prompts/`.

Weekly:
1. Review model performance.
2. Update wallet scores.
3. Add new filters.
4. Backtest new signals.
5. Cut any strategy with poor expectancy.

## Non-Negotiables

- No all-in trades.
- No blind sniping.
- No buying purely based on names/images.
- No trading without a logged thesis.
- No strategy goes live before paper-trading/backtesting.
- No wallet private keys inside Claude, GitHub, logs, or markdown.
- No wash trading, fake volume, spam launches, or manipulation.

## Suggested Build Order

1. Data ingestion.
2. Database.
3. Token launch listener.
4. Wallet history analyzer.
5. Feature extraction.
6. Scoring engine.
7. Dashboard.
8. Paper trading.
9. Backtesting.
10. Limited live execution.
