import argparse
import json
import signal
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import Event, current_thread, main_thread
from typing import Literal, get_args
from uuid import uuid4

from ..application.run_diagnosis import Failure
from ..bootstrap import ConfigError, Registry
from ..bootstrap.local import local_config, run_text
from ..bootstrap.registry import model_cache
from ..bootstrap.schema import Config
from ..contracts import ContractError, ExecutionContext
from ..contracts.storage import JobError
from ..infrastructure.model_files import BGE_FILES, MODELS, ModelFiles
from ..infrastructure.workspace import writer_lock
from ..observability import TraceHistory
from ..observability.events import Subscriber, read_trace
from ..observability.replay import replay
from ..showcase import DATASETS, DEFAULT_DATASET, DEFAULT_LANGUAGE, LANGUAGES

PROFILE = Path("config.yaml")
DEFAULT_PROFILE = """profile: local
workspace: .
allow_network: false
features: {mcp: false}
active: {embedding: fixed, vector_store: isolated}
models:
  fixture: {name: fixed-vector, revision: fixture-v1}
providers:
  embedding:
    fixed: {provider: fake, model_ref: fixture}
  vector_store:
    isolated: {provider: memory}
retrieval:
  routes: [{provider: dense, top_k: 30, timeout_ms: 3000}]
observability: {backend: jsonl}
"""


def prepare_model(
    model: ModelFiles, root: str | None, mode: Literal["check", "download"] | None
) -> int:
    cache = model_cache(model, root, "--cache-dir")
    required = model.required(cache)
    print(
        json.dumps(
            {
                "model": model.name,
                "revision": model.revision,
                "bytes": sum(item.size for item in model.files),
                "cache": str(cache),
                "required": [item.name for item in required],
            }
        ),
        flush=True,
    )
    if mode == "check":
        return int(bool(required))
    if mode == "download":
        for item in required:
            try:
                model.download(cache, item)
            except OSError:
                error = ContractError(
                    code="MODEL_UNAVAILABLE",
                    stage="prepare-model",
                    retryable=True,
                    trace_id=uuid4().hex,
                    safe_message=model.unavailable([item]),
                )
                print(error.model_dump_json())
                return 1
    return 0


@contextmanager
def _interruptible(cancellation: Event):
    if current_thread() is not main_thread():
        yield
        return
    previous = signal.signal(signal.SIGINT, lambda *_: cancellation.set())
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


def selected_ranges(args: argparse.Namespace):
    from ..contracts.documents import Read

    return tuple(
        Read(
            document_id=document,
            document_version_id=version,
            start=int(start),
            end=int(end),
        )
        for document, version, start, end in args.ranges
    )


def workspace_access(config: Config):
    from .stdio import effective_collections

    initial = config.model_copy(
        update={"workspace": str(Path(config.workspace).resolve())}
    )

    def authorized(collection: str):
        allowed = effective_collections(PROFILE, initial)
        return allowed is None or collection in allowed

    return authorized


def run_workspace_command(args: argparse.Namespace, config: Config) -> int:
    from ..application.candidates import Candidates
    from ..application.catalog import Catalog, SearchUnavailable, Unavailable
    from ..application.feedback import LocalFeedback
    from . import candidates, documents, feedback

    if config.workspace == ":temporary:":
        print(json.dumps({"code": "SEARCH_SNAPSHOT_UNAVAILABLE"}))
        return 1
    config.workspace = str(Path(config.workspace).resolve())

    authorized = workspace_access(config)
    try:
        with Registry(config) as registry, registry.workspace() as workspace:
            catalog = Catalog(
                workspace.manifest, config.retrieval.allowed_collections, Event()
            )
            if args.command == "diagnose":
                from .evaluations import diagnose_command

                with workspace.lease():
                    return diagnose_command(
                        args, config.workspace, workspace, catalog, authorized
                    )
            if args.command == "candidate":
                if args.action == "generate":
                    from . import questions

                    return questions.command(args, config, workspace)
                return candidates.command(args, Candidates(workspace, authorized))
            if args.command == "feedback":
                service = LocalFeedback(
                    workspace, config.workspace, catalog, authorized
                )
                return feedback.command(args, service)
            trace = read_trace(config.workspace, args.trace_id)
            with catalog.search_snapshot(trace, authorized) as snapshot:
                if args.action == "document":
                    result = documents.historical_document(
                        catalog, snapshot, args.document_id, args.document_version_id
                    )
                elif args.action == "select":
                    try:
                        request = documents.Selection(
                            ranges=list(selected_ranges(args))
                        )
                        result = documents.select(catalog, snapshot, request)
                    except ValueError:
                        print(json.dumps({"code": "INVALID_ARGUMENT"}))
                        return 1
                else:
                    result = documents.inventory(snapshot)
            print(result.model_dump_json())
            return 0
    except PermissionError:
        code = "ACCESS_DENIED"
    except SearchUnavailable:
        code = "SEARCH_SNAPSHOT_UNAVAILABLE"
    except Unavailable:
        code = "EVIDENCE_UNAVAILABLE"
    print(json.dumps({"code": code}))
    return 1


def main(*, subscribers: tuple[Subscriber, ...] = ()) -> int:
    parser = argparse.ArgumentParser(prog="knowledge-hub")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    demo_parser = commands.add_parser("demo", allow_abbrev=False)
    demo_parser.add_argument(
        "--dataset", choices=DATASETS, help=f"Corpus (default: {DEFAULT_DATASET})"
    )
    demo_parser.add_argument(
        "--lang",
        choices=(*LANGUAGES, "all"),
        help=f"Language or a shared trilingual library (default: {DEFAULT_LANGUAGE})",
    )
    demo_parser.add_argument(
        "--fixture",
        choices=["micro"],
        help="Use the two Chinese manuals for development checks",
    )
    commands.add_parser("core-status").set_defaults(
        workspace_id=None, interface_version=None, ready_timeout_ms=20000
    )
    mcp = commands.add_parser("mcp")
    start = commands.add_parser("start", allow_abbrev=False)
    start.add_argument(
        "--container",
        action="store_true",
        help="Bind all interfaces inside a loopback-published container",
    )
    start.set_defaults(transport="http")
    mcp.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    for entry in (mcp, start):
        entry.add_argument("--port", type=int)
        entry.add_argument("--workspace-id")
        entry.add_argument("--interface-version")
        entry.add_argument("--ready-timeout-ms", type=int, default=20000)
    diagnostics_command = commands.add_parser("diagnostics").add_subparsers(
        required=True
    )
    bundle = diagnostics_command.add_parser("export", allow_abbrev=False)
    bundle.add_argument("--output", type=Path, default=Path("diagnostics.json"))
    bundle.add_argument("--confirm", action="store_true")
    bundle.add_argument("--report", type=Path)
    doctor = commands.add_parser("doctor", allow_abbrev=False)
    doctor.add_argument("--port", type=int)
    doctor.add_argument("--test-api", choices=["llm"])
    commands.add_parser("run").add_argument("text")

    actions = commands.add_parser("job").add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    for action in ("status", "cancel", "resume", "retry", "publish", "discard"):
        command = actions.add_parser(action)
        command.add_argument("run_id")
        if action == "retry":
            command.add_argument("document_id")
        if action == "publish":
            command.add_argument("--confirm")
    ingest = commands.add_parser("ingest")
    ingest.add_argument("source", type=Path)
    ingest.add_argument("--collection", default="default")
    sync = commands.add_parser("sync")
    sync.add_argument("source", type=Path)
    sync.add_argument("--collection", default="default")
    sync.add_argument("--dry-run", action="store_true")
    candidate = commands.add_parser("candidate").add_subparsers(
        dest="action", required=True
    )
    candidate.add_parser("list")
    export = candidate.add_parser(
        "export",
        allow_abbrev=False,
        description="Preview personal JSONL. Repeat with --confirm TOKEN to create a private copy. Manage exported copies separately after withdrawal.",
    )
    export.add_argument("path", type=Path)
    export.add_argument("--collection", required=True)
    export.add_argument("--case-id", action="append")
    export.add_argument("--confirm")
    withdraw = candidate.add_parser(
        "withdraw",
        description="Preview withdrawal. Use the original contribution's candidate ID, "
        "or repeat the candidate ID for a single source. Cancel by omitting --confirm. "
        "Delete exported copies separately.",
    )
    withdraw.add_argument("candidate_id")
    withdraw.add_argument("contribution_id")
    withdraw.add_argument("--confirm")
    candidate.add_parser("tuning-set").add_argument("--collection", required=True)
    generate = candidate.add_parser(
        "generate",
        allow_abbrev=False,
        description="Read JSON on stdin with collection, selections [{document_id, document_version_id, optional span {start,end}}], language (en, zh-CN, ja), kind (keyword, paraphrase, distinguish, multi_evidence) and optional count. Preview before confirming. Ctrl+C stops generation.",
    )
    generate.add_argument("--confirm", metavar="PREVIEW_TOKEN")
    generate.add_argument("--allow-remote", action="store_true")
    candidate.add_parser("show").add_argument("candidate_id")
    review = candidate.add_parser(
        "review",
        help="Read a versioned review decision as JSON from stdin",
        description=(
            "Use candidate show to inspect the current revision. Read JSON from stdin, "
            'e.g. {"revision":1,"action":"request_info"}. Actions include reject, '
            "request_info, edit (query, filters, answerable, ranges), merge (other_id, "
            "other_revision), and approve (originals in range order or no_answer set "
            "to the scope you verified)."
        ),
    )
    review.add_argument("candidate_id")
    consent = candidate.add_parser(
        "from-feedback",
        allow_abbrev=False,
        description='Read JSON on stdin, e.g. {"query":"where?", "filters":{}}. Omit unknown fields. Preview unless --confirm is supplied.',
    )
    consent.add_argument("feedback_id")
    consent.add_argument("--confirm", metavar="PREVIEW_TOKEN")
    feedback = commands.add_parser("feedback").add_subparsers(
        dest="action", required=True
    )
    feedback.add_parser("list").add_argument("--trace-id")
    feedback.add_parser("delete").add_argument("feedback_id")
    diagnose = feedback.add_parser("diagnose")
    diagnose.add_argument("feedback_id")
    diagnose.add_argument("--threshold", type=float, default=1.0)
    no_answer = feedback.add_parser("no-answer")
    no_answer.add_argument("trace_id")
    irrelevant = feedback.add_parser("irrelevant")
    irrelevant.add_argument("trace_id")
    irrelevant.add_argument("evidence_id")
    correct = feedback.add_parser("correct")
    correct.add_argument("trace_id")
    correct.add_argument("evidence_id")
    correct.add_argument("--span", type=int, nargs=2, metavar=("START", "END"))
    trace = commands.add_parser("trace").add_subparsers(dest="action", required=True)
    trace.add_parser("documents").add_argument("trace_id")
    document = trace.add_parser("document")
    document.add_argument("trace_id")
    document.add_argument("document_id")
    document.add_argument("document_version_id")
    choose = trace.add_parser("select")
    missing = feedback.add_parser("missing")
    for marking in (no_answer, correct, irrelevant, missing):
        marking.add_argument("--dry-run", action="store_true")
    for selector in (choose, missing):
        selector.add_argument("trace_id")
        selector.add_argument(
            "--range",
            dest="ranges",
            required=True,
            action="append",
            nargs=4,
            metavar=("DOCUMENT_ID", "DOCUMENT_VERSION_ID", "START", "END"),
            help="Select a half-open range of Unicode code points in normalized text. Repeat for more ranges.",
        )
    show = trace.add_parser("show")
    show.add_argument("trace_id")
    show.add_argument("--chunk-id")
    export = trace.add_parser("export")
    export.add_argument("path", type=Path)
    export.add_argument("--trace-id")
    trace.add_parser("cleanup")
    commands.add_parser("read").add_argument("evidence_id")
    review = commands.add_parser("diagnose", allow_abbrev=False)
    review.add_argument("report", type=Path)
    review.add_argument("--stage", choices=get_args(Failure))
    review.add_argument("--case-id")
    legacy = review.add_mutually_exclusive_group()
    legacy.add_argument("--dataset", type=Path)
    legacy.add_argument("--showcase", choices=("tuning", "acceptance"))
    review.add_argument("--source-lang", choices=LANGUAGES)
    review.add_argument("--manifest", type=Path)
    batch = commands.add_parser("evaluate", allow_abbrev=False)
    inputs = batch.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--dataset", type=Path)
    inputs.add_argument(
        "--personal",
        action="store_true",
        help="Run retrieval only on the reviewed personal tuning set",
    )
    batch.add_argument(
        "--case-id", action="append", help="Select a personal question (repeatable)"
    )
    inputs.add_argument(
        "--showcase",
        choices=("tuning", "acceptance"),
        help="Evaluate the matching real Demo set in this workspace",
    )
    batch.add_argument(
        "--source-lang",
        choices=LANGUAGES,
        help="Question language for --showcase. On a single-language index, a different language selects cross-language evaluation.",
    )
    batch.add_argument("--manifest", type=Path)
    batch.add_argument("--baseline", type=Path)
    batch.add_argument("--variable")
    batch.add_argument("--retry", action="store_true")
    batch.add_argument("--variant-id", default="default")
    batch.add_argument("--collection")
    search = commands.add_parser("search")
    search.add_argument("query")
    search.add_argument("--collection", default="default")
    search.add_argument("--filter", action="append", default=[], metavar="FIELD=VALUE")
    prepare = commands.add_parser("prepare-model", allow_abbrev=False)
    prepare.add_argument("--model", choices=MODELS.keys(), default=BGE_FILES.key)
    prepare.add_argument("--cache-dir")
    mode = prepare.add_mutually_exclusive_group()
    mode.add_argument("--download", dest="mode", action="store_const", const="download")
    mode.add_argument(
        "--check",
        dest="mode",
        action="store_const",
        const="check",
        help="fail if cached files are missing or invalid",
    )
    args = parser.parse_args()
    if args.command == "evaluate":
        if args.personal and args.manifest:
            batch.error("--personal cannot use a manifest")
        if args.case_id and not args.personal:
            batch.error("--case-id requires --personal")
    if args.command == "diagnose":
        if args.source_lang and not args.showcase:
            review.error("--source-lang requires --showcase")
        if args.manifest and not args.dataset:
            review.error("--manifest requires --dataset")
    if args.command == "evaluate" and args.source_lang and not args.showcase:
        batch.error("--source-lang requires --showcase")
    if args.command in ("mcp", "start", "core-status"):
        from .stdio import connect

        return connect(
            PROFILE,
            status=args.command == "core-status",
            workspace_id=args.workspace_id,
            interface_version=args.interface_version,
            ready_timeout_ms=args.ready_timeout_ms,
            listener=args.command
            if getattr(args, "transport", None) == "http"
            else None,
            port=getattr(args, "port", None),
            container=getattr(args, "container", False),
        )
    try:
        if args.command == "diagnostics":
            from .diagnostics import export_diagnostics

            return export_diagnostics(PROFILE, args.output, args.confirm, args.report)
        if args.command == "demo":
            if args.fixture and (args.dataset or args.lang):
                demo_parser.error(
                    "--fixture cannot be combined with --dataset or --lang"
                )
            from .demo import Showcase, demo

            if args.fixture:
                return demo(None)
            return demo(
                Showcase(args.dataset or DEFAULT_DATASET, args.lang or DEFAULT_LANGUAGE)
            )
        if args.command == "prepare-model":
            return prepare_model(MODELS[args.model], args.cache_dir, args.mode)
        if args.command == "init":
            with PROFILE.open("x", encoding="utf-8") as stream:
                stream.write(DEFAULT_PROFILE)
            print(json.dumps({"created": PROFILE.name}))
            return 0
        config = local_config(PROFILE)
        if args.command in ("trace", "feedback", "candidate", "diagnose"):
            history = TraceHistory(config.workspace)
            try:
                if args.command == "trace" and args.action == "export":
                    print(
                        json.dumps(
                            {
                                "events": history.export_jsonl(
                                    args.path, trace_id=args.trace_id
                                )
                            }
                        )
                    )
                    return 0
                if args.command == "diagnose":
                    return run_workspace_command(args, config)
                if args.action == "cleanup":
                    with writer_lock(Path(config.workspace)):
                        expired = history.cleanup(
                            retention_days=config.observability.retention_days
                        )
                    print(json.dumps({"expired": expired}))
                    return 0
                if args.command in ("feedback", "candidate") or args.action in (
                    "documents",
                    "document",
                    "select",
                ):
                    return run_workspace_command(args, config)
                record = read_trace(config.workspace, args.trace_id)
                if args.chunk_id is not None:
                    print(replay(record, args.chunk_id).model_dump_json())
                else:
                    print(record.model_dump_json(exclude_none=True))
                return int(not record.events)
            except BlockingIOError:
                print(json.dumps({"error": "workspace or trace history is busy"}))
                return 2
            except FileExistsError:
                print(json.dumps({"error": "trace export already exists"}))
                return 2
            except (sqlite3.Error, ValueError, OSError):
                print(json.dumps({"error": "cannot access trace history"}))
                return 2
        with Registry(config) as registry:
            if args.command == "evaluate":
                from ..application.catalog import Unavailable
                from ..application.comparison import Report, compare
                from ..application.personal import PersonalRun
                from ..bootstrap.benchmark import benchmark
                from ..bootstrap.showcase import Selection
                from ..observability.redaction import identifier

                try:
                    baseline = (
                        Report.load(args.baseline.read_bytes())
                        if args.baseline
                        else None
                    )
                except (OSError, ValueError, RecursionError):
                    print(json.dumps({"error": "invalid baseline"}))
                    return 2
                try:
                    selection = None
                    if args.personal:
                        args.dataset = PersonalRun(
                            tuple(args.case_id) if args.case_id else None
                        )
                    if args.showcase:
                        if args.manifest or args.collection not in (None, "demo"):
                            batch.error(
                                "--showcase uses the Demo manifest and collection"
                            )
                        args.dataset, args.manifest, selection = Selection.open(
                            config.workspace, args.showcase, args.source_lang
                        )
                        args.collection = "demo"
                    report = benchmark(
                        registry,
                        config,
                        args.dataset,
                        args.manifest,
                        "default" if args.collection is None else args.collection,
                        subscribers,
                        identifier(args.variant_id),
                        args.retry,
                        args.variable,
                        selection=selection,
                        authorized=workspace_access(config),
                    )
                except ConfigError:
                    raise
                except (
                    OSError,
                    ValueError,
                    RecursionError,
                    Unavailable,
                    sqlite3.Error,
                ):
                    print(json.dumps({"error": "invalid evaluation input"}))
                    return 2
                if isinstance(report, ContractError):
                    print(report.model_dump_json())
                    return 1
                output = report.model_dump(mode="json")
                if baseline:
                    output["comparison"] = compare(baseline, report, args.variable)
                print(json.dumps(output))
                return 0
            if args.command == "job":
                with (
                    registry.workspace() as workspace,
                    _interruptible(workspace.manifest.interrupted),
                ):
                    if args.action == "list":
                        print(json.dumps(workspace.manifest.job_ids()))
                        return 0
                    if args.action == "status":
                        job = workspace.manifest.job(args.run_id)
                    elif args.action == "cancel":
                        job = workspace.manifest.cancel_job(args.run_id)
                    elif args.action == "discard":
                        job = registry.ingestion(workspace).discard(args.run_id)
                    elif args.action == "publish":
                        jobs = registry.ingestion(workspace, subscribers)
                        if args.confirm is None:
                            print(jobs.preview(args.run_id).model_dump_json())
                            return 0
                        job = jobs.publish(args.run_id, args.confirm)
                    else:
                        job = registry.ingestion(workspace, subscribers).resume(
                            args.run_id, retry=getattr(args, "document_id", None)
                        )
                    print(job.model_dump_json())
                    return int(
                        args.action in ("retry", "resume", "publish")
                        and job.status not in ("published", "partial")
                    )
            if args.command == "sync":
                with registry.workspace() as workspace:
                    result = registry.ingestion(workspace, subscribers).sync(
                        args.source, args.collection, dry_run=args.dry_run
                    )
                print(result.model_dump_json())
                return int(result.status == "failed")
            if args.command == "ingest":
                with (
                    registry.workspace() as workspace,
                    _interruptible(workspace.manifest.interrupted),
                ):
                    report = registry.ingest(
                        workspace, args.source, args.collection, subscribers
                    )
                print(report.model_dump_json())
                return int(report.status != "published")
            if args.command == "read":
                from ..application.retrieval import read_evidence

                with registry.workspace() as workspace:
                    item = read_evidence(
                        workspace,
                        args.evidence_id,
                        config.retrieval.allowed_collections,
                    )
                print(item.model_dump_json())
                return int(isinstance(item, ContractError))
            if args.command == "search":
                filters = {}
                for condition in args.filter:
                    field, separator, value = condition.partition("=")
                    if not separator or field in filters:
                        raise ConfigError(
                            "filters", "expected unique FIELD=VALUE conditions"
                        )
                    filters[field] = value
                with registry.workspace() as workspace:
                    result = registry.search(
                        workspace,
                        args.query,
                        args.collection,
                        subscribers,
                        filters=filters,
                    )
                    print(result.model_dump_json(), flush=True)
                return int(isinstance(result, ContractError))
            runner = registry.runner(input_fields={"text"})
            if args.command == "doctor":
                from .diagnostics import doctor_report, probe_api

                report = doctor_report(PROFILE, config, registry, args.port)
                if args.test_api:
                    report["api"] = probe_api(config)
                    print(json.dumps(report))
                    return int(report["api"]["code"] != "API_OK")
                print(json.dumps(report))
                return 0
            if not registry.descriptions:
                raise ConfigError("plugins", "enable at least one stage")
            context = ExecutionContext(trace_id=uuid4().hex)
            result = run_text(config, runner, args.text, context, subscribers)
            print(
                json.dumps(
                    {"trace_id": context.trace_id, **result.model_dump(mode="json")}
                )
            )
            return int(isinstance(result, ContractError))
    except JobError as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    except FileExistsError:
        print(json.dumps({"error": "config.yaml already exists"}))
        return 2
    except ConfigError as exc:
        if args.command == "doctor":
            from .diagnostics import config_error

            print(json.dumps(config_error(exc)))
        else:
            print(json.dumps({"path": exc.path, "error": str(exc)}))
        return 2
    except (OSError, UnicodeError):
        print(json.dumps({"error": "cannot access workspace configuration"}))
        return 2
