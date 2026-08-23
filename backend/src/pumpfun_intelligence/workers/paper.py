"""Restart-safe worker for forward candidate decisions and paper exits."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4, uuid5

from sqlalchemy import exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert

from pumpfun_intelligence.config import Settings
from pumpfun_intelligence.db.models import (
    ModelArtifact,
    PaperCandidate,
    PaperDecision,
    PaperEquitySnapshot,
    PaperPosition,
    PaperRun,
    PaperRunEvent,
    StrategyVersion,
    TokenEvent,
    TrainingDataset,
)
from pumpfun_intelligence.db.session import Database
from pumpfun_intelligence.events import EventType
from pumpfun_intelligence.experiments.fingerprint import canonicalize, fingerprint_json
from pumpfun_intelligence.paper.contracts import PaperStrategySpec
from pumpfun_intelligence.paper.deployment import (
    PAPER_DECISION_SCHEMA_VERSION,
    GateResult,
    evaluate_entry_gates,
    rejection_codes,
)
from pumpfun_intelligence.paper.deployment_service import PaperDeploymentService
from pumpfun_intelligence.paper.execution import (
    ExecutionCosts,
    ExitPolicy,
    TakeProfitLevel,
)
from pumpfun_intelligence.paper.ledger_service import (
    InsufficientPaperCashError,
    PaperLedgerService,
)
from pumpfun_intelligence.paper.runtime_evidence import (
    current_data_health,
    current_portfolio_risk,
    first_execution_quote,
    quote_from_event,
    reconstruct_forward_features,
)
from pumpfun_intelligence.training.logistic import LogisticModel

logger = logging.getLogger(__name__)
ENTRY_ORDER_NAMESPACE = UUID("a5b04f6d-eaa7-4e7d-bf16-0cc8dc32dff9")


@dataclass(frozen=True, slots=True)
class PaperRunLease:
    """Fenced ownership capability for one paper-run processing pass."""

    run_id: UUID
    worker_id: str
    generation: int


class PaperRunLeaseLostError(RuntimeError):
    pass


class PaperWorker:
    """Process one leased run at a time under database fencing invariants."""

    def __init__(
        self,
        database: Database,
        settings: Settings,
        *,
        worker_id: str | None = None,
    ) -> None:
        self.database = database
        self.settings = settings
        self.worker_id = worker_id or f"paper:{uuid4().hex}"

    async def run_forever(self) -> None:
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("paper worker iteration failed")
            await asyncio.sleep(self.settings.paper_worker_poll_seconds)

    async def run_once(self) -> bool:
        lease = await self._claim_next()
        if lease is None:
            return False
        try:
            return await self._process_run(lease)
        finally:
            await self._release(lease)

    async def _claim_next(self) -> PaperRunLease | None:
        now = datetime.now(timezone.utc)
        async with self.database.sessions() as session:
            run = await session.scalar(
                select(PaperRun)
                .where(
                    PaperRun.status.in_(("active", "paused", "stopping")),
                    or_(
                        PaperRun.worker_id.is_(None),
                        PaperRun.lease_expires_at <= now,
                    ),
                )
                .order_by(
                    PaperRun.last_processed_at.asc().nullsfirst(),
                    PaperRun.created_at,
                    PaperRun.id,
                )
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if run is None:
                return None
            run.worker_id = self.worker_id
            run.heartbeat_at = now
            run.lease_expires_at = now + timedelta(seconds=self.settings.paper_worker_lease_seconds)
            run.lease_generation += 1
            await session.commit()
            return PaperRunLease(run.id, self.worker_id, run.lease_generation)

    async def _renew(self, session, lease: PaperRunLease) -> PaperRun:
        now = datetime.now(timezone.utc)
        run = await session.scalar(
            select(PaperRun)
            .where(
                PaperRun.id == lease.run_id,
                PaperRun.worker_id == lease.worker_id,
                PaperRun.lease_generation == lease.generation,
                PaperRun.lease_expires_at > now,
            )
            .with_for_update()
        )
        if run is None:
            raise PaperRunLeaseLostError(str(lease.run_id))
        run.heartbeat_at = now
        run.lease_expires_at = now + timedelta(seconds=self.settings.paper_worker_lease_seconds)
        await session.commit()
        return run

    async def _release(self, lease: PaperRunLease) -> None:
        async with self.database.sessions() as session:
            run = await session.scalar(
                select(PaperRun)
                .where(
                    PaperRun.id == lease.run_id,
                    PaperRun.worker_id == lease.worker_id,
                    PaperRun.lease_generation == lease.generation,
                )
                .with_for_update()
            )
            if run is None:
                return
            run.worker_id = None
            run.heartbeat_at = None
            run.lease_expires_at = None
            run.last_processed_at = datetime.now(timezone.utc)
            await session.commit()

    async def _process_run(self, lease: PaperRunLease) -> bool:
        paper_run_id = lease.run_id
        changed = False
        async with self.database.sessions() as session:
            await self._renew(session, lease)
            changed = await self._discover_candidates(session, lease) or changed
        async with self.database.sessions() as session:
            await self._renew(session, lease)
            changed = await self._evaluate_candidates(session, lease) or changed
        async with self.database.sessions() as session:
            await self._renew(session, lease)
            changed = await self._process_exits(session, paper_run_id) or changed
        async with self.database.sessions() as session:
            await self._renew(session, lease)
            changed = await self._record_snapshot(session, paper_run_id, force=changed) or changed
        async with self.database.sessions() as session:
            await self._renew(session, lease)
            service = PaperDeploymentService(session, workspace_id=None)
            run = await service.get(paper_run_id)
            if run.status == "stopping":
                before = run.status
                run = await service.finalize_stopping(paper_run_id)
                changed = run.status != before or changed
        return changed

    async def _discover_candidates(self, session, lease: PaperRunLease) -> bool:
        paper_run_id = lease.run_id
        run = await session.scalar(
            select(PaperRun)
            .where(
                PaperRun.id == paper_run_id,
                PaperRun.worker_id == lease.worker_id,
                PaperRun.lease_generation == lease.generation,
            )
            .with_for_update()
        )
        if run is None or run.status == "stopped" or run.activated_at is None:
            return False
        dataset = await session.scalar(
            select(TrainingDataset)
            .join(ModelArtifact, ModelArtifact.training_dataset_id == TrainingDataset.id)
            .where(ModelArtifact.id == run.model_artifact_id)
        )
        if dataset is None:
            raise RuntimeError("paper run artifact has no finalized training dataset")
        already_assigned = exists().where(
            PaperCandidate.paper_run_id == paper_run_id,
            PaperCandidate.mint == TokenEvent.mint,
        )
        filters = [
            TokenEvent.id > (run.activation_event_id_cutoff or 0),
            TokenEvent.received_at > run.activated_at,
            TokenEvent.event_type == EventType.NEW_TOKEN.value,
            TokenEvent.mint.is_not(None),
            ~already_assigned,
        ]
        if run.status == "stopping":
            filters.append(TokenEvent.received_at < run.updated_at)
        launches = list(
            (
                await session.scalars(
                    select(TokenEvent)
                    .where(*filters)
                    .order_by(TokenEvent.id)
                    .limit(self.settings.paper_worker_batch_size)
                )
            ).all()
        )
        for launch in launches:
            await session.execute(
                insert(PaperCandidate)
                .values(
                    id=uuid5(run.id, f"candidate:{launch.mint}"),
                    paper_run_id=run.id,
                    launch_event_id=launch.id,
                    mint=launch.mint,
                    launch_observed_at=launch.received_at,
                    observation_due_at=launch.received_at
                    + timedelta(seconds=dataset.observation_horizon_seconds),
                )
                .on_conflict_do_nothing()
            )
        if launches:
            await session.commit()
        return bool(launches)

    async def _evaluate_candidates(self, session, lease: PaperRunLease) -> bool:
        paper_run_id = lease.run_id
        now = datetime.now(timezone.utc)
        candidates = list(
            (
                await session.scalars(
                    select(PaperCandidate)
                    .where(
                        PaperCandidate.paper_run_id == paper_run_id,
                        PaperCandidate.observation_due_at <= now,
                        ~exists().where(PaperDecision.paper_candidate_id == PaperCandidate.id),
                    )
                    .order_by(PaperCandidate.observation_due_at, PaperCandidate.id)
                    .with_for_update(skip_locked=True)
                    .limit(self.settings.paper_worker_batch_size)
                )
            ).all()
        )
        changed = False
        for candidate in candidates:
            changed = (
                await self._evaluate_candidate(
                    session,
                    candidate,
                    lease=lease,
                    now=now,
                )
                or changed
            )
        return changed

    async def _evaluate_candidate(
        self,
        session,
        candidate: PaperCandidate,
        *,
        lease: PaperRunLease,
        now: datetime,
    ) -> bool:
        run = await session.scalar(
            select(PaperRun)
            .where(
                PaperRun.id == candidate.paper_run_id,
                PaperRun.worker_id == lease.worker_id,
                PaperRun.lease_generation == lease.generation,
            )
            .with_for_update()
        )
        if run is None:
            raise PaperRunLeaseLostError(str(candidate.paper_run_id))
        artifact = await session.get(ModelArtifact, run.model_artifact_id)
        version = await session.get(StrategyVersion, run.strategy_version_id)
        launch = await session.get(TokenEvent, candidate.launch_event_id)
        if artifact is None or version is None or launch is None:
            raise RuntimeError("paper candidate identity is incomplete")
        strategy = PaperStrategySpec.model_validate(version.normalized_spec)
        evidence = await reconstruct_forward_features(
            session,
            launch=launch,
            observation_at=candidate.observation_due_at,
            selected_feature_keys=list(artifact.selected_feature_keys),
        )
        model = LogisticModel.from_payload(artifact.model_payload)
        raw_score = model.predict_score(evidence.model_inputs)
        score = Decimal(str(raw_score))

        eligible_quote_at = candidate.observation_due_at + timedelta(
            seconds=strategy.execution.latency_seconds
        )
        quote = await first_execution_quote(
            session,
            mint=candidate.mint,
            eligible_at=eligible_quote_at,
            observed_by=now,
        )
        quote_deadline = eligible_quote_at + timedelta(
            seconds=self.settings.paper_quote_wait_seconds
        )
        if quote is None and now < quote_deadline:
            return False

        health = await current_data_health(
            session,
            launch_observed_at=candidate.launch_observed_at,
            now=now,
            max_staleness=timedelta(seconds=self.settings.paper_data_health_max_staleness_seconds),
        )
        risk = await current_portfolio_risk(
            session,
            paper_run_id=run.id,
            mint=candidate.mint,
            now=now,
        )
        lifecycle_status = await self._status_at_launch(
            session,
            paper_run_id=run.id,
            observed_at=candidate.launch_observed_at,
        )
        gates = [
            GateResult(
                gate="run_lifecycle",
                passed=lifecycle_status == "active",
                code="run_not_active_at_launch",
                observed=lifecycle_status,
                required="active",
            ),
            *evaluate_entry_gates(
                strategy=strategy,
                feature_values=evidence.feature_values,
                score=score,
                risk=risk,
                data_health=health,
            ),
            GateResult(
                gate="execution_quote",
                passed=quote is not None,
                code="execution_quote_unavailable",
                observed=None if quote is None else quote.observed_at.isoformat(),
                required={"available_by": quote_deadline.isoformat()},
            ),
        ]
        reasons = rejection_codes(tuple(gates))
        position_id = None
        if not reasons and quote is not None:
            try:
                write = await PaperLedgerService(session).execute_entry(
                    paper_run_id=run.id,
                    client_order_id=uuid5(ENTRY_ORDER_NAMESPACE, str(candidate.id)),
                    quote=quote,
                    notional_sol=strategy.sizing.notional_sol,
                    costs=_execution_costs(strategy),
                    occurred_at=quote.observed_at,
                    max_quote_age=timedelta(0),
                    commit=False,
                )
                position_id = write.position.id
            except InsufficientPaperCashError:
                gates.append(
                    GateResult(
                        gate="execution_cash",
                        passed=False,
                        code="insufficient_cash_at_execution",
                        observed=str(risk.cash_balance_sol),
                        required="entry all-in cost",
                    )
                )
                reasons = rejection_codes(tuple(gates))

        quote_payload = (
            {
                "mint": quote.mint,
                "reference_price_sol": str(quote.reference_price_sol),
                "observed_at": quote.observed_at.isoformat(),
                "source_event_id": quote.source_event_id,
                "eligible_at": eligible_quote_at.isoformat(),
            }
            if quote is not None
            else None
        )
        identity = {
            "decision_schema_version": PAPER_DECISION_SCHEMA_VERSION,
            "paper_run_id": run.id,
            "paper_candidate_id": candidate.id,
            "strategy_fingerprint": version.version_fingerprint,
            "artifact_fingerprint": artifact.artifact_fingerprint,
            "feature_event_ids": evidence.source_event_ids,
            "feature_values": evidence.feature_values,
            "model_inputs": evidence.model_inputs,
            "score_hex": raw_score.hex(),
            "score_threshold": strategy.prediction.score_threshold,
            "gate_results": [gate.as_payload() for gate in gates],
            "execution_quote": quote_payload,
            "decision": "entered" if position_id else "rejected",
            "rejection_reasons": reasons,
            "paper_position_id": position_id,
        }
        session.add(
            PaperDecision(
                id=uuid5(candidate.id, "decision:v1"),
                paper_run_id=run.id,
                paper_candidate_id=candidate.id,
                strategy_version_id=version.id,
                model_artifact_id=artifact.id,
                paper_position_id=position_id,
                quote_event_id=quote.source_event_id if quote else None,
                decision_schema_version=PAPER_DECISION_SCHEMA_VERSION,
                artifact_fingerprint=artifact.artifact_fingerprint,
                strategy_fingerprint=version.version_fingerprint,
                feature_catalog_version=artifact.feature_catalog_version,
                feature_schema_version=artifact.feature_schema_version,
                feature_event_id_cutoff=evidence.source_event_id_cutoff,
                feature_event_ids=evidence.source_event_ids,
                feature_values=canonicalize(evidence.feature_values),
                model_inputs=canonicalize(evidence.model_inputs),
                missing_feature_keys=evidence.missing_feature_keys,
                data_completeness=evidence.data_completeness,
                score=score,
                score_hex=raw_score.hex(),
                score_threshold=strategy.prediction.score_threshold,
                gate_results=canonicalize([gate.as_payload() for gate in gates]),
                data_health=canonicalize(health.evidence),
                execution_quote=quote_payload,
                decision="entered" if position_id else "rejected",
                rejection_reasons=reasons,
                decision_hash=fingerprint_json(identity),
                decided_at=now,
            )
        )
        await session.commit()
        return True

    async def _process_exits(self, session, paper_run_id: UUID) -> bool:
        run = await session.get(PaperRun, paper_run_id)
        if run is None:
            return False
        version = await session.get(StrategyVersion, run.strategy_version_id)
        if version is None:
            return False
        strategy = PaperStrategySpec.model_validate(version.normalized_spec)
        positions = list(
            (
                await session.scalars(
                    select(PaperPosition)
                    .where(
                        PaperPosition.paper_run_id == paper_run_id,
                        PaperPosition.status == "open",
                    )
                    .order_by(PaperPosition.opened_at, PaperPosition.id)
                )
            ).all()
        )
        changed = False
        for position in positions:
            events = list(
                (
                    await session.scalars(
                        select(TokenEvent)
                        .where(
                            TokenEvent.mint == position.mint,
                            TokenEvent.id > (position.last_source_event_id or 0),
                            TokenEvent.market_cap_sol.is_not(None),
                            TokenEvent.market_cap_sol > 0,
                        )
                        .order_by(TokenEvent.id)
                        .limit(self.settings.paper_worker_batch_size)
                    )
                ).all()
            )
            for event in events:
                quote = quote_from_event(event)
                result = await PaperLedgerService(session).process_quote(
                    paper_run_id=paper_run_id,
                    paper_position_id=position.id,
                    quote=quote,
                    policy=_exit_policy(strategy),
                    costs=_execution_costs(strategy),
                    occurred_at=quote.observed_at,
                    max_quote_age=timedelta(0),
                )
                position = result.position
                changed = True
                if position.status == "closed":
                    break
        return changed

    async def _record_snapshot(self, session, paper_run_id: UUID, *, force: bool) -> bool:
        existing = await session.scalar(
            select(PaperEquitySnapshot.id)
            .where(PaperEquitySnapshot.paper_run_id == paper_run_id)
            .limit(1)
        )
        if existing is not None and not force:
            return False
        positions = list(
            (
                await session.scalars(
                    select(PaperPosition).where(
                        PaperPosition.paper_run_id == paper_run_id,
                        PaperPosition.status == "open",
                    )
                )
            ).all()
        )
        marks = {}
        cutoffs = []
        for position in positions:
            event = await session.scalar(
                select(TokenEvent)
                .where(
                    TokenEvent.mint == position.mint,
                    TokenEvent.market_cap_sol.is_not(None),
                    TokenEvent.market_cap_sol > 0,
                )
                .order_by(TokenEvent.id.desc())
                .limit(1)
            )
            if event is None:
                return False
            quote = quote_from_event(event)
            marks[position.id] = quote.reference_price_sol
            cutoffs.append(event.id)
        if not cutoffs:
            cutoff = await session.scalar(select(func.coalesce(func.max(TokenEvent.id), 0)))
            cutoffs.append(int(cutoff or 0))
        await PaperLedgerService(session).record_snapshot(
            paper_run_id=paper_run_id,
            mark_prices_sol=marks,
            source_event_id_cutoff=max(cutoffs),
            observed_at=datetime.now(timezone.utc),
        )
        return True

    @staticmethod
    async def _status_at_launch(
        session,
        *,
        paper_run_id: UUID,
        observed_at: datetime,
    ) -> str:
        event = await session.scalar(
            select(PaperRunEvent)
            .where(
                PaperRunEvent.paper_run_id == paper_run_id,
                PaperRunEvent.event_type.in_(
                    ("activated", "paused", "resumed", "stop_requested", "stopped")
                ),
                PaperRunEvent.created_at <= observed_at,
            )
            .order_by(PaperRunEvent.created_at.desc(), PaperRunEvent.id.desc())
            .limit(1)
        )
        return event.to_status if event is not None else "draft"


def _execution_costs(strategy: PaperStrategySpec) -> ExecutionCosts:
    rules = strategy.execution
    return ExecutionCosts(
        slippage_bps=rules.slippage_bps,
        variable_fee_bps=rules.fee_bps,
        fixed_fee_sol=rules.priority_fee_sol,
    )


def _exit_policy(strategy: PaperStrategySpec) -> ExitPolicy:
    rules = strategy.exit
    return ExitPolicy(
        stop_loss_drawdown_fraction=rules.hard_loss_fraction,
        take_profit_levels=tuple(
            TakeProfitLevel(
                multiple=level.price_multiple,
                fraction_of_initial_quantity=level.fraction_of_initial_quantity,
            )
            for level in rules.take_profit_levels
        ),
        trailing_stop_drawdown_fraction=rules.trailing_drawdown_fraction,
        max_hold=timedelta(seconds=rules.max_hold_seconds),
    )
