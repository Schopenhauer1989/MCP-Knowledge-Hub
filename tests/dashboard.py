import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from tests.test_local_api import listening, record_plugin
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
                if command == "limited":
                    limited = True
                    break
                if command == "review":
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
        if command == "review":
            records = cli(root, "feedback", "list")
            result = {"records": records}
            if records:
                record = records[0]
                result["report"] = cli(
                    root, "feedback", "diagnose", record["feedback_id"]
                )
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
            print(json.dumps(result), flush=True)
            return


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        serve(Path(directory))
