# Wallet Graph AI

## Core Idea

The token is less important than the wallets behind it.

A new token can look random, but the wallets often reveal patterns:
- Repeat creators.
- Repeat early buyers.
- Rug clusters.
- Smart money clusters.
- Funding relationships.
- Coordinated wallet networks.

## Graph Nodes

- Wallet.
- Token.
- Transaction.
- Funding source.
- DEX pool.
- Creator identity cluster.

## Graph Edges

- Wallet created token.
- Wallet bought token.
- Wallet sold token.
- Wallet funded wallet.
- Wallet transferred token.
- Wallet co-bought with another wallet.
- Wallet sold after another wallet.

## Important Graph Features

### Creator Features
- Number of previous tokens created.
- Previous graduation rate.
- Median peak market cap.
- Dev sell timing.
- Rug history.
- Average holder growth.

### Buyer Features
- Historical ROI.
- Average entry timing.
- Average sell timing.
- Graduation hit rate.
- Rug exposure.
- Profit consistency.

### Cluster Features
- Shared funding source.
- Repeated co-trading.
- Similar transaction timing.
- Wallet age similarity.
- Common withdrawal/deposit paths.

## Smart Wallet Score

Possible scoring formula:

```text
smart_wallet_score =
    0.30 * historical_roi_score
  + 0.25 * graduation_hit_rate
  + 0.20 * early_entry_quality
  + 0.15 * consistency_score
  + 0.10 * low_rug_exposure
```

## Rug Wallet Score

```text
rug_wallet_score =
    0.35 * creator_rug_history
  + 0.25 * early_dump_frequency
  + 0.20 * suspicious_cluster_score
  + 0.10 * top_holder_concentration
  + 0.10 * repeated_failed_launches
```

## First Build

Do not start with complex graph neural networks.

Start with:
1. Wallet-level summary table.
2. Co-occurrence matrix.
3. Connected component clustering.
4. Manual labels.
5. Simple graph-derived features.

Later:
- Node2Vec.
- Graph embeddings.
- Temporal graph models.

---

## Related Notes

- [[Model_Strategy]] — How graph features feed the ML model
- [[Signal_Library]] — Creator and buyer signal categories
- [[Market_Thesis]] — Wallet intelligence as primary edge
- [[Database_Schema]] — wallets and wallet_token_positions tables
- [[Prompt_02_Wallet_Intelligence]] — Build prompt for this module
- [[Architecture_Overview]] — Wallet Intelligence module in full system
