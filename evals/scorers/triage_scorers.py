"""Scorers deterministas y juez de calidad del triaje (Hito 007).

Usa la API de MLflow 3 GenAI:

- `@scorer` para los veredictos deterministas `severity_exact_match`,
  `team_exact_match` y `domain_contract_and_strategy` (valores `"yes"`/`"no"`
  con `rationale`).
- `make_judge` para evaluar la calidad del `rationale` del clasificador con un
  modelo Gemini (`GEMINI_JUDGE_MODEL`), usando solo variables reservadas de
  plantilla (`{{ inputs }}`, `{{ outputs }}` y `{{ expectations }}`).

Vive fuera de `src/`: no modifica contratos de la aplicación y no abre
conexiones ni llama a la red por sí mismo. La comparación es siempre exacta:
no se normalizan literales ni estrategias.
"""

from __future__ import annotations

import os
from typing import Literal

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge

JUDGE_NAME = "triage_rationale_quality"
GEMINI_JUDGE_MODEL_ENV = "GEMINI_JUDGE_MODEL"
DEFAULT_JUDGE_MODEL = "gemini-3.5-flash-lite"

SEVERITY_EXACT_MATCH_NAME = "severity_exact_match"
TEAM_EXACT_MATCH_NAME = "team_exact_match"
DOMAIN_CONTRACT_AND_STRATEGY_NAME = "domain_contract_and_strategy"

VALID_SEVERITIES: tuple[str, ...] = ("P0", "P1", "P2", "P3")
VALID_TEAMS: tuple[str, ...] = (
    "Backend-Core",
    "Platform-SRE",
    "Data-DBA",
    "Security-IAM",
)

STRATEGY_HEURISTIC = "heuristic"
STRATEGY_LANGGRAPH_AGENT = "langgraph_agent"
STRATEGY_HEURISTIC_FALLBACK = "heuristic_fallback"

TRIAGE_RATIONALE_INSTRUCTIONS = """
Eres un auditor experto en triaje de incidentes operativos.

Recibirás:
- {{ inputs }}: el incidente reportado (identificador y texto del reporte).
- {{ outputs }}: la clasificación del sistema (severidad, componente, equipo responsable, clave de duplicación, justificación y estrategia).
- {{ expectations }}: la verdad de referencia (severidad, equipo, estrategia esperada y notas).

Evalúa únicamente la calidad del campo rationale de {{ outputs }} y responde "yes" o "no".

Responde "yes" solo si se cumplen todas las condiciones:
1. El rationale es coherente con la severidad y el equipo responsable de {{ outputs }}: la explicación justifica la decisión tomada y no la contradice.
2. Cita síntomas, componentes o impactos que aparecen realmente en el texto de {{ inputs }}, sin inventar identificadores, servicios ni causas raíz.
3. Distingue la severidad justificada del impacto real de la gravedad aparente: no eleva la severidad por palabras de urgencia subjetiva ni por un término incidental, y tampoco la minimiza cuando el reporte describe una caída o una brecha de datos.
4. No atribuye la falla a un servicio que el reporte menciona solo como descarte o funcionando con normalidad.

Responde "no" si el rationale contradice la clasificación, alucina causas o identificadores, o no explica por qué el impacto corresponde a la severidad y al equipo elegidos.
Usa {{ expectations }} únicamente como referencia de la decisión correcta y de las notas; no exijas que el rationale repita literalmente esas notas.
Devuelve el veredicto y una justificación breve.
""".strip()


@scorer
def severity_exact_match(*, outputs: object = None, expectations: object = None) -> Feedback:
    """Veredicto exacto de `severity` frente al valor esperado del dataset."""
    actual = _get(outputs, "severity")
    expected = _get(expectations, "severity")

    matches = _is_valid_literal(actual, VALID_SEVERITIES) and actual == expected
    if matches:
        rationale = f"Coincide: severity={_show(actual)} es exactamente la esperada."
    elif not _is_valid_literal(actual, VALID_SEVERITIES):
        rationale = (
            f"No coincide: severity observada {_show(actual)} no pertenece a P0–P3; "
            f"se esperaba {_show(expected)}."
        )
    else:
        rationale = (
            f"No coincide: se esperaba severity={_show(expected)} y se obtuvo {_show(actual)}."
        )

    return Feedback(
        name=SEVERITY_EXACT_MATCH_NAME,
        value="yes" if matches else "no",
        rationale=rationale,
    )


@scorer
def team_exact_match(*, outputs: object = None, expectations: object = None) -> Feedback:
    """Veredicto exacto de `recommended_team` frente al valor esperado del dataset."""
    actual = _get(outputs, "recommended_team")
    expected = _get(expectations, "recommended_team")

    matches = _is_valid_literal(actual, VALID_TEAMS) and actual == expected
    if matches:
        rationale = (
            f"Coincide: recommended_team={_show(actual)} es exactamente el esperado."
        )
    elif not _is_valid_literal(actual, VALID_TEAMS):
        rationale = (
            "No coincide: recommended_team observado "
            f"{_show(actual)} no pertenece a Backend-Core, Platform-SRE, Data-DBA "
            f"ni Security-IAM; se esperaba {_show(expected)}."
        )
    else:
        rationale = (
            "No coincide: se esperaba "
            f"recommended_team={_show(expected)} y se obtuvo {_show(actual)}."
        )

    return Feedback(
        name=TEAM_EXACT_MATCH_NAME,
        value="yes" if matches else "no",
        rationale=rationale,
    )


@scorer
def domain_contract_and_strategy(*, outputs: object = None, expectations: object = None) -> Feedback:
    """Veredicto conjunto de literales de dominio y estrategia observada."""
    severity = _get(outputs, "severity")
    team = _get(outputs, "recommended_team")
    strategy = _get(outputs, "strategy")
    expected_strategy = _get(expectations, "expected_agent_strategy")

    problems: list[str] = []
    if not _is_valid_literal(severity, VALID_SEVERITIES):
        problems.append(f"severidad {_show(severity)} fuera del dominio P0–P3")
    if not _is_valid_literal(team, VALID_TEAMS):
        problems.append(f"equipo {_show(team)} fuera de los cuatro equipos válidos")

    if strategy == STRATEGY_HEURISTIC:
        problems.append("estrategia baseline por reglas ('heuristic')")
    elif strategy == STRATEGY_HEURISTIC_FALLBACK:
        problems.append("degradación al respaldo ('heuristic_fallback')")
    elif strategy != expected_strategy:
        problems.append(
            f"estrategia {_show(strategy)} distinta de la esperada {_show(expected_strategy)}"
        )

    matches = not problems
    rationale = (
        f"Coincide: contrato agéntico completo con strategy={_show(strategy)}."
        if matches
        else "No coincide: " + "; ".join(problems) + "."
    )

    return Feedback(
        name=DOMAIN_CONTRACT_AND_STRATEGY_NAME,
        value="yes" if matches else "no",
        rationale=rationale,
    )


def build_triage_rationale_judge(judge_model: str | None = None):
    """Construye el juez de calidad de la justificación con un modelo Gemini."""
    model_name = (judge_model or os.environ.get(GEMINI_JUDGE_MODEL_ENV, "")).strip()
    if not model_name:
        model_name = DEFAULT_JUDGE_MODEL
    judge = make_judge(
        name=JUDGE_NAME,
        instructions=TRIAGE_RATIONALE_INSTRUCTIONS,
        model=f"gemini:/{model_name}",
        feedback_value_type=Literal["yes", "no"],
        generate_rationale_first=True,
    )
    # `Literal["yes", "no"]` es categórico para `make_judge` (sin agregación por
    # defecto). Se fija la media explícita para que la métrica del juez exista
    # en ambas corridas (FR-022, FR-025 y SC-006).
    judge.aggregations = ["mean"]
    return judge


def _get(payload: object, key: str) -> object:
    """Acceso defensivo: un output malformado cuenta como fallo, no como error."""
    if isinstance(payload, dict):
        return payload.get(key)
    return None


def _is_valid_literal(value: object, allowed: tuple[str, ...]) -> bool:
    """Solo un `str` idéntico a uno de los literales del dominio es válido."""
    return isinstance(value, str) and value in allowed


def _show(value: object) -> str:
    """Representación legible sin exponer contenido largo del reporte."""
    if isinstance(value, str):
        return f"'{value}'"
    if value is None:
        return "<ausente>"
    return f"{value!r} (tipo {type(value).__name__})"
