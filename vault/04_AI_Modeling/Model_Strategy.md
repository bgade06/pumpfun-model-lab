# Model Strategy

## Prediction Targets

### Primary Target
`graduated = true/false`

This predicts whether the token reaches migration/graduation.

### Secondary Targets
- `return_2x`.
- `return_5x`.
- `return_10x`.
- `rugged`.
- `dev_sold_early`.
- `peak_market_cap_sol`.
- `time_to_peak`.
- `max_drawdown`.

## Modeling Stages

### Stage 1 — Baseline Rules
Before ML, create rule-based scoring.

Example:

```text
+20 smart wallets bought early
+15 creator has prior graduate
+10 holder count increasing quickly
-30 dev sold within first minute
-25 top holder concentration too high
-20 suspicious wallet cluster
```

### Stage 2 — Logistic Regression
Use a simple interpretable baseline.

Purpose:
- Understand feature importance.
- Build calibration expectations.
- Detect leakage.

### Stage 3 — XGBoost / LightGBM
Use gradient boosting for structured data.

Strengths:
- Handles nonlinear patterns.
- Works well on tabular data.
- Strong baseline for finance-style features.

### Stage 4 — Calibration
Raw model probabilities are not enough.

Use:
- Platt scaling.
- Isotonic regression.
- Reliability plots.

A 70% model score should actually win about 70% of the time.

### Stage 5 — LLM Layer
The LLM should not directly say “buy.”

It should classify:
- Narrative category.
- Metadata quality.
- Social authenticity.
- Scam language.
- Uniqueness.
- Breaking-news relevance.

Then convert those into structured features.

## Feature Windows

Train separate models for each window:

- 5-second model.
- 15-second model.
- 30-second model.
- 60-second model.
- 5-minute model.

Why:
- Earlier models are faster but less accurate.
- Later models are more accurate but miss early upside.

## Evaluation Metrics

Do not only use accuracy.

Use:
- Precision at top 1%.
- Precision at top 5%.
- Expected value by score bucket.
- Profit factor.
- Max drawdown.
- Calibration error.
- False positive cost.
- Missed winner rate.

## Avoid Data Leakage

Bad features:
- Final peak market cap before decision time.
- Graduation status before prediction window.
- Future holder count.
- Future social mentions.
- Future liquidity.

Every feature must be available at the exact decision timestamp.

## Model Output

```json
{
  "mint": "...",
  "model_version": "grad_xgb_v1",
  "graduation_probability": 0.74,
  "rug_probability": 0.12,
  "expected_return_score": 0.68,
  "confidence": 0.81,
  "top_reasons": [
    "creator has 2 prior graduates",
    "3 smart wallets bought within 20 seconds",
    "holder distribution below concentration threshold",
    "bonding curve progress accelerating organically"
  ],
  "warnings": [
    "social presence weak",
    "market-wide launch volume elevated"
  ]
}
```

---

## Related Notes

- [[Signal_Library]] — Features this model consumes
- [[Wallet_Graph_AI]] — Graph features fed into the model
- [[LLM_Narrative_Engine]] — Narrative features fed into the model
- [[Database_Schema]] — token_features and outcomes tables
- [[Prompt_04_Modeling]] — Build prompt to implement this pipeline
- [[Architecture_Overview]] — ML scoring module in full system
- [[Market_Thesis]] — Thesis this model tests
