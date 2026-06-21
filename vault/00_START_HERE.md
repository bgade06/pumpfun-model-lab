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
1. Review [[Market_Thesis]] and [[Signal_Library]].
2. Add token observations to [[Trade_Log_Template]] in `05_Trading_Logs/`.
3. Review failed calls in [[Daily_Review_Template]].
4. Update feature ideas in [[Signal_Library]].
5. Give Claude one implementation task from `08_Claude_Build_Prompts/` — start with [[Claude_Master_Prompt]].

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

1. Data ingestion → [[Prompt_01_Data_Ingestion]]
2. Database → [[Database_Schema]]
3. Token launch listener → [[API_Options]], [[Current_Data_Source_Notes]]
4. Wallet history analyzer → [[Prompt_02_Wallet_Intelligence]], [[Wallet_Graph_AI]]
5. Feature extraction → [[Prompt_03_Feature_Engine]], [[Signal_Library]]
6. Scoring engine → [[Prompt_04_Modeling]], [[Model_Strategy]]
7. Dashboard → [[Prompt_06_Dashboard]]
8. Paper trading → [[Prompt_05_Paper_Trading]], [[Risk_Rules]]
9. Backtesting → [[Model_Strategy]]
10. Limited live execution → [[Execution_Engine]], [[Security_Checklist]]

---

## Related Notes

- [[Welcome]] — Vault index
- [[Claude_State]] — Current build status (what's done, what's next)
- [[Claude_Skill]] — Build session templates for each module
- [[Architecture_Overview]] — Full system map
- [[Data_Flow]] — Pipeline detail
- [[Roadmap]] — Phase-by-phase plan
- [[MVP_Spec]] — First version scope
- [[Claude_Master_Prompt]] — Master build prompt
