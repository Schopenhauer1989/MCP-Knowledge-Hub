from tests.test_bounded_ask import chat as chat
from tests.test_candidate_review import candidate, submit
from tests.test_evaluate_cli import HIT
from tests.test_local_api import listening
from tests.test_search_snapshot import cli
from tests.test_stdio import publish
from tests.test_tuning_set import approve

PERSONAL = ("evaluate", "--personal", "--collection", "demo")


def withdraw_source(api, key):
    path = f"candidates/{key}/withdraw"
    remove = {"contribution_id": key}
    token = api.post(path, json=remove).json()["confirmation"]
    assert api.post(path, json=dict(remove, confirm=token)).is_success


def test_personal_cases_use_only_retrieval_and_explain_exclusions(tmp_path, chat):
    calls, _, _ = chat
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        stale = approve(api, candidate(api, "no_answer"))["candidate_id"]
        positive = approve(api, candidate(api, query="hello private"))["candidate_id"]
        negative = approve(
            api, candidate(api, "no_answer", filters={"source_key": "guide.txt"})
        )["candidate_id"]
        pending = candidate(api)["candidate_id"]
        rejected = submit(api, candidate(api), "reject").json()["candidate_id"]
    generation = publish(tmp_path, added="new")
    report = cli(tmp_path, *PERSONAL)
    assert report["total"] == 5 and report["snapshot_id"] == generation
    assert {i["case_id"]: (i["reason"], i["status"]) for i in report["issues"]} == {
        pending: ("pending", "pending"),
        rejected: ("rejected", "invalid"),
        stale: ("scope_changed", "stale"),
    }
    assert set(report["cases"]) == {positive, negative}
    assert report["quality_exclusions"] == {negative: "unanswerable"}
    assert report["metrics"][HIT]["case_values"] == {positive: 1}
    assert report["metrics"]["custom.answer.abstention_rate"]["n_valid"] == 0
    assert not calls and "hello private" not in str(report)
    one = cli(tmp_path, *PERSONAL, "--case-id", negative)
    assert list(one["cases"]) == [negative] and one["total"] == 1
    assert one["dataset_hash"] != report["dataset_hash"]


def test_personal_job_freezes_selection_on_a_single_snapshot(tmp_path, monkeypatch):
    from threading import Event

    from tests.test_local_api import completed, embedding_service

    entered, release = Event(), Event()
    inputs = []

    def observe(text):
        inputs.extend(text)
        if "hold" in text:
            entered.set()
            release.wait(10)

    with embedding_service(tmp_path, monkeypatch, observe):
        snapshot = publish(tmp_path, guide="hello secret answer")
        with listening(tmp_path) as api:
            first = approve(api, candidate(api, query="hold"))["candidate_id"]
            second = approve(api, candidate(api, query="before"))
            key = second["candidate_id"]
            duplicate = approve(api, candidate(api, query="duplicate"))["candidate_id"]
            inputs.clear()
            body = {
                "collection": "demo",
                "case_ids": [first, key, duplicate, duplicate],
            }
            request = api.post("tuning-set/evaluate", json=body)
            assert request.status_code == 202, request.text
            try:
                assert entered.wait(5)
                waiting = api.post(
                    "tuning-set/evaluate",
                    json={"collection": "demo", "case_ids": [key]},
                )
                assert submit(
                    api,
                    second,
                    "edit",
                    query="after",
                    filters={},
                    ranges=second["ranges"],
                    answerable=True,
                ).is_success
            finally:
                release.set()
            job = completed(api, request)
            assert job["status"] == "succeeded" and job["evaluated"] == 2
            skipped = completed(api, waiting)
            assert (
                skipped["status"] == "failed"
                and skipped["error_code"] == "VERSION_CONFLICT"
            )
            report = api.get("evaluations/" + job["evaluation_id"]).json()
            assert report["snapshot_id"] == snapshot and report["total"] == 4
            assert inputs == ["hold", "before"]
            assert list(report["cases"]) == [first, key]
            assert [(i["case_id"], i["reason"]) for i in report["issues"]] == [
                (duplicate, "duplicate_id"),
                (duplicate, "duplicate_id"),
            ]


def test_ac30_export_only_usable_questions_and_revalidate_after_reload(tmp_path):
    import json

    from tests.test_stdio import configure

    configure(tmp_path, allowed=("demo", "other"))
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        positive = approve(
            api, candidate(api, query="hello", filters={"source_key": "guide.txt"})
        )
        approve(api, candidate(api, "no_answer", query="secret stale"))
        candidate(api, query="secret pending")
    publish(tmp_path, appendix="appendix")
    with listening(tmp_path) as api:
        negative = approve(api, candidate(api, "no_answer", query="where?"))
    path = tmp_path / "personal.jsonl"
    args = ("candidate", "export", "--collection", "demo", str(path))
    preview = cli(tmp_path, *args)
    assert not path.exists()
    assert "secret" not in str(preview)
    assert {issue["reason"] for issue in preview["issues"]} == {
        "pending",
        "scope_changed",
    }
    keys = [positive["candidate_id"], negative["candidate_id"]]
    assert [q["id"] for q in preview["questions"]] == keys
    assert preview["questions"][0]["scope"] == positive["verified_scope"]
    confirmed = (*args, "--confirm", preview["confirmation"])
    cli(tmp_path, *confirmed)
    data = path.read_text()
    assert path.stat().st_mode & 0o077 == 0
    assert "secret" not in data and positive["sources"][0]["feedback_id"] not in data
    assert cli(tmp_path, *confirmed, code=1) == {"code": "FILE_EXISTS"}
    assert path.read_text() == data

    direct = cli(tmp_path, *PERSONAL)
    reload = ("evaluate", "--dataset", str(path), "--collection")
    same = cli(tmp_path, *reload, "demo")
    assert same["dataset_hash"] == direct["dataset_hash"] == preview["dataset_hash"]
    assert same["quality_exclusions"] == direct["quality_exclusions"]
    assert same["metrics"][HIT] == direct["metrics"][HIT]
    for key in keys:
        for field in ("request", "annotation", "stages"):
            assert same["cases"][key][field] == direct["cases"][key][field]
    publish(tmp_path, "other", guide="hello world")
    switched = cli(tmp_path, *reload, "other")
    assert not switched["cases"]
    assert [i["reason"] for i in switched["issues"]] == ["collection_changed"] * 2
    publish(tmp_path, extra="new document")
    changed = cli(tmp_path, *reload, "demo")
    assert list(changed["cases"]) == [keys[0]]
    assert changed["issues"][0]["reason"] == "scope_changed"
    assert changed["dataset_hash"] == direct["dataset_hash"]

    first, second = map(json.loads, data.splitlines())
    second["scope"]["collection"] = "other"
    del first["scope"]
    path.write_text(json.dumps(first) + "\n" + json.dumps(second) + "\n")
    altered = cli(tmp_path, *reload, "other")
    assert not altered["cases"] and len(altered["issues"]) == 2
    assert all(i["status"] == "invalid" for i in altered["issues"])


def test_export_confirmation_expires_on_withdrawal_and_download_is_private(
    tmp_path, chat
):
    import json

    from tests.test_local_api import completed
    from tests.test_tuning_set import merge

    calls, _, _ = chat
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        original = candidate(api, query="private primary")
        key = original["candidate_id"]
        approve(api, merge(api, original, candidate(api, query="private merged")))
        kept = approve(api, candidate(api, "no_answer", query="keep"))["candidate_id"]
        path = "tuning-set/export"
        body = {"collection": "demo"}
        preview = api.post(path, json=body)
        assert preview.is_success and preview.headers["cache-control"] == "no-store"
        assert "dataset" not in preview.json()
        withdraw_source(api, key)
        stale = api.post(path, json=dict(body, confirm=preview.json()["confirmation"]))
        assert stale.status_code == 409 and "private" not in stale.text
        fresh = api.post(path, json=body)
        assert "private" not in fresh.text
        assert [q["id"] for q in fresh.json()["questions"]] == [kept]
        subset = dict(body, case_ids=[kept])
        token = api.post(path, json=subset).json()["confirmation"]
        download = api.post(path, json=dict(subset, confirm=token))
        assert download.is_success and download.headers["cache-control"] == "no-store"
        text = download.json()["dataset"]
        assert json.loads(text)["id"] == kept and "private" not in text
        job = completed(api, api.post("evaluations", json=dict(body, dataset=text)))
        report = api.get("evaluations/" + job["evaluation_id"]).json()
        assert list(report["cases"]) == [kept]
        assert not calls
        generic = json.dumps({"id": "manual", "query": "hello", "answerable": False})
        manual = completed(
            api, api.post("evaluations", json=dict(body, dataset=generic))
        )
        assert manual["status"] == "succeeded" and calls


def test_personal_timeouts_do_not_enter_the_score(tmp_path, monkeypatch):
    import time

    import yaml

    from tests.test_local_api import completed, embedding_service

    def delay(text):
        if "slow" in text:
            time.sleep(2)

    with embedding_service(tmp_path, monkeypatch, delay) as config:
        config["retrieval"]["routes"][0].update(timeout_ms=1000, required=True)
        (tmp_path / "config.yaml").write_text(yaml.safe_dump(config))
        publish(tmp_path, guide="hello")
        with listening(tmp_path) as api:
            valid = approve(api, candidate(api, query="hello"))["candidate_id"]
            failed = approve(api, candidate(api, query="slow"))["candidate_id"]
            job = completed(
                api, api.post("tuning-set/evaluate", json={"collection": "demo"})
            )
            assert job["status"] == "succeeded" and job["evaluated"] == 2
            report = api.get("evaluations/" + job["evaluation_id"]).json()
            assert report["cases"][failed]["reason"] == "TIMEOUT"
            assert report["quality_exclusions"] == {failed: "timeout"}
            assert report["metrics"][HIT]["case_values"] == {valid: 1}


def test_packaged_groups_never_consume_the_personal_set(tmp_path):
    import shutil

    from mcp_knowledge_hub.bootstrap.showcase import stage_evaluation
    from mcp_knowledge_hub.showcase import SHOWCASE_ROOT
    from tests.test_diagnostics import invoke
    from tests.test_stdio import configure

    configure(tmp_path)
    shutil.copytree(SHOWCASE_ROOT / "git" / "en", tmp_path / "corpus" / "en")
    invoke(tmp_path, "ingest", "corpus", "--collection", "demo")
    stage_evaluation(tmp_path / "data", "git", "en")
    with listening(tmp_path) as api:
        personal = approve(api, candidate(api, "no_answer"))["candidate_id"]
    for split, expected in (("tuning", 20), ("acceptance", 10)):
        report = invoke(tmp_path, "evaluate", "--showcase", split)
        assert report["total"] == expected and not report["issues"]
        assert personal not in report["cases"]
        assert report["showcase"]["split"] == split
        assert len(report["showcase"]["groups"]) == 5


def test_withdrawal_stops_pinned_question_before_retrieval(tmp_path, monkeypatch):
    from threading import Event

    from tests.test_local_api import completed, embedding_service
    from tests.test_tuning_set import merge

    entered, release = Event(), Event()
    inputs = []

    def observe(text):
        inputs.extend(text)
        if "hold" in text:
            entered.set()
            release.wait(10)

    with embedding_service(tmp_path, monkeypatch, observe):
        publish(tmp_path, guide="hello world")
        with listening(tmp_path) as api:
            first = approve(api, candidate(api, query="hold"))["candidate_id"]
            private = candidate(api, query="withdrawn")
            key = private["candidate_id"]
            approve(api, merge(api, private, candidate(api, query="independent")))
            inputs.clear()
            request = api.post(
                "tuning-set/evaluate",
                json={"collection": "demo", "case_ids": [first, key]},
            )
            try:
                assert entered.wait(5)
                withdraw_source(api, key)
                approve(api, api.get(f"candidates/{key}").json()["candidate"])
            finally:
                release.set()
            job = completed(api, request)
            assert inputs == ["hold"]
            assert job["status"] == "failed" and job["error_code"] == "VERSION_CONFLICT"


def test_cli_rechecks_collection_before_each_personal_question(tmp_path, monkeypatch):
    import yaml

    from tests.test_local_api import embedding_service

    inputs = []

    def observe(text):
        inputs.extend(text)
        if "first" in text:
            config["retrieval"]["allowed_collections"] = []
            (tmp_path / "config.yaml").write_text(yaml.safe_dump(config))

    with embedding_service(tmp_path, monkeypatch, observe) as config:
        publish(tmp_path, guide="hello world")
        with listening(tmp_path) as api:
            first = approve(api, candidate(api, query="first"))["candidate_id"]
            second = approve(api, candidate(api, query="private"))["candidate_id"]
        inputs.clear()
        result = cli(
            tmp_path, *PERSONAL, "--case-id", first, "--case-id", second, code=2
        )
        assert inputs == ["first"]
        assert "private" not in str(result)


def test_withdrawal_during_embedding_stops_personal_rerank(tmp_path, monkeypatch, chat):
    import yaml

    from tests.test_local_api import completed, embedding_service

    calls, handler, _ = chat
    handler.respond = staticmethod(lambda prompt: list(prompt["candidates"]))
    profile = tmp_path / "config.yaml"
    endpoint = yaml.safe_load(profile.read_text())["providers"]["llm"]["chat"][
        "endpoint"
    ]

    def withdraw(text):
        if "withdrawn" in text:
            withdraw_source(api, key)

    with embedding_service(tmp_path, monkeypatch, withdraw) as config:
        config["active"]["reranker"] = "judge"
        config["providers"]["reranker"] = {
            "judge": {
                "provider": "llm",
                "endpoint": endpoint,
                "model_ref": "fixture",
                "api_key_env": "HUB_EMBED_KEY",
            }
        }
        config["retrieval"]["reranker"] = {"enabled": True, "on_error": "fallback"}
        profile.write_text(yaml.safe_dump(config))
        publish(tmp_path, guide="hello world")
        with listening(tmp_path) as api:
            key = approve(api, candidate(api, query="withdrawn"))["candidate_id"]
            assert calls
            calls.clear()
            job = completed(
                api, api.post("tuning-set/evaluate", json={"collection": "demo"})
            )
            assert not calls
            assert job["status"] == "failed" and job["error_code"] == "VERSION_CONFLICT"


def test_export_survives_withdrawal_but_cannot_retry_after_collection_revocation(
    tmp_path, monkeypatch
):
    import time

    import yaml

    from tests.test_local_api import embedding_service

    inputs = []
    profile = tmp_path / "config.yaml"

    def observe(text):
        inputs.extend(text)
        if "private" in text and len(inputs) == 1:
            config["retrieval"]["allowed_collections"] = []
            profile.write_text(yaml.safe_dump(config))
            time.sleep(2)

    with embedding_service(tmp_path, monkeypatch, observe) as config:
        config["retrieval"]["routes"][0].update(timeout_ms=1000, required=True)
        profile.write_text(yaml.safe_dump(config))
        publish(tmp_path, guide="hello")
        with listening(tmp_path) as api:
            key = approve(api, candidate(api, query="private"))["candidate_id"]
            body = {"collection": "demo"}
            path = "tuning-set/export"
            body["confirm"] = api.post(path, json=body).json()["confirmation"]
            copy = tmp_path / "copy.jsonl"
            copy.write_text(api.post(path, json=body).json()["dataset"])
            withdraw_source(api, key)
        inputs.clear()
        args = ("evaluate", "--dataset", str(copy), "--collection", "demo", "--retry")
        cli(tmp_path, *args, code=2)
        assert inputs == ["private"]
