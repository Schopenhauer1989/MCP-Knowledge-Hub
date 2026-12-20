import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

from ..bootstrap import ConfigError, Registry
from ..bootstrap.local import local_config, run_text
from ..bootstrap.schema import Config
from ..bootstrap.sources import ENV_PREFIX
from ..contracts import ContractError, ExecutionContext
from ..observability.events import Subscriber
from ..observability.redaction import safe_version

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


def diagnostics(config: Config, registry: Registry):
    return {
        **config.summary,
        "sources": [
            PROFILE.name,
            *sorted(k for k in os.environ if k.startswith(ENV_PREFIX)),
        ],
        "credentials": {
            c.api_key_env: "present"
            for c in config.components.values()
            if c.api_key_env
        },
        "plugins": [
            {
                "name": item.name,
                "category": item.category,
                "version": safe_version(item.version),
                "capabilities": item.capabilities,
            }
            for item in registry.descriptions
        ],
    }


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
        config = local_config(PROFILE)
        with Registry(config) as registry:
            runner = registry.runner(input_fields={"text"})
            if args.command == "doctor":
                print(json.dumps(diagnostics(config, registry)))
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
    except FileExistsError:
        print(json.dumps({"error": "config.yaml already exists"}))
        return 2
    except ConfigError as exc:
        print(json.dumps({"path": exc.path, "error": str(exc)}))
        return 2
    except (OSError, UnicodeError):
        print(json.dumps({"error": "cannot access workspace configuration"}))
        return 2
