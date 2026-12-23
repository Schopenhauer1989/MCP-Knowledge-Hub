import csv
import hashlib
import posixpath
import re
from html import escape
from io import StringIO
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .. import milestones
from ..issue_tracker import PROGRESS, SHEET, task_rows

OUTPUT = Path("MCP-Knowledge-Hub.html")
TEMPLATE = Path("tools/handbook/template.html")
MATRIX = milestones.MATRIX
DECISIONS = Path("planning/decision-record.md")
MAPPING = Path("planning/traceability.csv")
HOME = Path("DEVELOPMENT.md")
GUIDES = {
    Path("README.md"): "English",
    Path("README.zh-CN.md"): "简体中文",
    Path("README.ja.md"): "日本語",
}
TITLES = {
    **GUIDES,
    Path("examples/README.md"): "评分脚本说明",
    SHEET: "任务总表",
    MAPPING: "决策与任务映射",
}
COLUMNS = {
    "id": "编号",
    "title": "任务",
    "milestone": "里程碑",
    "target": "交付节点",
    "area": "模块",
    "status": "状态",
    "wave": "批次",
    "depends_on": "前置",
    "unlocks": "后续",
    "decisions": "决策",
    "specs": "关联规格",
    "implementation": "实现",
    "deliverable": "交付物",
    "acceptance": "验收条件",
    "owner": "负责人",
    "evidence": "证据",
    "decision": "决策",
    "subject": "主题",
    "decision_summary": "摘要",
    "spec": "规格",
    "task": "任务",
    "task_file": "任务文件",
}


def contents(root: Path, updates: dict[Path, str] | None = None) -> dict[Path, str]:
    groups = {
        "阅读指南": [
            HOME,
            Path("planning/mvp-scope.md"),
            Path("planning/milestones.md"),
            Path("planning/dependency-map.md"),
            MATRIX,
            Path("planning/consistency-review.md"),
            DECISIONS,
        ],
        "分阶段任务": sorted(
            p.relative_to(root) for p in (root / "planning/tasks").glob("M*.md")
        ),
        "模块规格": sorted(
            p.relative_to(root) for p in (root / "docs").glob("[0-9][0-9]-*.md")
        ),
        "使用指南": list(GUIDES),
        "评分样例": [
            Path("examples") / name
            for name in (
                "README.md",
                "config/demo.yaml",
                "corpus/guide.md",
                "corpus/ops.md",
                "manifest.json",
                "cases.jsonl",
                "predictions.jsonl",
                "expected.json",
                "check_fixture.py",
            )
        ],
        "表格索引": [SHEET, MAPPING],
        "里程碑验收": milestones.records(root, updates or {}),
    }
    return {path: group for group, paths in groups.items() for path in paths}


def local_link(href: str, source: Path, pages: dict[Path, str]) -> str:
    url = urlsplit(href)
    if url.scheme or url.netloc or href.startswith("/"):
        return href
    path = (
        Path(posixpath.normpath(posixpath.join(source.parent.as_posix(), url.path)))
        if url.path
        else source
    )
    if path == OUTPUT:
        return "#" + pages[HOME]
    if path in pages and not url.query:
        anchor = "-" + unquote(url.fragment) if url.fragment else ""
        return "#" + pages[path] + anchor
    return url._replace(path=path.as_posix()).geturl()


def markdown(root: Path, source: Path, text: str, pages: dict[Path, str]) -> str:
    from markdown_it import MarkdownIt

    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = md.parse(text)
    anchors = set()
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            heading = tokens[index + 1].content.lower()
            slug = re.sub(r"[^\w -]", "", heading).replace(" ", "-")
            anchor = slug
            suffix = 0
            while anchor in anchors:
                suffix += 1
                anchor = f"{slug}-{suffix}"
            anchors.add(anchor)
            token.attrSet("id", f"{pages[source]}-{anchor}")
        if token.type == "fence" and token.info == "mermaid":
            key = hashlib.sha256(token.content.encode()).hexdigest()[:16]
            svg = root / TEMPLATE.parent / f"{source.stem}-{key}.svg"
            if svg.is_file():
                token.type = "html_block"
                token.content = f"<figure>{svg.read_text(encoding='utf-8')}</figure>\n"
        if token.type != "inline":
            continue
        for child in token.children or ():
            if child.type == "link_open":
                href = str(child.attrGet("href"))
                child.attrSet("href", local_link(href, source, pages))
    html = md.renderer.render(tokens, md.options, {})
    html = html.replace("<table>", '<div class="table"><table>').replace(
        "</table>", "</table></div>"
    )
    return re.sub(
        r"<li>\[([ xX])\] ",
        lambda m: (
            '<li><input type="checkbox" disabled'
            + (" checked" if m[1].strip() else "")
            + ">"
        ),
        html,
    )


def csv_table(source: Path, text: str) -> str:
    reader = (
        task_rows(text)
        if source == SHEET
        else csv.DictReader(StringIO(text.removeprefix("\ufeff")))
    )
    fields = reader.fieldnames or []
    headers = "".join(f"<th>{escape(COLUMNS.get(name, name))}</th>" for name in fields)
    body = []
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"{source} line {reader.line_num}: wrong column count")
        cells = "".join(f"<td>{escape(value)}</td>" for value in row.values())
        body.append(f"<tr>{cells}</tr>")
    return "\n".join(
        [
            f"<p>共 {len(body)} 行。可左右滚动查看全部字段。</p>",
            '<div class="table"><table class="csv">',
            f"<thead><tr>{headers}</tr></thead><tbody>",
            *body,
            "</tbody></table></div>",
        ]
    )


def statistics(sources: dict[Path, str], pages: dict[Path, str]) -> str:
    tasks = list(task_rows(sources[SHEET]))
    done = sum(row["status"] == PROGRESS["completed"] for row in tasks)
    modules = [path for path in pages if path.parent == Path("docs")]
    stats = [
        (modules[0], len(modules), "模块规格"),
        (
            DECISIONS,
            len(re.findall(r"^### R\d+", sources[DECISIONS], re.M)),
            "设计决策",
        ),
        (SHEET, f"{done}/{len(tasks)}", "任务通过"),
        (MATRIX, len(re.findall(r"^\| AC\d+", sources[MATRIX], re.M)), "验收场景"),
    ]
    counters = "".join(
        f'<a href="#{pages[p]}"><b>{n}</b>{label}</a>' for p, n, label in stats
    )
    return f'<div class="stats">{counters}</div>'


def build(root: Path, updates: dict[Path, str] | None = None) -> str:
    groups = contents(root, updates)
    pages = {path: f"page{i}" for i, path in enumerate(groups)}
    sources = {}
    titles = {}
    for path in pages:
        file = root / path
        text = (
            updates[file].replace("\r\n", "\n")
            if updates and file in updates
            else file.read_text(encoding="utf-8")
        )
        sources[path] = text
        title = (
            text.partition("\n")[0].removeprefix("# ")
            if path.suffix == ".md" and path.parent.name != "corpus"
            else path.name
        )
        if path.is_relative_to(milestones.EVIDENCE):
            milestones.validate_report(path, text)
            title = (
                path.stem.removesuffix("-review") + " 复审补充验证"
                if path.parent == milestones.EVIDENCE
                else f"{path.parent.name} 验收 · {path.stem[:12]}"
            )
        titles[path] = escape(TITLES.get(path, title))

    links = [f'<a href="#{pages[p]}">{titles[p]}</a>' for p in pages]
    navigation = []
    articles = []
    previous = ""
    for i, (path, group) in enumerate(groups.items()):
        if group != previous:
            navigation.append(f'<div class="group">{group}</div>')
            previous = group
        navigation.append(links[i])
        title = titles[path]
        text = sources[path]
        articles.append(
            f'<article id="{pages[path]}" data-name="{title}"><div class="eyebrow">{group}　 /　 {escape(path.as_posix())}</div>'
        )
        if path.suffix == ".md":
            html = markdown(root, path, text, pages)
            if i == 0:
                html = html.replace("</p>", "</p>\n" + statistics(sources, pages), 1)
            articles.append(html)
        else:
            articles.append(f"<h1>{title}</h1>")
            articles.append(
                csv_table(path, text)
                if path.suffix == ".csv"
                else f"<pre><code>{escape(text)}</code></pre>"
            )
        back = "←　" + links[i - 1] if i else ""
        forward = links[i + 1] + "　→" if i + 1 < len(links) else ""
        articles.append(
            f"<footer><span>{back}</span><span>{forward}</span></footer></article>"
        )
    template = (root / TEMPLATE).read_text(encoding="utf-8")
    if any(template.count(slot) != 1 for slot in ("{{navigation}}", "{{articles}}")):
        raise ValueError(
            f"{TEMPLATE} requires one navigation slot and one articles slot"
        )
    return template.replace("{{navigation}}", "\n".join(navigation)).replace(
        "{{articles}}", "\n".join(articles)
    )


def checked_content(root: Path, files: dict[Path, str] | None = None) -> str:
    output = root / OUTPUT
    content = build(root, files)
    if not output.is_file() or output.read_bytes() != content.encode("utf-8"):
        raise ValueError(f"{OUTPUT} is missing or stale. Run make docs.")
    return content
