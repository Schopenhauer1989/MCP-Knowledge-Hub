from pathlib import Path

from ..contracts import ContractError, ExecutionContext, StageData
from ..core.stages import StageRunner
from ..observability import EventDispatcher, JsonlWriter, NoOpTracer, Span, Tracer
from ..observability.events import Subscriber
from . import ConfigError, resolve_config
from .schema import Config


def local_config(profile: Path) -> Config:
    config = resolve_config(profile)
    if config.features.observability and config.observability.backend != "jsonl":
        raise ConfigError("observability.backend", "use jsonl or disable tracing")
    return config


def run_text(
    config: Config,
    runner: StageRunner,
    text: str,
    context: ExecutionContext,
    subscribers: tuple[Subscriber, ...],
) -> StageData | ContractError:
    dispatcher = EventDispatcher(
        JsonlWriter(Path(config.workspace) / "events.jsonl"), subscribers
    )
    tracer = (
        Tracer(config_fingerprint=config.fingerprint)
        if config.features.observability
        else NoOpTracer()
    )

    def execute(root: Span):
        return runner.run(
            StageData(fields={"text": text}),
            context,
            observe=lambda stage, operation: root.run(
                stage.name, lambda _: operation(), component_version=stage.version
            ),
        )

    return tracer.trace(context, dispatcher, execute)
