"""Independently check the bundled synthetic evidence intervals. Standard library only."""

import hashlib
import json
import math
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def rows(name):
    return [json.loads(line) for line in read(name).splitlines() if line]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def positions(span):
    doc_id = span["document_version_id"]
    start, end = span["start_char"], span["end_char"]
    require(0 <= start < end <= len(docs[doc_id]), f"Invalid range {span}")
    if "text" in span:
        require(docs[doc_id][start:end] == span["text"], f"Evidence mismatch {span}")
    return {(doc_id, i) for i in range(start, end)}


docs = {}
for version, item in json.loads(read("manifest.json")).items():
    content = unicodedata.normalize("NFC", read("corpus/" + item["relative_path"]))
    require(
        hashlib.sha256(content.encode()).hexdigest() == item["normalized_sha256"],
        version,
    )
    docs[version] = content
gold = rows("cases.jsonl")
predictions = rows("predictions.jsonl")
results = {row["case_id"]: row["results"] for row in predictions}
require(len(gold) == len(results) == len(predictions), "Invalid input size")
require({row["id"] for row in gold} == results.keys(), "IDs do not match")
expected = json.loads(read("expected.json"))
observed = {}
values = []
for case in gold:
    key = case["id"]
    if not case["answerable"]:
        require(not case["evidence"], key)
        observed[key] = "unanswerable"
        continue
    targets = [positions(e) for e in case["evidence"]]
    require(bool(targets), key)
    covered, rr = set(), 0
    for rank, hit in enumerate(results[key], 1):
        covered |= positions(hit)
        if not rr and any(t <= covered for t in targets):
            rr = 1 / rank
    count = sum(t <= covered for t in targets)
    fraction = count / len(targets)
    coverage = sum(len(t & covered) / len(t) for t in targets) / len(targets)
    observed[key] = "full" if fraction == 1 else "partial" if count else "miss"
    values.append(
        (count > 0, fraction == 1, 0 < fraction < 1, count == 0, fraction, coverage, rr)
    )
observed.update(n_valid=len(values), strict_threshold=1.0)
fields = (
    "hit_rate",
    "full_hit_rate",
    "partial_hit_rate",
    "miss_rate",
    "recall",
    "evidence_coverage",
    "mrr",
)
for name, column in zip(fields, zip(*values, strict=True), strict=True):
    observed[name] = sum(column) / len(column)
require(expected.keys() == observed.keys(), "Metric set mismatch")
for key, value in expected.items():
    actual = observed[key]
    require(
        actual == value if isinstance(value, str) else math.isclose(actual, value), key
    )
print(json.dumps(observed, indent=2))
