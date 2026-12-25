import json
import subprocess

import yaml

from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from tests.test_bounded_ask import chat as chat
from tests.test_local_api import ingest, listening, upload
from tests.test_stdio import configure, publish, stdio


def cli(root, *args, code=0):
    result = subprocess.run(
        ["knowledge-hub", *args], cwd=root, capture_output=True, text=True, timeout=20
    )
    assert result.returncode == code, result
    return json.loads(result.stdout)


def test_zero_hits_still_identify_the_original_published_collection(tmp_path):
    configure(tmp_path, allowed=("demo", "other"))
    generation = publish(tmp_path, guide="hello")
    search = cli(
        tmp_path,
        "search",
        "hello",
        "--collection",
        "demo",
        "--filter",
        "source_key=absent.txt",
    )
    assert not search["context"]
    publish(tmp_path, "other", guide="another")
    scope = cli(tmp_path, "trace", "documents", search["trace_id"])
    assert scope["trace_id"] == search["trace_id"]
    assert scope["snapshot_id"] == generation
    assert scope["status"] == "success"
    assert scope["collection"] == "demo"
    [doc] = scope["documents"]
    assert doc["title"] == "guide.txt" and doc["generation"] == generation
    identity = doc["document_id"], doc["document_version_id"]
    row = cli(tmp_path, "trace", "document", search["trace_id"], *identity)
    assert row["text"] == "hello" and row["document"] == doc
    choose = ("trace", "select", search["trace_id"], "--range", *identity)
    chosen = cli(tmp_path, *choose, "1", "3", "--range", *identity, "4", "5")
    assert [item["text"] for item in chosen["ranges"]] == ["el", "o"]
    assert cli(tmp_path, *choose, "3", "3", code=1) == {"code": "INVALID_ARGUMENT"}
    configure(tmp_path, allowed=("other",))
    assert cli(tmp_path, *choose, "1", "2", code=1) == {"code": "ACCESS_DENIED"}


def test_dashboard_and_degraded_mcp_search_scope_require_live_access(tmp_path):
    configure(tmp_path)
    generation = publish(tmp_path, guide="hello")
    profile = tmp_path / "config.yaml"
    data = yaml.safe_load(profile.read_text())
    del data["retrieval"]["routes"]
    profile.write_text(yaml.safe_dump(data))
    with listening(tmp_path) as api, stdio(tmp_path) as mcp:
        query = {"collection": "demo", "query": "hello"}
        search = api.post("search", json=query).json()
        compact = mcp.call("search_knowledge", mode="compact", **query)
        assert compact["status"] == "degraded"
        for result in (search, compact):
            path = "traces/" + result["trace_id"] + "/documents"
            scope = api.get(path).json()
            assert scope["status"] == result["status"]
            assert scope["snapshot_id"] == generation
            assert scope["collection"] == "demo"
            assert scope["documents"] == api.get("documents").json()
        assert api.get("traces/unknown/documents").json() == {
            "code": "SEARCH_SNAPSHOT_UNAVAILABLE"
        }
        data["retrieval"]["allowed_collections"] = []
        profile.write_text(yaml.safe_dump(data))
        assert api.get(path).status_code == 403
        assert api.get("traces/" + compact["trace_id"]).is_success


def test_history_only_reads_the_requested_version_while_retained_and_authorized(
    tmp_path,
):
    configure(tmp_path)
    with listening(tmp_path) as api:

        def replace(text):
            assert ingest(api, upload("guide.txt", text))["status"] == "succeeded"
            return api.get("documents").json()[0]

        def search():
            query = api.post(
                "search", json={"collection": "demo", "query": "hello"}
            ).json()
            assert query["context"]
            return "traces/" + query["trace_id"] + "/documents"

        old = replace("old\r\ne\u0301😀")
        path = search()
        current = replace("updated")

        def read(scope, doc):
            return api.get(
                scope + "/" + doc["document_id"],
                params={"document_version_id": doc["document_version_id"]},
            )

        assert api.get(path).json()["documents"] == [old]
        assert read(path, old).json()["text"] == "old\né😀"
        assert read(path, current).status_code == 404
        configure(tmp_path, allowed=())
        assert read(path, old).status_code == 403
        configure(tmp_path)
        replace("latest")
        assert api.get(path).json() == {"code": "SEARCH_SNAPSHOT_UNAVAILABLE"}
        assert read(path, old).status_code == 404

        latest = api.get("documents").json()[0]
        active = search()
        response = api.request(
            "DELETE",
            "documents/" + latest["document_id"],
            json={
                "confirm": True,
                "generation": latest["generation"],
                "document_version_id": latest["document_version_id"],
            },
        )
        assert response.is_success
        assert api.get(active).json()["documents"] == []
        assert read(active, latest).status_code == 404
        fresh = replace("latest")
        assert fresh["document_version_id"] != latest["document_version_id"]
        assert read(active, latest).status_code == 404
        assert read(active, fresh).status_code == 404


def test_selection_across_chunks_and_same_named_documents_checks_every_range(tmp_path):
    configure(tmp_path, allowed=("demo", "other"))
    publish(tmp_path, "other", guide="other library")
    nested = tmp_path / "demo" / "part"
    nested.mkdir(parents=True)
    (nested / "guide.txt").write_text("x" * 520 + "😀end")
    publish(tmp_path, guide="a\u0301b\u0301😀zz")
    with listening(tmp_path) as api:
        search = api.post(
            "search",
            json={
                "collection": "demo",
                "query": "hello",
                "filters": {"source_key": "absent"},
            },
        ).json()
        assert not search["context"]
        path = "traces/" + search["trace_id"]
        docs = api.get(path + "/documents").json()["documents"]
        assert [doc["title"] for doc in docs] == ["guide.txt", "guide.txt"]
        short, long = sorted(docs, key=lambda d: d["source_key"])
        assert long["chunks"] > 1
        [other] = api.get("documents?collection=other").json()

        def span(doc, start, end):
            return {
                "document_id": doc["document_id"],
                "document_version_id": doc["document_version_id"],
                "start": start,
                "end": end,
            }

        def select(*ranges):
            return api.post(path + "/selection", json={"ranges": ranges})

        ranges = [span(short, 1, 4), span(long, 0, 521), span(short, 0, 1)]
        selection = select(*ranges).json()
        assert [item["text"] for item in selection["ranges"]] == [
            "b\u0301😀",
            "x" * 520 + "😀",
            "á",
        ]
        for invalid in (
            span(short, -1, 2),
            span(short, 1, 1),
            span(short, 3, 7),
            span(short, False, 1),
        ):
            assert select(*ranges, invalid).json() == {"code": "INVALID_ARGUMENT"}
        for invalid in (
            span(other, 0, 1),
            {**ranges[0], "document_version_id": long["document_version_id"]},
        ):
            assert select(*ranges, invalid).json() == {"code": "EVIDENCE_UNAVAILABLE"}
        assert select().status_code == 422
        configure(tmp_path, allowed=("other",))
        assert select(*ranges).status_code == 403


def test_empty_answer_does_not_qualify_as_a_zero_hit_search(tmp_path, chat):
    publish(tmp_path, guide="hello")
    config = resolve_config(
        tmp_path / "config.yaml", cli={"workspace": str(tmp_path / "data")}
    )
    with Registry(config) as registry, registry.workspace() as workspace:
        answer = registry.ask(
            workspace, "hello", "demo", filters={"source_key": "missing"}
        )
    trace = cli(tmp_path, "trace", "show", answer.trace_id)
    assert trace["events"][-1]["answer"]["status"] == "insufficient"
    assert cli(tmp_path, "trace", "documents", answer.trace_id, code=1) == {
        "code": "SEARCH_SNAPSHOT_UNAVAILABLE"
    }
