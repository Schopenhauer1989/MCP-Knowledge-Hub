from tests.test_candidate_review import candidate, submit
from tests.test_local_api import listening
from tests.test_question_generation import answer
from tests.test_question_generation import endpoint as endpoint
from tests.test_search_snapshot import cli
from tests.test_stdio import configure, publish


def approve(api, item):
    detail = api.get(f"candidates/{item['candidate_id']}").json()
    check = (
        {"originals": detail["originals"]}
        if item["answerable"]
        else {"no_answer": detail["scope"]}
    )
    result = submit(api, item, "approve", **check)
    assert result.is_success
    return result.json()


def test_tuning_set_tracks_the_approved_scope_per_question(tmp_path):
    configure(tmp_path, allowed=("demo", "other"))
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        positive = approve(api, candidate(api))
        negative = approve(api, candidate(api, "no_answer"))
        filtered = approve(
            api, candidate(api, "no_answer", filters={"source_key": "guide.txt"})
        )
        pending = candidate(api)
        path = "tuning-set?collection=demo"
        result = api.get(path)
        assert result.is_success and result.headers["cache-control"] == "no-store"
        assert result.json()["usable"] == [positive, negative, filtered]
        assert result.json()["excluded"] == [
            {"candidate_id": pending["candidate_id"], "reason": "pending"}
        ]
    publish(tmp_path, "other", guide="hello world")
    other = cli(tmp_path, "candidate", "tuning-set", "--collection", "other")
    assert other["usable"] == []
    assert {item["reason"] for item in other["excluded"]} == {"collection_changed"}
    publish(tmp_path, notes="added")
    with listening(tmp_path) as api:
        after = api.get(path).json()
        assert after["usable"] == [positive, filtered]
        detail = api.get(f"candidates/{negative['candidate_id']}").json()
        assert detail["invalid_reason"] == "scope_changed"
        assert after["excluded"][0] == {
            "candidate_id": negative["candidate_id"],
            "reason": "scope_changed",
        }
    publish(tmp_path, guide="updated")
    after = cli(tmp_path, "candidate", "tuning-set", "--collection", "demo")
    assert after["usable"] == []
    assert [entry["reason"] for entry in after["excluded"]] == [
        "evidence_changed",
        "scope_changed",
        "scope_changed",
        "pending",
    ]


def test_withdrawal_after_cleanup_expires_old_consent_and_preserves_the_mark(tmp_path):
    from datetime import UTC, datetime, timedelta

    from mcp_knowledge_hub.observability.history import TraceHistory
    from tests.test_evaluation_consent import mark

    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        record = mark(api)
        path = f"feedback/{record['feedback_id']}/candidate"
        draft = {"query": "sentinel", "filters": {}}
        old = dict(draft, confirm=api.post(path, json=draft).json()["confirmation"])
        approved = approve(api, api.post(path, json=old).json())
    TraceHistory(tmp_path / "data").cleanup(
        retention_days=1, now=datetime.now(UTC) + timedelta(days=2)
    )
    key = approved["candidate_id"]
    with listening(tmp_path) as api:
        assert api.get("feedback").json() == [record]
        assert api.get("tuning-set?collection=demo").json()["usable"] == [approved]
        request = {"contribution_id": key}
        result = api.post(f"candidates/{key}/withdraw", json=request)
        assert result.is_success
        preview = result.json()
        assert preview["effect"] == "delete" and preview["reason"] == "only_source"
        assert preview["manage_exported_copies"] and not preview["confirmed"]
        assert api.get("candidates").json() == [approved]
        assert (
            api.post(
                f"candidates/{key}/withdraw", json=dict(request, confirm="stale")
            ).status_code
            == 409
        )
    configure(tmp_path, allowed=())
    assert cli(
        tmp_path,
        "candidate",
        "withdraw",
        key,
        key,
        "--confirm",
        preview["confirmation"],
        code=1,
    ) == {"code": "ACCESS_DENIED"}
    configure(tmp_path)
    assert (
        cli(tmp_path, "feedback", "diagnose", record["feedback_id"])["status"]
        == "not_found"
    )
    withdrawn = cli(
        tmp_path,
        "candidate",
        "withdraw",
        key,
        key,
        "--confirm",
        preview["confirmation"],
    )
    assert withdrawn["confirmed"] and "sentinel" not in str(withdrawn)
    with listening(tmp_path) as api:
        assert api.post(path, json=old).status_code == 409
        assert api.get("candidates").json() == []
        assert api.get(f"candidates/{key}").status_code == 404
        assert api.get("tuning-set?collection=demo").json()["usable"] == []
        assert api.get("feedback").json() == [record]
        fresh = api.post(path, json=draft).json()
        assert (
            api.post(path, json=dict(draft, confirm=fresh["confirmation"])).json()[
                "status"
            ]
            == "pending"
        )


def merge(api, first, other):
    result = submit(
        api,
        first,
        "merge",
        other_id=other["candidate_id"],
        other_revision=other["revision"],
    )
    assert result.is_success
    return result.json()


def test_merged_withdrawal_rebuilds_only_independent_contributions(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        first = candidate(api, query="private first")
        retained = candidate(api, query="retained")
        merged = merge(api, first, retained)
        key = first["candidate_id"]
        path = f"candidates/{key}/withdraw"
        request = {"contribution_id": key}
        stale = api.post(path, json=request).json()
        assert stale["effect"] == "review" and stale["reason"] == "independent_sources"
        approve(api, merged)
        assert (
            api.post(
                path, json=dict(request, confirm=stale["confirmation"])
            ).status_code
            == 409
        )
        independent = approve(api, candidate(api, query="independent"))
    preview = cli(tmp_path, "candidate", "withdraw", key, key)
    with listening(tmp_path) as api:
        result = api.post(path, json=dict(request, confirm=preview["confirmation"]))
        assert result.json()["confirmed"]
    with listening(tmp_path) as api:
        records = api.get("candidates")
        assert "private first" not in records.text
        kept, untouched = records.json()
        assert untouched == independent
        assert kept["candidate_id"] == key and kept["sources"] == retained["sources"]
        assert kept["query"] == "retained" and kept["status"] == "pending"
        assert "verified_scope" not in kept
        assert api.get("tuning-set?collection=demo").json()["usable"] == [independent]
        assert (
            api.post(
                path, json=dict(request, confirm=preview["confirmation"])
            ).status_code
            == 409
        )
        new = candidate(api, query="third")
        combined = merge(api, kept, new)
        edited = submit(
            api,
            combined,
            "edit",
            query="private combined",
            ranges=new["ranges"],
            filters={},
            answerable=True,
        ).json()
        approve(api, edited)
        request = {"contribution_id": new["candidate_id"]}
        preview = api.post(path, json=request).json()
        assert preview["effect"] == "delete" and preview["reason"] == "inseparable"
        assert api.post(
            path, json=dict(request, confirm=preview["confirmation"])
        ).is_success
        assert api.get("candidates").json() == [independent]
        assert api.get("tuning-set?collection=demo").json()["usable"] == [independent]


def test_sync_purges_deleted_evidence_across_edits_and_merges(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        removed = approve(api, candidate(api, query="private primary"))
        marked = candidate(api, "irrelevant", query="private negative")
        mixed = candidate(api, query="private contribution")
    publish(tmp_path, keep="independent")
    with listening(tmp_path) as api:
        document = next(
            d for d in api.get("documents").json() if d["title"] == "keep.txt"
        )
        search = api.post(
            "search",
            json={
                "collection": "demo",
                "query": "independent",
                "filters": {"source_key": "keep.txt"},
            },
        ).json()
        mark = api.post(
            f"traces/{search['trace_id']}/feedback",
            json={
                "kind": "correct",
                "evidence_id": search["context"][0]["evidence_id"],
            },
        ).json()
        assert mark["ranges"][0]["document_id"] == document["document_id"]
        path = f"feedback/{mark['feedback_id']}/candidate"
        draft = {"query": "retained", "filters": {}}
        preview = api.post(path, json=draft).json()
        retained = api.post(
            path, json=dict(draft, confirm=preview["confirmation"])
        ).json()
        merge(api, mixed, retained)
        edited = submit(
            api,
            marked,
            "edit",
            query="private edited",
            ranges=retained["ranges"],
            filters={},
            answerable=True,
        ).json()
        approve(api, edited)
        negative = approve(api, candidate(api, "no_answer", query="uncertain"))
    (tmp_path / "demo/guide.txt").unlink()
    sync = ("sync", "demo", "--collection", "demo")
    cli(tmp_path, *sync, "--dry-run")
    assert "private" in str(cli(tmp_path, "candidate", "list"))
    cli(tmp_path, *sync)
    with listening(tmp_path) as api:
        rows = api.get("candidates")
        assert "private" not in rows.text
        rebuilt, stale = rows.json()
        assert rebuilt["query"] == "retained" and rebuilt["status"] == "pending"
        assert rebuilt["sources"] == retained["sources"]
        assert stale == negative
        assert api.get(f"candidates/{removed['candidate_id']}").status_code == 404
        removed_id = removed["sources"][0]["feedback_id"]
        blocked = api.post(
            f"feedback/{removed_id}/candidate", json={"query": "private", "filters": {}}
        )
        assert blocked.status_code == 409 and blocked.json() == {
            "code": "SOURCE_DELETED"
        }
        result = api.get("tuning-set?collection=demo").json()
        assert result["usable"] == []
        assert {e["candidate_id"]: e["reason"] for e in result["excluded"]} == {
            negative["candidate_id"]: "scope_changed",
            mixed["candidate_id"]: "pending",
            removed["candidate_id"]: "source_deleted",
            edited["candidate_id"]: "source_deleted",
        }
        approve(api, rebuilt)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        assert "private" not in api.get("candidates").text
        assert [
            x["query"] for x in api.get("tuning-set?collection=demo").json()["usable"]
        ] == ["retained"]
        span = removed["ranges"][0]
        trace = removed["sources"][0]["trace_id"]
        assert (
            api.get(
                f"traces/{trace}/documents/{span['document_id']}",
                params={"document_version_id": span["document_version_id"]},
            ).status_code
            == 404
        )


def test_delete_purges_uncited_model_inputs_and_keeps_independent_positive(
    tmp_path, endpoint
):
    def cite_one(prompt):
        result = answer(prompt)
        question = result["questions"][0]
        question["evidence"] = question["evidence"][:1]
        return result

    _, handler = endpoint
    handler.respond = staticmethod(cite_one)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        independent = approve(api, candidate(api))
    publish(tmp_path, notes="uncited")
    with listening(tmp_path) as api:
        docs = sorted(api.get("documents").json(), key=lambda d: d["title"])
        guide, notes = docs
        request = {
            "collection": "demo",
            "language": "en",
            "kind": "keyword",
            "count": 1,
            "selections": [
                {k: d[k] for k in ("document_id", "document_version_id")} for d in docs
            ],
        }
        preview = api.post("candidate-generations", json=request).json()
        request["confirm"] = preview["confirmation"]
        assert api.post("candidate-generations", json=request).json()["accepted"] == 1
        generated = approve(api, api.get("candidates").json()[-1])
        assert [r["document_id"] for r in generated["ranges"]] == [guide["document_id"]]
        assert api.get("tuning-set?collection=demo").json()["usable"] == [
            independent,
            generated,
        ]
        result = api.request(
            "DELETE",
            "documents/" + notes["document_id"],
            json={
                "confirm": True,
                "generation": notes["generation"],
                "document_version_id": notes["document_version_id"],
            },
        )
        assert result.is_success
        assert api.post("candidate-generations", json=request).is_error
        assert api.get("candidates").json() == [independent]
        assert api.get("tuning-set?collection=demo").json()["usable"] == [independent]
    assert cli(tmp_path, "candidate", "list") == [independent]


def test_withdrawal_after_later_merge_removes_only_the_joint_edit(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        first = candidate(api, query="private first")
        second = candidate(api, query="private second")
        combined = merge(api, first, second)
        edit = submit(
            api,
            combined,
            "edit",
            query="private joint",
            ranges=first["ranges"],
            filters={},
            answerable=True,
        ).json()
        independent = candidate(api, query="independent")
        approved = approve(api, merge(api, edit, independent))
        key = approved["candidate_id"]
        path = f"candidates/{key}/withdraw"
        request = {"contribution_id": second["candidate_id"]}
        preview = api.post(path, json=request).json()
        assert preview["effect"] == "review"
        assert preview["removed_ids"] == [first["candidate_id"], second["candidate_id"]]
        assert api.post(
            path, json=dict(request, confirm=preview["confirmation"])
        ).is_success
    with listening(tmp_path) as api:
        records = api.get("candidates")
        assert "private" not in records.text
        [kept] = records.json()
        assert kept["status"] == "pending" and kept["query"] == "independent"
        assert kept["sources"] == independent["sources"]
        assert api.get("tuning-set?collection=demo").json()["usable"] == []


def test_delete_purges_no_answer_question_naming_the_source(tmp_path):
    configure(tmp_path)
    publish(tmp_path, confidential="hello")
    with listening(tmp_path) as api:
        private = approve(
            api,
            candidate(
                api,
                "no_answer",
                query="private",
                filters={"source_key": "confidential.txt"},
            ),
        )
        independent = approve(api, candidate(api, "no_answer", query="general"))
    (tmp_path / "demo/confidential.txt").unlink()
    cli(tmp_path, "sync", "demo", "--collection", "demo")
    with listening(tmp_path) as api:
        assert api.get("candidates").json() == [independent]
        assert api.get(f"candidates/{private['candidate_id']}").status_code == 404
        tuning = api.get("tuning-set?collection=demo").json()
        assert {e["candidate_id"]: e["reason"] for e in tuning["excluded"]} == {
            private["candidate_id"]: "source_deleted",
            independent["candidate_id"]: "scope_changed",
        }
