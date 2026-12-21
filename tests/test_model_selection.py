import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture
def collect_models(tmp_path: Path):
    config = Path(__file__).with_name("conftest.py")
    (tmp_path / "conftest.py").write_bytes(config.read_bytes())
    sample = tmp_path / "test_examples.py"
    sample.write_text(
        """import pytest

@pytest.fixture
def derived(local_model):
    return local_model

def test_search(derived): pass

def test_contract(embedding_profile): pass

@pytest.mark.remote
def test_remote(): pass

def test_regular(): pass
"""
    )

    def collect(*args: str):
        return subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )

    return collect


def test_fixture_classifies_each_model_case_before_selection(collect_models):
    offline = collect_models("-m", "local_model", "--require-local-models")
    assert offline.returncode == 0, offline.stderr
    assert "test_search" in offline.stdout and "test_contract[local]" in offline.stdout
    assert "test_contract[test]" not in offline.stdout
    assert "test_remote" not in offline.stdout
    default = collect_models("-m", "not live")
    assert default.returncode == 0, default.stderr
    assert "test_contract[test]" in default.stdout and "test_regular" in default.stdout
    assert (
        "test_search" not in default.stdout
        and "test_contract[local]" not in default.stdout
    )
    assert "test_remote" not in default.stdout


def test_collection_rejects_incomplete_offline_suite(collect_models):
    result = collect_models("-k", "contract", "--require-local-models")
    assert result.returncode != 0
    assert "test_search" in result.stderr


def test_collection_rejects_unclassified_live_case(collect_models, tmp_path: Path):
    (tmp_path / "test_extra.py").write_text(
        "import pytest\n@pytest.mark.live\ndef test_unknown(): pass\n"
    )
    result = collect_models("-m", "not live")
    assert result.returncode != 0
    assert "test_unknown" in result.stderr and "local_model" in result.stderr


def test_required_local_model_cannot_skip(collect_models, tmp_path: Path):
    (tmp_path / "test_extra.py").write_text(
        "import pytest\ndef test_missing(local_model): pytest.skip('missing weights')\n"
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--require-local-models",
            "test_extra.py",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == pytest.ExitCode.TESTS_FAILED
    assert "required local model skipped" in result.stdout


def test_required_tokenizer_contracts_cannot_be_omitted_or_skipped(
    collect_models, tmp_path: Path
):
    option = "--require-tokenizers"
    empty = collect_models(option)
    assert empty.returncode != 0 and "No tokenizer contract" in empty.stderr
    (tmp_path / "test_extra.py").write_text(
        """import pytest

@pytest.mark.tokenizer_contract
@pytest.mark.parametrize("name", ["default", "optional"])
def test_contract(name):
    if name == "optional":
        pytest.skip("plugin unavailable")
"""
    )
    partial = collect_models(option, "-k", "not optional")
    assert partial.returncode != 0 and "test_contract[optional]" in partial.stderr
    command = [sys.executable, "-m", "pytest", "-q", "test_extra.py"]
    regular = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
    assert regular.returncode == 0, regular.stderr
    strict = subprocess.run(
        [*command, option], cwd=tmp_path, capture_output=True, text=True
    )
    assert strict.returncode == pytest.ExitCode.TESTS_FAILED
    assert "plugin unavailable" in strict.stdout
