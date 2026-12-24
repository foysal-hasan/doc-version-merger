"""What the document merger needs from outside. Each unit of work belongs to one organization."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from foundation.application.ports import JobQueue
from products.doc_version_merger.domain.merges import Choice, HistoryEntry, Merge, NewMerge, Passage, View


@dataclass(frozen=True)
class Texts:
    base: str
    a: str
    b: str
    explain: bool


class Comparer(Protocol):
    async def compare(self, texts: Texts) -> list[dict[str, Any]]:
        """The segments of the merged document. Raise InvalidInput for documents that need too much work."""


class MergeStore(Protocol):
    async def plan(self) -> str: ...
    async def lock_merges(self) -> None:
        """Serialize new merges, which are checked against a plan limit."""

    async def count(self) -> int: ...
    async def add(self, merge: NewMerge, actor: str) -> UUID: ...
    async def get(self, merge_id: UUID) -> Merge | None: ...
    async def list(self, before: UUID | None, limit: int) -> builtins.list[Merge]: ...
    async def delete(self, merge_id: UUID) -> bool: ...

    async def texts(self, merge_id: UUID) -> Texts | None:
        """None when the versions were merged already."""

    async def save_segments(self, merge_id: UUID, segments: Sequence[Mapping[str, Any]]) -> int | None:
        """Start the review and delete the three texts. Return how many need approval, or None if it was too late."""

    async def fail(self, merge_id: UUID, error: str) -> bool:
        """Only while the versions are being merged. Also deletes the three texts."""

    async def passages(self, merge_id: UUID, view: View, after: int | None, limit: int) -> builtins.list[Passage]: ...
    async def passage(self, merge_id: UUID, idx: int) -> Passage | None: ...
    async def in_review(self, merge_id: UUID) -> bool:
        """Also holds the merge until the end of the transaction, so nobody can finalize it meanwhile."""

    async def decide(self, merge_id: UUID, idx: int, revision: int, choice: Choice, text: str, actor: str) -> bool:
        """Only if nobody decided since this revision. Also counts again what is pending."""

    async def finalize(self, merge_id: UUID, actor: str) -> bool:
        """Only a merge in review with nothing pending."""

    async def final_parts(self, merge_id: UUID) -> builtins.list[tuple[str, str]]:
        """Kind and text of every passage as decided."""

    async def start_explaining(self, merge_id: UUID, idx: int) -> int | None:
        """The new run, or None if this passage is being explained already."""

    async def start_explaining_conflicts(
        self, merge_id: UUID, longest: int, limit: int
    ) -> builtins.list[tuple[int, int]]:
        """Index and run of the first conflicts whose versions are not longer than `longest`."""

    async def set_notice(self, merge_id: UUID, notice: str) -> None: ...
    async def save_explanation(self, merge_id: UUID, idx: int, run: int, explanation: Mapping[str, Any]) -> bool: ...
    async def fail_explanation(self, merge_id: UUID, idx: int, run: int, error: str) -> bool: ...

    async def log(self, merge_id: UUID, who: str, action: str, detail: str = "") -> None: ...
    async def history(self, merge_id: UUID, before: UUID | None, limit: int) -> builtins.list[HistoryEntry]: ...


class MergeUnit(Protocol):
    @property
    def store(self) -> MergeStore: ...
    @property
    def jobs(self) -> JobQueue: ...


class MergeUnits(Protocol):
    def __call__(self, org_id: UUID) -> AbstractAsyncContextManager[MergeUnit]: ...
