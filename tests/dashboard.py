import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.test_cli import enable
from tests.test_local_api import listening
from tests.test_stdio import configure, status, stdio


def record_plugin(root: Path):
    enable(root, "Loaded", version="1.2")
    (root / "data").mkdir(exist_ok=True)
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
from hub_stage_fixture import Loaded
from mcp_knowledge_hub.interfaces.cli import main
Loaded.display_schema={"schema_version":"1","properties":{"requests":{
    "unit":"calls","type":"integer","label":"<img src=/unsafe>"
}}}
raise SystemExit(main())
""",
            "run",
            "sample",
        ],
        cwd=root,
        check=True,
        stdout=subprocess.DEVNULL,
    )


def serve(root: Path):
    plugin = False
    while True:
        configure(root)
        if plugin:
            record_plugin(root)
        with listening(root) as api, stdio(root) as client:
            print(api.base_url, flush=True)
            for line in sys.stdin:
                command = line.strip()
                if command in {"install", "remove"}:
                    plugin = command == "install"
                    break
                if command == "documents":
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


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        serve(Path(directory))
