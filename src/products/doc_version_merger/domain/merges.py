"""A merge that people review, and what each decision puts into the document."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput

from .merging import join_blocks

type Choice = Literal["a", "b", "base", "both", "combined", "custom"]


class Status(StrEnum):
    MERGING = "merging"
    REVIEW = "review"
    FINAL = "final"
    FAILED = "failed"


class ExplainStatus(StrEnum):
    NONE = "none"
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


class View(StrEnum):
    PENDING = "pending"  # still needs a decision
    CHANGES = "changes"  # everything that somebody changed or that looks out of date
    ALL = "all"


@dataclass(frozen=True)
class NewMerge:
    title: str
    name_a: str
    name_b: str
    base: str
    a: str
    b: str
    explain: bool


@dataclass(frozen=True)
class Merge:
    id: UUID
    title: str
    name_a: str
    name_b: str
    status: Status
    error: str | None
    notice: str
    pending: int
    created_by: str
    created_at: datetime
    finalized_by: str | None
    finalized_at: datetime | None


@dataclass(frozen=True)
class Passage:
    """A segment of the merged document, with what people and the AI added to it."""

    idx: int
    status: str
    kind: str
    section: str
    base: str | None
    a: str | None
    b: str | None
    proposal: str | None
    reason: str
    facts: Sequence[str]
    warnings: Sequence[str]
    diff_a: Sequence[tuple[str, str]]
    diff_b: Sequence[tuple[str, str]]
    needs_approval: bool
    choice: Choice | None
    text: str | None
    decided_by: str | None
    decided_at: datetime | None
    revision: int
    explain_status: ExplainStatus
    explain_run: int
    explanation: Mapping[str, Any] | None
    explain_error: str | None


@dataclass(frozen=True)
class HistoryEntry:
    id: UUID
    at: datetime
    who: str
    action: str
    detail: str


def chosen_text(passage: Passage, choice: Choice, custom: str | None) -> str:
    """What the document will say here. An empty text removes the passage."""
    if passage.status == "same" and not passage.warnings:
        raise Conflict("Nobody changed this passage, so there is nothing to decide.")
    match choice:
        case "custom":
            if custom is None:
                raise InvalidInput("Write the text you want to use.")
            return custom
        case "combined":
            if passage.status == "conflict":
                raise Conflict("There is no automatic result for this conflict.")
            return passage.proposal or ""
        case "both":
            if not passage.a or not passage.b:
                raise Conflict("Only one version has text here.")
            return join_blocks([(passage.kind, passage.a), (passage.kind, passage.b)]).rstrip("\n")
        case "a":
            return passage.a or ""
        case "b":
            return passage.b or ""
        case "base":
            return passage.base or ""
