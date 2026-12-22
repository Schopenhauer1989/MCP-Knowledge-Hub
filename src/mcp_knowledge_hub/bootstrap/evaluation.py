from collections.abc import Callable, Mapping

from ..contracts.evaluation import BaseEvaluator, EvaluationBatch, MetricResult
from ..plugins.evaluation import CustomEvaluator
from .schema import Evaluation
from .sources import ConfigError


async def evaluate(
    batch: EvaluationBatch,
    config: Evaluation,
    *,
    factories: Mapping[str, Callable[[], BaseEvaluator]] | None = None,
) -> dict[str, MetricResult]:
    available: dict[str, Callable[[], BaseEvaluator]] = dict(factories or {})
    available["custom"] = lambda: CustomEvaluator(
        config.evidence_threshold, config.strict_routes
    )
    metrics: dict[str, MetricResult] = {}
    for index, entry in enumerate(config.evaluators):
        if not entry.enabled:
            continue
        path = f"evaluation.evaluators.{index}.provider"
        if entry.provider not in available:
            raise ConfigError(
                path, "unknown evaluator, disable this entry or use custom"
            )
        adapter = available[entry.provider]()
        for key, result in (await adapter.evaluate(batch)).items():
            if (
                key in metrics
                or not key.startswith(entry.provider + ".")
                or not all(key.split("."))
            ):
                raise ConfigError(path, "duplicate or invalid metric key")
            if result.stage not in adapter.supported_stages():
                raise ConfigError(path, "unsupported metric stage")
            metrics[key] = result
    return metrics
