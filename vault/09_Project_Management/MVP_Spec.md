# MVP Spec

## MVP Goal

Within the first working version, the system should:

1. Stream new Pump.fun token launches.
2. Stream trades.
3. Store raw events.
4. Show live dashboard.
5. Compute simple rule-based alpha score.
6. Send Telegram alerts.
7. Record paper trades.

## MVP Does Not Need

- Fully automated live trading.
- Complex graph neural networks.
- Perfect PnL calculations.
- Social scraping.
- Paid subscriptions.
- Advanced ML.

## MVP Alpha Score

```text
alpha_score =
    creator_score
  + early_buyer_score
  + holder_growth_score
  + buy_pressure_score
  + bonding_curve_score
  - rug_risk_score
  - concentration_penalty
```

## MVP Alert Rule

Alert if:
- alpha_score >= 80
- rug_risk_score <= 30
- top holder concentration acceptable
- market cap below max chase threshold
- data feed healthy

## MVP Telegram Alert Format

```text
🚨 Pump.fun Candidate

Name: {{name}} ({{symbol}})
Mint: {{mint}}
Age: {{age_seconds}}s
Market Cap: {{market_cap_sol}} SOL
Alpha Score: {{alpha_score}}
Graduation Prob: {{graduation_probability}}
Rug Risk: {{rug_risk}}

Why:
- {{reason_1}}
- {{reason_2}}
- {{reason_3}}

Warnings:
- {{warning_1}}

Dashboard: {{link}}
```

---

## Related Notes

- [[Roadmap]] — Full phase plan this MVP is Phase 1–2 of
- [[Architecture_Overview]] — Full system the MVP is a slice of
- [[Risk_Rules]] — Alert filters defined here
- [[Execution_Engine]] — Alert-only mode referenced
- [[Signal_Library]] — Signals used in the MVP alpha score
- [[Claude_Master_Prompt]] — Start building the MVP here
- [[Prompt_06_Dashboard]] — Dashboard referenced in alerts
