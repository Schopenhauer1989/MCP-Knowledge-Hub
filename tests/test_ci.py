import os
import socket
from pathlib import Path

import pytest
import yaml


def test_ci_runs_local_suites_with_loopback_only():
    workflow = Path(__file__).resolve().parents[1] / ".github/workflows/check.yml"
    steps = yaml.safe_load(workflow.read_text())["jobs"]["check"]["steps"]
    for target in ("check", "check-optional-install", "check-tokenizers"):
        (step,) = [step for step in steps if step.get("run") == f"make {target}"]
        assert step.get("shell") == "bash tools/ci-offline.sh {0}"


def test_ci_network_allows_local_requests_only():
    if os.getenv("GITHUB_ACTIONS") != "true" and not os.getenv("HUB_TEST_ISOLATED"):
        pytest.skip("requires the CI network namespace")
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        with socket.create_connection(server.getsockname(), timeout=2) as client:
            connection, _ = server.accept()
            with connection:
                client.sendall(b"ping")
                assert connection.recv(4) == b"ping"


def test_every_local_gate_matches_its_actual_workflow_step():
    from tools.candidate import GATES, MAKE_GATES

    steps = yaml.safe_load(Path(".github/workflows/check.yml").read_text())["jobs"][
        "check"
    ]["steps"]
    assert {
        step["run"].split()[1]: step["name"]
        for step in steps
        if step.get("run", "").startswith("make check")
    } == MAKE_GATES
    assert set(GATES) == {
        step["name"]
        for step in steps
        if "name" in step and not step.get("continue-on-error")
    }
    (audit,) = [step for step in steps if step.get("name") == "AC19 review"]
    assert "tools.client_matrix verify" in audit["run"]
