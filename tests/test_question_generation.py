import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import pytest
import yaml

from tests.redaction import assert_redacted
from tests.test_basic_rag import reply
from tests.test_local_api import listening
from tests.test_stdio import configure, publish


@pytest.fixture
def endpoint(tmp_path):
    with model_endpoint(tmp_path) as service:
        yield service


@contextmanager
def model_endpoint(tmp_path):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        respond = staticmethod(answer)
        usage: dict[str, int] | None = None

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(body)
            result = self.respond(json.loads(body["messages"][-1]["content"]))
            self.send_response(200)
            self.end_headers()
            try:
                self.wfile.write(
                    reply(None, usage=self.usage, content=json.dumps(result)).content
                )
            except BrokenPipeError:
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        configure(tmp_path)
        path = tmp_path / "config.yaml"
        profile = yaml.safe_load(path.read_text())
        profile["features"]["generation"] = True
        profile["active"]["llm"] = "chat"
        profile["providers"]["llm"] = {
            "chat": {
                "provider": "ollama",
                "endpoint": f"http://127.0.0.1:{server.server_port}/v1",
                "model_ref": "fixture",
            }
        }
        path.write_text(yaml.safe_dump(profile))
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield calls, Handler
        finally:
            server.shutdown()
            thread.join()


def task(api, **options):
    [doc] = api.get("documents").json()
    selection = {key: doc[key] for key in ("document_id", "document_version_id")}
    return (
        dict(collection="demo", selections=[selection], language="en", kind="keyword")
        | options
    )


def test_preview_discloses_exact_messages_without_sending(tmp_path, endpoint):
    calls, _ = endpoint
    publish(tmp_path, guide="hidden Tokyo secret")
    with listening(tmp_path) as api:
        request = task(api)
        request["selections"][0]["span"] = {"start": 7, "end": 12}
        response = api.post("candidate-generations", json=request)
        assert response.is_success, response.text
        assert response.headers["cache-control"] == "no-store"
        preview = response.json()
        assert preview["confirmation"]
        assert preview["model"] == "fixed-vector"
        assert preview["provider"] == "ollama"
        assert not preview["remote"]
        assert preview["calls"] == 1
        [batch] = preview["batches"]
        assert batch["count"] == 5
        assert "Tokyo" in batch["messages"][-1]["content"]
        assert "secret" not in response.text and "hidden" not in response.text
        assert preview["ranges"] == [
            {k: v for k, v in request["selections"][0].items() if k != "span"}
            | {"start": 7, "end": 12}
        ]
        assert calls == []
        assert api.get("candidates").json() == []


def answer(prompt):
    refs = [
        {"source": item["source"], "quote": item["text"]}
        for item in prompt["materials"]
    ]
    return {
        "questions": [
            {
                "query": f"{prompt['language']} {i}?",
                "evidence": [r.copy() for r in refs],
            }
            for i in range(prompt["count"])
        ]
    }


def test_confirmed_languages_and_kinds_use_only_selected_text(tmp_path, endpoint):
    calls, handler = endpoint
    handler.respond = staticmethod(answer)
    publish(tmp_path, guide="Tokyo secret Edo")
    with listening(tmp_path) as api:
        for kind, language in [
            ("keyword", "en"),
            ("paraphrase", "zh-CN"),
            ("distinguish", "ja"),
            ("multi_evidence", "en"),
        ]:
            request = task(api, kind=kind, language=language, count=1)
            first = request["selections"][0]
            first["span"] = {"start": 0, "end": 5}
            if kind == "multi_evidence":
                request["selections"].append(first | {"span": {"start": 13, "end": 16}})
            preview = api.post("candidate-generations", json=request).json()
            token = preview["confirmation"]
            assert api.post(
                "candidate-generations", json=request | {"confirm": "invalid"}
            ).is_error
            assert api.post(
                "candidate-generations", json=request | {"confirm": token, "count": 2}
            ).is_error
            before = len(calls)
            result = api.post(
                "candidate-generations", json=request | {"confirm": token}
            )
            assert result.is_success, result.text
            assert len(calls) == before + 1
            body = calls[-1]
            assert body["messages"] == preview["batches"][0]["messages"]
            assert "secret" not in json.dumps(body)
            assert body["model"] == "fixed-vector"
            prompt = json.loads(body["messages"][-1]["content"])
            assert prompt["language"] == language and prompt["kind"] == kind
            candidate = api.get("candidates").json()[-1]
            assert candidate["query"] == f"{language} 0?"
            assert candidate["status"] == "pending" and candidate["answerable"]
            assert candidate["ranges"] == preview["ranges"]
            detail = api.get(f"candidates/{candidate['candidate_id']}").json()
            assert detail["originals"] == (
                ["Tokyo", "Edo"] if kind == "multi_evidence" else ["Tokyo"]
            )
            [source] = candidate["sources"]
            assert source["job_id"] == result.json()["job_id"]
            assert source["kind"] == "model" and source["batch"] == 1
        assert api.post(
            "candidate-generations", json=request | {"kind": "no_answer"}
        ).is_error
        assert len(calls) == 4


def test_twenty_questions_are_four_durable_batches(tmp_path, endpoint):
    calls, handler = endpoint
    handler.respond = staticmethod(answer)
    publish(tmp_path, guide="Tokyo")
    with listening(tmp_path) as api:
        request = task(api, count=20)
        preview = api.post("candidate-generations", json=request).json()
        assert preview["calls"] == 4
        assert [b["count"] for b in preview["batches"]] == [5] * 4
        assert preview["timeout_ms"] == 60000
        assert preview["input_tokens"] == 8192
        assert preview["output_tokens"] == 4096
        assert api.post(
            "candidate-generations", json=request | {"count": 21}
        ).json() == {"code": "SPLIT_TASK"}
        for count in [0, -1, True, 1.5]:
            assert api.post(
                "candidate-generations", json=request | {"count": count}
            ).is_error
        approved = request | {"confirm": preview["confirmation"]}
        result = api.post("candidate-generations", json=approved).json()
        assert result["accepted"] == 20 and result["completed"] == 4
        assert result["job_id"] == preview["job_id"]
        assert [body["max_tokens"] for body in calls] == [4096] * 4
        assert len({c["messages"][-1]["content"] for c in calls}) == 4
    with listening(tmp_path) as api:
        assert api.post("candidate-generations", json=approved).json() == result
        assert len(calls) == 4
        assert [c["sources"][0]["batch"] for c in api.get("candidates").json()] == [
            1
        ] * 5 + [2] * 5 + [3] * 5 + [4] * 5


def profile(root, **updates):
    path = root / "config.yaml"
    config = yaml.safe_load(path.read_text())
    config.update(updates)
    path.write_text(yaml.safe_dump(config))
    return config


def test_limits_and_model_capacity_fail_closed_without_truncation(tmp_path, endpoint):
    calls, handler = endpoint
    handler.respond = staticmethod(answer)
    publish(tmp_path, guide="abcde")
    limits = dict(
        default_count=3,
        max_count=4,
        batch_size=2,
        input_tokens=4,
        output_tokens=128,
        timeout_ms=2000,
    )
    config = profile(tmp_path, question_generation=limits)
    with listening(tmp_path) as api:
        request = task(api)
        assert api.post("candidate-generations", json=request).json() == {
            "code": "SPLIT_MATERIALS"
        }
        request["selections"][0]["span"] = {"start": 0, "end": 4}
        assert api.post(
            "candidate-generations", json=request | {"count": 5}
        ).json() == {"code": "SPLIT_TASK"}
        plan = api.post("candidate-generations", json=request).json()
        assert [b["count"] for b in plan["batches"]] == [2, 1]
        assert plan["timeout_ms"] == 2000
        result = api.post(
            "candidate-generations", json=request | {"confirm": plan["confirmation"]}
        )
        assert result.json()["accepted"] == 3
        assert [c["max_tokens"] for c in calls] == [128, 128]
    config["providers"]["llm"]["chat"]["context_tokens"] = 130
    profile(tmp_path, **config)
    with listening(tmp_path) as api:
        assert api.post("candidate-generations", json=request).json() == {
            "code": "SPLIT_MATERIALS"
        }
        assert len(calls) == 2


def generate_cli(root, request, *args, code=0):
    process = subprocess.run(
        ["knowledge-hub", "candidate", "generate", *args],
        cwd=root,
        text=True,
        input=json.dumps(request),
        capture_output=True,
        timeout=20,
    )
    assert process.returncode == code, process
    assert_redacted(process.stderr, sentinels=("private-key", "Tokyo"))
    return json.loads(process.stdout)


def test_cli_remote_needs_separate_consent_and_backend_is_pinned(
    tmp_path, endpoint, monkeypatch
):
    calls, handler = endpoint
    handler.respond = staticmethod(answer)
    publish(tmp_path, guide="Tokyo")
    config = profile(tmp_path)
    with listening(tmp_path) as api:
        request = task(api, count=1)
        local = api.post("candidate-generations", json=request).json()
    config["allow_network"] = True
    config["providers"]["llm"]["chat"].update(
        provider="openai", api_key_env="QUESTIONS_KEY"
    )
    monkeypatch.setenv("QUESTIONS_KEY", "private-key")
    profile(tmp_path, **config)
    assert generate_cli(
        tmp_path, request, "--confirm", local["confirmation"], "--allow-remote", code=1
    ) == {"code": "PREVIEW_CHANGED"}
    remote = generate_cli(tmp_path, request)
    assert remote["remote"] and remote["provider"] == "openai"
    assert_redacted(remote, sentinels=("private-key",))
    approve = ["--confirm", remote["confirmation"]]
    assert generate_cli(tmp_path, request, *approve, code=1) == {
        "code": "REMOTE_CONSENT_REQUIRED"
    }
    assert calls == []
    assert generate_cli(tmp_path, request, *approve, "--allow-remote")["accepted"] == 1
    assert len(calls) == 1 and calls[0]["max_completion_tokens"] == 4096


def confirm(api, request):
    preview = api.post("candidate-generations", json=request)
    assert preview.is_success, preview.text
    return request | {"confirm": preview.json()["confirmation"]}, preview.json()[
        "job_id"
    ]


def test_malformed_items_report_safe_reasons_without_discarding_valid_items(
    tmp_path, endpoint
):
    calls, handler = endpoint

    def mixed(prompt):
        questions = answer(prompt)["questions"]
        questions[1]["evidence"][0]["quote"] = "secret"
        questions[2]["evidence"][0]["source"] = "forged"
        questions[3]["evidence"][0]["document_version_id"] = "forged"
        questions[4]["answerable"] = False
        return {"questions": questions}

    handler.respond = staticmethod(mixed)
    publish(tmp_path, guide="Tokyo secret")
    with listening(tmp_path) as api:
        request = task(api)
        request["selections"][0]["span"] = {"start": 0, "end": 5}
        approved, _ = confirm(api, request)
        result = api.post("candidate-generations", json=approved)
        assert result.is_success, result.text
        assert result.json()["accepted"] == 1
        assert [(r["item"], r["code"]) for r in result.json()["rejected"]] == [
            (2, "QUOTE_MISMATCH"),
            (3, "UNKNOWN_SOURCE"),
            (4, "INVALID_QUESTION"),
            (5, "INVALID_QUESTION"),
        ]
        assert_redacted(result.text, sentinels=("secret", "forged"))
        handler.respond = staticmethod(answer)
        approved, _ = confirm(api, request | {"kind": "multi_evidence", "count": 1})
        assert (
            api.post("candidate-generations", json=approved).json()["rejected"][0][
                "code"
            ]
            == "MULTIPLE_EVIDENCE_REQUIRED"
        )
        for payload, code in [
            ({"questions": []}, "COUNT_MISMATCH"),
            ({"secret": "forged"}, "INVALID_OUTPUT"),
            ("secret", "INVALID_OUTPUT"),
        ]:
            handler.respond = staticmethod(lambda _, value=payload: value)
            approved, _ = confirm(api, request)
            result = api.post("candidate-generations", json=approved)
            assert result.json()["code"] == code
            assert_redacted(result.text, sentinels=("secret", "forged"))
        assert len(calls) == 5
        [candidate] = api.get("candidates").json()
        assert candidate["query"] == "en 0?"


def test_authorization_is_rechecked_before_dispatch_and_after_model_returns(
    tmp_path, endpoint
):
    calls, handler = endpoint
    publish(tmp_path, guide="Tokyo")
    config = profile(tmp_path)
    with listening(tmp_path) as api:
        request = task(api, count=6)
        approved, job = confirm(api, request)

        def revoke(prompt):
            config["retrieval"]["allowed_collections"] = ["other"]
            profile(tmp_path, **config)
            return answer(prompt)

        handler.respond = staticmethod(revoke)
        assert api.post("candidate-generations", json=approved).status_code == 403
        assert len(calls) == 1
        assert api.get(f"candidate-generations/{job}").status_code == 403
        assert api.post("candidate-generations", json=approved).status_code == 403
        config["retrieval"]["allowed_collections"] = ["demo", "other"]
        profile(tmp_path, **config)
        assert api.post("candidate-generations", json=approved).is_error
        assert len(calls) == 1
        assert api.get("candidates").json() == []
    config["retrieval"]["allowed_collections"] = ["demo"]
    profile(tmp_path, **config)
    publish(tmp_path, guide="replacement")
    with listening(tmp_path) as api:
        assert api.post("candidate-generations", json=approved).is_error
        assert api.post(
            "candidate-generations",
            json=task(api, count=6) | {"confirm": approved["confirm"]},
        ).is_error
        assert len(calls) == 1


def test_cancel_pending_batch_and_resume_without_repeating_successes(
    tmp_path, endpoint
):
    calls, handler = endpoint
    entered = Event()
    release = Event()

    def wait(prompt):
        if len(calls) == 2:
            entered.set()
            release.wait(timeout=10)
        return answer(prompt)

    handler.respond = staticmethod(wait)
    publish(tmp_path, guide="Tokyo")
    with listening(tmp_path) as api, ThreadPoolExecutor(1) as pool:
        approved, job = confirm(api, task(api, count=6))
        running = pool.submit(api.post, "candidate-generations", json=approved)
        try:
            assert entered.wait(timeout=10)
            path = f"candidate-generations/{job}"
            progress = api.get(path).json()
            assert progress["completed"] == 1 and progress["accepted"] == 5
            assert api.post("candidate-generations", json=approved).json() == {
                "code": "GENERATION_RUNNING"
            }
            assert api.delete(path).is_success
            assert running.result(timeout=3).json() == {"code": "CANCELLED"}
            assert len(api.get("candidates").json()) == 5
        finally:
            release.set()
    with listening(tmp_path) as api:
        assert api.post("candidate-generations", json=approved).json() == {
            "code": "CANCELLED"
        }
        approved["resume"] = api.get(path).json()["resume"]
        result = api.post("candidate-generations", json=approved).json()
        assert result["accepted"] == 6 and result["completed"] == 2
        assert [json.loads(c["messages"][-1]["content"])["count"] for c in calls] == [
            5,
            1,
            1,
        ]
        assert len(api.get("candidates").json()) == 6


def test_structured_model_receives_schema_and_timeout_stops_job(tmp_path, endpoint):
    calls, handler = endpoint
    publish(tmp_path, guide="Tokyo")
    config = profile(tmp_path)
    config["providers"]["llm"]["chat"]["capabilities"] = {"structured_output": True}
    profile(tmp_path, **config, question_generation={"timeout_ms": 1500})
    release = Event()

    def stall(prompt):
        release.wait(5)
        return answer(prompt)

    handler.respond = staticmethod(stall)
    with listening(tmp_path) as api:
        approved, job = confirm(api, task(api, count=6))
        try:
            response = api.post("candidate-generations", json=approved)
            assert response.json() == {"code": "TIMEOUT"}
            assert api.get(f"candidate-generations/{job}").json()["completed"] == 0
        finally:
            release.set()
        [body] = calls
        assert body["response_format"]["json_schema"]["schema"]["required"] == [
            "questions"
        ]
        assert api.get("candidates").json() == []


def test_disabled_or_unavailable_model_keeps_manual_review_online(tmp_path, endpoint):
    calls, _ = endpoint
    publish(tmp_path, guide="Tokyo")
    config = profile(tmp_path)
    for enabled in (False, True):
        config["features"]["generation"] = enabled
        if enabled:
            config["providers"]["llm"]["chat"] = {
                "provider": "missing",
                "model_ref": "fixture",
            }
        profile(tmp_path, **config)
        with listening(tmp_path) as api:
            response = api.post("candidate-generations", json=task(api))
            assert response.json() == {"code": "MODEL_UNAVAILABLE"}
            assert api.get("candidates").json() == []
            assert api.get("feedback").json() == []
    assert calls == []


def test_killed_cli_and_restarted_api_share_committed_batches(tmp_path, endpoint):
    calls, handler = endpoint
    entered, release = Event(), Event()

    def pause(prompt):
        if len(calls) == 2:
            entered.set()
            release.wait(timeout=20)
        return answer(prompt)

    handler.respond = staticmethod(pause)
    publish(tmp_path, guide="Tokyo")
    with listening(tmp_path) as api:
        approved, _ = confirm(api, task(api, count=6))
    request = approved.copy()
    token = request.pop("confirm")
    with subprocess.Popen(
        ["knowledge-hub", "candidate", "generate", "--confirm", token],
        cwd=tmp_path,
        stdin=subprocess.PIPE,
        text=True,
    ) as process:
        assert process.stdin
        process.stdin.write(json.dumps(request))
        process.stdin.close()
        try:
            assert entered.wait(timeout=20)
        finally:
            process.kill()
            process.wait(timeout=5)
            release.set()
    with listening(tmp_path) as api:
        assert len(api.get("candidates").json()) == 5
        result = api.post("candidate-generations", json=approved)
        assert result.json()["accepted"] == 6
        assert len(calls) == 3


def test_model_context_includes_schema_and_reserved_output(tmp_path, endpoint):
    calls, _ = endpoint
    publish(tmp_path, guide="東京")
    config = profile(tmp_path, question_generation={"output_tokens": 128})
    model = config["providers"]["llm"]["chat"]
    model["capabilities"] = {"structured_output": True}
    profile(tmp_path, **config)
    with listening(tmp_path) as api:
        request = task(api, count=1)
        preview = api.post("candidate-generations", json=request).json()
        assert preview["material_bytes"] == 6
        assert preview["prompt_bytes"] > len(preview["output_schema"].encode())
        assert preview.get("context_tokens") is None
    model["context_tokens"] = preview["prompt_bytes"] + 127
    profile(tmp_path, **config)
    with listening(tmp_path) as api:
        assert api.post("candidate-generations", json=request).json() == {
            "code": "SPLIT_MATERIALS"
        }
    model["context_tokens"] += 1
    profile(tmp_path, **config)
    with listening(tmp_path) as api:
        plan = api.post("candidate-generations", json=request).json()
        assert plan["context_tokens"] == preview["prompt_bytes"] + 128
        assert calls == []


def test_reported_context_overrun_stops_further_batches(tmp_path, endpoint):
    calls, handler = endpoint
    publish(tmp_path, guide="Tokyo")
    config = profile(tmp_path)
    config["providers"]["llm"]["chat"]["context_tokens"] = 8192
    profile(tmp_path, **config)
    with listening(tmp_path) as api:
        for prompt, total in [(8192, 8193), (1000, 8193)]:
            handler.usage = {
                "prompt_tokens": prompt,
                "completion_tokens": 1,
                "total_tokens": total,
            }
            approved, _ = confirm(api, task(api, count=6))
            assert api.post("candidate-generations", json=approved).json() == {
                "code": "SPLIT_MATERIALS"
            }
        assert len(calls) == 2
        assert api.get("candidates").json() == []


def test_cancel_before_confirmation_survives_restart_and_requires_new_attempt(
    tmp_path, endpoint
):
    calls, handler = endpoint
    handler.respond = staticmethod(answer)
    publish(tmp_path, guide="Tokyo")
    with listening(tmp_path) as api:
        approved, job = confirm(api, task(api, count=1))
        cancelled = api.delete(f"candidate-generations/{job}")
        assert cancelled.is_success
    with listening(tmp_path) as api:
        late = api.post("candidate-generations", json=approved)
        assert calls == []
        assert late.status_code == 409 and late.json() == {"code": "CANCELLED"}
        resumed = approved | {"resume": cancelled.json()["resume"]}
        assert api.post("candidate-generations", json=resumed).json()["accepted"] == 1
        assert len(calls) == 1
