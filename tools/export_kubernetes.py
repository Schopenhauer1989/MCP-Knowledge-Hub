import argparse
import json
import re
import tarfile
import tomllib
from hashlib import sha256
from pathlib import Path
from unicodedata import normalize

import yaml

COMMIT = "6328c9c8f33fb88f1aad816bc9e4911da9f3678b"
ROOTS = {
    lang: f"content/{lang.lower()}/docs/concepts/workloads/"
    for lang in ("en", "zh-CN", "ja")
}


def shortcode(match: re.Match[str], labels: dict[str, str]) -> str:
    kind, args = match.groups()
    attrs = dict(re.findall(r'(\w+)="([^"]*)"', args))
    match kind:
        case "heading":
            return labels[args.strip().strip('"') + "_heading"]
        case "glossary_tooltip":
            return attrs.get("text") or attrs["term_id"]
        case "api-reference":
            return attrs["page"]
        case "param":
            return "v1.34"
        case "skew":
            return "1.34"
        case "feature-state":
            if "feature_gate_name" in attrs:
                return f"`{attrs['feature_gate_name']}`"
            return f"Kubernetes {attrs['for_k8s_version']} ({attrs['state']})"
        case "note" | "caution" | "warning":
            return f"**{labels[kind]}**"
        case "table" | "figure":
            return " ".join(
                attrs[key] for key in ("title", "caption", "alt") if key in attrs
            )
        case "code_sample" | "codenew":
            return f"`{attrs['file']}`"
        case "tab":
            name = attrs["name"]
            if "codelang" in attrs:
                return f"```{attrs['codelang']}\n{name}"
            return f"**{name}**"
        case "/tab":
            return "```" if match[0].startswith("{{<") else ""
        case (
            "/note"
            | "/caution"
            | "/warning"
            | "tabs"
            | "/tabs"
            | "/table"
            | "glossary_definition"
            | "thirdparty-content"
        ):
            return ""
        case _:
            raise ValueError(f"Unsupported shortcode {kind}")


def markdown(raw: bytes, labels: dict[str, str]) -> bytes:
    front, body = raw.decode().split("\n---\n", 1)
    title = yaml.safe_load(front)["title"]
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    body = re.sub(r"{{< comment >}}.*?{{< /comment >}}", "", body, flags=re.S)
    body = re.sub(r'<a id="[^"]+" />', "", body)
    body = re.sub(
        r"{{[<%]\s*([\w/-]+)(.*?)[>%]}}",
        lambda m: shortcode(m, labels),
        body,
        flags=re.S,
    )
    body = re.sub(r"[ \t]*{#[^{}\n]+}[ \t]*$", "", body, flags=re.M)
    body = re.sub(r"[ \t]+$", "", body, flags=re.M)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    return normalize("NFC", f"# {title}\n\n{body}".rstrip() + "\n").encode()


def sources(archive: Path) -> dict[str, bytes]:
    files = {}
    with tarfile.open(archive, "r:*") as snapshot:
        if snapshot.pax_headers.get("comment") != COMMIT:
            raise ValueError(
                f"Expected a git archive of kubernetes/website at {COMMIT}"
            )
        for entry in snapshot:
            match = re.fullmatch(
                r"(?:[^/]+/)?(content/[\w-]+/docs/concepts/workloads/(?:[\w-]+/)*[\w-]+\.md|i18n/[\w-]+/[\w-]+\.toml)",
                entry.name,
            )
            if match and entry.isfile():
                stream = snapshot.extractfile(entry)
                assert stream is not None
                files[match[1]] = stream.read()
    return files


def export(archive: Path, output: Path) -> None:
    files = sources(archive)
    topics = set.intersection(
        *(
            {p.removeprefix(root) for p in files if p.startswith(root)}
            for root in ROOTS.values()
        )
    )
    if len(topics) != 20:
        raise ValueError(f"Expected 20 common Workloads pages, found {len(topics)}")
    pages = []
    output.mkdir(parents=True, exist_ok=False)
    for lang, root in ROOTS.items():
        locale = lang.lower()
        messages = tomllib.loads(files[f"i18n/{locale}/{locale}.toml"].decode())
        labels = {
            key: msg["other"].rstrip(":：")
            for key, msg in messages.items()
            if "other" in msg
        }
        for topic in sorted(topics):
            source = root + topic
            path = f"{lang}/{topic}"
            data = markdown(files[source], labels)
            (output / path).parent.mkdir(parents=True, exist_ok=True)
            (output / path).write_bytes(data)
            pages.append(
                {
                    "path": path,
                    "source": source,
                    "source_sha256": sha256(files[source]).hexdigest(),
                    "sha256": sha256(data).hexdigest(),
                }
            )
    manifest = {
        "repository": "https://github.com/kubernetes/website",
        "commit": COMMIT,
        "license": "CC BY 4.0",
        "files": pages,
    }
    (output / "manifest.json").write_bytes(
        (json.dumps(manifest, indent=2) + "\n").encode()
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Export the Kubernetes v1.34 Workloads corpus offline."
    )
    parser.add_argument(
        "archive", type=Path, help=f"Git archive of kubernetes/website at {COMMIT}"
    )
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(args.archive, args.output)
