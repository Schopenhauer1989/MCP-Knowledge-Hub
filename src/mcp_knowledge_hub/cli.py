import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

from .bootstrap import ConfigError, Registry, resolve_config
from .bootstrap.sources import ENV_PREFIX
from .contracts import ContractError, ExecutionContext, StageData
from .observability import EventDispatcher, JsonlWriter, NoOpTracer, Tracer
from .observability.events import Subscriber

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
observability: {backend: jsonl}
"""


def main(*, subscribers: tuple[Subscriber, ...] = ()) -> int:
    parser = argparse.ArgumentParser(prog="knowledge-hub")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("doctor")
    commands.add_parser("run").add_argument("text")
    args = parser.parse_args()
    try:
        if args.command == "init":
            with PROFILE.open("x", encoding="utf-8") as stream:
                stream.write(DEFAULT_PROFILE)
            print(json.dumps({"created": PROFILE.name}))
            return 0
        config = resolve_config(PROFILE)
        sources = [
            PROFILE.name,
            *sorted(k for k in os.environ if k.startswith(ENV_PREFIX)),
        ]
        credentials = {
            c.api_key_env: "present"
            for c in config.components.values()
            if c.api_key_env
        }
        with Registry(config) as registry:
            runner = registry.runner(input_fields={"text"})
            if args.command == "run":
                context = ExecutionContext(trace_id=uuid4().hex)
                dispatcher = EventDispatcher(
                    JsonlWriter(Path(config.workspace) / "events.jsonl"), subscribers
                )
                tracer = (
                    Tracer(config_fingerprint=config.fingerprint)
                    if config.features.observability
                    else NoOpTracer()
                )
                result = tracer.trace(
                    context,
                    dispatcher,
                    lambda root: runner.run(
                        StageData(fields={"text": args.text}),
                        context,
                        observe=lambda stage, operation: root.run(
                            stage.name,
                            lambda _: operation(),
                            component_version=stage.version,
                        ),
                    ),
                )
                print(
                    json.dumps(
                        {"trace_id": context.trace_id, **result.model_dump(mode="json")}
                    )
                )
                return int(isinstance(result, ContractError))
            plugins = [
                item.model_dump(
                    mode="json", include={"category", "name", "version", "capabilities"}
                )
                for item in registry.descriptions
            ]
            print(
                json.dumps(
                    {
                        **config.summary,
                        "sources": sources,
                        "plugins": plugins,
                        "credentials": credentials,
                    }
                )
            )
        return 0
    except FileExistsError:
        print(json.dumps({"error": "config.yaml already exists"}))
        return 2
    except ConfigError as exc:
        print(json.dumps({"path": exc.path, "error": str(exc)}))
        return 2
    except (OSError, UnicodeError):
        print(json.dumps({"error": "cannot access workspace configuration"}))
        return 2
