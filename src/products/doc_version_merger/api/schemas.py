"""Request and response shapes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from foundation.api.text import Text, no_null_bytes
from products.doc_version_merger.domain.explaining import Explanation
from products.doc_version_merger.domain.merges import Choice, ExplainStatus, NewMerge, Status

MAX_TEXT = 1_000_000


Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80), AfterValidator(no_null_bytes)
]
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200), AfterValidator(no_null_bytes)
]
Document = Annotated[Text, Field(max_length=MAX_TEXT)]
Diff = list[tuple[Literal["same", "add", "del"], str]]


class MergeIn(BaseModel):
    title: Title
    name_a: Name = "Version A"
    name_b: Name = "Version B"
    base: Document = Field(description="The version both edits started from. May be empty")
    a: Annotated[Document, Field(pattern=r"\S")]
    b: Annotated[Document, Field(pattern=r"\S")]
    explain_conflicts: bool = Field(default=False, description="Send conflicts to the AI provider for an explanation")

    def merge(self) -> NewMerge:
        return NewMerge(self.title, self.name_a, self.name_b, self.base, self.a, self.b, self.explain_conflicts)


class MergeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    name_a: str
    name_b: str
    status: Status
    error: str | None = Field(description="Why the versions could not be merged")
    notice: str
    pending: int = Field(description="Passages that still need a decision")
    created_by: str
    created_at: datetime
    finalized_by: str | None
    finalized_at: datetime | None


class ExplanationOut(Explanation):
    problems: list[str] = Field(description="What failed the checks")


class PassageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    idx: int
    status: Literal["same", "auto", "combined", "conflict"]
    kind: str
    section: str
    base: str | None
    a: str | None
    b: str | None
    proposal: str | None = Field(description="The automatic result. Null for conflicts")
    reason: str
    facts: list[str] = Field(description="Changed numbers, dates and words such as may and must")
    warnings: list[str]
    diff_a: Diff
    diff_b: Diff
    needs_approval: bool
    choice: Choice | None
    text: str | None = Field(description="What was chosen. Empty removes the passage")
    decided_by: str | None
    decided_at: datetime | None
    revision: int = Field(description="Send this back with a decision")
    explain_status: ExplainStatus
    explanation: ExplanationOut | None
    explain_error: str | None


class DecisionIn(BaseModel):
    choice: Choice
    text: Text | None = Field(default=None, max_length=100_000, description="Needed when choice is custom")
    revision: int = Field(ge=0, le=2**31 - 1, description="The revision you saw. A newer one gives a conflict")


class DecisionOut(BaseModel):
    merge: MergeOut
    passage: PassageOut


class HistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    at: datetime
    who: str
    action: str
    detail: str
