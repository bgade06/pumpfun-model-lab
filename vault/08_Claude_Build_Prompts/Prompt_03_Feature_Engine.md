# Claude Prompt 03 — Feature Engine

```text
Build the token feature extraction engine.

For each token, compute features at:
- 5 seconds
- 15 seconds
- 30 seconds
- 60 seconds
- 300 seconds

Features:
- unique holder count estimate
- buy count
- sell count
- buy/sell ratio
- SOL volume
- average buy size
- median buy size
- largest buy size
- top holder concentration if available
- bonding curve progress
- market cap
- creator prior launches
- creator prior graduates
- creator rug score
- number of smart wallets involved
- average smart wallet score
- suspicious wallet involvement
- wallet cluster concentration score

Store features in token_features table with feature_window_seconds.

Include:
- batch mode for historical backfill
- live mode for newly launched tokens
- tests
```

---

## Related Notes

- [[Signal_Library]] — The full list of features to compute
- [[Database_Schema]] — token_features table
- [[Model_Strategy]] — How features feed the model
- [[Architecture_Overview]] — Feature Engineering module
- [[Claude_Master_Prompt]] — Master build context
