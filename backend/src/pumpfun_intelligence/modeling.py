import asyncio
import logging
import math
import random
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.db.models import ModelEvaluation, Outcome, PaperTrade, TokenFeature
from pumpfun_intelligence.db.session import Database

logger = logging.getLogger(__name__)

MODEL_VERSION = "logistic_baseline_v0"
RETURN_MODEL_VERSION = "paper_return_logistic_v0"

# Numeric and boolean feature columns pulled out of the TokenFeature JSON blob.
# Missing values (e.g. trade signals before ingestion is on) default to 0.
NUMERIC_FEATURE_KEYS = (
    "creator_prior_launches",
    "creator_prior_graduates",
    "initial_market_cap_sol",
    "data_completeness",
    "trade_count",
    "buy_count",
    "sell_count",
    "net_sol_flow",
    "sol_volume",
    "unique_wallets",
    "estimated_holders",
    "top_holder_share",
    "latest_market_cap_sol",
    "market_cap_growth",
    "latest_bonding_curve_progress",
)
BOOL_FEATURE_KEYS = (
    "metadata_present",
    "name_present",
    "symbol_present",
    "creator_sold",
)
FEATURE_NAMES = NUMERIC_FEATURE_KEYS + BOOL_FEATURE_KEYS


def dataset_readiness(
    total_tokens: int,
    positive_labels: int,
    negative_labels: int,
    feature_rows: int,
    feature_schema_complete: bool = False,
) -> dict[str, Any]:
    labeled_tokens = positive_labels + negative_labels
    requirements = {
        "labeled_tokens": 1000,
        "positive_labels": 50,
        "negative_labels": 200,
        "feature_rows": 1000,
    }
    observed = {
        "total_tokens": total_tokens,
        "labeled_tokens": labeled_tokens,
        "positive_labels": positive_labels,
        "negative_labels": negative_labels,
        "feature_rows": feature_rows,
    }
    blockers = [
        name
        for name, minimum in requirements.items()
        if observed.get(name, 0) < minimum
    ]
    if not feature_schema_complete:
        blockers.append("feature_schema")
    return {
        **observed,
        "requirements": requirements,
        "label_coverage": labeled_tokens / total_tokens if total_tokens else 0,
        "observed_positive_rate": positive_labels / labeled_tokens if labeled_tokens else None,
        "ready_for_training": not blockers,
        "blockers": blockers,
        "feature_schema_complete": feature_schema_complete,
        "split_strategy": "chronological",
        "target": "graduated",
    }


def extract_features(features: dict[str, Any]) -> list[float]:
    """Flatten a TokenFeature JSON blob into a fixed numeric vector."""
    vector = [_as_float(features.get(key)) for key in NUMERIC_FEATURE_KEYS]
    vector += [1.0 if features.get(key) else 0.0 for key in BOOL_FEATURE_KEYS]
    return vector


def _as_float(value: Any) -> float:
    if value is None or isinstance(value, bool):
        return 1.0 if value else 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


@dataclass(frozen=True)
class TrainingRow:
    mint: str
    features: list[float]
    label: int
    computed_at: datetime


def _sigmoid(z: float) -> float:
    if z >= 30:
        return 1.0
    if z <= -30:
        return 0.0
    return 1.0 / (1.0 + math.exp(-z))


@dataclass(frozen=True)
class LogisticModel:
    weights: list[float]
    bias: float
    mean: list[float]
    std: list[float]

    def predict_proba(self, features: list[float]) -> float:
        z = self.bias
        for value, w, mu, sigma in zip(features, self.weights, self.mean, self.std):
            z += w * ((value - mu) / sigma)
        return _sigmoid(z)


def train_logistic(
    rows: list[TrainingRow],
    *,
    epochs: int = 400,
    learning_rate: float = 0.3,
    l2: float = 0.001,
) -> LogisticModel:
    """Tiny pure-Python logistic regression with standardized inputs and class
    balancing (positives are rare), so the baseline learns signal rather than the
    prior. Heavier models (XGBoost/LightGBM) come once there is enough labeled
    data with real trade features."""
    n_features = len(rows[0].features)
    columns = list(zip(*[row.features for row in rows]))
    mean = [sum(col) / len(col) for col in columns]
    std = [(_stddev(col, mu) or 1.0) for col, mu in zip(columns, mean)]

    standardized = [
        [(value - mu) / sigma for value, mu, sigma in zip(row.features, mean, std)]
        for row in rows
    ]
    labels = [row.label for row in rows]
    positives = sum(labels) or 1
    negatives = (len(labels) - sum(labels)) or 1
    pos_weight = len(labels) / (2 * positives)
    neg_weight = len(labels) / (2 * negatives)

    weights = [0.0] * n_features
    bias = 0.0
    for _ in range(epochs):
        grad_w = [0.0] * n_features
        grad_b = 0.0
        for x, y in zip(standardized, labels):
            z = bias + sum(w * xi for w, xi in zip(weights, x))
            error = _sigmoid(z) - y
            sample_weight = pos_weight if y == 1 else neg_weight
            error *= sample_weight
            for i in range(n_features):
                grad_w[i] += error * x[i]
            grad_b += error
        scale = learning_rate / len(rows)
        weights = [
            w - scale * (gw + l2 * w) for w, gw in zip(weights, grad_w)
        ]
        bias -= scale * grad_b

    return LogisticModel(weights=weights, bias=bias, mean=mean, std=std)


def train_graduation_model(rows: list[TrainingRow]) -> Optional[LogisticModel]:
    """Fit the production graduation scorer on all currently usable rows."""
    if not rows:
        return None
    labels = [row.label for row in rows]
    if not any(labels) or all(labels):
        return None
    return train_logistic(rows)


def train_expected_return_model(rows: list[TrainingRow]) -> Optional[LogisticModel]:
    """Fit a scorer for profitable paper-trade outcomes."""
    return train_graduation_model(rows)


def _stddev(values: list[float], mean: float) -> float:
    if len(values) < 2:
        return 0.0
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))


def roc_auc(labels: list[int], scores: list[float]) -> Optional[float]:
    """Rank-based AUC (probability a random positive outranks a random negative)."""
    pos = [s for y, s in zip(labels, scores) if y == 1]
    neg = [s for y, s in zip(labels, scores) if y == 0]
    if not pos or not neg:
        return None
    wins = 0.0
    for p in pos:
        for n in neg:
            wins += 1.0 if p > n else 0.5 if p == n else 0.0
    return round(wins / (len(pos) * len(neg)), 6)


def lift_by_bucket(
    labels: list[int], scores: list[float], buckets: int = 5
) -> list[dict[str, Any]]:
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    base_rate = sum(labels) / len(labels) if labels else 0
    result = []
    size = max(1, len(order) // buckets)
    for b in range(buckets):
        chunk = order[b * size : (b + 1) * size] if b < buckets - 1 else order[b * size :]
        if not chunk:
            continue
        chunk_rate = sum(labels[i] for i in chunk) / len(chunk)
        result.append(
            {
                "bucket": b + 1,
                "count": len(chunk),
                "graduation_rate": round(chunk_rate, 6),
                "lift_vs_base": round(chunk_rate / base_rate, 4) if base_rate else None,
            }
        )
    return result


def train_and_evaluate_graduation_model(
    rows: list[TrainingRow], test_fraction: float = 0.3
) -> dict[str, Any]:
    """Chronological split, train the baseline, and report ranking/lift metrics
    against the naive base-rate baseline."""
    ordered = sorted(rows, key=lambda r: r.computed_at)
    n = len(ordered)
    split = int(n * (1 - test_fraction))
    train, test = ordered[:split], ordered[split:]

    summary: dict[str, Any] = {
        "samples": n,
        "train_size": len(train),
        "test_size": len(test),
        "feature_names": list(FEATURE_NAMES),
    }
    if not train or not test or sum(r.label for r in train) == 0:
        summary["status"] = "insufficient_signal"
        summary["note"] = "need positives in the chronological train split to fit a model"
        return summary

    model = train_graduation_model(train)
    if model is None:
        summary["status"] = "insufficient_signal"
        summary["note"] = "need both positive and negative labels in the train split"
        return summary
    test_scores = [model.predict_proba(r.features) for r in test]
    test_labels = [r.label for r in test]
    base_rate = sum(test_labels) / len(test_labels)
    buckets = lift_by_bucket(test_labels, test_scores)
    top_lift = buckets[0]["lift_vs_base"] if buckets else None

    importances = sorted(
        ({"feature": name, "weight": round(w, 4)} for name, w in zip(FEATURE_NAMES, model.weights)),
        key=lambda item: abs(item["weight"]),
        reverse=True,
    )

    summary.update(
        {
            "status": "trained",
            "model": "logistic_baseline_v0",
            "test_base_rate": round(base_rate, 6),
            "test_auc": roc_auc(test_labels, test_scores),
            "top_bucket_lift_vs_base": top_lift,
            "lift_buckets": buckets,
            "top_features": importances[:8],
        }
    )
    return summary


async def build_training_rows(
    session: AsyncSession, feature_window_seconds: Optional[int] = None
) -> list[TrainingRow]:
    """Assemble one labeled training row per token by joining its features to its
    graduation outcome. Uses the widest available feature window per token (most
    observation) unless a specific window is requested."""
    label_rows = (
        await session.execute(select(Outcome.mint, Outcome.graduated, Outcome.graduated_at))
    ).all()
    labels = {mint: graduated for mint, graduated, _ in label_rows}
    if not labels:
        return []

    # Decide which mints to train on BEFORE touching the (large) feature table:
    # keep positives (sampled once abundant), sample negatives. Pure-Python
    # logistic, so a bounded, roughly balanced set keeps training fast and
    # CPU-cheap on a small host. Hard caps also keep the mint list far below
    # asyncpg's 32767-parameter limit (an uncapped list crashed the paper loop
    # at ~363k labels on 2026-07-03).
    rng = random.Random(42)
    positive_mints = [m for m, grad in labels.items() if grad]
    negative_mints = [m for m, grad in labels.items() if not grad]
    max_positives = 6000
    if len(positive_mints) > max_positives:
        positive_mints = rng.sample(positive_mints, max_positives)
    max_negatives = max(2000, min(len(positive_mints) * 8, 24000))
    if len(negative_mints) > max_negatives:
        negative_mints = rng.sample(negative_mints, max_negatives)
    keep = set(positive_mints) | set(negative_mints)
    if not keep:
        return []

    # One row per kept mint — its widest PRE-graduation feature window — chosen in
    # SQL (DISTINCT ON) so we never load the whole feature table into the loop.
    # The leakage guard (computed_at < graduated_at) is pushed into the WHERE.
    # The mint list is chunked: asyncpg hard-fails past 32767 bind parameters.
    keep_list = sorted(keep)
    chunk_size = 10_000
    rows: list[TrainingRow] = []
    for start in range(0, len(keep_list), chunk_size):
        stmt = (
            select(TokenFeature.mint, TokenFeature.features, TokenFeature.computed_at)
            .join(Outcome, Outcome.mint == TokenFeature.mint)
            .where(
                TokenFeature.mint.in_(keep_list[start : start + chunk_size]),
                or_(
                    Outcome.graduated.is_(False),
                    Outcome.graduated_at.is_(None),
                    TokenFeature.computed_at < Outcome.graduated_at,
                ),
            )
            .order_by(TokenFeature.mint, TokenFeature.feature_window_seconds.desc())
            .distinct(TokenFeature.mint)
        )
        if feature_window_seconds is not None:
            stmt = stmt.where(
                TokenFeature.feature_window_seconds == feature_window_seconds
            )
        rows.extend(
            TrainingRow(
                mint=mint,
                features=extract_features(features),
                label=1 if labels[mint] else 0,
                computed_at=computed_at,
            )
            for mint, features, computed_at in (await session.execute(stmt)).all()
        )
    return rows


async def build_expected_return_rows(session: AsyncSession) -> list[TrainingRow]:
    """Train rows from closed paper trades using the latest pre-entry features.

    Label is 1 when the simulated trade realized positive PnL. This is not a
    perfect market-wide return model yet because it reflects the historical entry
    policy, but it is a useful live guardrail against setups that looked like
    graduates but still lost money under our exit rules.
    """
    stmt = (
        select(
            PaperTrade.mint,
            PaperTrade.realized_pnl_sol,
            PaperTrade.opened_at,
            TokenFeature.features,
            TokenFeature.computed_at,
        )
        .join(TokenFeature, TokenFeature.mint == PaperTrade.mint)
        .where(
            PaperTrade.status != "open",
            PaperTrade.realized_pnl_sol.is_not(None),
            TokenFeature.computed_at <= PaperTrade.opened_at,
        )
        .order_by(
            PaperTrade.mint,
            TokenFeature.feature_window_seconds.desc(),
            TokenFeature.computed_at.desc(),
        )
        .distinct(PaperTrade.mint)
    )
    return [
        TrainingRow(
            mint=mint,
            features=extract_features(features),
            label=1 if realized_pnl_sol and realized_pnl_sol > 0 else 0,
            computed_at=opened_at,
        )
        for mint, realized_pnl_sol, opened_at, features, _computed_at in (
            await session.execute(stmt)
        ).all()
    ]


def _to_decimal(value: Any) -> Optional[Decimal]:
    return Decimal(str(value)) if value is not None else None


async def record_model_evaluation(session: AsyncSession) -> dict[str, Any]:
    """Train + evaluate on current data and persist a snapshot of the model's edge.

    Snapshots accumulate so we can watch AUC / lift / positive-count develop over
    days of collection and know when the model crosses from noise into real signal.
    """
    rows = await build_training_rows(session)
    report = await asyncio.to_thread(train_and_evaluate_graduation_model, rows)
    positives = sum(row.label for row in rows)

    snapshot = ModelEvaluation(
        computed_at=datetime.now(timezone.utc),
        model_version=MODEL_VERSION,
        status=str(report.get("status", "unknown")),
        samples=int(report.get("samples", 0)),
        train_size=int(report.get("train_size", 0)),
        test_size=int(report.get("test_size", 0)),
        positive_labels=positives,
        test_base_rate=_to_decimal(report.get("test_base_rate")),
        test_auc=_to_decimal(report.get("test_auc")),
        top_bucket_lift=_to_decimal(report.get("top_bucket_lift_vs_base")),
        report=report,
    )
    session.add(snapshot)
    await session.commit()
    report["positive_labels"] = positives
    return report


async def run_model_eval_scheduler(
    database: Database, interval_seconds: float = 1800
) -> None:
    while True:
        try:
            async with database.sessions() as session:
                report = await record_model_evaluation(session)
                logger.info(
                    "model snapshot: status=%s positives=%s auc=%s lift=%s",
                    report.get("status"),
                    report.get("positive_labels"),
                    report.get("test_auc"),
                    report.get("top_bucket_lift_vs_base"),
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("model evaluation snapshot failed")
        await asyncio.sleep(interval_seconds)
