import json
import subprocess
from concurrent.futures import ThreadPoolExecutor

from tests.redaction import assert_redacted
from tests.test_local_api import listening
from tests.test_search_snapshot import cli
from tests.test_stdio import configure, publish


def mark(api, kind="correct"):
    result = api.post("search", json={"collection": "demo", "query": "hello"}).json()
    data = {"kind": kind}
    if kind != "no_answer":
        data["evidence_id"] = result["context"][0]["evidence_id"]
    return api.post(f"traces/{result['trace_id']}/feedback", json=data).json()


def test_preview_and_cancel_leave_no_candidate(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        record = mark(api)
        assert api.get("candidates").json() == []
        path = f"feedback/{record['feedback_id']}/candidate"
        request = {"query": "where?", "filters": {"source_key": "guide.txt"}}
        preview = api.post(path, json=request).json()
        draft = preview["draft"]
        assert draft["collection"] == "demo"
        assert draft["query"] == request["query"]
        assert draft["filters"] == request["filters"]
        assert draft["ranges"] == record["ranges"]
        assert draft["answerable"] is True
        [source] = draft["sources"]
        assert source["kind"] == "feedback"
        assert source["entry"] == "manual"
        assert source["feedback_id"] == record["feedback_id"]
        assert source["trace_id"] == record["trace_id"]
        assert source["snapshot_id"] == record["snapshot_id"]
        assert source["evidence_id"] == record["evidence_id"]
        assert preview["confirmation"]
    with listening(tmp_path) as api:
        assert api.get("candidates").json() == []
        assert api.delete(f"feedback/{record['feedback_id']}").json() == record


def test_confirmation_is_bound_to_the_preview_and_survives_restart(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        record = mark(api)
        path = f"feedback/{record['feedback_id']}/candidate"
        request = {"query": "hello", "filters": {}, "entry": "playground"}
        preview = api.post(path, json=request).json()
        assert preview["draft"]["sources"][0]["entry"] == "playground"
        consent = dict(request, confirm=preview["confirmation"])
        for changed in [{"filters": None}, {"query": "different"}, {"entry": "manual"}]:
            assert api.post(path, json=consent | changed).status_code == 409
        assert api.get("candidates").json() == []
        with ThreadPoolExecutor(2) as pool:
            saved, repeated = pool.map(lambda _: api.post(path, json=consent), range(2))
        assert saved.is_success and repeated.json() == saved.json()
        candidate = saved.json()
        assert candidate["status"] == "pending"
        assert candidate["filters"] == {}
        assert candidate["candidate_id"] != record["feedback_id"]
    with listening(tmp_path) as api:
        assert api.post(path, json=consent).json() == candidate
        assert api.get("candidates").json() == [candidate]
        assert api.delete(f"feedback/{record['feedback_id']}").status_code == 409
        assert api.get("feedback").json() == [record]
        modified = {"query": "changed", "filters": {}}
        second = api.post(path, json=modified).json()
        assert (
            api.post(
                path, json=dict(modified, confirm=second["confirmation"])
            ).status_code
            == 409
        )
        assert api.get("candidates").json() == [candidate]


def test_missing_fields_and_negative_marks_need_supplementation(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        for kind, request in [
            ("correct", {"filters": {}}),
            ("correct", {"query": "missing filters"}),
            ("irrelevant", {"query": "negative only", "filters": {}}),
            ("no_answer", {"query": "none?", "filters": {}}),
        ]:
            record = mark(api, kind)
            path = f"feedback/{record['feedback_id']}/candidate"
            preview = api.post(path, json=request).json()
            candidate = api.post(
                path, json=dict(request, confirm=preview["confirmation"])
            ).json()
            if kind == "no_answer":
                assert candidate["status"] == "pending"
                assert candidate["answerable"] is False
            else:
                assert candidate["status"] == "needs_info"
            if kind == "irrelevant":
                assert candidate.get("answerable") is None
            assert candidate.get("filters") == request.get("filters")
            assert candidate.get("query") == request.get("query")


def test_cli_requires_explicit_confirmation_and_keeps_sensitive_input_local(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    query, value = "private question", "private filter"
    request = {"query": query, "filters": {"source_key": value}}
    secrets = (query, value)
    with listening(tmp_path) as api:
        record = mark(api)
        path = f"feedback/{record['feedback_id']}/candidate"
        failure = api.post(path, json=dict(request, status="approved"))
        assert failure.status_code == 422
        assert_redacted(failure.text, sentinels=secrets)

    def invoke(payload, *args, code=0):
        result = subprocess.run(
            [
                "knowledge-hub",
                "candidate",
                "from-feedback",
                record["feedback_id"],
                *args,
            ],
            input=json.dumps(payload),
            cwd=tmp_path,
            text=True,
            capture_output=True,
            timeout=20,
        )
        assert result.returncode == code, result
        assert_redacted(result.stderr, sentinels=secrets)
        if code:
            assert_redacted(result.stdout, sentinels=secrets)
        return json.loads(result.stdout)

    preview = invoke(request)
    token = preview["confirmation"]
    assert preview["draft"]["query"] == query
    assert preview["draft"]["filters"] == request["filters"]
    assert invoke(dict(request, confirm=token), code=1) == {"code": "INVALID_ARGUMENT"}
    assert cli(tmp_path, "candidate", "list") == []
    saved = invoke(request, "--confirm", token)
    assert cli(tmp_path, "candidate", "list") == [saved]
    (tmp_path / "pending.jsonl").write_text(json.dumps(saved) + "\n")
    report = cli(
        tmp_path, "evaluate", "--dataset", "pending.jsonl", "--collection", "demo"
    )
    assert report["total"] == 1 and not report["cases"]
    assert_redacted(report, sentinels=secrets)
    assert cli(tmp_path, "feedback", "delete", record["feedback_id"], code=1) == {
        "code": "FEEDBACK_ALREADY_LINKED"
    }
    cli(tmp_path, "trace", "export", "trace.jsonl")
    cli(tmp_path, "diagnostics", "export", "--confirm")
    assert_redacted(
        (tmp_path / "trace.jsonl").read_text(),
        (tmp_path / "diagnostics.json").read_text(),
        cli(tmp_path, "feedback", "list"),
        sentinels=(*secrets, saved["candidate_id"]),
    )


def test_consent_rechecks_access_and_does_not_cache_private_data(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        record = mark(api)
        request = {"query": "private question", "filters": {}}
        path = f"feedback/{record['feedback_id']}/candidate"
        response = api.post(path, json=request)
        assert response.headers.get("cache-control") == "no-store"
        consent = dict(request, confirm=response.json()["confirmation"])
        configure(tmp_path, allowed=("other",))
        assert api.post(path, json=consent).status_code == 403
        configure(tmp_path)
        assert api.get("candidates").json() == []
        assert api.post(path, json=consent).is_success
        assert api.get("candidates").headers.get("cache-control") == "no-store"
        configure(tmp_path, allowed=("other",))
        assert api.get("candidates").json() == []
        assert api.post(path, json=consent).status_code == 403
    assert cli(tmp_path, "candidate", "list") == []


def test_candidate_list_declares_model_sources_but_feedback_cannot_claim_one(tmp_path):
    configure(tmp_path)
    with listening(tmp_path) as api:
        contract = api.get("openapi.json").json()
        schemas = contract["components"]["schemas"]
        sources = schemas["ReviewCandidate"]["properties"]["sources"]["items"]
        assert set(sources["discriminator"]["mapping"]) == {"feedback", "model"}
        response = api.post(
            "feedback/unknown/candidate",
            json={
                "sources": [
                    {"kind": "model", "job_id": "fake", "batch": 1, "model_id": "fake"}
                ]
            },
        )
        assert response.status_code == 422
