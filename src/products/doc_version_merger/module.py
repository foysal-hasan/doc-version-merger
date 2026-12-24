"""Connects the parts of the document version merger and hands them to the service."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from foundation.infrastructure.jobs import Job
from foundation.services import ProductModule, Services

from .api.routes import build_router
from .application.explaining import PRODUCT, Explaining
from .application.merges import EXPLAIN_JOB, MERGE_JOB, Merges
from .domain.merges import NewMerge
from .infrastructure.comparer import ChildProcessComparer
from .infrastructure.store import PostgresMergeUnits

DATA = Path(__file__).parent / "data"


def load_example() -> NewMerge:
    base, a, b = ((DATA / f"{name}.md").read_text(encoding="utf-8") for name in ("base", "version_a", "version_b"))
    return NewMerge("Example: volunteer handbook", "Ana's version", "Bo's version", base, a, b, explain=False)


def create(services: Services) -> ProductModule:
    units = PostgresMergeUnits(services.database)
    merges, explaining = Merges(units, ChildProcessComparer()), Explaining(units, services.model)

    async def merge(job: Job) -> None:
        await merges.merge(*_target(job))

    async def merge_failed(job: Job) -> None:
        await merges.fail(*_target(job))

    async def explain(job: Job) -> None:
        await explaining.explain(*_target(job), job.payload["idx"], job.payload["run"])

    async def explain_failed(job: Job) -> None:
        await explaining.fail(*_target(job), job.payload["idx"], job.payload["run"])

    return ProductModule(
        slug=PRODUCT,
        name="Document version merger",
        summary="Join two edited copies of a document, decide the conflicts and keep a record of who approved what.",
        router=build_router(merges, explaining, load_example()),
        jobs={MERGE_JOB: merge, EXPLAIN_JOB: explain},
        failed_jobs={MERGE_JOB: merge_failed, EXPLAIN_JOB: explain_failed},
    )


def _target(job: Job) -> tuple[UUID, UUID]:
    if job.org_id is None:
        raise ValueError(f"{job.kind} needs an organization")
    return job.org_id, UUID(job.payload["merge_id"])
