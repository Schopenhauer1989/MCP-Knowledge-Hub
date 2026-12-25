import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

import yaml

from tests.test_candidate_review import review
from tests.test_local_api import listening, record_plugin
from tests.test_question_generation import answer, model_endpoint, profile
from tests.test_search_snapshot import cli
from tests.test_stdio import configure, status, stdio


def serve(root: Path):
    plugin = False
    limited = False
    while True:
        configure(root)
        if limited:
            profile = root / "config.yaml"
            data = yaml.safe_load(profile.read_text())
            del data["retrieval"]["routes"]
            data["retrieval"]["context"]["max_tokens"] = 8
            profile.write_text(yaml.safe_dump(data))
        if plugin:
            record_plugin(root)
        with listening(root) as api, stdio(root) as client:
            print(api.base_url, flush=True)
            for line in sys.stdin:
                command = line.strip()
                if command in {"install", "remove"}:
                    plugin = command == "install"
                    break
                if command.startswith("evaluate "):
                    _, run_id, dataset = command.split(" ", 2)
                    report = api.get("evaluations/" + run_id)
                    report.raise_for_status()
                    (root / "report.json").write_bytes(report.content)
                    (root / "export.jsonl").write_text(json.loads(dataset))
                    break
                if command == "limited":
                    limited = True
                    break
                if command in {"approve", "review"} or command.startswith("stale "):
                    break
                if command.startswith("compact "):
                    tools = client.request("tools/list")["tools"]
                    assert tools and all(
                        t["annotations"]["readOnlyHint"] for t in tools
                    )
                    result = client.call(
                        "search_knowledge",
                        query="hello",
                        collection="demo",
                        filters={"document_id": command.split()[1]},
                        mode="compact",
                    )
                    print(json.dumps(result), flush=True)
                elif command == "documents":
                    owner = status(root)
                    assert owner["clients"] == 2
                    assert owner["pid"] == api.get("diagnostics").json()["pid"]
                    response = client.call("list_documents", collection="demo")
                    for doc in response["documents"]:
                        data = client.call(
                            "read_document",
                            document_id=doc["document_id"],
                            document_version_id=doc["document_version_id"],
                            start=0,
                            end=20,
                        )
                        doc["text"] = data["text"]
                    print(json.dumps(response["documents"]), flush=True)
                elif command in {"revoke", "restore"}:
                    configure(root, allowed=() if command == "revoke" else ("demo",))
                    print("ok", flush=True)
                else:
                    raise ValueError(command)
            else:
                return
        if command.startswith("evaluate "):
            configure(root, top_k=1)
            result = {
                "report": cli(
                    root,
                    "evaluate",
                    "--dataset",
                    "export.jsonl",
                    "--collection",
                    "demo",
                ),
                "diagnosis": cli(root, "diagnose", "report.json"),
            }
            print(json.dumps(result), flush=True)
            return
        if command == "approve":
            approve_pending(root)
            return
        if command.startswith("stale "):
            _, key, revision = command.split()
            item = {"candidate_id": key, "revision": int(revision)}
            print(json.dumps(review(root, item, "request_info", 1)), flush=True)
            return
        if command == "review":
            print(json.dumps(review_feedback(root)), flush=True)
            return


def review_feedback(root: Path):
    records = cli(root, "feedback", "list")
    result = {"records": records}
    if records:
        record = records[0]
        result["report"] = cli(root, "feedback", "diagnose", record["feedback_id"])
        if record["ranges"]:
            args = []
            for span in record["ranges"]:
                args.extend(
                    [
                        "--range",
                        span["document_id"],
                        span["document_version_id"],
                        str(span["start"]),
                        str(span["end"]),
                    ]
                )
            result["selection"] = cli(
                root, "trace", "select", record["trace_id"], *args
            )
    return result


def serve_model(root: Path):
    release = Event()
    with model_endpoint(root) as (calls, handler):
        config = profile(root)
        os.environ["QUESTIONS_KEY"] = "fixture"
        config["providers"]["llm"]["chat"].update(
            provider="openai", api_key_env="QUESTIONS_KEY"
        )
        config["allow_network"] = True
        profile(root, **config)

        def respond(prompt):
            if len(calls) == 2:
                release.wait(timeout=30)
            result = answer(prompt)
            result["questions"][0]["query"] = '<img src=x onerror="document.title=123">'
            if len(result["questions"]) > 1:
                result["questions"][-1]["evidence"] = []
            return result

        handler.respond = staticmethod(respond)
        try:
            with listening(root) as api:
                print(api.base_url, flush=True)
                for line in sys.stdin:
                    command = line.strip()
                    if command == "calls":
                        print(len(calls), flush=True)
                    elif command in {"revoke", "restore"}:
                        config["retrieval"]["allowed_collections"] = (
                            ["other"] if command == "revoke" else ["demo"]
                        )
                        profile(root, **config)
                        release.set()
                        print("ok", flush=True)
                    elif command == "approve":
                        break
                    else:
                        raise ValueError(command)
                else:
                    release.set()
                    return
        finally:
            release.set()
        approve_pending(root)


def approve_pending(root: Path):
    result = []
    for candidate in cli(root, "candidate", "list"):
        detail = cli(root, "candidate", "show", candidate["candidate_id"])
        if candidate["status"] == "pending":
            result.append(
                review(root, candidate, "approve", originals=detail["originals"])
            )
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        (serve_model if "--model" in sys.argv else serve)(Path(directory))
