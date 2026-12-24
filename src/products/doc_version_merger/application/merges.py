"""Adding a merge, comparing its versions in the background, and reviewing the result."""

from __future__ import annotations

import builtins
import re
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput, LimitReached, NotFound
from foundation.domain.plans import PLANS
from products.doc_version_merger.domain.explaining import MAX_TEXT
from products.doc_version_merger.domain.merges import (
    Choice,
    HistoryEntry,
    Merge,
    NewMerge,
    Passage,
    Status,
    View,
    chosen_text,
)
from products.doc_version_merger.domain.merging import join_blocks

from .ports import Comparer, MergeStore, MergeUnits

MERGE_JOB = "doc_version_merger.merge"
EXPLAIN_JOB = "doc_version_merger.explain"
MAX_EXPLAINED = 20
NOT_FOUND = "There is no such merge."
NO_PASSAGE = "There is no such passage."
CLOSED = "This merge is not in review. Start a new merge to change a final document."
APP_FAILED = "The app failed while merging these versions."


class Merges:
    def __init__(self, units: MergeUnits, comparer: Comparer):
        self._units, self._comparer = units, comparer

    async def add(self, org_id: UUID, merge: NewMerge, actor: str) -> Merge:
        async with self._units(org_id) as unit:
            await unit.store.lock_merges()
            limit = PLANS[await unit.store.plan()].storage_items
            if await unit.store.count() >= limit:
                raise LimitReached(f"Your plan keeps {limit} merges. Delete one or upgrade.")
            merge_id = await unit.store.add(merge, actor)
            await unit.store.log(merge_id, actor, "created")
            await unit.jobs.add(MERGE_JOB, {"merge_id": str(merge_id)}, org_id)
            return await _existing(unit.store, merge_id)

    async def merge(self, org_id: UUID, merge_id: UUID) -> None:
        async with self._units(org_id) as unit:
            texts = await unit.store.texts(merge_id)
        if texts is None:
            return
        try:
            segments = await self._comparer.compare(texts)
        except InvalidInput as e:
            await self.fail(org_id, merge_id, e.message)
            return
        async with self._units(org_id) as unit:
            pending = await unit.store.save_segments(merge_id, segments)
            if pending is None:
                return
            await unit.store.log(merge_id, "app", "merged", f"{pending} passage(s) need approval")
            if not texts.explain:
                return
            started = await unit.store.start_explaining_conflicts(merge_id, MAX_TEXT, MAX_EXPLAINED)
            for idx, run in started:
                await unit.jobs.add(EXPLAIN_JOB, {"merge_id": str(merge_id), "idx": idx, "run": run}, org_id)
            conflicts = sum(s["status"] == "conflict" for s in segments)
            if len(started) < conflicts:
                notice = f"The AI was asked about {len(started)} of {conflicts} conflicts. Ask about others one by one."
                await unit.store.set_notice(merge_id, notice)

    async def fail(self, org_id: UUID, merge_id: UUID, error: str = APP_FAILED) -> None:
        async with self._units(org_id) as unit:
            await unit.store.fail(merge_id, error)

    async def get(self, org_id: UUID, merge_id: UUID) -> Merge:
        async with self._units(org_id) as unit:
            return await _existing(unit.store, merge_id)

    async def list(self, org_id: UUID, before: UUID | None, limit: int) -> list[Merge]:
        async with self._units(org_id) as unit:
            return await unit.store.list(before, limit)

    async def delete(self, org_id: UUID, merge_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete(merge_id):
                raise NotFound(NOT_FOUND)

    async def passages(
        self, org_id: UUID, merge_id: UUID, view: View, after: int | None, limit: int
    ) -> builtins.list[Passage]:
        async with self._units(org_id) as unit:
            await _existing(unit.store, merge_id)
            return await unit.store.passages(merge_id, view, after, limit)

    async def passage(self, org_id: UUID, merge_id: UUID, idx: int) -> Passage:
        async with self._units(org_id) as unit:
            await _existing(unit.store, merge_id)
            return await _passage(unit.store, merge_id, idx)

    async def history(
        self, org_id: UUID, merge_id: UUID, before: UUID | None, limit: int
    ) -> builtins.list[HistoryEntry]:
        async with self._units(org_id) as unit:
            await _existing(unit.store, merge_id)
            return await unit.store.history(merge_id, before, limit)

    async def decide(
        self, org_id: UUID, merge_id: UUID, idx: int, revision: int, choice: Choice, custom: str | None, actor: str
    ) -> tuple[Merge, Passage]:
        async with self._units(org_id) as unit:
            passage = await open_passage(unit.store, merge_id, idx)
            text = chosen_text(passage, choice, custom)
            if not await unit.store.decide(merge_id, idx, revision, choice, text, actor):
                raise Conflict("Someone else decided about this passage. Look at it again before you change it.")
            merge = await _existing(unit.store, merge_id)
            await unit.store.log(merge_id, actor, "decided", _decision(merge, passage, choice, text))
            return merge, await _passage(unit.store, merge_id, idx)

    async def finalize(self, org_id: UUID, merge_id: UUID, actor: str) -> Merge:
        async with self._units(org_id) as unit:
            merge = await _existing(unit.store, merge_id)
            if not await unit.store.finalize(merge_id, actor):
                raise Conflict(_still_pending(merge) if merge.pending else CLOSED)
            await unit.store.log(merge_id, actor, "finalized")
            return await _existing(unit.store, merge_id)

    async def export(self, org_id: UUID, merge_id: UUID) -> tuple[str, str]:
        """A file name and the merged document."""
        async with self._units(org_id) as unit:
            merge = await _existing(unit.store, merge_id)
            if merge.status not in (Status.REVIEW, Status.FINAL):
                raise Conflict("This merge has no result to export.")
            if merge.pending:
                raise Conflict(_still_pending(merge))
            parts = await unit.store.final_parts(merge_id)
        name = re.sub(r"[^a-z0-9]+", "-", merge.title.lower()).strip("-") or "merged"
        return f"{name}.md", join_blocks(parts)


async def open_passage(store: MergeStore, merge_id: UUID, idx: int) -> Passage:
    """A passage that may still change. The merge stays in review until the transaction ends."""
    await _existing(store, merge_id)
    passage = await _passage(store, merge_id, idx)
    if not await store.in_review(merge_id):
        raise Conflict(CLOSED)
    return passage


def _decision(merge: Merge, passage: Passage, choice: Choice, text: str) -> str:
    """What the history says. It has to make sense without the page beside it."""
    names = {
        "a": merge.name_a, "b": merge.name_b, "base": "original", "both": "both versions",
        "combined": "merged text", "custom": "own text",
    }
    section = f" in “{passage.section[:80]}”" if passage.section else ""
    result = f"“{text[:120]}{'…' if len(text) > 120 else ''}”" if text.strip() else "removed"
    return f"passage {passage.idx + 1}{section}: {names[choice]}, {result}"


def _still_pending(merge: Merge) -> str:
    return f"{merge.pending} passage(s) still need a decision."


async def _existing(store: MergeStore, merge_id: UUID) -> Merge:
    merge = await store.get(merge_id)
    if merge is None:
        raise NotFound(NOT_FOUND)
    return merge


async def _passage(store: MergeStore, merge_id: UUID, idx: int) -> Passage:
    passage = await store.passage(merge_id, idx)
    if passage is None:
        raise NotFound(NO_PASSAGE)
    return passage
