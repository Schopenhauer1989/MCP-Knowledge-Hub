import json
import subprocess

import pytest

from mcp_knowledge_hub.application.candidates import make_candidate
from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts.candidates import CandidateDraft, ModelSource
from tests.test_evaluation_consent import mark
from tests.test_local_api import listening
from tests.test_search_snapshot import cli
from tests.test_stdio import configure, publish


def candidate(api, kind="correct", query="where is the guide?", filters=None):
    record = mark(api, kind)
    path = f"feedback/{record['feedback_id']}/candidate"
    draft = {"query": query, "filters": filters or {}}
    preview = api.post(path, json=draft).json()
    return api.post(path, json=dict(draft, confirm=preview["confirmation"])).json()


def review(root, item, action, code=0, /, **fields):
    result = subprocess.run(
        ["knowledge-hub", "candidate", "review", item["candidate_id"]],
        cwd=root,
        input=json.dumps({"revision": item["revision"], "action": action, **fields}),
        text=True,
        capture_output=True,
        timeout=20,
    )
    assert result.returncode == code, result
    return json.loads(result.stdout)


def submit(api, item, action, **fields):
    return api.post(
        f"candidates/{item['candidate_id']}/review",
        json={"revision": item["revision"], "action": action, **fields},
    )


def test_review_rejects_stale_decisions_from_the_other_client(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        pending = candidate(api)
        malformed = {**pending, "revision": True}
        assert submit(api, malformed, "reject").status_code == 422
    changes = dict(
        query="new question", filters={}, answerable=True, ranges=pending["ranges"]
    )
    corrected = review(tmp_path, pending, "edit", **changes)
    assert corrected["query"] == changes["query"]
    with listening(tmp_path) as api:
        assert (
            submit(api, pending, "edit", **dict(changes, query="stale")).status_code
            == 409
        )
        assert api.get("candidates").json() == [corrected]
        returned = submit(api, corrected, "request_info").json()
        assert returned["status"] == "needs_info"
        assert returned["sources"] == pending["sources"]


def seed_model(root, example, *, document_ids=()):
    draft = CandidateDraft.model_validate(
        {
            **{
                k: example[k]
                for k in ("collection", "query", "filters", "ranges", "answerable")
            },
            "sources": [
                ModelSource(
                    job_id="generated",
                    model_id="synthetic",
                    batch=1,
                    document_ids=document_ids,
                )
            ],
        }
    )
    config = resolve_config(root / "config.yaml", cli={"workspace": str(root / "data")})
    with (
        Registry(config) as registry,
        registry.workspace() as workspace,
        workspace.feedback() as store,
    ):
        store.add_candidate(make_candidate(draft))


@pytest.mark.parametrize("source", ["feedback", "model"])
def test_each_source_requires_fresh_verification_of_every_passage(tmp_path, source):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        example = candidate(api)
    if source == "model":
        seed_model(tmp_path, example)
    with listening(tmp_path) as api:
        pending = api.get("candidates").json()[-1]
        assert pending["status"] == "pending"
        assert pending["sources"][0]["kind"] == source
        rejected = submit(api, pending, "reject").json()
        assert rejected["status"] == "rejected"
        waiting = submit(api, rejected, "request_info").json()
        assert waiting["status"] == "needs_info"
        assert submit(api, waiting, "approve").status_code == 409
        [span] = waiting["ranges"]
        ranges = [dict(span, end=5), dict(span, start=6)]
        fields = dict(
            query="what greeting?",
            filters={"source_key": "guide.txt"},
            answerable=True,
            ranges=ranges,
        )
        edited = submit(api, waiting, "edit", **fields).json()
        assert edited["status"] == "pending"
        assert edited["sources"] == pending["sources"]
        assert all(edited[key] == value for key, value in fields.items())
        detail = api.get(f"candidates/{edited['candidate_id']}").json()
        assert detail["candidate"] == edited
        assert detail["originals"] == ["hello", "world"]
        for originals in [["hello"], ["hello", "wrong"]]:
            assert (
                submit(api, edited, "approve", originals=originals).status_code == 409
            )
        approved = submit(api, edited, "approve", originals=detail["originals"]).json()
        assert approved["status"] == "approved"
        assert submit(api, edited, "edit", **fields).status_code == 409
        corrected = submit(api, approved, "edit", **dict(fields, query="who?")).json()
        assert corrected["status"] == "pending"
    assert (
        cli(tmp_path, "candidate", "show", corrected["candidate_id"])["candidate"]
        == corrected
    )


def test_no_answer_requires_explicit_confirmation_of_the_current_filtered_corpus(
    tmp_path,
):
    configure(tmp_path)
    publish(tmp_path, guide="hello world", other="notes")
    with listening(tmp_path) as api:
        filters = {"source_key": "guide.txt"}
        item = candidate(api, "no_answer", filters=filters)
        path = f"candidates/{item['candidate_id']}"
        scope = api.get(path).json()["scope"]
        assert scope["collection"] == "demo"
        assert scope["filters"] == filters
        assert len(scope["versions"]) == 1
        assert submit(api, item, "approve").status_code == 409
        for bad in [dict(scope, filters={}), dict(scope, collection="other")]:
            assert submit(api, item, "approve", no_answer=bad).status_code == 409
        assert (
            submit(
                api, item, "approve", no_answer=scope, originals=["hello"]
            ).status_code
            == 409
        )
    publish(tmp_path, guide="replaced")
    with listening(tmp_path) as api:
        assert submit(api, item, "approve", no_answer=scope).status_code == 409
        current = api.get(path).json()["scope"]
    approved = review(tmp_path, item, "approve", no_answer=current)
    assert approved["status"] == "approved"
    assert approved["verified_scope"] == current


def test_supplement_needs_active_evidence_within_search_filters(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world " * 150)
    with listening(tmp_path) as api:
        negative = candidate(api, "irrelevant")
        assert submit(api, negative, "approve").status_code == 409
        search = api.post(
            "search", json={"query": "hello", "collection": "demo"}
        ).json()
        hit = search["context"][0]
        assert len(hit["chunk_ids"]) > 1
        chunk_filter = {"chunk_id": hit["chunk_ids"][0]}
        filtered = api.post(
            "search",
            json={"query": "hello", "collection": "demo", "filters": chunk_filter},
        ).json()
        [selected] = filtered["context"]
        start = 0 if selected["source_ranges"][0]["start"] else 12 * 149
        span = dict(candidate(api)["ranges"][0], start=start, end=start + 5)
        fields = dict(query="where?", answerable=True, ranges=[span], filters={})
        for bad in [dict(fields, answerable=False), dict(fields, ranges=[])]:
            assert submit(api, negative, "edit", **bad).status_code == 409
        restricted = dict(fields, filters=chunk_filter)
        edited = submit(api, negative, "edit", **restricted).json()
        assert submit(api, edited, "approve", originals=["hello"]).status_code == 409
        edited = submit(api, edited, "edit", **fields).json()
        assert edited["status"] == "pending"
        assert api.get(f"candidates/{edited['candidate_id']}").json()["originals"] == [
            "hello"
        ]
    publish(tmp_path, guide="hello again")
    assert review(tmp_path, edited, "approve", 1, originals=["hello"]) == {
        "code": "UNVERIFIED"
    }


def test_duplicate_and_similar_questions_can_remain_independent_or_merge(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        first = candidate(api)
        duplicate = candidate(api)
        near = candidate(api, query="Where's the guide?")
        unrelated = candidate(api, query="When do we go?")
        detail = api.get(f"candidates/{first['candidate_id']}").json()
        assert set(detail["similar"]) == {
            duplicate["candidate_id"],
            near["candidate_id"],
        }
        approved = submit(api, first, "approve", originals=["hello world"]).json()
        assert approved["status"] == "approved"
        assert api.get("candidates").json() == [approved, duplicate, near, unrelated]
        rejected = submit(api, duplicate, "reject").json()
        merge = {
            "other_id": duplicate["candidate_id"],
            "other_revision": duplicate["revision"],
        }
        assert submit(api, approved, "merge", **merge).status_code == 409
        merge["other_revision"] = rejected["revision"]
        merged = submit(api, approved, "merge", **merge).json()
        assert merged["status"] == "pending"
        assert "verified_scope" not in merged
        assert merged["sources"] == first["sources"] + duplicate["sources"]
        assert not merged["conflicts"]
        assert not merged["inseparable"]
        assert api.get("candidates").json() == [merged, near, unrelated]
        for source in merged["sources"]:
            assert api.delete(f"feedback/{source['feedback_id']}").status_code == 409


def test_merge_preserves_contributions_and_requires_resolving_conflicts(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        example = candidate(api, query="What is the greeting?")
        negative = candidate(api, "no_answer", filters={"source_key": "guide.txt"})
    seed_model(tmp_path, example)
    model = cli(tmp_path, "candidate", "list")[-1]
    merged = review(
        tmp_path,
        model,
        "merge",
        other_id=negative["candidate_id"],
        other_revision=negative["revision"],
    )
    assert merged["status"] == "needs_info"
    assert set(merged["conflicts"]) == {"answerable", "ranges", "filters"}
    assert merged["sources"] == model["sources"] + negative["sources"]
    for saved, original in zip(merged["contributions"], [model, negative], strict=True):
        for key in (
            "candidate_id",
            "query",
            "filters",
            "ranges",
            "sources",
            "answerable",
        ):
            assert saved[key] == original[key]
    with listening(tmp_path) as api:
        assert (
            submit(api, merged, "approve", originals=["hello world"]).status_code == 409
        )
        resolved = submit(
            api,
            merged,
            "edit",
            query="Where is the greeting?",
            filters={},
            ranges=model["ranges"],
            answerable=True,
        ).json()
        assert resolved["status"] == "pending"
        assert not resolved["conflicts"]
        assert resolved["inseparable"]
        assert resolved["contributions"] == merged["contributions"]
        assert (
            submit(api, resolved, "approve", originals=["hello world"]).json()["status"]
            == "approved"
        )
