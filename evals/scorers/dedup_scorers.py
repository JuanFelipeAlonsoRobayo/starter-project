"""Scorers deterministas y juez de fundamentación del arnés de deduplicación.

Usa la API de MLflow 3 GenAI:

- `@scorer` para los veredictos deterministas `duplicate_decision_exact` y
  `short_circuit_strategy` (valores `"yes"`/`"no"` con `rationale`).
- `make_judge` para evaluar la calidad del `rationale` del agente con un modelo
  Gemini (`GEMINI_JUDGE_MODEL`), usando solo variables reservadas de plantilla
  (`{{ inputs }}`, `{{ outputs }}`, `{{ expectations }}`).

Vive fuera de `src/`: no modifica contratos de la aplicación y no abre
conexiones ni llama a la red por sí mismo.
"""

from __future__ import annotations

import os
from typing import Literal

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge

JUDGE_NAME = "dedup_rationale_groundedness"
GEMINI_JUDGE_MODEL_ENV = "GEMINI_JUDGE_MODEL"
DEFAULT_JUDGE_MODEL = "gemini-3.5-flash-lite"

STRATEGY_HEURISTIC_FALLBACK = "heuristic_fallback"
STRATEGY_SEMANTIC_SHORT_CIRCUIT = "semantic_short_circuit"
STRATEGY_LANGGRAPH_SEMANTIC_AGENT = "langgraph_semantic_agent"

DEDUP_RATIONALE_INSTRUCTIONS = """
Eres un auditor experto en detección de duplicados de incidentes operativos.

Recibirás:
- {{ inputs }}: el incidente consultado (identificador, título, texto y clave de correlación).
- {{ outputs }}: la decisión del detector (is_duplicate, duplicate_of, strategy y rationale).
- {{ expectations }}: la verdad de referencia (is_duplicate, duplicate_of, expected_agent_strategy y notes).

Evalúa únicamente la calidad del campo rationale de {{ outputs }} y responde "yes" o "no".

Responde "yes" solo si se cumplen todas las condiciones:
1. El rationale es coherente con is_duplicate y duplicate_of de {{ outputs }}.
2. Cita síntomas, componentes o causas que aparecen realmente en {{ inputs }}, sin inventar identificadores, componentes ni causas raíz, y sin atribuir la falla a un servicio mencionado en {{ inputs }} solo como descarte o funcionando con normalidad.
3. Cuando la decisión es duplicado, explica que la falla o causa raíz es la misma que la de los incidentes de duplicate_of.
4. Cuando la decisión es no duplicado, distingue el falso positivo: reconoce el parecido superficial (mismo componente, tema o severidad) y explica por qué la causa raíz es distinta.

Responde "no" si el rationale contradice la decisión, alucina causas o identificadores, o no justifica el descarte de un falso positivo.
Usa {{ expectations }} únicamente como referencia de la decisión correcta y de las notas; no exijas que el rationale repita literalmente esas notas.
Devuelve el veredicto y una justificación breve.
""".strip()


@scorer
def duplicate_decision_exact(outputs: dict, expectations: dict) -> Feedback:
    """Veredicto exacto de `is_duplicate` y del conjunto `duplicate_of`."""
    actual_is_duplicate = bool(_get(outputs, "is_duplicate"))
    expected_is_duplicate = bool(_get(expectations, "is_duplicate"))
    actual_ids = _as_id_set(_get(outputs, "duplicate_of"))
    expected_ids = _as_id_set(_get(expectations, "duplicate_of"))

    decision_matches = actual_is_duplicate == expected_is_duplicate
    ids_match = actual_ids == expected_ids
    matches = decision_matches and ids_match

    if matches:
        rationale = (
            f"Coincide: is_duplicate={expected_is_duplicate} y "
            f"duplicate_of={_format_ids(expected_ids)}."
        )
    elif not decision_matches:
        rationale = (
            "No coincide: se esperaba "
            f"is_duplicate={expected_is_duplicate} y se obtuvo {actual_is_duplicate}; "
            f"duplicate_of obtenido {_format_ids(actual_ids)} vs esperado "
            f"{_format_ids(expected_ids)}."
        )
    else:
        rationale = (
            "No coincide: is_duplicate es correcto, pero duplicate_of difiere; "
            f"obtenido {_format_ids(actual_ids)} vs esperado {_format_ids(expected_ids)}."
        )

    return Feedback(
        name="duplicate_decision_exact",
        value="yes" if matches else "no",
        rationale=rationale,
    )


@scorer
def short_circuit_strategy(outputs: dict, expectations: dict) -> Feedback:
    """Veredicto de la estrategia observada frente a la esperada por caso."""
    strategy = str(_get(outputs, "strategy") or "").strip()
    expected = str(_get(expectations, "expected_agent_strategy") or "").strip()

    if strategy == STRATEGY_HEURISTIC_FALLBACK:
        return Feedback(
            name="short_circuit_strategy",
            value="no",
            rationale=(
                "No coincide: el detector degradó a "
                f"'{STRATEGY_HEURISTIC_FALLBACK}' en lugar de completar el camino esperado."
            ),
        )

    required = (
        STRATEGY_SEMANTIC_SHORT_CIRCUIT
        if expected == STRATEGY_SEMANTIC_SHORT_CIRCUIT
        else STRATEGY_LANGGRAPH_SEMANTIC_AGENT
    )
    matches = strategy == required
    rationale = (
        f"Coincide: strategy='{strategy}' es la estrategia esperada."
        if matches
        else f"No coincide: se esperaba strategy='{required}' y se obtuvo '{strategy or '<vacía>'}'."
    )
    return Feedback(
        name="short_circuit_strategy",
        value="yes" if matches else "no",
        rationale=rationale,
    )


def build_dedup_rationale_judge(judge_model: str | None = None):
    """Construye el juez de fundamentación del `rationale` con un modelo Gemini."""
    model_name = (judge_model or os.environ.get(GEMINI_JUDGE_MODEL_ENV, "")).strip()
    if not model_name:
        model_name = DEFAULT_JUDGE_MODEL
    return make_judge(
        name=JUDGE_NAME,
        instructions=DEDUP_RATIONALE_INSTRUCTIONS,
        model=f"gemini:/{model_name}",
        feedback_value_type=Literal["yes", "no"],
        generate_rationale_first=True,
    )


def _get(payload: object, key: str) -> object:
    """Acceso defensivo: un output malformado cuenta como fallo, no como error."""
    if isinstance(payload, dict):
        return payload.get(key)
    return None


def _as_id_set(value: object) -> set[str]:
    """Normaliza `duplicate_of` a un conjunto de identificadores de texto."""
    if value is None:
        return set()
    if isinstance(value, str):
        return {value}
    if isinstance(value, (list, tuple, set)):
        return {str(item) for item in value}
    return {str(value)}


def _format_ids(ids: set[str]) -> str:
    return "[" + ", ".join(sorted(ids)) + "]" if ids else "[]"
