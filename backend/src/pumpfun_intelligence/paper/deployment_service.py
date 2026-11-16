"""Transactional control plane for forward-only paper deployments."""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pumpfun_intelligence.auth.constants import DEFAULT_WORKSPACE_ID
from pumpfun_intelligence.db.models import (
    ModelArtifact,
    PaperAccount,
    PaperCandidate,
    PaperDecision,
    PaperPosition,
    PaperRun,
    PaperRunEvent,
    TokenEvent,
)
from pumpfun_intelligence.paper.api_schemas import PaperRunCreateRequest
from pumpfun_intelligence.paper.deployment import PaperRunTransitionError, require_transition
from pumpfun_intelligence.paper.ledger_service import (
    DraftPaperRunResult,
    PaperLedgerService,
)


class PaperDeploymentNotFoundError(LookupError):
    pass


class PaperDeploymentStateError(RuntimeError):
    pass


class PaperDeploymentService:
    """Own lifecycle transitions and their append-only audit records."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID | None = DEFAULT_WORKSPACE_ID,
    ) -> None:
        self.session = session
        self.workspace_id = workspace_id
        self.ledger = PaperLedgerService(session)

    async def create(
        self,
        request: PaperRunCreateRequest,
        *,
        actor: str,
    ) -> DraftPaperRunResult:
        result = await self.ledger.initialize_draft_run(
            client_request_id=request.client_request_id,
            name=request.name,
            strategy_version_id=request.strategy_version_id,
            initial_cash_sol=request.initial_cash_sol,
            workspace_id=self._required_workspace(),
        )
        existing_event = await self.session.scalar(
            select(PaperRunEvent.id).where(
                PaperRunEvent.paper_run_id == result.run.id,
                PaperRunEvent.event_type == "created",
            )
        )
        if existing_event is None:
            self._event(
                result.run,
                event_type="created",
                from_status=None,
                to_status="draft",
                actor=actor,
                message="Paper run draft created",
                details={"replayed_request": result.replayed},
            )
            await self.session.commit()
        return result

    async def activate(
        self,
        paper_run_id: UUID,
        *,
        actor: str,
        message: str | None = None,
    ) -> PaperRun:
        run = await self._locked_run(paper_run_id)
        if run.status != "draft":
            await self._reject(run, requested="active", actor=actor, message=message)
            raise PaperDeploymentStateError(f"cannot activate a {run.status} paper run")

        artifact = await self.session.scalar(
            select(ModelArtifact).where(
                ModelArtifact.id == run.model_artifact_id,
                ModelArtifact.finalized_at.is_not(None),
            )
        )
        if artifact is None:
            await self._reject(
                run,
                requested="active",
                actor=actor,
                message="The bound model artifact is not finalized",
            )
            raise PaperDeploymentStateError("paper activation requires a finalized artifact")

        # The share lock makes the event cutoff and activation time one atomic boundary.
        await self.session.execute(text("LOCK TABLE token_events IN SHARE MODE"))
        cutoff = await self.session.scalar(select(func.coalesce(func.max(TokenEvent.id), 0)))
        activated_at = await self.session.scalar(select(func.clock_timestamp()))
        if activated_at is None:
            activated_at = datetime.now(timezone.utc)
        run.status = "active"
        run.activation_event_id_cutoff = int(cutoff or 0)
        run.activated_at = activated_at
        run.updated_at = activated_at
        self._event(
            run,
            event_type="activated",
            from_status="draft",
            to_status="active",
            actor=actor,
            message=message or "Paper deployment activated",
            details={
                "activation_event_id_cutoff": run.activation_event_id_cutoff,
                "model_artifact_id": str(run.model_artifact_id),
                "strategy_version_id": str(run.strategy_version_id),
            },
        )
        await self.session.commit()
        await self.session.refresh(run)
        return run

    async def pause(
        self,
        paper_run_id: UUID,
        *,
        actor: str,
        message: str | None = None,
    ) -> PaperRun:
        return await self._transition(
            paper_run_id,
            target="paused",
            event_type="paused",
            actor=actor,
            message=message,
        )

    async def resume(
        self,
        paper_run_id: UUID,
        *,
        actor: str,
        message: str | None = None,
    ) -> PaperRun:
        return await self._transition(
            paper_run_id,
            target="active",
            event_type="resumed",
            actor=actor,
            message=message,
        )

    async def stop(
        self,
        paper_run_id: UUID,
        *,
        actor: str,
        message: str | None = None,
    ) -> PaperRun:
        # Stopping disables entries immediately; the worker keeps managing exits.
        return await self._transition(
            paper_run_id,
            target="stopping",
            event_type="stop_requested",
            actor=actor,
            message=message,
        )

    async def finalize_stopping(
        self,
        paper_run_id: UUID,
        *,
        actor: str = "worker:paper",
    ) -> PaperRun:
        run = await self._locked_run(paper_run_id)
        if run.status != "stopping":
            return run
        open_count = await self.session.scalar(
            select(func.count())
            .select_from(PaperPosition)
            .where(
                PaperPosition.paper_run_id == paper_run_id,
                PaperPosition.status == "open",
            )
        )
        if int(open_count or 0) > 0:
            return run
        undiscovered_count = await self.session.scalar(
            select(func.count())
            .select_from(TokenEvent)
            .where(
                TokenEvent.id > (run.activation_event_id_cutoff or 0),
                TokenEvent.received_at > run.activated_at,
                TokenEvent.received_at < run.updated_at,
                TokenEvent.event_type == "new_token",
                TokenEvent.mint.is_not(None),
                ~select(PaperCandidate.id)
                .where(
                    PaperCandidate.paper_run_id == paper_run_id,
                    PaperCandidate.mint == TokenEvent.mint,
                )
                .exists(),
            )
        )
        if int(undiscovered_count or 0) > 0:
            return run
        pending_count = await self.session.scalar(
            select(func.count())
            .select_from(PaperCandidate)
            .where(
                PaperCandidate.paper_run_id == paper_run_id,
                ~select(PaperDecision.id)
                .where(PaperDecision.paper_candidate_id == PaperCandidate.id)
                .exists(),
            )
        )
        if int(pending_count or 0) > 0:
            return run
        return await self._apply_transition(
            run,
            target="stopped",
            event_type="stopped",
            actor=actor,
            message="All paper positions are closed",
        )

    async def get(self, paper_run_id: UUID) -> PaperRun:
        filters = [PaperRun.id == paper_run_id]
        if self.workspace_id is not None:
            filters.append(PaperRun.workspace_id == self.workspace_id)
        run = await self.session.scalar(select(PaperRun).where(*filters))
        if run is None:
            raise PaperDeploymentNotFoundError(str(paper_run_id))
        return run

    async def account(self, paper_run_id: UUID) -> PaperAccount:
        account = await self.session.scalar(
            select(PaperAccount).where(PaperAccount.paper_run_id == paper_run_id)
        )
        if account is None:
            raise PaperDeploymentNotFoundError(str(paper_run_id))
        return account

    async def list_runs(self, *, limit: int, offset: int) -> tuple[list[PaperRun], int]:
        filters = []
        if self.workspace_id is not None:
            filters.append(PaperRun.workspace_id == self.workspace_id)
        items = list(
            (
                await self.session.scalars(
                    select(PaperRun)
                    .where(*filters)
                    .order_by(PaperRun.created_at.desc(), PaperRun.id.desc())
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
        )
        total = await self.session.scalar(
            select(func.count()).select_from(PaperRun).where(*filters)
        )
        return items, int(total or 0)

    async def list_events(
        self, paper_run_id: UUID, *, limit: int, offset: int
    ) -> tuple[list[PaperRunEvent], int]:
        await self.get(paper_run_id)
        filters = [PaperRunEvent.paper_run_id == paper_run_id]
        items = list(
            (
                await self.session.scalars(
                    select(PaperRunEvent)
                    .where(*filters)
                    .order_by(PaperRunEvent.created_at, PaperRunEvent.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
        )
        total = await self.session.scalar(
            select(func.count()).select_from(PaperRunEvent).where(*filters)
        )
        return items, int(total or 0)

    async def list_candidates(
        self, paper_run_id: UUID, *, limit: int, offset: int
    ) -> tuple[list[PaperCandidate], int]:
        await self.get(paper_run_id)
        filters = [PaperCandidate.paper_run_id == paper_run_id]
        items = list(
            (
                await self.session.scalars(
                    select(PaperCandidate)
                    .where(*filters)
                    .order_by(PaperCandidate.launch_observed_at, PaperCandidate.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
        )
        total = await self.session.scalar(
            select(func.count()).select_from(PaperCandidate).where(*filters)
        )
        return items, int(total or 0)

    async def list_decisions(
        self, paper_run_id: UUID, *, limit: int, offset: int
    ) -> tuple[list[PaperDecision], int]:
        await self.get(paper_run_id)
        filters = [PaperDecision.paper_run_id == paper_run_id]
        items = list(
            (
                await self.session.scalars(
                    select(PaperDecision)
                    .where(*filters)
                    .order_by(PaperDecision.decided_at.desc(), PaperDecision.id.desc())
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
        )
        total = await self.session.scalar(
            select(func.count()).select_from(PaperDecision).where(*filters)
        )
        return items, int(total or 0)

    async def _transition(
        self,
        paper_run_id: UUID,
        *,
        target: str,
        event_type: str,
        actor: str,
        message: str | None,
    ) -> PaperRun:
        run = await self._locked_run(paper_run_id)
        try:
            require_transition(run.status, target)
        except PaperRunTransitionError as exc:
            await self._reject(run, requested=target, actor=actor, message=message)
            raise PaperDeploymentStateError(str(exc)) from exc
        return await self._apply_transition(
            run,
            target=target,
            event_type=event_type,
            actor=actor,
            message=message,
        )

    async def _apply_transition(
        self,
        run: PaperRun,
        *,
        target: str,
        event_type: str,
        actor: str,
        message: str | None,
    ) -> PaperRun:
        source = run.status
        # One clock authority: activation and worker leases stamp this row with the
        # database clock, so lifecycle transitions must too. Mixing in the application
        # clock let a skewed host write a timestamp the next lease update "preceded".
        now = await self.session.scalar(select(func.clock_timestamp()))
        if now is None:
            now = datetime.now(timezone.utc)
        run.status = target
        run.updated_at = now
        if target == "paused":
            run.paused_at = now
        if target == "stopped":
            run.stopped_at = now
        self._event(
            run,
            event_type=event_type,
            from_status=source,
            to_status=target,
            actor=actor,
            message=message,
            details={},
        )
        await self.session.commit()
        await self.session.refresh(run)
        return run

    async def _locked_run(self, paper_run_id: UUID) -> PaperRun:
        filters = [PaperRun.id == paper_run_id]
        if self.workspace_id is not None:
            filters.append(PaperRun.workspace_id == self.workspace_id)
        run = await self.session.scalar(select(PaperRun).where(*filters).with_for_update())
        if run is None:
            raise PaperDeploymentNotFoundError(str(paper_run_id))
        return run

    async def _reject(
        self,
        run: PaperRun,
        *,
        requested: str,
        actor: str,
        message: str | None,
    ) -> None:
        self._event(
            run,
            event_type="command_rejected",
            from_status=run.status,
            to_status=run.status,
            actor=actor,
            message=message,
            details={"requested_status": requested},
        )
        await self.session.commit()

    def _event(
        self,
        run: PaperRun,
        *,
        event_type: str,
        from_status: str | None,
        to_status: str,
        actor: str,
        message: str | None,
        details: dict[str, Any],
    ) -> None:
        self.session.add(
            PaperRunEvent(
                paper_run_id=run.id,
                event_type=event_type,
                from_status=from_status,
                to_status=to_status,
                actor=actor[:128],
                message=message,
                details=details,
            )
        )

    def _required_workspace(self) -> UUID:
        if self.workspace_id is None:
            raise RuntimeError("unscoped worker services cannot create paper runs")
        return self.workspace_id
