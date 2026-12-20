from pathlib import Path

from tools.issue_tracker import check_tracker


def test_implementation_progress_and_evidence_match():
    check_tracker(Path(__file__).resolve().parents[1])
