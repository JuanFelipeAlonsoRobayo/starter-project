"""Evaluación comparativa de deduplicación en MLflow 3 (Hito 007).

Ejecuta dos corridas nombradas sobre el dataset dorado `dedup_golden.json`
contra el corpus aislado de `db-eval`:

- `dedup_heuristic_baseline`: detector heurístico por `duplicate_group_key`.
- `dedup_langgraph_agent`: detector semántico agéntico con verificación.

Vive fuera de `src/` y no modifica contratos de la aplicación ni la base de
datos de la app: siembra y lee exclusivamente `db-eval`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import mlflow
import mlflow.genai

from evals.scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.seed_corpus import (
    EvalConfigurationError,
    prepare_eval_environment,
    resolve_eval_database_url,
)
from src.adapters.outbound.factory import (
    GEMINI_API_KEY_ENV,
    GEMINI_PLACEHOLDER_KEY,
    create_repository,
    load_dotenv_if_needed,
)
from src.adapters.outbound.langgraph_duplicate_detector import (
    HeuristicDuplicateDetector,
    LangGraphDuplicateDetector,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = PROJECT_ROOT / "evals" / "datasets" / "dedup_golden.json"

EXPERIMENT_NAME = "incidentops-dedup-evals"
DEFAULT_TRACKING_URI = "http://localhost:5000"
MLFLOW_TRACKING_URI_ENV = "MLFLOW_TRACKING_URI"

# Vocabulario del adaptador -> vocabulario congelado del dataset dorado.
STRATEGY_ALIASES = {"langgraph_semantic_llm": "langgraph_semantic_agent"}

# Corridas comparadas: nombre de corrida -> tipo de detector.
RUN_SPECS: dict[str, str] = {
    "dedup_heuristic_baseline": "heuristic",
    "dedup_langgraph_agent": "agent",
}

REQUIRED_INPUTS = ("incident_id", "title", "raw_text", "duplicate_group_key")
REQUIRED_EXPECTATIONS = (
    "is_duplicate",
    "duplicate_of",
    "expected_agent_strategy",
    "notes",
)


def load_dedup_dataset(path: Path | str = DATASET_PATH) -> list[dict[str, Any]]:
    """Carga el dataset dorado y expone solo `inputs` y `expectations` por fila."""
    cases = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(cases, list) or len(cases) != 8:
        raise EvalConfigurationError(
            f"El dataset dorado debe tener exactamente 8 casos ({Path(path).name})."
        )

    dataset: list[dict[str, Any]] = []
    for case in cases:
        inputs = case.get("inputs") if isinstance(case, dict) else None
        expectations = case.get("expectations") if isinstance(case, dict) else None
        if not isinstance(inputs, dict) or not isinstance(expectations, dict):
            raise EvalConfigurationError(
                f"Caso malformado en {Path(path).name}: faltan 'inputs' o 'expectations'."
            )
        missing_inputs = [key for key in REQUIRED_INPUTS if key not in inputs]
        missing_expectations = [key for key in REQUIRED_EXPECTATIONS if key not in expectations]
        if missing_inputs or missing_expectations:
            raise EvalConfigurationError(
                f"Caso {case.get('case_id', '<sin id>')} incompleto: "
                f"inputs ausentes {missing_inputs}, expectations ausentes {missing_expectations}."
            )
        dataset.append({"inputs": dict(inputs), "expectations": dict(expectations)})
    return dataset


def make_predict_fn(kind: str, eval_dsn: str) -> Callable[..., dict[str, Any]]:
    """Crea la función de predicción con los parámetros que MLflow desempaqueta."""
    if kind not in ("heuristic", "agent"):
        raise EvalConfigurationError(f"Detector desconocido: {kind!r}.")

    def predict_fn(
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
    ) -> dict[str, Any]:
        repository = create_repository(eval_dsn)
        semantic_store = None
        try:
            if kind == "heuristic":
                detector = HeuristicDuplicateDetector(repository)
            else:
                from src.adapters.outbound.pgvector_semantic_store import (
                    PgVectorIncidentSemanticStore,
                )

                semantic_store = PgVectorIncidentSemanticStore(dsn=eval_dsn)
                detector = LangGraphDuplicateDetector(
                    semantic_store=semantic_store,
                    fallback_detector=HeuristicDuplicateDetector(repository),
                )
            result = detector.detect_open_duplicates(
                incident_id=incident_id,
                title=title,
                raw_text=raw_text,
                duplicate_group_key=duplicate_group_key,
            )
        finally:
            _close_quietly(semantic_store)
            _close_quietly(repository)

        return {
            "is_duplicate": result.is_duplicate,
            "duplicate_of": list(result.duplicate_of),
            "strategy": STRATEGY_ALIASES.get(result.strategy, result.strategy),
            "rationale": result.rationale,
            "candidate_ids": list(result.candidate_ids),
        }

    return predict_fn


def run_dedup_eval(skip_judge: bool = False) -> dict[str, dict[str, float]]:
    """Siembra `db-eval` y ejecuta las dos corridas comparables en MLflow."""
    load_dotenv_if_needed()
    _require_gemini_api_key()

    eval_dsn = resolve_eval_database_url()
    if not skip_judge:
        _require_litellm()
        judge_model = _judge_model_name()
    else:
        judge_model = "none"

    prepare_eval_environment()

    mlflow.set_tracking_uri(os.environ.get(MLFLOW_TRACKING_URI_ENV, DEFAULT_TRACKING_URI))
    mlflow.set_experiment(EXPERIMENT_NAME)

    dataset = load_dedup_dataset()
    deterministic_scorers = [duplicate_decision_exact, short_circuit_strategy]
    judge = None if skip_judge else build_dedup_rationale_judge()

    metrics: dict[str, dict[str, float]] = {}
    for run_name, kind in RUN_SPECS.items():
        scorers = list(deterministic_scorers)
        if kind == "agent" and judge is not None:
            scorers.append(judge)
        with mlflow.start_run(run_name=run_name):
            mlflow.log_params(
                {
                    "detector": kind,
                    "dataset": DATASET_PATH.name,
                    "cases": len(dataset),
                    "corpus": "db-eval",
                    "judge_enabled": judge is not None and kind == "agent",
                    "judge_model": judge_model,
                }
            )
            result = mlflow.genai.evaluate(
                data=dataset,
                scorers=scorers,
                predict_fn=make_predict_fn(kind, eval_dsn),
            )
            metrics[run_name] = dict(result.metrics or {})

    _print_summary(metrics)
    return metrics


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada CLI: `python -m evals.run_dedup_eval [--skip-judge]`."""
    parser = argparse.ArgumentParser(
        description="Compara baseline heurístico contra detector agéntico en MLflow 3."
    )
    parser.add_argument(
        "--skip-judge",
        action="store_true",
        help="Ejecuta solo scorers deterministas (sin juez de fundamentación).",
    )
    args = parser.parse_args(argv)

    try:
        run_dedup_eval(skip_judge=args.skip_judge)
    except EvalConfigurationError as exc:
        print(f"[run_dedup_eval] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # infraestructura externa: MLflow, db-eval o proveedor
        print(f"[run_dedup_eval] Error al ejecutar la evaluación: {exc}", file=sys.stderr)
        print(
            "[run_dedup_eval] Verifica MLflow en MLFLOW_TRACKING_URI y el contenedor "
            "db-eval (docker compose --profile eval up -d --wait db-eval mlflow).",
            file=sys.stderr,
        )
        return 1
    return 0


def _require_gemini_api_key() -> None:
    """Exige una `GEMINI_API_KEY` válida (mismas reglas que `factory`)."""
    key = os.environ.get(GEMINI_API_KEY_ENV, "").strip()
    if not key or key == GEMINI_PLACEHOLDER_KEY:
        raise EvalConfigurationError(
            f"{GEMINI_API_KEY_ENV} es obligatoria para ejecutar el detector agéntico."
        )


def _require_litellm() -> None:
    """Verifica el proveedor del juez antes de gastar llamadas de evaluación."""
    try:
        import litellm  # noqa: F401
    except ImportError as exc:
        raise EvalConfigurationError(
            "El juez de fundamentación usa LiteLLM para 'gemini:/...'. "
            "Instala la dependencia de desarrollo (`uv add --dev litellm`) o ejecuta "
            "con --skip-judge para una corrida solo determinista."
        ) from exc


def _judge_model_name() -> str:
    from evals.scorers import DEFAULT_JUDGE_MODEL
    from evals.scorers.dedup_scorers import GEMINI_JUDGE_MODEL_ENV

    model_name = os.environ.get(GEMINI_JUDGE_MODEL_ENV, "").strip()
    return model_name or DEFAULT_JUDGE_MODEL


def _close_quietly(resource: object | None) -> None:
    """Cierra el recurso si expone `close()` (los puertos no lo declaran)."""
    if resource is None:
        return
    close = getattr(resource, "close", None)
    if callable(close):
        close()


def _print_summary(metrics: dict[str, dict[str, float]]) -> None:
    """Imprime el resumen comparativo de métricas por corrida."""
    if not metrics:
        return

    metric_names = sorted({name for run_metrics in metrics.values() for name in run_metrics})
    if not metric_names:
        print("Sin métricas registradas por los scorers.")
        return

    run_width = max(len("Corrida"), *(len(name) for name in metrics))
    widths = {
        name: max(len(name), *(len(_format_metric(metrics[run].get(name))) for run in metrics))
        for name in metric_names
    }

    header = "  ".join(
        [f"{'Corrida':<{run_width}}", *(f"{name:<{widths[name]}}" for name in metric_names)]
    )
    print("\nResumen comparativo de deduplicación")
    print(header)
    print("-" * len(header))
    for run_name, run_metrics in metrics.items():
        cells = [
            f"{_format_metric(run_metrics.get(name)):<{widths[name]}}" for name in metric_names
        ]
        print("  ".join([f"{run_name:<{run_width}}", *cells]))
    print("")


def _format_metric(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{float(value):.3f}"


if __name__ == "__main__":
    raise SystemExit(main())
