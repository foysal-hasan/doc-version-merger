import asyncio
from typing import Any

import httpx
import pytest

from foundation.domain.errors import Unavailable
from foundation.domain.plans import PLANS
from foundation.infrastructure.jobs import MAX_ATTEMPTS
from products.doc_version_merger.module import load_example
from tests.conftest import World

pytestmark = [pytest.mark.anyio, pytest.mark.integration]
BASE = "/api/v1/doc-version-merger/merges"
EXAMPLE = load_example()
DOCUMENTS: dict[str, Any] = {"title": "Hand book", "base": EXAMPLE.base, "a": EXAMPLE.a, "b": EXAMPLE.b}
ANSWER = {
    "summary": "Different caps.", "relation": "contradictory", "evidence": [{"version": "a", "quote": "$20 per shift"}],
    "suggested_text": None, "question_for_authors": "Which cap is right?",
}


async def add(world: World, client: httpx.AsyncClient, **changes: Any) -> tuple[dict[str, Any], str]:
    response = await client.post(BASE, json=DOCUMENTS | changes)
    assert response.status_code == 202 and response.json()["status"] == "merging", response.text
    await world.work()
    url = f"{BASE}/{response.json()['id']}"
    return (await client.get(url)).json(), url


async def pending(client: httpx.AsyncClient, url: str) -> list[dict[str, Any]]:
    return (await client.get(f"{url}/passages?view=pending")).json()


async def the_conflict(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    return next(p for p in await pending(client, url) if p["status"] == "conflict")


async def decide(client: httpx.AsyncClient, url: str, idx: int, choice: str = "a", **body: Any) -> httpx.Response:
    return await client.put(f"{url}/passages/{idx}/decision", json={"choice": choice, "revision": 0} | body)


async def decide_all(client: httpx.AsyncClient, url: str) -> None:
    for p in await pending(client, url):
        choice = {"choice": "a"} if p["status"] == "conflict" else {"choice": "custom", "text": "Edited."}
        assert (await decide(client, url, p["idx"], **choice)).status_code == 200


async def test_from_three_versions_to_a_final_document(world: World) -> None:
    client = await world.sign_up("ana@example.com")
    merge, url = await add(world, client)
    assert (merge["status"], merge["pending"]) == ("review", 3)
    assert (await client.get(f"{url}/export")).status_code == 409
    assert (await client.post(f"{url}/finalize")).status_code == 409
    await decide_all(client, url)
    assert await pending(client, url) == []
    done = (await client.post(f"{url}/finalize")).json()
    assert (done["status"], done["finalized_by"], done["pending"]) == ("final", "ana@example.com", 0)
    actions = [h["action"] for h in (await client.get(f"{url}/history")).json()]
    assert actions == ["finalized", *["decided"] * 3, "merged", "created"]
    out = await client.get(f"{url}/export")
    assert "$20" in out.text and "$25" not in out.text and out.text.count("Edited.") == 2
    assert "hand-book.md" in out.headers["content-disposition"]
    assert (await decide(client, url, 4, revision=1)).status_code == 409
    assert (await client.post(f"{url}/finalize")).status_code == 409
    assert (await client.delete(url)).status_code == 204 and (await client.get(url)).status_code == 404


async def test_the_history_says_what_was_chosen_and_where(world: World) -> None:
    client = await world.sign_up("ana@example.com")
    _, url = await add(world, client, name_a="Ana's version")
    conflict = await the_conflict(client, url)
    await decide(client, url, conflict["idx"], "a")
    await decide(client, url, conflict["idx"], "custom", text="", revision=1)
    removed, chosen, *_ = [h["detail"] for h in (await client.get(f"{url}/history")).json()]
    where = f"passage {conflict['idx'] + 1} in “Expenses”"
    assert chosen.startswith(f"{where}: Ana's version, “We pay back travel costs up to $20")
    assert removed == f"{where}: own text, removed"


async def test_the_three_texts_are_deleted_after_merging(world: World) -> None:
    client = await world.sign_up("ana@example.com")
    await add(world, client)
    async with world.services.database.transaction() as db:
        org = (await (await db.execute("SELECT id FROM organizations")).fetchone())["id"]
    async with world.services.database.transaction(org) as db:
        query = "SELECT count(base_text) + count(a_text) + count(b_text) AS n FROM doc_version_merger_merges"
        assert (await (await db.execute(query)).fetchone())["n"] == 0


async def test_views_and_paging(world: World) -> None:
    client = await world.sign_up("ana@example.com")
    _, url = await add(world, client)
    everything = (await client.get(f"{url}/passages")).json()
    first = (await client.get(f"{url}/passages?limit=5")).json()
    rest = (await client.get(f"{url}/passages?after={first[-1]['idx']}")).json()
    assert [p["idx"] for p in first + rest] == [p["idx"] for p in everything] == list(range(len(everything)))
    changes = (await client.get(f"{url}/passages?view=changes")).json()
    assert len(await pending(client, url)) == 3 < len(changes) < len(everything)
    assert ["add", "20"] in next(p for p in changes if p["status"] == "conflict")["diff_a"]


async def test_two_people_cannot_overwrite_each_others_decision(world: World) -> None:
    client = await world.sign_up("ana@example.com")
    _, url = await add(world, client)
    idx = (await the_conflict(client, url))["idx"]
    answers = await asyncio.gather(*(decide(client, url, idx, choice) for choice in ("a", "b", "base", "both")))
    assert sorted(r.status_code for r in answers) == [200, 409, 409, 409]
    assert (await client.get(url)).json()["pending"] == 2
    again = await decide(client, url, idx, "b", revision=1)
    assert again.json()["passage"]["decided_by"] == "ana@example.com" and again.json()["merge"]["pending"] == 2


async def test_a_decision_and_the_final_version_never_cross(world: World) -> None:
    client = await world.sign_up("ana@example.com")
    _, url = await add(world, client)
    idx = (await the_conflict(client, url))["idx"]
    await decide_all(client, url)
    finals = [client.post(f"{url}/finalize") for _ in range(3)]
    late, *results = await asyncio.gather(decide(client, url, idx, "b", revision=1), *finals)
    assert sorted(r.status_code for r in results) == [200, 409, 409]
    text = (await client.get(f"{url}/export")).text
    assert ("$25" in text) == (late.status_code == 200)


async def test_wrong_decisions(world: World) -> None:
    client = await world.sign_up("ana@example.com")
    _, url = await add(world, client)
    idx = (await the_conflict(client, url))["idx"]
    assert (await decide(client, url, idx, "combined")).status_code == 409
    assert (await decide(client, url, 0, "a")).status_code == 409
    assert (await decide(client, url, idx, "custom")).status_code == 422
    assert (await decide(client, url, idx, "maybe")).status_code == 422
    assert (await decide(client, url, 9_999)).status_code == 404
    assert (await client.post(f"{url}/passages/0/explain")).status_code == 409


async def test_explanations_are_checked_and_decide_nothing(world: World) -> None:
    client = await world.sign_up("ana@example.com")
    world.model.answers = [ANSWER | {"evidence": [*ANSWER["evidence"], {"version": "b", "quote": "invented"}]}]
    _, url = await add(world, client, explain_conflicts=True)
    conflict = await the_conflict(client, url)
    assert conflict["explain_status"] == "ready" and conflict["choice"] is None
    assert len(conflict["explanation"]["evidence"]) == len(conflict["explanation"]["problems"]) == 1
    assert "$25" in world.model.prompts[0] and "Taxis" not in world.model.prompts[0]


async def test_without_ai_the_merge_works_and_says_why(world: World) -> None:
    client = await world.sign_up("ana@example.com")
    merge, url = await add(world, client, explain_conflicts=True)
    assert merge["status"] == "review" and merge["pending"] == 3
    conflict = await the_conflict(client, url)
    assert conflict["explain_status"] == "failed" and "not switched on" in conflict["explain_error"]
    explain = f"{url}/passages/{conflict['idx']}/explain"
    world.model.answers = [Unavailable("The AI service is busy.")]
    assert (await client.post(explain)).json()["explain_status"] == "working"
    assert (await client.post(explain)).status_code == 409
    await world.work()
    assert (await the_conflict(client, url))["explain_error"] == "The AI service is busy."


async def test_only_some_conflicts_are_explained_without_asking(world: World) -> None:
    client = await world.sign_up("ana@example.com")
    versions = {
        key: "\n\n".join(f"Fee {i} for this service is {fee} dollars per month." for i in range(25))
        for key, fee in (("base", 10), ("a", 20), ("b", 30))
    }
    merge, _ = await add(world, client, **versions, explain_conflicts=True)
    assert merge["pending"] == 25 and "20 of 25 conflicts" in merge["notice"] and len(world.model.prompts) == 20


async def test_documents_that_cannot_be_merged(world: World) -> None:
    client = await world.sign_up("ana@example.com")
    bad = (
        {"a": " "}, {"title": " "}, {"title": "a\x00"}, {"base": "x\x00"}, {"b": "x" * 1_000_001}, {"name_a": "x" * 81},
    )
    for changes in bad:
        assert (await client.post(BASE, json=DOCUMENTS | changes)).status_code == 422
    merge, url = await add(world, client, base="- x\n" * 3_001)
    assert merge["status"] == "failed" and "Split it" in merge["error"]
    assert (await client.get(f"{url}/export")).status_code == 409
    assert (await client.post(f"{url}/finalize")).status_code == 409


async def test_jobs_that_keep_failing_are_reported(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("ana@example.com")
    _, url = await add(world, client)
    idx = (await the_conflict(client, url))["idx"]
    world.model.answers = [RuntimeError("bug")] * MAX_ATTEMPTS
    await client.post(f"{url}/passages/{idx}/explain")

    async def crash(*_: object) -> None:
        raise RuntimeError("bug")

    monkeypatch.setattr("foundation.infrastructure.limited.LimitedProcess.run", crash)
    broken = (await client.post(BASE, json=DOCUMENTS)).json()
    for _ in range(MAX_ATTEMPTS * 2):
        assert await world.worker.run_one()
        async with world.services.database.transaction() as db:
            await db.execute("UPDATE jobs SET run_at = now() WHERE failed_at IS NULL")
    assert "app failed" in (await the_conflict(client, url))["explain_error"]
    after = (await client.get(f"{BASE}/{broken['id']}")).json()
    assert after["status"] == "failed" and "app failed" in after["error"]


async def test_customers_cannot_reach_each_other(world: World) -> None:
    ann, bob = await world.sign_up("ann@example.com"), await world.sign_up("bob@example.com")
    _, url = await add(world, ann)
    idx = (await the_conflict(ann, url))["idx"]
    attempts = [
        bob.get(url), bob.delete(url), bob.get(f"{url}/passages"), bob.get(f"{url}/passages/{idx}"),
        decide(bob, url, idx), bob.post(f"{url}/passages/{idx}/explain"), bob.post(f"{url}/finalize"),
        bob.get(f"{url}/history"), bob.get(f"{url}/export"),
    ]
    assert [r.status_code for r in await asyncio.gather(*attempts)] == [404] * len(attempts)
    assert (await bob.get(BASE)).json() == []


async def test_the_database_itself_separates_customers(world: World) -> None:
    await add(world, await world.sign_up("ana@example.com"))
    async with world.services.database.transaction() as db:
        for name in ("merges", "segments", "history"):
            row = await (await db.execute(f"SELECT count(*) AS n FROM doc_version_merger_{name}")).fetchone()
            assert row["n"] == 0


async def test_paging_and_plan_limit(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("ana@example.com")
    monkeypatch.setitem(PLANS, "free", PLANS["free"].__class__(**{**vars(PLANS["free"]), "storage_items": 3}))
    answers = await asyncio.gather(*(client.post(f"{BASE}/example") for _ in range(5)))
    assert sorted(r.status_code for r in answers) == [202, 202, 202, 402, 402]
    first = (await client.get(f"{BASE}?limit=2")).json()
    rest = (await client.get(f"{BASE}?limit=2&before={first[-1]['id']}")).json()
    assert len({m["id"] for m in first + rest}) == 3 and len(rest) == 1
    history = f"{BASE}/{first[0]['id']}/history"
    assert (await client.get(history)).json()[0]["action"] == "created"
