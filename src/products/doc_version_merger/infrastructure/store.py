"""Merges in Postgres. Row-level security limits every query to one organization, and every query names it."""

from __future__ import annotations

import builtins
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from foundation.infrastructure.database import Database, Row
from foundation.infrastructure.jobs import PostgresJobs
from foundation.infrastructure.organization_store import OrganizationStore
from products.doc_version_merger.application.ports import Texts
from products.doc_version_merger.domain.merges import (
    Choice,
    ExplainStatus,
    HistoryEntry,
    Merge,
    NewMerge,
    Passage,
    Status,
    View,
)

MERGE = """id, title, name_a, name_b, status, error, notice, pending, created_by, created_at, finalized_by,
    finalized_at"""
SEGMENT = ("status", "kind", "section", "base", "a", "b", "proposal", "reason", "facts", "warnings", "needs_approval")
PASSAGE = f"""idx, {', '.join(SEGMENT)}, diff_a, diff_b, choice, text, decided_by, decided_at, revision,
    explain_status, explain_run, explanation, explain_error"""
VIEWS = {
    View.PENDING: " AND needs_approval AND choice IS NULL",
    View.CHANGES: " AND (status <> 'same' OR needs_approval)",
    View.ALL: "",
}
ONE = "org_id = %(org)s AND merge_id = %(id)s AND idx = %(idx)s"


class PostgresMerges(OrganizationStore):
    async def lock_merges(self) -> None:
        await self._one("SELECT pg_advisory_xact_lock(hashtextextended('doc_version_merger:' || %(org)s::text, 0))")

    async def count(self) -> int:
        row = await self._one("SELECT count(*) AS n FROM doc_version_merger_merges WHERE org_id = %(org)s")
        return row["n"] if row else 0

    # Merges

    async def add(self, merge: NewMerge, actor: str) -> UUID:
        row = await self._one(
            """INSERT INTO doc_version_merger_merges
                 (org_id, title, name_a, name_b, base_text, a_text, b_text, explain, created_by)
               VALUES (%(org)s, %(title)s, %(name_a)s, %(name_b)s, %(base)s, %(a)s, %(b)s, %(explain)s, %(actor)s)
               RETURNING id""",
            **vars(merge), actor=actor,
        )
        assert row is not None  # noqa: S101
        return row["id"]

    async def get(self, merge_id: UUID) -> Merge | None:
        row = await self._one(
            f"SELECT {MERGE} FROM doc_version_merger_merges WHERE org_id = %(org)s AND id = %(id)s",  # noqa: S608
            id=merge_id,
        )
        return _merge(row) if row else None

    async def list(self, before: UUID | None, limit: int) -> builtins.list[Merge]:
        older = " AND id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT {MERGE} FROM doc_version_merger_merges WHERE org_id = %(org)s{older}
                ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            before=before, limit=limit,
        )
        return [_merge(row) for row in rows]

    async def delete(self, merge_id: UUID) -> bool:
        return await self._changed(
            "DELETE FROM doc_version_merger_merges WHERE org_id = %(org)s AND id = %(id)s", id=merge_id
        )

    async def texts(self, merge_id: UUID) -> Texts | None:
        row = await self._one(
            """SELECT base_text AS base, a_text AS a, b_text AS b, explain FROM doc_version_merger_merges
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'merging'""",
            id=merge_id,
        )
        return Texts(**row) if row else None

    async def save_segments(self, merge_id: UUID, segments: Sequence[Mapping[str, Any]]) -> int | None:
        pending = sum(s["needs_approval"] for s in segments)
        started = await self._changed(
            """UPDATE doc_version_merger_merges SET status = 'review', pending = %(pending)s,
               base_text = NULL, a_text = NULL, b_text = NULL
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'merging'""",
            id=merge_id, pending=pending,
        )
        if not started:
            return None
        async with self._db.cursor() as cursor:
            await cursor.executemany(
                f"""INSERT INTO doc_version_merger_segments
                      (org_id, merge_id, idx, {', '.join(SEGMENT)}, diff_a, diff_b)
                    VALUES (%(org)s, %(id)s, %(idx)s, {', '.join(f'%({name})s' for name in SEGMENT)},
                            %(diff_a)s, %(diff_b)s)""",  # noqa: S608
                [
                    {**s, "org": self._org, "id": merge_id, "idx": idx,
                     "diff_a": Jsonb(s["diff_a"]), "diff_b": Jsonb(s["diff_b"])}
                    for idx, s in enumerate(segments)
                ],
            )
        return pending

    async def fail(self, merge_id: UUID, error: str) -> bool:
        return await self._changed(
            """UPDATE doc_version_merger_merges SET status = 'failed', error = %(error)s,
               base_text = NULL, a_text = NULL, b_text = NULL
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'merging'""",
            id=merge_id, error=error,
        )

    async def set_notice(self, merge_id: UUID, notice: str) -> None:
        await self._changed(
            "UPDATE doc_version_merger_merges SET notice = %(notice)s WHERE org_id = %(org)s AND id = %(id)s",
            id=merge_id, notice=notice,
        )

    # Review

    async def passages(self, merge_id: UUID, view: View, after: int | None, limit: int) -> builtins.list[Passage]:
        later = " AND idx > %(after)s" if after is not None else ""
        rows = await self._all(
            f"""SELECT {PASSAGE} FROM doc_version_merger_segments
                WHERE org_id = %(org)s AND merge_id = %(id)s{VIEWS[view]}{later}
                ORDER BY idx LIMIT %(limit)s""",  # noqa: S608
            id=merge_id, after=after, limit=limit,
        )
        return [_passage(row) for row in rows]

    async def passage(self, merge_id: UUID, idx: int) -> Passage | None:
        row = await self._one(
            f"SELECT {PASSAGE} FROM doc_version_merger_segments WHERE {ONE}", id=merge_id, idx=idx  # noqa: S608
        )
        return _passage(row) if row else None

    async def in_review(self, merge_id: UUID) -> bool:
        row = await self._one(
            """SELECT 1 FROM doc_version_merger_merges
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'review' FOR UPDATE""",
            id=merge_id,
        )
        return row is not None

    async def decide(self, merge_id: UUID, idx: int, revision: int, choice: Choice, text: str, actor: str) -> bool:
        decided = await self._changed(
            f"""UPDATE doc_version_merger_segments SET choice = %(choice)s, text = %(text)s, decided_by = %(actor)s,
                decided_at = now(), revision = revision + 1
                WHERE {ONE} AND revision = %(revision)s""",  # noqa: S608
            id=merge_id, idx=idx, revision=revision, choice=choice, text=text, actor=actor,
        )
        if decided:
            await self._changed(
                """UPDATE doc_version_merger_merges SET pending = (
                     SELECT count(*) FROM doc_version_merger_segments
                     WHERE org_id = %(org)s AND merge_id = %(id)s AND needs_approval AND choice IS NULL)
                   WHERE org_id = %(org)s AND id = %(id)s""",
                id=merge_id,
            )
        return decided

    async def finalize(self, merge_id: UUID, actor: str) -> bool:
        return await self._changed(
            """UPDATE doc_version_merger_merges SET status = 'final', finalized_by = %(actor)s, finalized_at = now()
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'review' AND pending = 0""",
            id=merge_id, actor=actor,
        )

    async def final_parts(self, merge_id: UUID) -> builtins.list[tuple[str, str]]:
        rows = await self._all(
            """SELECT kind, coalesce(CASE WHEN choice IS NULL THEN proposal ELSE text END, '') AS text
               FROM doc_version_merger_segments WHERE org_id = %(org)s AND merge_id = %(id)s ORDER BY idx""",
            id=merge_id,
        )
        return [(row["kind"], row["text"]) for row in rows]

    # AI explanations

    async def start_explaining(self, merge_id: UUID, idx: int) -> int | None:
        row = await self._one(
            f"""UPDATE doc_version_merger_segments
                SET explain_status = 'working', explain_run = explain_run + 1, explain_error = NULL
                WHERE {ONE} AND explain_status <> 'working' RETURNING explain_run""",  # noqa: S608
            id=merge_id, idx=idx,
        )
        return row["explain_run"] if row else None

    async def start_explaining_conflicts(
        self, merge_id: UUID, longest: int, limit: int
    ) -> builtins.list[tuple[int, int]]:
        rows = await self._all(
            """UPDATE doc_version_merger_segments SET explain_status = 'working', explain_run = explain_run + 1
               WHERE org_id = %(org)s AND merge_id = %(id)s AND idx IN (
                 SELECT idx FROM doc_version_merger_segments
                 WHERE org_id = %(org)s AND merge_id = %(id)s AND status = 'conflict'
                   AND length(concat(base, a, b)) <= %(longest)s ORDER BY idx LIMIT %(limit)s)
               RETURNING idx, explain_run""",
            id=merge_id, longest=longest, limit=limit,
        )
        return sorted((row["idx"], row["explain_run"]) for row in rows)

    async def save_explanation(self, merge_id: UUID, idx: int, run: int, explanation: Mapping[str, Any]) -> bool:
        return await self._changed(
            f"""UPDATE doc_version_merger_segments SET explain_status = 'ready', explanation = %(explanation)s
                WHERE {ONE} AND explain_run = %(run)s AND explain_status = 'working'""",  # noqa: S608
            id=merge_id, idx=idx, run=run, explanation=Jsonb(dict(explanation)),
        )

    async def fail_explanation(self, merge_id: UUID, idx: int, run: int, error: str) -> bool:
        return await self._changed(
            f"""UPDATE doc_version_merger_segments SET explain_status = 'failed', explain_error = %(error)s
                WHERE {ONE} AND explain_run = %(run)s AND explain_status = 'working'""",  # noqa: S608
            id=merge_id, idx=idx, run=run, error=error,
        )

    # History

    async def log(self, merge_id: UUID, who: str, action: str, detail: str = "") -> None:
        await self._changed(
            """INSERT INTO doc_version_merger_history (org_id, merge_id, who, action, detail)
               VALUES (%(org)s, %(id)s, %(who)s, %(action)s, %(detail)s)""",
            id=merge_id, who=who, action=action, detail=detail,
        )

    async def history(self, merge_id: UUID, before: UUID | None, limit: int) -> builtins.list[HistoryEntry]:
        older = " AND id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT id, at, who, action, detail FROM doc_version_merger_history
                WHERE org_id = %(org)s AND merge_id = %(id)s{older} ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            id=merge_id, before=before, limit=limit,
        )
        return [HistoryEntry(**row) for row in rows]


def _merge(row: Row) -> Merge:
    return Merge(**{**row, "status": Status(row["status"])})


def _passage(row: Row) -> Passage:
    return Passage(**{**row, "explain_status": ExplainStatus(row["explain_status"])})


@dataclass(frozen=True)
class MergeSession:
    store: PostgresMerges
    jobs: PostgresJobs


class PostgresMergeUnits:
    def __init__(self, database: Database):
        self._database = database

    @asynccontextmanager
    async def __call__(self, org_id: UUID) -> AsyncIterator[MergeSession]:
        async with self._database.transaction(org_id) as connection:
            yield MergeSession(PostgresMerges(connection, org_id), PostgresJobs(connection))
