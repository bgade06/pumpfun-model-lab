# Database Schema

## Tables

### tokens

```sql
CREATE TABLE tokens (
    mint TEXT PRIMARY KEY,
    name TEXT,
    symbol TEXT,
    creator_wallet TEXT,
    metadata_uri TEXT,
    created_at TIMESTAMP,
    first_seen_at TIMESTAMP,
    bonding_curve_address TEXT,
    initial_market_cap_sol NUMERIC,
    current_status TEXT,
    migrated BOOLEAN DEFAULT FALSE,
    migrated_at TIMESTAMP,
    amm_pool TEXT
);
```

### token_events

```sql
CREATE TABLE token_events (
    id BIGSERIAL PRIMARY KEY,
    mint TEXT,
    event_type TEXT,
    wallet TEXT,
    side TEXT,
    token_amount NUMERIC,
    sol_amount NUMERIC,
    market_cap_sol NUMERIC,
    tx_signature TEXT,
    source TEXT,
    event_timestamp TIMESTAMP,
    received_at TIMESTAMP,
    raw_payload JSONB
);
```

### wallets

```sql
CREATE TABLE wallets (
    wallet TEXT PRIMARY KEY,
    first_seen_at TIMESTAMP,
    wallet_type TEXT,
    total_tokens_traded INTEGER DEFAULT 0,
    estimated_pnl_sol NUMERIC DEFAULT 0,
    win_rate NUMERIC,
    graduation_hit_rate NUMERIC,
    smart_wallet_score NUMERIC,
    rug_risk_score NUMERIC,
    notes TEXT
);
```

### wallet_token_positions

```sql
CREATE TABLE wallet_token_positions (
    id BIGSERIAL PRIMARY KEY,
    wallet TEXT,
    mint TEXT,
    first_buy_at TIMESTAMP,
    first_sell_at TIMESTAMP,
    total_bought_sol NUMERIC,
    total_sold_sol NUMERIC,
    token_balance NUMERIC,
    realized_pnl_sol NUMERIC,
    estimated_unrealized_pnl_sol NUMERIC
);
```

### token_features

```sql
CREATE TABLE token_features (
    id BIGSERIAL PRIMARY KEY,
    mint TEXT,
    feature_window_seconds INTEGER,
    computed_at TIMESTAMP,
    features JSONB,
    model_version TEXT,
    graduation_probability NUMERIC,
    rug_probability NUMERIC,
    expected_return_score NUMERIC,
    final_alpha_score NUMERIC
);
```

### trade_decisions

```sql
CREATE TABLE trade_decisions (
    id BIGSERIAL PRIMARY KEY,
    mint TEXT,
    decision_time TIMESTAMP,
    decision TEXT,
    mode TEXT,
    model_version TEXT,
    alpha_score NUMERIC,
    rug_score NUMERIC,
    position_size_sol NUMERIC,
    entry_price NUMERIC,
    stop_loss_price NUMERIC,
    take_profit_plan JSONB,
    explanation TEXT,
    executed BOOLEAN,
    tx_signature TEXT
);
```

### outcomes

```sql
CREATE TABLE outcomes (
    mint TEXT PRIMARY KEY,
    graduated BOOLEAN,
    graduated_at TIMESTAMP,
    peak_market_cap_sol NUMERIC,
    peak_time TIMESTAMP,
    rugged BOOLEAN,
    dev_sold_early BOOLEAN,
    max_drawdown NUMERIC,
    return_2x BOOLEAN,
    return_5x BOOLEAN,
    return_10x BOOLEAN,
    label_finalized_at TIMESTAMP
);
```

## Indexes

```sql
CREATE INDEX idx_token_events_mint_time ON token_events (mint, event_timestamp);
CREATE INDEX idx_token_events_wallet_time ON token_events (wallet, event_timestamp);
CREATE INDEX idx_tokens_creator ON tokens (creator_wallet);
CREATE INDEX idx_features_score ON token_features (final_alpha_score);
CREATE INDEX idx_decisions_time ON trade_decisions (decision_time);
```

## Design Notes

- Store raw payloads for future reprocessing.
- Do not overwrite old feature rows; model versions matter.
- Always separate raw events from derived features.
- Use outcome labels to train and evaluate models.

---

## Related Notes

- [[Architecture_Overview]] — How these tables fit the full system
- [[Data_Flow]] — What events populate these tables
- [[API_Options]] — Data sources that feed ingestion
- [[Prompt_01_Data_Ingestion]] — Build prompt for ingestion layer
- [[Prompt_02_Wallet_Intelligence]] — Wallet table usage
- [[Prompt_03_Feature_Engine]] — Feature table population
- [[Prompt_04_Modeling]] — How outcome labels train models
- [[Model_Strategy]] — Model output stored in token_features
