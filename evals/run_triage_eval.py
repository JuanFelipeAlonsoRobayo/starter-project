"""Evaluación comparativa del triaje en MLflow 3 (Hito 007).

Ejecuta dos corridas nombradas sobre el dataset dorado `triage_golden.json`
contra el corpus aislado de `db-eval`:

- `triage_rules_baseline`: motor determinista por reglas (`heuristic`).
- `triage_langgraph_agent`: agente LangGraph con respaldo determinista
  (`langgraph_agent`, o `heuristic_fallback` si degrada).

Vive fuera de `src/` y no modifica contratos de la aplicación ni la base de
datos operativa: siembra y lee exclusivamente `db-eval`. La suite automatizada
no ejecuta este flujo real; lo sustituye por dobles 100 % offline.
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

from evals.scorers.triage_scorers import (
    DEFAULT_JUDGE_MODEL,
    GEMINI_JUDGE_MODEL_ENV,
    JUDGE_NAME,
    VALID_SEVERITIES,
    VALID_TEAMS,
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from evals.seed_corpus import (
    EvalConfigurationError,
    prepare_eval_environment,
    resolve_eval_database_url,
)
from src.adapters.outbound.factory import (
    GEMINI_API_KEY_ENV,
    GEMINI_PLACEHOLDER_KEY,
    load_dotenv_if_needed,
)
from src.adapters.outbound.langgraph_triage_agent import (
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)
from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = PROJECT_ROOT / "evals" / "datasets" / "triage_golden.json"

EXPERIMENT_NAME = "incidentops-triage-evals"
DEFAULT_TRACKING_URI = "http://localhost:5000"
MLFLOW_TRACKING_URI_ENV = "MLFLOW_TRACKING_URI"

EXPECTED_CASE_IDS: tuple[str, ...] = tuple(
    f"TRIAGE-{index:02d}" for index in range(1, 11)
)
CASE_KEYS = frozenset({"case_id", "inputs", "expectations"})
INPUT_KEYS = frozenset({"incident_id", "raw_text"})
EXPECTATION_KEYS = frozenset(
    {"severity", "recommended_team", "expected_agent_strategy", "notes"}
)
EXPECTED_AGENT_STRATEGY = "langgraph_agent"

# Corridas comparadas: nombre de corrida -> tipo de clasificador.
RUN_SPECS: dict[str, str] = {
    "triage_rules_baseline": "baseline",
    "triage_langgraph_agent": "agent",
}


def load_triage_dataset(path: Path | str = DATASET_PATH) -> list[dict[str, Any]]:
    """Carga el dataset dorado y expone solo `inputs` y `expectations` por fila.

    Valida estructura, número de casos, orden, unicidad, literales y cobertura
    antes de que MLflow o `db-eval` entren en juego.
    """
    source = Path(path)
    try:
        cases = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise EvalConfigurationError(
            f"No se encontró el dataset dorado {source.name} en {source.parent}."
        ) from exc
    except json.JSONDecodeError as exc:
        raise EvalConfigurationError(
            f"El dataset dorado {source.name} no es JSON válido: {exc.msg} "
            f"(línea {exc.lineno}, columna {exc.colno})."
        ) from exc

    if not isinstance(cases, list):
        raise EvalConfigurationError(
            f"El dataset dorado {source.name} debe ser un arreglo JSON de 10 casos."
        )
    if len(cases) != 10:
        raise EvalConfigurationError(
            f"El dataset dorado debe tener exactamente 10 casos "
            f"({source.name} contiene {len(cases)})."
        )

    dataset: list[dict[str, Any]] = []
    severities: set[str] = set()
    teams: set[str] = set()

    for position, case in enumerate(cases, start=1):
        label = _case_label(case, position)
        if not isinstance(case, dict):
            raise EvalConfigurationError(f"Caso {label}: debe ser un objeto JSON.")

        extra_keys = set(case) - CASE_KEYS
        missing_keys = CASE_KEYS - set(case)
        if extra_keys or missing_keys:
            raise EvalConfigurationError(
                f"Caso {label}: claves inesperadas {sorted(extra_keys)} y "
                f"claves ausentes {sorted(missing_keys)}."
            )

        case_id = case["case_id"]
        expected_case_id = EXPECTED_CASE_IDS[position - 1]
        if case_id != expected_case_id:
            raise EvalConfigurationError(
                f"Caso en posición {position}: se esperaba case_id "
                f"'{expected_case_id}' y se obtuvo {case_id!r}. Los casos deben ser "
                "TRIAGE-01..TRIAGE-10 en orden, sin duplicados ni faltantes."
            )

        inputs = case["inputs"]
        expectations = case["expectations"]
        if not isinstance(inputs, dict):
            raise EvalConfigurationError(f"Caso {case_id}: 'inputs' debe ser un objeto.")
        if not isinstance(expectations, dict):
            raise EvalConfigurationError(
                f"Caso {case_id}: 'expectations' debe ser un objeto."
            )

        extra_inputs = set(inputs) - INPUT_KEYS
        missing_inputs = INPUT_KEYS - set(inputs)
        if extra_inputs or missing_inputs:
            raise EvalConfigurationError(
                f"Caso {case_id}: 'inputs' debe contener exactamente "
                f"{sorted(INPUT_KEYS)}; sobran {sorted(extra_inputs)} y faltan "
                f"{sorted(missing_inputs)}."
            )

        extra_expectations = set(expectations) - EXPECTATION_KEYS
        missing_expectations = EXPECTATION_KEYS - set(expectations)
        if extra_expectations or missing_expectations:
            raise EvalConfigurationError(
                f"Caso {case_id}: 'expectations' debe contener exactamente "
                f"{sorted(EXPECTATION_KEYS)}; sobran {sorted(extra_expectations)} y "
                f"faltan {sorted(missing_expectations)}."
            )

        incident_id = inputs["incident_id"]
        raw_text = inputs["raw_text"]
        if not isinstance(incident_id, str) or not incident_id.strip():
            raise EvalConfigurationError(
                f"Caso {case_id}: 'inputs.incident_id' debe ser texto no vacío."
            )
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise EvalConfigurationError(
                f"Caso {case_id}: 'inputs.raw_text' debe ser texto no vacío."
            )

        severity = expectations["severity"]
        if severity not in VALID_SEVERITIES:
            raise EvalConfigurationError(
                f"Caso {case_id}: 'expectations.severity' debe ser uno de "
                f"{list(VALID_SEVERITIES)}; se obtuvo {severity!r}."
            )

        recommended_team = expectations["recommended_team"]
        if recommended_team not in VALID_TEAMS:
            raise EvalConfigurationError(
                f"Caso {case_id}: 'expectations.recommended_team' debe ser uno de "
                f"{list(VALID_TEAMS)}; se obtuvo {recommended_team!r}."
            )

        expected_agent_strategy = expectations["expected_agent_strategy"]
        if expected_agent_strategy != EXPECTED_AGENT_STRATEGY:
            raise EvalConfigurationError(
                f"Caso {case_id}: 'expectations.expected_agent_strategy' debe ser "
                f"'{EXPECTED_AGENT_STRATEGY}'; se obtuvo {expected_agent_strategy!r}."
            )

        if not isinstance(expectations["notes"], str):
            raise EvalConfigurationError(
                f"Caso {case_id}: 'expectations.notes' debe ser texto libre."
            )

        severities.add(severity)
        teams.add(recommended_team)
        dataset.append(
            {"inputs": dict(inputs), "expectations": dict(expectations)}
        )

    missing_severities = set(VALID_SEVERITIES) - severities
    if missing_severities:
        raise EvalConfigurationError(
            "El dataset no cubre todas las severidades; faltan "
            f"{sorted(missing_severities)}."
        )
    missing_teams = set(VALID_TEAMS) - teams
    if missing_teams:
        raise EvalConfigurationError(
            "El dataset no cubre todos los equipos válidos; faltan "
            f"{sorted(missing_teams)}."
        )

    return dataset


def make_predict_fn(kind: str, eval_dsn: str) -> Callable[..., dict[str, Any]]:
    """Crea la función de predicción con los parámetros que MLflow desempaqueta."""
    if kind not in ("baseline", "agent"):
        raise EvalConfigurationError(f"Clasificador desconocido: {kind!r}.")

    def predict_fn(incident_id: str, raw_text: str) -> dict[str, Any]:
        semantic_store = None
        try:
            if kind == "baseline":
                classifier = RuleBasedTriageClassifier(strategy="heuristic")
            else:
                semantic_store = PgVectorIncidentSemanticStore(dsn=eval_dsn)
                classifier = LangGraphTriageAgent(
                    semantic_store=semantic_store,
                    fallback=RuleBasedTriageClassifier(
                        strategy="heuristic_fallback"
                    ),
                )
            result = classifier.classify(incident_id=incident_id, raw_text=raw_text)
        finally:
            _close_quietly(semantic_store)

        return {
            "incident_id": result.incident_id,
            "severity": result.severity,
            "component": result.component,
            "recommended_team": result.recommended_team,
            "duplicate_group_key": result.duplicate_group_key,
            "rationale": result.rationale,
            "strategy": result.strategy,
            "similar_incident_ids": list(result.similar_incident_ids),
        }

    return predict_fn


def run_triage_eval(skip_judge: bool = False) -> dict[str, dict[str, float]]:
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

    mlflow.set_tracking_uri(_default_tracking_uri())
    mlflow.set_experiment(EXPERIMENT_NAME)

    dataset = load_triage_dataset()
    deterministic_scorers = [
        severity_exact_match,
        team_exact_match,
        domain_contract_and_strategy,
    ]
    judge = None if skip_judge else build_triage_rationale_judge()

    metrics: dict[str, dict[str, float]] = {}
    for run_name, kind in RUN_SPECS.items():
        scorers = list(deterministic_scorers)
        if judge is not None:
            scorers.append(judge)
        with mlflow.start_run(run_name=run_name):
            mlflow.log_params(
                {
                    "classifier": kind,
                    "dataset": DATASET_PATH.name,
                    "cases": len(dataset),
                    "corpus": "db-eval",
                    "judge_enabled": judge is not None,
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
    """Punto de entrada CLI: `python -m evals.run_triage_eval [--skip-judge]`."""
    parser = argparse.ArgumentParser(
        description=(
            "Compara el triaje determinista por reglas contra el agente LangGraph "
            "en MLflow 3."
        )
    )
    parser.add_argument(
        "--skip-judge",
        action="store_true",
        help=(
            "Modo preflight/diagnóstico: ejecuta solo los scorers deterministas, "
            "sin juez de calidad de justificación."
        ),
    )
    args = parser.parse_args(argv)

    try:
        run_triage_eval(skip_judge=args.skip_judge)
    except EvalConfigurationError as exc:
        print(f"[run_triage_eval] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # infraestructura externa: MLflow, db-eval o proveedor
        print(
            f"[run_triage_eval] Error al ejecutar la evaluación: {exc}",
            file=sys.stderr,
        )
        print(
            "[run_triage_eval] Verifica MLflow en MLFLOW_TRACKING_URI y el contenedor "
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
            f"{GEMINI_API_KEY_ENV} es obligatoria para ejecutar el agente de triaje; "
            "una corrida agéntica degradada no es una comparación válida."
        )


def _require_litellm() -> None:
    """Verifica el proveedor del juez antes de gastar llamadas de evaluación."""
    try:
        import litellm  # noqa: F401
    except ImportError as exc:
        raise EvalConfigurationError(
            "El juez de calidad de justificación usa LiteLLM para 'gemini:/...'. "
            "Instala la dependencia de desarrollo (`uv sync`) o ejecuta "
            "con --skip-judge para un preflight solo determinista."
        ) from exc


def _judge_model_name() -> str:
    """Resuelve `GEMINI_JUDGE_MODEL`, con el modelo por defecto como respaldo."""
    model_name = os.environ.get(GEMINI_JUDGE_MODEL_ENV, "").strip()
    return model_name or DEFAULT_JUDGE_MODEL


def _default_tracking_uri() -> str:
    """`MLFLOW_TRACKING_URI` o el servidor local por defecto."""
    return os.environ.get(MLFLOW_TRACKING_URI_ENV, "").strip() or DEFAULT_TRACKING_URI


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

    metric_names = sorted(
        {name for run_metrics in metrics.values() for name in run_metrics}
        | {f"{JUDGE_NAME}/mean"}
    )

    run_width = max(len("Corrida"), *(len(name) for name in metrics))
    widths = {
        name: max(len(name), *(len(_format_metric(metrics[run].get(name))) for run in metrics))
        for name in metric_names
    }

    header = "  ".join(
        [f"{'Corrida':<{run_width}}", *(f"{name:<{widths[name]}}" for name in metric_names)]
    )
    print("\nResumen comparativo de triaje")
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
        return "no disponible"
    return f"{float(value):.3f}"


def _case_label(case: object, position: int) -> str:
    if isinstance(case, dict) and isinstance(case.get("case_id"), str):
        return case["case_id"]
    return f"en posición {position}"


if __name__ == "__main__":
    raise SystemExit(main())
