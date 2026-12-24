"""HTTP routes. They translate between JSON and the use cases, and nothing else."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path, Query
from fastapi.responses import PlainTextResponse

from foundation.api.dependencies import PrincipalDep
from products.doc_version_merger.application.explaining import Explaining
from products.doc_version_merger.application.merges import Merges
from products.doc_version_merger.domain.merges import NewMerge, View

from .schemas import DecisionIn, DecisionOut, HistoryOut, MergeIn, MergeOut, PassageOut

MAX_INT = 2**31 - 1
Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[UUID | None, Query(description="Return items older than this id")]
After = Annotated[int | None, Query(ge=0, le=MAX_INT, description="Return passages after this index")]
Index = Annotated[int, Path(ge=0, le=MAX_INT)]


def build_router(merges: Merges, explaining: Explaining, example: NewMerge) -> APIRouter:
    router = APIRouter(tags=["Document version merger"])

    @router.post("/merges", status_code=202)
    async def add_merge(body: MergeIn, who: PrincipalDep) -> MergeOut:
        """Merging runs in the background. Read the merge until its status is no longer `merging`."""
        return MergeOut.model_validate(await merges.add(who.org_id, body.merge(), who.actor))

    @router.post("/merges/example", status_code=202)
    async def add_example(who: PrincipalDep) -> MergeOut:
        """Three versions of an invented handbook, to try the product with."""
        return MergeOut.model_validate(await merges.add(who.org_id, example, who.actor))

    @router.get("/merges")
    async def list_merges(who: PrincipalDep, before: Before = None, limit: Limit = 50) -> list[MergeOut]:
        """The newest merges of the organization first."""
        return [MergeOut.model_validate(m) for m in await merges.list(who.org_id, before, limit)]

    @router.get("/merges/{merge_id}")
    async def get_merge(merge_id: UUID, who: PrincipalDep) -> MergeOut:
        """The state of one merge, and how many passages still need a decision."""
        return MergeOut.model_validate(await merges.get(who.org_id, merge_id))

    @router.delete("/merges/{merge_id}", status_code=204)
    async def delete_merge(merge_id: UUID, who: PrincipalDep) -> None:
        """Deletes the merge, its decisions and its history for everyone."""
        await merges.delete(who.org_id, merge_id)

    @router.get("/merges/{merge_id}/passages")
    async def list_passages(
        merge_id: UUID, who: PrincipalDep, view: View = View.ALL, after: After = None, limit: Limit = 50
    ) -> list[PassageOut]:
        """In the order of the document."""
        found = await merges.passages(who.org_id, merge_id, view, after, limit)
        return [PassageOut.model_validate(p) for p in found]

    @router.put("/merges/{merge_id}/passages/{idx}/decision")
    async def decide(merge_id: UUID, idx: Index, body: DecisionIn, who: PrincipalDep) -> DecisionOut:
        """Chooses the text of one passage and records who chose it. It can change until the merge is final."""
        merge, passage = await merges.decide(
            who.org_id, merge_id, idx, body.revision, body.choice, body.text, who.actor
        )
        return DecisionOut(merge=MergeOut.model_validate(merge), passage=PassageOut.model_validate(passage))

    @router.post("/merges/{merge_id}/passages/{idx}/explain", status_code=202)
    async def explain(merge_id: UUID, idx: Index, who: PrincipalDep) -> PassageOut:
        """Sends this passage to the AI provider."""
        return PassageOut.model_validate(await explaining.start(who.org_id, merge_id, idx, who.actor))

    @router.get("/merges/{merge_id}/passages/{idx}")
    async def get_passage(merge_id: UUID, idx: Index, who: PrincipalDep) -> PassageOut:
        """One passage, for example to read an explanation once it is ready."""
        return PassageOut.model_validate(await merges.passage(who.org_id, merge_id, idx))

    @router.post("/merges/{merge_id}/finalize")
    async def finalize(merge_id: UUID, who: PrincipalDep) -> MergeOut:
        """Decisions cannot change afterwards."""
        return MergeOut.model_validate(await merges.finalize(who.org_id, merge_id, who.actor))

    @router.get("/merges/{merge_id}/history")
    async def history(
        merge_id: UUID, who: PrincipalDep, before: Before = None, limit: Limit = 50
    ) -> list[HistoryOut]:
        """Who created, decided and finalized, newest first."""
        return [HistoryOut.model_validate(h) for h in await merges.history(who.org_id, merge_id, before, limit)]

    @router.get("/merges/{merge_id}/export", response_class=PlainTextResponse)
    async def export(merge_id: UUID, who: PrincipalDep) -> PlainTextResponse:
        """The merged document, once every passage is decided."""
        name, text = await merges.export(who.org_id, merge_id)
        return PlainTextResponse(
            text, media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    return router
