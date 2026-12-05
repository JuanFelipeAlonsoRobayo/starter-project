"""Inspección de resultados de evaluación de MLflow 3 (Hito 007).

Vive fuera de `src/` y solo lee MLflow: no modifica contratos, no escribe en la
base de datos y no importa adaptadores de la aplicación.

Uso:
    uv run --env-file .env python -m evals.inspect_eval
    uv run --env-file .env python -m evals.inspect_eval --run-name dedup_langgraph_agent
    uv run --env-file .env python -m evals.inspect_eval --output evals/report.md

La función `render_experiment_markdown` es pura (sin I/O ni llamadas de red) y
puede probarse 100 % offline con `pytest`.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_EXPERIMENT = "incidentops-dedup-evals"
DEFAULT_TRACKING_URI = "http://localhost:5000"
TRACKING_URI_ENV = "MLFLOW_TRACKING_URI"
RUN_NAME_TAG = "mlflow.runName"

_CASE_OUTPUT_KEYS = {"is_duplicate", "duplicate_of", "strategy", "rationale", "candidate_ids"}
_LLM_PAYLOAD_KEYS = {
    "sdk_http_response",
    "candidates",
    "usage_metadata",
    "automatic_function_calling_history",
    "prompt_feedback",
    "response_id",
    "create_time",
    "model_version",
    "model_status",
}
_INCIDENT_ID_PATTERNS = (
    re.compile(r'"incident_id"\s*:\s*"([^"]+)"'),
    re.compile(r"incident_id\s*:\s*([A-Za-z0-9][A-Za-z0-9_.:-]*)"),
)
_NEW_INCIDENT_MARKER = re.compile(
    r"(?:INCIDENTE\s+NUEVO|NUEVO\s+INCIDENTE|NEW\s+INCIDENT)"
    r"[\s\S]*?incident_id\s*:\s*([A-Za-z0-9][A-Za-z0-9_.:-]*)",
    re.IGNORECASE,
)
_STRATEGY_PATTERNS = (
    re.compile(r"se\s+obtuvo\s+'([^']+)'", re.IGNORECASE),
    re.compile(r"strategy\s*=\s*'([^']+)'", re.IGNORECASE),
)


class InspectEvalError(RuntimeError):
    """Error de configuración o de datos al inspeccionar MLflow."""


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    """Construye el parser de la CLI de inspección."""
    parser = argparse.ArgumentParser(
        description=(
            "Inspecciona las corridas más recientes de un experimento MLflow 3 "
            "y genera un reporte Markdown comparativo."
        )
    )
    parser.add_argument(
        "--experiment",
        default=DEFAULT_EXPERIMENT,
        help=f"Nombre del experimento MLflow (por defecto: {DEFAULT_EXPERIMENT!r}).",
    )
    parser.add_argument(
        "--run-name",
        default=None,
        help="Filtra una sola corrida por su run_name (se elige la más reciente).",
    )
    parser.add_argument(
        "--tracking-uri",
        default=os.environ.get(TRACKING_URI_ENV, DEFAULT_TRACKING_URI),
        help=(
            "URI del servidor MLflow (por defecto: MLFLOW_TRACKING_URI o "
            f"{DEFAULT_TRACKING_URI!r})."
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Ruta opcional del reporte Markdown en UTF-8; si se omite, se imprime a stdout.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada CLI: `python -m evals.inspect_eval [opciones]`."""
    args = build_parser().parse_args(argv)

    try:
        report = inspect_experiment(
            experiment_name=args.experiment,
            run_name=args.run_name,
            tracking_uri=args.tracking_uri,
        )
    except InspectEvalError as exc:
        print(f"[inspect_eval] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # infraestructura externa: MLflow o red
        print(f"[inspect_eval] Error al consultar MLflow: {exc}", file=sys.stderr)
        print(
            "[inspect_eval] Verifica que el servidor MLflow esté disponible en "
            f"{args.tracking_uri!r} y que el experimento {args.experiment!r} exista.",
            file=sys.stderr,
        )
        return 1

    if args.output is not None:
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(report, encoding="utf-8")
        except OSError as exc:
            print(f"[inspect_eval] No se pudo escribir {args.output}: {exc}", file=sys.stderr)
            return 1
        print(f"Reporte guardado en {args.output}")
    else:
        sys.stdout.write(report)
    return 0


# ---------------------------------------------------------------------------
# Consulta a MLflow (I/O)
# ---------------------------------------------------------------------------
def inspect_experiment(
    experiment_name: str = DEFAULT_EXPERIMENT,
    run_name: str | None = None,
    tracking_uri: str = DEFAULT_TRACKING_URI,
) -> str:
    """Consulta MLflow y devuelve el reporte Markdown del experimento."""
    mlflow = _import_mlflow()
    mlflow.set_tracking_uri(tracking_uri)

    experiment = mlflow.get_experiment_by_name(experiment_name)
    if experiment is None:
        raise InspectEvalError(
            f"El experimento {experiment_name!r} no existe en {tracking_uri!r}."
        )

    runs = mlflow.search_runs(
        experiment_ids=[experiment.experiment_id],
        order_by=["start_time DESC"],
        output_format="list",
    )
    selected_runs = _select_latest_runs(runs, run_name)
    if not selected_runs:
        available = sorted({_run_name(run) for run in runs})
        hint = f" Corridas disponibles: {', '.join(available)}." if available else ""
        if run_name is not None:
            raise InspectEvalError(
                f"No hay una corrida con run_name={run_name!r} en el experimento "
                f"{experiment_name!r}.{hint}"
            )
        raise InspectEvalError(
            f"El experimento {experiment_name!r} no tiene corridas.{hint}"
        )

    run_reports: list[dict[str, Any]] = []
    cases_by_run: dict[str, list[dict[str, Any]]] = {}
    for run in selected_runs:
        name = _run_name(run)
        cases_by_run[name] = _collect_cases(
            mlflow=mlflow,
            experiment_id=experiment.experiment_id,
            run_id=run.info.run_id,
        )
        run_reports.append(
            {
                "run_id": run.info.run_id,
                "run_name": name,
                "start_time": _format_start_time(run.info.start_time),
                "metrics": dict(run.data.metrics),
                "params": dict(run.data.params),
            }
        )

    return render_experiment_markdown(experiment_name, run_reports, cases_by_run)


def _import_mlflow() -> Any:
    """Importa MLflow de forma diferida para que el renderizador sea offline."""
    try:
        import mlflow
    except ImportError as exc:  # pragma: no cover - MLflow es dependencia del proyecto
        raise InspectEvalError(
            "MLflow no está instalado; ejecuta `uv sync` antes de inspeccionar resultados."
        ) from exc
    return mlflow


def _select_latest_runs(runs: Sequence[Any], run_name: str | None) -> list[Any]:
    """Elige la corrida más reciente de cada run_name distinto (o solo una)."""
    ordered = sorted(runs, key=lambda run: run.info.start_time or 0, reverse=True)
    selected: list[Any] = []
    seen: set[str] = set()

    for run in ordered:
        name = _run_name(run)
        if run_name is not None and name != run_name:
            continue
        if name in seen:
            continue
        seen.add(name)
        selected.append(run)

    return sorted(selected, key=_run_name)


def _run_name(run: Any) -> str:
    """Obtiene el nombre visible de una corrida, con el run_id como respaldo."""
    name = _safe_attr(run.info, "run_name")
    if name:
        return str(name)
    tags = _safe_attr(run.data, "tags", {}) or {}
    return str(tags.get(RUN_NAME_TAG) or run.info.run_id)


def _collect_cases(mlflow: Any, experiment_id: str, run_id: str) -> list[dict[str, Any]]:
    """Extrae y ordena por incident_id los casos evaluados de una corrida."""
    traces = mlflow.search_traces(
        locations=[experiment_id],
        run_id=run_id,
        return_type="list",
    )

    best_by_incident: dict[str, dict[str, Any]] = {}
    for trace in traces:
        case = _case_from_trace(trace)
        if case is None:
            continue
        incident_id = case["incident_id"]
        previous = best_by_incident.get(incident_id)
        if previous is None or _case_rank(case) > _case_rank(previous):
            best_by_incident[incident_id] = case

    cases: list[dict[str, Any]] = []
    for case in best_by_incident.values():
        case.pop("_has_assessments", None)
        cases.append(case)
    return sorted(cases, key=lambda case: _incident_sort_key(case["incident_id"]))


def _case_rank(case: Mapping[str, Any]) -> tuple[int, int, int]:
    """Prioriza la traza evaluada sobre las trazas auxiliares del mismo caso."""
    return (
        1 if case.get("_has_assessments") else 0,
        1 if case.get("outputs") is not None else 0,
        len(case.get("feedbacks") or ()),
    )


def _case_from_trace(trace: Any) -> dict[str, Any] | None:
    """Convierte una traza de MLflow en un caso renderizable."""
    info = _safe_attr(trace, "info")
    trace_id = _as_text(_safe_attr(info, "trace_id")) or "trace-desconocido"
    assessments = list(_safe_attr(info, "assessments", []) or ())

    root = _root_span(trace)
    raw_inputs = _safe_attr(root, "inputs")
    raw_outputs = _safe_attr(root, "outputs")
    if raw_inputs is None:
        raw_inputs = _safe_attr(_safe_attr(trace, "data"), "request")
    if raw_outputs is None:
        raw_outputs = _safe_attr(_safe_attr(trace, "data"), "response")

    inputs = _as_mapping(raw_inputs)
    outputs = _as_mapping(raw_outputs)
    expectations = _expectations_from_assessments(assessments)
    feedbacks = _feedbacks_from_assessments(assessments)
    structured_output, rationale = _extract_structured_output(outputs)
    incident_id = _extract_incident_id(inputs, outputs, expectations, trace)

    if not assessments and structured_output is None:
        return None
    if incident_id is None:
        incident_id = f"<{trace_id}>"

    if structured_output is not None and "strategy" not in structured_output:
        strategy = _strategy_from_feedbacks(feedbacks)
        if strategy is not None:
            structured_output = {**structured_output, "strategy": strategy}

    if rationale is None and structured_output is not None:
        rationale = _as_text(structured_output.get("rationale"))

    return {
        "incident_id": incident_id,
        "trace_id": trace_id,
        "outputs": structured_output,
        "rationale": rationale,
        "expectations": expectations,
        "feedbacks": feedbacks,
        "_has_assessments": bool(assessments),
    }


def _root_span(trace: Any) -> Any | None:
    """Devuelve el span raíz de una traza (o el primero si no hay jerarquía)."""
    spans = list(_safe_attr(_safe_attr(trace, "data"), "spans", []) or ())
    for span in spans:
        if _safe_attr(span, "parent_id") is None:
            return span
    return spans[0] if spans else None


def _expectations_from_assessments(assessments: Sequence[Any]) -> dict[str, Any]:
    """Extrae las expectations de las assessments de una traza."""
    expectations: dict[str, Any] = {}
    for assessment in assessments:
        expectation = _safe_attr(assessment, "expectation")
        if expectation is None:
            continue
        name = _as_text(_safe_attr(assessment, "name"))
        if name:
            expectations[name] = _safe_attr(expectation, "value")
    return dict(sorted(expectations.items()))


def _feedbacks_from_assessments(assessments: Sequence[Any]) -> list[dict[str, Any]]:
    """Extrae nombre, valor, rationale y error de cada Feedback de la traza."""
    feedbacks: list[dict[str, Any]] = []
    for assessment in assessments:
        if _safe_attr(assessment, "feedback") is None:
            continue
        name = _as_text(_safe_attr(assessment, "name")) or "feedback"
        error = _safe_attr(assessment, "error")
        if isinstance(error, str):
            error_message = _as_text(error)
        else:
            error_message = _as_text(_safe_attr(error, "error_message"))
        feedbacks.append(
            {
                "name": name,
                "value": _safe_attr(assessment, "value"),
                "rationale": _as_text(_safe_attr(assessment, "rationale")),
                "error": error_message,
            }
        )
    return sorted(feedbacks, key=lambda feedback: feedback["name"])


def _extract_incident_id(
    inputs: Mapping[str, Any] | None,
    outputs: Mapping[str, Any] | None,
    expectations: Mapping[str, Any],
    trace: Any,
) -> str | None:
    """Localiza el incident_id en la entrada, salida, expectations o prompt del agente."""
    for source in (inputs, outputs):
        if not source:
            continue
        for key in ("incident_id", "incidentId", "case_id", "id"):
            value = source.get(key)
            if value is not None:
                text = _as_text(value)
                if text:
                    return text

    for key in ("incident_id", "incidentId", "case_id"):
        value = expectations.get(key)
        if value is not None:
            text = _as_text(value)
            if text:
                return text

    info = _safe_attr(trace, "info")
    sources = (
        inputs,
        outputs,
        _safe_attr(info, "request_preview"),
        _safe_attr(info, "response_preview"),
    )
    for source in sources:
        text = _json_or_text(source)
        if not text:
            continue
        match = _NEW_INCIDENT_MARKER.search(text)
        if match:
            return match.group(1)
        for pattern in _INCIDENT_ID_PATTERNS:
            match = pattern.search(text)
            if match:
                return match.group(1)
    return None


def _extract_structured_output(outputs: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Extrae la salida estructurada y su rationale de la raíz de la traza."""
    data = _as_mapping(outputs)
    if not data:
        return None, None

    direct = _direct_case_output(data)
    if direct is not None:
        return direct, _as_text(direct.get("rationale"))

    nested = _as_mapping(data.get("result"))
    if nested is not None:
        direct = _direct_case_output(nested)
        if direct is not None:
            return direct, _as_text(direct.get("rationale"))

    parsed = _as_mapping(data.get("parsed"))
    if parsed is None:
        parsed = _parsed_from_candidate_text(data)
    if parsed is not None:
        direct = _direct_case_output(parsed)
        if direct is not None:
            return direct, _as_text(direct.get("rationale"))

        duplicate_ids = parsed.get("duplicate_incident_ids")
        if isinstance(duplicate_ids, str):
            duplicate_of = [duplicate_ids] if duplicate_ids.strip() else []
        elif isinstance(duplicate_ids, (list, tuple, set)):
            duplicate_of = [str(item) for item in duplicate_ids]
        else:
            duplicate_of = None

        if duplicate_of is not None:
            rationale = _as_text(parsed.get("rationale"))
            structured = {
                "is_duplicate": bool(duplicate_of),
                "duplicate_of": duplicate_of,
                "rationale": rationale,
            }
            return structured, rationale

    return None, None


def _direct_case_output(data: Mapping[str, Any]) -> dict[str, Any] | None:
    """Reconoce una salida de caso ya estructurada (no una respuesta LLM cruda)."""
    if not (_CASE_OUTPUT_KEYS & set(data)):
        return None
    if not ({"is_duplicate", "duplicate_of", "strategy"} & set(data)):
        return None
    return {key: value for key, value in data.items() if key not in _LLM_PAYLOAD_KEYS}


def _parsed_from_candidate_text(data: Mapping[str, Any]) -> dict[str, Any] | None:
    """Recupera el JSON estructurado del texto de una respuesta de Gemini."""
    candidates = data.get("candidates")
    if not isinstance(candidates, list):
        return None
    for candidate in candidates:
        content = _as_mapping(candidate) or {}
        parts = content.get("parts")
        if not isinstance(parts, list):
            continue
        for part in parts:
            text = _as_text((_as_mapping(part) or {}).get("text"))
            if not text:
                continue
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                continue
            parsed_mapping = _as_mapping(parsed)
            if parsed_mapping is not None:
                return parsed_mapping
    return None


def _strategy_from_feedbacks(feedbacks: Sequence[Mapping[str, Any]]) -> str | None:
    """Infiere la estrategia observada desde el feedback determinista de estrategia."""
    for feedback in feedbacks:
        if feedback.get("name") != "short_circuit_strategy":
            continue
        rationale = _as_text(feedback.get("rationale")) or ""
        for pattern in _STRATEGY_PATTERNS:
            match = pattern.search(rationale)
            if match:
                return match.group(1)
    return None


# ---------------------------------------------------------------------------
# Renderizado puro (sin I/O ni red)
# ---------------------------------------------------------------------------
def render_experiment_markdown(
    experiment_name: str,
    runs: Sequence[Mapping[str, Any]],
    cases_by_run: Mapping[str, Sequence[Mapping[str, Any]]],
) -> str:
    """Renderiza un reporte Markdown comparativo a partir de datos ya consultados.

    Args:
        experiment_name: Nombre del experimento mostrado en el título.
        runs: Corridas seleccionadas. Cada una admite las claves ``run_id``,
            ``run_name``, ``start_time``, ``metrics`` y ``params``.
        cases_by_run: Casos por ``run_name``. Cada caso admite las claves
            ``incident_id``, ``trace_id``, ``outputs``, ``rationale``,
            ``expectations`` y ``feedbacks``. Cada feedback admite ``name``,
            ``value``, ``rationale`` y ``error``.

    Returns:
        Reporte Markdown terminado en salto de línea. La función no abre
        conexiones, no lee archivos y no llama a MLflow.
    """
    runs = list(runs)
    lines: list[str] = [f"# Inspección de evaluación: `{experiment_name}`", ""]
    lines.append(
        "Corrida más reciente por cada `run_name` distinto. "
        "La comparativa usa solo métricas cuya clave termina en `*/mean`."
    )
    lines.append("")
    lines.append(
        "Cuando la traza raíz es una llamada LLM, la salida estructurada se "
        "reconstruye del JSON devuelto por el modelo y la estrategia se toma "
        "del feedback `short_circuit_strategy`."
    )
    lines.append("")

    if not runs:
        lines.append("_No hay corridas para mostrar._")
        return "\n".join(lines) + "\n"

    lines.extend(_render_runs_table(runs))
    lines.append("")
    lines.extend(_render_metrics_table(runs))
    lines.append("")
    lines.append("## Detalle por caso")

    cases_by_incident: dict[str, dict[str, Mapping[str, Any]]] = {}
    for run in runs:
        run_name = str(run.get("run_name") or run.get("run_id") or "—")
        for case in cases_by_run.get(run_name) or ():
            incident_id = str(case.get("incident_id") or "—")
            cases_by_incident.setdefault(incident_id, {})[run_name] = case

    if not cases_by_incident:
        lines.append("")
        lines.append("_Sin casos registrados._")
    else:
        for incident_id in sorted(cases_by_incident, key=_incident_sort_key):
            lines.append("")
            lines.append(f"### {incident_id}")
            for run in runs:
                run_name = str(run.get("run_name") or run.get("run_id") or "—")
                case = cases_by_incident[incident_id].get(run_name)
                if case is None:
                    continue
                lines.append("")
                lines.append(f"#### {run_name}")
                lines.append("")
                lines.append(f"_Run ID: `{run.get('run_id') or '—'}`_")
                lines.append("")
                lines.extend(_render_case_details(case))

    return "\n".join(lines).rstrip() + "\n"


def _render_runs_table(runs: Sequence[Mapping[str, Any]]) -> list[str]:
    lines = [
        "## Corridas seleccionadas",
        "",
        "| Corrida | Run ID | Inicio (UTC) |",
        "| --- | --- | --- |",
    ]
    for run in runs:
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_cell(run.get("run_name") or run.get("run_id") or "—"),
                    _md_cell(run.get("run_id") or "—"),
                    _md_cell(run.get("start_time") or "—"),
                ]
            )
            + " |"
        )
    return lines


def _render_metrics_table(runs: Sequence[Mapping[str, Any]]) -> list[str]:
    lines = ["## Comparativa de métricas `*/mean`", ""]
    metric_names = _mean_metric_names(runs)
    if not metric_names:
        lines.append("_Sin métricas `*/mean` registradas._")
        return lines

    header = "| Métrica | " + " | ".join(
        _md_cell(run.get("run_name") or run.get("run_id") or "—") for run in runs
    ) + " |"
    separator = "| --- | " + " | ".join("---:" for _ in runs) + " |"
    lines.extend([header, separator])
    for metric in metric_names:
        cells = [
            _format_metric((run.get("metrics") or {}).get(metric))
            for run in runs
        ]
        lines.append(f"| `{metric}` | " + " | ".join(cells) + " |")
    return lines


def _render_case_details(case: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    trace_id = _as_text(case.get("trace_id"))
    if trace_id:
        lines.extend([f"_Trace ID: `{trace_id}`_", ""])

    lines.extend(["**Salida estructurada**", ""])
    outputs = case.get("outputs")
    if isinstance(outputs, Mapping) and outputs:
        lines.append(_json_block(outputs))
    else:
        lines.append("_No disponible._")
    lines.append("")

    lines.extend(["**Rationale del sistema**", ""])
    rationale = _as_text(case.get("rationale"))
    lines.append(rationale if rationale else "_No disponible._")
    lines.append("")

    lines.extend(["**Expectations**", ""])
    expectations = case.get("expectations") or {}
    if expectations:
        lines.extend(["| Expectation | Valor |", "| --- | --- |"])
        for name in sorted(expectations):
            lines.append(
                f"| `{_md_cell(name)}` | {_md_cell(_format_value(expectations[name]))} |"
            )
    else:
        lines.append("_Sin expectations registradas._")
    lines.append("")

    lines.extend(["**Feedback**", ""])
    feedbacks = list(case.get("feedbacks") or ())
    if feedbacks:
        lines.extend(["| Feedback | Valor | Rationale |", "| --- | --- | --- |"])
        for feedback in feedbacks:
            value = feedback.get("value")
            error = _as_text(feedback.get("error"))
            value_text = _format_value(value)
            if value is None and error:
                value_text = f"— (error: {error})"
            lines.append(
                f"| `{_md_cell(feedback.get('name') or 'feedback')}` | "
                f"{_md_cell(value_text)} | {_md_cell(feedback.get('rationale') or '—')} |"
            )
    else:
        lines.append("_Sin feedback registrado._")
    lines.append("")
    return lines


def _mean_metric_names(runs: Sequence[Mapping[str, Any]]) -> list[str]:
    names: set[str] = set()
    for run in runs:
        metrics = run.get("metrics") or {}
        names.update(str(name) for name in metrics if str(name).endswith("/mean"))
    return sorted(names)


# ---------------------------------------------------------------------------
# Utilidades de formato
# ---------------------------------------------------------------------------
def _safe_attr(obj: Any, name: str, default: Any = None) -> Any:
    """Accede a un atributo sin dejar que una traza perezosa rompa el reporte."""
    try:
        return getattr(obj, name, default)
    except Exception:
        return default


def _as_mapping(value: Any) -> dict[str, Any] | None:
    """Normaliza mappings, modelos Pydantic y cadenas JSON a un diccionario."""
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            dumped = model_dump()
        except Exception:
            dumped = None
        if isinstance(dumped, Mapping):
            return {str(key): item for key, item in dumped.items()}
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return None
        if isinstance(parsed, Mapping):
            return {str(key): item for key, item in parsed.items()}
    return None


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    text = value if isinstance(value, str) else str(value)
    text = text.strip()
    return text or None


def _json_or_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _json_block(value: Any) -> str:
    try:
        text = json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=str,
        )
    except TypeError:
        text = json.dumps(value, ensure_ascii=False, indent=2, default=str)
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}json\n{text}\n{fence}"


def _md_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("|", "\\|")
    text = text.replace("\n", "<br>")
    return text or "—"


def _format_value(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, str):
        return value or "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return str(value)


def _format_metric(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return _md_cell(value)
    if math.isnan(number) or math.isinf(number):
        return "—"
    return f"{number:.3f}"


def _format_start_time(start_time_ms: Any) -> str | None:
    if start_time_ms is None:
        return None
    try:
        timestamp = float(start_time_ms) / 1000.0
        return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S UTC"
        )
    except (TypeError, ValueError, OSError):
        return str(start_time_ms)


def _incident_sort_key(incident_id: str) -> tuple[int, str]:
    text = str(incident_id).strip()
    if not text or text.startswith("<"):
        return (1, text)
    return (0, text)


if __name__ == "__main__":
    raise SystemExit(main())
