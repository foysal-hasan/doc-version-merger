"""The background job that asks the AI to explain one passage and checks the answer."""

from __future__ import annotations

from uuid import UUID

from foundation.application.ports import LanguageModel
from foundation.domain.errors import Conflict, InvalidInput, LimitReached, Unavailable
from products.doc_version_merger.domain.explaining import (
    INSTRUCTIONS,
    MAX_TEXT,
    Explanation,
    build_prompt,
    check,
)
from products.doc_version_merger.domain.merges import ExplainStatus, Passage

from .merges import EXPLAIN_JOB, open_passage
from .ports import MergeUnits

PRODUCT = "doc-version-merger"
APP_FAILED = "The app failed while asking the AI."


class Explaining:
    def __init__(self, units: MergeUnits, model: LanguageModel):
        self._units, self._model = units, model

    async def start(self, org_id: UUID, merge_id: UUID, idx: int, actor: str) -> Passage:
        async with self._units(org_id) as unit:
            passage = await open_passage(unit.store, merge_id, idx)
            if passage.status == "same":
                raise Conflict("Nobody changed this passage.")
            if sum(len(text or "") for text in (passage.base, passage.a, passage.b)) > MAX_TEXT:
                raise InvalidInput(f"The AI explains passages of up to {MAX_TEXT:,} characters.")
            run = await unit.store.start_explaining(merge_id, idx)
            if run is None:
                raise Conflict("The AI is reading this passage already.")
            await unit.store.log(merge_id, actor, "asked the AI", f"passage {idx + 1}")
            await unit.jobs.add(EXPLAIN_JOB, {"merge_id": str(merge_id), "idx": idx, "run": run}, org_id)
            return await open_passage(unit.store, merge_id, idx)

    async def explain(self, org_id: UUID, merge_id: UUID, idx: int, run: int) -> None:
        async with self._units(org_id) as unit:
            passage, plan = await unit.store.passage(merge_id, idx), await unit.store.plan()
        if passage is None or passage.explain_status is not ExplainStatus.WORKING or passage.explain_run != run:
            return
        try:
            answer = await self._model.structured(
                org_id=org_id, plan=plan, product=PRODUCT, system=INSTRUCTIONS,
                prompt=build_prompt(passage), schema=Explanation,
            )
        except (LimitReached, Unavailable) as e:
            await self.fail(org_id, merge_id, idx, run, e.message)
            return
        async with self._units(org_id) as unit:
            await unit.store.save_explanation(merge_id, idx, run, check(passage, answer))

    async def fail(self, org_id: UUID, merge_id: UUID, idx: int, run: int, error: str = APP_FAILED) -> None:
        async with self._units(org_id) as unit:
            await unit.store.fail_explanation(merge_id, idx, run, error)
