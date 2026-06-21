# Claude Prompt 04 — Modeling

```text
Build the first ML modeling pipeline.

Goal:
Predict whether a Pump.fun token graduates.

Requirements:
- Load token_features and outcomes.
- Prevent data leakage.
- Train logistic regression baseline.
- Train XGBoost or LightGBM if installed.
- Split data chronologically, not randomly.
- Evaluate:
  - precision at top 1%
  - precision at top 5%
  - ROC-AUC
  - PR-AUC
  - calibration error
  - expectancy by score bucket
- Save model artifact.
- Save feature list.
- Save model version.
- Provide prediction function:
  predict_token(features) -> JSON with probability, confidence, top reasons, warnings.
- Add notebook or script for training.
```

---

## Related Notes

- [[Model_Strategy]] — Full modeling spec this prompt implements
- [[Signal_Library]] — Features used in training
- [[Wallet_Graph_AI]] — Graph features for the model
- [[LLM_Narrative_Engine]] — Narrative features for the model
- [[Database_Schema]] — token_features and outcomes tables
- [[Claude_Master_Prompt]] — Master build context
