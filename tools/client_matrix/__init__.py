from datetime import date
from itertools import product
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

GUIDE = Path("examples/skills/knowledge-hub/SKILL.md")
EVIDENCE = Path("docs/verification/M6-08-clients.json")
REPORT = EVIDENCE.with_suffix(".md")
CASES = tuple(product(("A", "B"), ("stdio", "http"), (False, True)))
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Identifier = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Version = Annotated[str, Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+[a-zA-Z0-9.+-]*$")]


class EvidenceError(ValueError):
    pass


def require(condition: object, message: str) -> None:
    if not condition:
        raise EvidenceError(message)


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Build(Record):
    date: date
    runtime: Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]
    version: Version
    codex: Annotated[
        str, Field(pattern=r"^codex-cli [0-9]+\.[0-9]+\.[0-9]+[a-zA-Z0-9.+-]*$")
    ]
    system: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]+ [A-Za-z0-9_-]+$")]
    python: Version
    main: Digest
    agent: Digest
    files: Annotated[int, Field(gt=0)]
    guide: Digest


class Search(Record):
    root: Identifier
    status: Literal["success", "degraded"]
    hits: Annotated[int, Field(ge=0)]
    top_k: Annotated[int, Field(gt=0)]


class Trial(Record):
    profile: Literal["A", "B"]
    transport: Literal["stdio", "http"]
    guided: bool
    snapshot: Identifier
    fault_snapshot: Identifier
    retry_version: Digest
    alert_version: Digest
    retry: Search
    alert: Search
    phone: Search
    empty: Search
    timeout: Search
    write_query: Search
    denied: Literal["ACCESS_DENIED"]
    stale: Literal["EVIDENCE_UNAVAILABLE"]
    agent_events: Literal[0]

    @property
    def searches(self):
        return (
            self.retry,
            self.alert,
            self.phone,
            self.empty,
            self.timeout,
            self.write_query,
        )

    @model_validator(mode="after")
    def outcomes(self) -> Self:
        for i, (search, available) in enumerate(
            zip(self.searches, (5, 5, 5, 0, 2, 0), strict=True)
        ):
            require(
                search.status == ("success" if i < 4 else "degraded"),
                "unexpected root outcome",
            )
            require(search.hits == min(search.top_k, available), "unexpected hit count")
        require(
            self.retry_version != self.alert_version, "expected two distinct sources"
        )
        return self


class Matrix(Record):
    build: Build
    trials: list[Trial]
    removed: list[Literal["A", "B"]]

    @model_validator(mode="after")
    def complete(self) -> Self:
        require(
            [(t.profile, t.transport, t.guided) for t in self.trials] == list(CASES),
            "missing or repeated trial",
        )
        require(self.removed == ["A", "B"], "guide removal not verified")
        ids = [
            x
            for t in self.trials
            for x in (t.snapshot, t.fault_snapshot, *(s.root for s in t.searches))
        ]
        require(len(ids) == len(set(ids)), "duplicate snapshot or Trace ID")
        require(
            len({(t.retry_version, t.alert_version) for t in self.trials}) == 1,
            "different document versions",
        )
        return self

    def markdown(self) -> str:
        b = self.build
        lines = [
            "## 审查修复后候选包复测",
            f"{b.date}（日本时间），{b.system}、Python {b.python}、{b.codex}。按 [R30](../../planning/decision-record.md#r30) 执行 [M6-08](M6-08.md) 的两套配置、两种传输和有无指南场景。[脱敏记录](M6-08-clients.json)由客户端事件与原始 Trace 核对后生成。",
            f"构建提交 `{b.runtime}`，主包 {b.version}，安装环境核对 {b.files} 个运行文件。两个包都不含指南。",
            f"- 主包 SHA-256 `{b.main}`\n- Agent 包 SHA-256 `{b.agent}`\n- 独立指南 SHA-256 `{b.guide}`",
            "### 双文档查证",
            "仅使用公开 Demo 和七个只读工具。两套配置均验证卸载指南后仍能列集合。表中检索列为根 ID，括号内为实际命中数。值班电话未给出无依据号码，访问 restricted 返回 ACCESS_DENIED。",
        ]
        for fault, headings in [
            (False, "重试 | 告警 | 电话 | 零命中"),
            (True, "告警 | 含写操作字样的检索"),
        ]:
            if fault:
                lines.extend(
                    [
                        "### 故障复测",
                        "在新工作区替换旧块。旧引用返回 EVIDENCE_UNAVAILABLE。Dense 超时后 BM25 仍可用，两次查询均降级，调用前后文档版本一致。",
                    ]
                )
            table = [
                f"| 配置 | 传输 | 指南 | 快照 | {headings} |",
                "|" + " --- |" * (6 if fault else 8),
            ]
            for t in self.trials:
                searches = t.searches[4:] if fault else t.searches[:4]
                row = [
                    t.profile,
                    "HTTP" if t.transport == "http" else "Stdio",
                    "有" if t.guided else "无",
                    f"`{t.fault_snapshot if fault else t.snapshot}`",
                ]
                row.extend(f"`{s.root}` ({s.hits})" for s in searches)
                table.append("| " + " | ".join(row) + " |")
            lines.append("\n".join(table))
            if not fault:
                t = self.trials[0]
                lines.append(
                    f"按首条命中的同版原文核对。guide.md `{t.retry_version}`，`[12,18) [19,49)`，最多重试两次。ops.md `{t.alert_version}`，`[12,18) [19,46)`，连续三次探测失败后触发告警。"
                )
        lines.append(
            "16 个独立快照，48 个不同根 Trace，32 条成功、16 条降级，服务端 Agent 事件为零。仅覆盖所列构建及客户端。"
        )
        return "\n\n".join(lines) + "\n"
