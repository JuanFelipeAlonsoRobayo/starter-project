"""Adaptador saliente: detección de duplicados con LangGraph + fallback heurístico.

Implementa `DuplicateDetectorPort` (definido en `src.application.ports`).
Capa externa: `langgraph`, `langchain_google_genai`, `pydantic` y `os.environ`
viven **sólo aquí**; `src/domain` y `src/application` no se contaminan.

- `HeuristicDuplicateDetector`: búsqueda clásica por `duplicate_group_key`.
- `LangGraphDuplicateDetector`: `StateGraph` con 3 nodos + enrutamiento
  condicional sobre candidatos semánticos; verificación por LLM estructurada;
  fallback heurístico ante error, `GEMINI_API_KEY` ausente, excepción o timeout.
"""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from typing import Any, Protocol, TypedDict

from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from src.application.ports import (
    DuplicateDetectorPort,
    IncidentRepositoryPort,
    IncidentSemanticSearchPort,
)
from src.domain.models import DuplicateDetectionResult, SimilarIncidentMatch

# --- Parámetros semánticos ----------------------------------------------------
SEMANTIC_LIMIT = 5
SEMANTIC_MIN_SIMILARITY = 0.68

# --- Estrategias (DuplicateDetectionResult.strategy) --------------------------
STRATEGY_HEURISTIC = "heuristic"
STRATEGY_HEURISTIC_FALLBACK = "heuristic_fallback"
STRATEGY_SEMANTIC_SHORT_CIRCUIT = "semantic_short_circuit"
STRATEGY_LANGGRAPH_SEMANTIC_LLM = "langgraph_semantic_llm"

# --- Entorno (sólo capa externa) ----------------------------------------------
GEMINI_MODEL_ENV = "GEMINI_MODEL"
GEMINI_API_KEY_ENV = "GEMINI_API_KEY"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

# --- Nodos --------------------------------------------------------------------
NODE_RETRIEVE_CANDIDATES = "retrieve_candidates"
NODE_VERIFY_DUPLICATES = "verify_duplicates"
NODE_FALLBACK_HEURISTIC = "fallback_heuristic"

_log = logging.getLogger("incidentops.langgraph_duplicate_detector")


class _DuplicateVerification(BaseModel):
    """Esquema Pydantic interno para `.with_structured_output(...)`."""

    duplicate_incident_ids: list[str] = Field(default_factory=list)
    rationale: str = ""


class _Verifier(Protocol):
    """Verificador estructurado compatible con un runnable LangChain."""

    def invoke(self, input: object) -> object: ...


class _DuplicateState(TypedDict, total=False):
    """Estado tipado del `StateGraph`."""

    incident_id: str
    title: str
    raw_text: str
    duplicate_group_key: str
    query_text: str
    candidates: list[SimilarIncidentMatch]
    candidate_ids: list[str]
    error: str | None
    result: DuplicateDetectionResult


class HeuristicDuplicateDetector(DuplicateDetectorPort):
    """Detector clásico por `duplicate_group_key` (sin LLM ni store semántico)."""

    def __init__(self, repository: IncidentRepositoryPort) -> None:
        self._repository = repository

    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
        strategy: str = STRATEGY_HEURISTIC,
    ) -> DuplicateDetectionResult:
        """Búsqueda clásica por `duplicate_group_key`; `strategy='heuristic'` (o `'heuristic_fallback'`)."""
        duplicates = self._repository.find_open_duplicates(
            duplicate_group_key=duplicate_group_key,
            exclude_incident_id=incident_id,
        )
        ids = [duplicate.incident_id for duplicate in duplicates]
        rationale = (
            f"{len(ids)} incidente(s) abierto(s) con duplicate_group_key='{duplicate_group_key}'."
            if ids
            else "Sin incidentes abiertos con el mismo duplicate_group_key."
        )
        return DuplicateDetectionResult(
            is_duplicate=bool(ids),
            duplicate_of=ids,
            strategy=strategy,
            rationale=rationale,
            candidate_ids=list(ids),
        )


class LangGraphDuplicateDetector(DuplicateDetectorPort):
    """Detector `DuplicateDetectorPort` basado en `StateGraph` + semántica + LLM estructurado."""

    def __init__(
        self,
        semantic_store: IncidentSemanticSearchPort,
        fallback_detector: DuplicateDetectorPort | None = None,
        repository: IncidentRepositoryPort | None = None,
        verifier: _Verifier | None = None,
        min_similarity: float = SEMANTIC_MIN_SIMILARITY,
    ) -> None:
        self._semantic_store = semantic_store
        self._verifier = verifier
        self._min_similarity = min_similarity
        if fallback_detector is not None:
            self._fallback_detector: DuplicateDetectorPort = fallback_detector
        elif repository is not None:
            self._fallback_detector = HeuristicDuplicateDetector(repository)
        else:
            raise ValueError("LangGraphDuplicateDetector requiere `fallback_detector` o `repository`.")
        self._graph = self._build_graph()

    # --- Puerto ---------------------------------------------------------------
    def detect_open_duplicates(
        self, incident_id: str, title: str, raw_text: str, duplicate_group_key: str
    ) -> DuplicateDetectionResult:
        """Detecta duplicados abiertos vía grafo; nunca lanza: termina en fallback heurístico."""
        query_text = f"{title}\n{raw_text}"
        initial: _DuplicateState = {
            "incident_id": incident_id,
            "title": title,
            "raw_text": raw_text,
            "duplicate_group_key": duplicate_group_key,
            "query_text": query_text,
            "candidates": [],
            "candidate_ids": [],
            "error": None,
        }
        try:
            final = self._graph.invoke(initial)
            result = final.get("result")
            if isinstance(result, DuplicateDetectionResult):
                return result
        except Exception as exc:  # el grafo no debe abortar la creación
            _log.warning("error en grafo de duplicados; fallback heurístico: %s", exc)
        return replace(
            self._fallback_detector.detect_open_duplicates(
                incident_id=incident_id,
                title=title,
                raw_text=raw_text,
                duplicate_group_key=duplicate_group_key,
            ),
            strategy=STRATEGY_HEURISTIC_FALLBACK,
        )

    # --- Construcción del grafo ----------------------------------------------
    def _build_graph(self) -> Any:
        graph: StateGraph = StateGraph(_DuplicateState)
        graph.add_node(NODE_RETRIEVE_CANDIDATES, self._retrieve_candidates)
        graph.add_node(NODE_VERIFY_DUPLICATES, self._verify_duplicates)
        graph.add_node(NODE_FALLBACK_HEURISTIC, self._fallback_heuristic)
        graph.add_edge(START, NODE_RETRIEVE_CANDIDATES)
        graph.add_conditional_edges(
            NODE_RETRIEVE_CANDIDATES,
            self._route_after_retrieval,
            {
                NODE_FALLBACK_HEURISTIC: NODE_FALLBACK_HEURISTIC,
                NODE_VERIFY_DUPLICATES: NODE_VERIFY_DUPLICATES,
                END: END,
            },
        )
        graph.add_conditional_edges(
            NODE_VERIFY_DUPLICATES,
            self._route_after_verification,
            {NODE_FALLBACK_HEURISTIC: NODE_FALLBACK_HEURISTIC, END: END},
        )
        graph.add_edge(NODE_FALLBACK_HEURISTIC, END)
        return graph.compile()

    # --- Nodo 1: retrieve_candidates -----------------------------------------
    def _retrieve_candidates(self, state: _DuplicateState) -> dict[str, Any]:
        query_text = state.get("query_text") or f"{state['title']}\n{state['raw_text']}"
        try:
            candidates = self._semantic_store.search_similar(
                query_text=query_text,
                limit=SEMANTIC_LIMIT,
                only_open=True,
                exclude_incident_id=state["incident_id"],
                min_similarity=self._min_similarity,
            )
        except Exception as exc:  # cualquier excepción del store -> fallback
            _log.warning("error en store semántico; fallback heurístico: %s", exc)
            return {"candidates": [], "candidate_ids": [], "error": f"semantic_store_error: {exc}"}

        candidate_ids = [candidate.incident_id for candidate in candidates]
        if len(candidates) == 0:  # short-circuit: END, 0 llamadas al LLM
            return {
                "candidates": [],
                "candidate_ids": [],
                "error": None,
                "result": DuplicateDetectionResult(
                    is_duplicate=False,
                    duplicate_of=[],
                    strategy=STRATEGY_SEMANTIC_SHORT_CIRCUIT,
                    rationale=(
                        "Sin candidatos semánticos con similarity_score >= "
                        f"{SEMANTIC_MIN_SIMILARITY}; no se invoca al LLM."
                    ),
                    candidate_ids=[],
                ),
            }
        return {"candidates": list(candidates), "candidate_ids": candidate_ids, "error": None}

    # --- Arista condicional: route_after_retrieval ---------------------------
    @staticmethod
    def _route_after_retrieval(state: _DuplicateState) -> str:
        if state.get("error"):
            return NODE_FALLBACK_HEURISTIC
        if len(state.get("candidates", [])) == 0:
            return END
        return NODE_VERIFY_DUPLICATES

    # --- Nodo 2: verify_duplicates -------------------------------------------
    def _verify_duplicates(self, state: _DuplicateState) -> dict[str, Any]:
        candidate_ids = list(state.get("candidate_ids", []))
        if self._verifier is None and not os.environ.get(GEMINI_API_KEY_ENV, "").strip():
            return {"error": f"missing {GEMINI_API_KEY_ENV}"}
        try:
            verifier = self._verifier or _build_default_verifier()
            verdict = verifier.invoke(_build_prompt(state))
            duplicate_ids = _extract_duplicate_ids(verdict, candidate_ids)
            return {
                "error": None,
                "result": DuplicateDetectionResult(
                    is_duplicate=bool(duplicate_ids),
                    duplicate_of=duplicate_ids,
                    strategy=STRATEGY_LANGGRAPH_SEMANTIC_LLM,
                    rationale=_extract_rationale(verdict),
                    candidate_ids=candidate_ids,
                ),
            }
        except Exception as exc:  # excepción/timeout -> fallback
            _log.warning("error verificando duplicados con LLM; fallback heurístico: %s", exc)
            return {"error": f"verifier_error: {exc}"}

    # --- Arista condicional tras verificación --------------------------------
    @staticmethod
    def _route_after_verification(state: _DuplicateState) -> str:
        if state.get("error"):
            return NODE_FALLBACK_HEURISTIC
        return END

    # --- Nodo 3: fallback_heuristic ------------------------------------------
    def _fallback_heuristic(self, state: _DuplicateState) -> dict[str, Any]:
        result = self._fallback_detector.detect_open_duplicates(
            incident_id=state["incident_id"],
            title=state["title"],
            raw_text=state["raw_text"],
            duplicate_group_key=state["duplicate_group_key"],
        )
        return {"error": None, "result": replace(result, strategy=STRATEGY_HEURISTIC_FALLBACK)}


def _build_default_verifier() -> _Verifier:
    """`ChatGoogleGenerativeAI` + `.with_structured_output(...)` (Gemini, lazy)."""
    llm = ChatGoogleGenerativeAI(
        model=os.environ.get(GEMINI_MODEL_ENV, DEFAULT_GEMINI_MODEL),
        google_api_key=os.environ.get(GEMINI_API_KEY_ENV),
    )
    return llm.with_structured_output(_DuplicateVerification)


def _build_prompt(state: _DuplicateState) -> str:
    """Prompt: misma falla/causa raíz; rechaza falsos positivos del mismo componente."""
    lines = [
        "Eres un verificador de duplicados de incidentes.",
        "Decide cuáles CANDIDATOS comparten REALMENTE la misma falla o causa raíz probable",
        "que el INCIDENTE NUEVO. Rechaza falsos positivos: mismo componente, tema parecido,",
        "misma severidad o mismo equipo NO implican duplicado si la causa/falla difiere.",
        "Devuelve `duplicate_incident_ids` con los `incident_id` exactos de los candidatos",
        "que SÍ son el mismo incidente subyacente (lista vacía si ninguno) y una `rationale`.",
        "",
        "## INCIDENTE NUEVO",
        f"incident_id: {state['incident_id']}",
        f"title: {state['title']}",
        f"raw_text: {state['raw_text']}",
        f"duplicate_group_key: {state['duplicate_group_key']}",
        "",
        "## CANDIDATOS RECUPERADOS",
    ]
    for candidate in state.get("candidates", []):
        lines.append(
            f"- incident_id={candidate.incident_id} | component={candidate.component} | "
            f"status={candidate.status} | similarity_score={candidate.similarity_score:.4f} | "
            f"title={candidate.title} | snippet={candidate.snippet}"
        )
    return "\n".join(lines)


def _extract_duplicate_ids(verdict: object, candidate_ids: list[str]) -> list[str]:
    """IDs de duplicado del veredicto; filtra IDs inventados (deben ser candidatos)."""
    raw: object
    if isinstance(verdict, dict):
        raw = verdict.get("duplicate_incident_ids", [])
    else:
        raw = getattr(verdict, "duplicate_incident_ids", [])
    if not isinstance(raw, list):
        return []
    valid = set(candidate_ids)
    return [str(item) for item in raw if str(item) in valid]


def _extract_rationale(verdict: object) -> str:
    if isinstance(verdict, dict):
        return str(verdict.get("rationale", ""))
    return str(getattr(verdict, "rationale", ""))
