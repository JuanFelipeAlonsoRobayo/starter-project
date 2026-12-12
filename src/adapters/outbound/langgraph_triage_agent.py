"""Adaptador saliente: triaje agéntico con LangGraph y respaldo determinista (Hito 006).

Implementa `TriageClassifierPort` (`src.application.ports`). Capa externa:
`langgraph`, `langchain_google_genai`, `Pydantic`, `os.environ`, `GEMINI_*`
viven **sólo aquí**; `src.domain` y `src.application` no se contaminan. Inbound
no importa `RuleBasedTriageClassifier`/`LangGraphTriageAgent`; `factory` compone.

- `RuleBasedTriageClassifier`: determinista sobre
  `src.domain.triage_rules.classify_incident_report`; `strategy="heuristic"`
  (baseline) o `"heuristic_fallback"`; `similar_incident_ids=()`;
  `consistency_ratio=1.0`; sin red/LLM/cuota/`GEMINI_API_KEY`/`IncidentSemanticSearchPort`.
- `LangGraphTriageAgent`: `StateGraph`, nodos exactamente
  `retrieve_similar_incidents` -> `reason_triage` -> `fallback_rule_based` con
  aristas condicionales; `ChatGoogleGenerativeAI.with_structured_output(...)`;
  `IncidentSemanticSearchPort` reutilizado; `retrieve_similar_incidents`
  `only_open=false`, `limit=3`, `min_similarity=0.45`, no bloqueante; recuperación
  semántica sólo contexto (no playbook, no duplicado); valida salida; fallback
  automático `RuleBasedTriageClassifier`, `strategy="heuristic_fallback"`;
  `strategy="langgraph_agent"` si válido; `similar_incident_ids` real ≤3 orden
  similitud descendente; no `triage_strategy`; no `raw_text` output/echo/logs.

`strategy` siempre en minúscula: `heuristic`, `langgraph_agent`, `heuristic_fallback`.
"""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from typing import Any, Optional, Protocol, TypedDict, get_args

from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from src.adapters.outbound.observability import configure_mlflow_tracing
from src.application.ports import IncidentSemanticSearchPort, TriageClassifierPort
from src.domain.models import (
    RecommendedTeam,
    SeverityLevel,
    SimilarIncidentMatch,
    TriageResult,
)
from src.domain.triage_rules import classify_incident_report

# --- Parámetros semánticos H006 ----------------------------------------------
SEMANTIC_LIMIT = 3
SEMANTIC_MIN_SIMILARITY = 0.45
ONLY_OPEN_HISTORY = False

# --- Estrategias (TriageResult.strategy; siempre minúscula) ------------------
STRATEGY_HEURISTIC = "heuristic"
STRATEGY_LANGGRAPH_AGENT = "langgraph_agent"
STRATEGY_HEURISTIC_FALLBACK = "heuristic_fallback"
VALID_STRATEGIES = (STRATEGY_HEURISTIC, STRATEGY_LANGGRAPH_AGENT, STRATEGY_HEURISTIC_FALLBACK)

# --- Entorno (sólo capa externa) ---------------------------------------------
GEMINI_API_KEY_ENV = "GEMINI_API_KEY"
GEMINI_MODEL_ENV = "GEMINI_MODEL"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

# --- Nodos -------------------------------------------------------------------
NODE_RETRIEVE_SIMILAR_INCIDENTS = "retrieve_similar_incidents"
NODE_REASON_TRIAGE = "reason_triage"
NODE_FALLBACK_RULE_BASED = "fallback_rule_based"

_VALID_SEVERITIES = get_args(SeverityLevel)
_VALID_TEAMS = get_args(RecommendedTeam)

_log = logging.getLogger("incidentops.langgraph_triage_agent")

_NO_TRIAGE_STRATEGY = "triage_strategy"  # rechazado; nunca salida


class _TriageOutput(BaseModel):
    """Esquema `Pydantic` outbound sólo para `.with_structured_output(...)`.

    No `strategy`, `similar_incident_ids`, `consistency_ratio`, `triage_strategy`,
    `raw_text`, `title`, `incident_id`; no dominio. `recommended_team`/severidad
    validados explícitamente tras la llamada.
    """

    severity: str
    component: str
    recommended_team: str
    duplicate_group_key: str
    rationale: str = Field(default="")


class _ReasonRunnable(Protocol):
    """Runnable LangChain estructurado inyectable (offline tests)."""

    def invoke(self, input: object) -> object: ...


class _TriageState(TypedDict, total=False):
    """Estado tipado del `StateGraph`."""

    incident_id: str
    raw_text: str
    query_text: str
    similar_incident_ids: tuple[str, ...]
    error: Optional[str]
    result: TriageResult


class RuleBasedTriageClassifier(TriageClassifierPort):
    """Clasificador determinista sobre `classify_incident_report`. Siempre disponible."""

    def __init__(self, strategy: str = STRATEGY_HEURISTIC) -> None:
        if strategy not in (STRATEGY_HEURISTIC, STRATEGY_HEURISTIC_FALLBACK):
            strategy = STRATEGY_HEURISTIC
        self._strategy = strategy

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """`classify_incident_report`; `strategy` minúscula; `similar=()`; `1.0`; sin IO/red/key."""
        base = classify_incident_report(incident_id=incident_id, raw_text=raw_text)
        return replace(
            base,
            strategy=self._strategy,
            similar_incident_ids=(),
            consistency_ratio=1.0,
        )


class LangGraphTriageAgent(TriageClassifierPort):
    """`TriageClassifierPort` con `StateGraph` + semántica + LLM estructurado + fallback."""

    def __init__(
        self,
        semantic_store: Optional[IncidentSemanticSearchPort] = None,
        fallback: Optional[RuleBasedTriageClassifier] = None,
        reason_runnable: Optional[_ReasonRunnable] = None,
        semantic_limit: int = SEMANTIC_LIMIT,
        min_similarity: float = SEMANTIC_MIN_SIMILARITY,
        only_open: bool = ONLY_OPEN_HISTORY,
    ) -> None:
        configure_mlflow_tracing()
        self._semantic_store = semantic_store
        self._fallback = fallback or RuleBasedTriageClassifier(strategy=STRATEGY_HEURISTIC_FALLBACK)
        self._reason_runnable = reason_runnable
        self._semantic_limit = max(1, min(SEMANTIC_LIMIT, int(semantic_limit)))
        self._min_similarity = min_similarity
        self._only_open = only_open
        self._graph = self._build_graph()

    # --- Puerto ---------------------------------------------------------------
    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """`StateGraph`; nunca lanza; termina con `TriageResult` válido (`langgraph_agent`/`heuristic_fallback`)."""
        initial: _TriageState = {
            "incident_id": incident_id,
            "raw_text": raw_text,
            "query_text": raw_text,
            "similar_incident_ids": (),
            "error": None,
        }
        try:
            final = self._graph.invoke(initial)
            result = final.get("result")
            if isinstance(result, TriageResult) and _is_valid_triage_result(result):
                return result
        except Exception as exc:  # nunca abortar; `raw_text` no log
            _log.warning("error en grafo de triaje; fallback determinista (%s)", type(exc).__name__)
        return self._fallback_result(incident_id=incident_id, raw_text=raw_text)

    # --- Construcción del grafo ----------------------------------------------
    def _build_graph(self) -> Any:
        graph: StateGraph = StateGraph(_TriageState)
        graph.add_node(NODE_RETRIEVE_SIMILAR_INCIDENTS, self._retrieve_similar_incidents)
        graph.add_node(NODE_REASON_TRIAGE, self._reason_triage)
        graph.add_node(NODE_FALLBACK_RULE_BASED, self._fallback_rule_based)
        graph.add_edge(START, NODE_RETRIEVE_SIMILAR_INCIDENTS)
        # tras recuperación: siempre `reason_triage`; falla semántica NO => `heuristic_fallback`
        graph.add_edge(NODE_RETRIEVE_SIMILAR_INCIDENTS, NODE_REASON_TRIAGE)
        # tras razonamiento: `END` si `TriageResult` válido, si no `fallback_rule_based`
        graph.add_conditional_edges(
            NODE_REASON_TRIAGE,
            self._route_after_reason,
            {END: END, NODE_FALLBACK_RULE_BASED: NODE_FALLBACK_RULE_BASED},
        )
        graph.add_edge(NODE_FALLBACK_RULE_BASED, END)
        return graph.compile()

    # --- Nodo 1: retrieve_similar_incidents ----------------------------------
    def _retrieve_similar_incidents(self, state: _TriageState) -> dict[str, Any]:
        """`IncidentSemanticSearchPort.search_similar`; `only_open=false`,`limit=3`,`min_similarity=0.45`.

        No bloqueante; `similar_incident_ids=()`; no `raw_text` output; no `DuplicateDetectorPort`;
        no `heuristic_fallback` sólo por semántica; no store => sin historial. No inventado.
        """
        similar: tuple[str, ...] = ()
        if self._semantic_store is not None:
            query_text = state.get("query_text") or state.get("raw_text") or ""
            try:
                matches = self._semantic_store.search_similar(
                    query_text=query_text,
                    limit=self._semantic_limit,
                    only_open=self._only_open,
                    min_similarity=self._min_similarity,
                )
                similar = _extract_similar_incident_ids(matches, self._semantic_limit)
            except Exception as exc:  # semántica no aborta; `raw_text` no log
                _log.warning("error recuperando incidentes similares; similar=[] (%s)", type(exc).__name__)
                similar = ()
        return {"similar_incident_ids": similar, "error": None}

    # --- Nodo 2: reason_triage -----------------------------------------------
    def _reason_triage(self, state: _TriageState) -> dict[str, Any]:
        """`ChatGoogleGenerativeAI.with_structured_output(...)`; valida; `strategy="langgraph_agent"`."""
        similar = state.get("similar_incident_ids", ())
        if not isinstance(similar, tuple):
            similar = tuple(similar) if isinstance(similar, list) else ()
        incident_id = state.get("incident_id", "")
        raw_text = state.get("raw_text", "")

        if self._reason_runnable is None and not os.environ.get(GEMINI_API_KEY_ENV, "").strip():
            return {"error": "missing_api_key"}

        try:
            runnable = self._reason_runnable or _build_default_reason_runnable()
            verdict = runnable.invoke(_build_prompt(incident_id=incident_id, raw_text=raw_text, similar=similar))
            candidate = _candidate_to_triage_result(
                verdict=verdict,
                incident_id=incident_id,
                similar_incident_ids=similar,
            )
            if candidate is None:
                return {"error": "invalid_output"}
            return {"error": None, "result": candidate}
        except Exception as exc:  # proveedor/timeout/... -> fallback; no raw log
            _log.warning("error razonando triaje; fallback determinista (%s)", type(exc).__name__)
            return {"error": "provider_error"}

    # --- Arista condicional tras `reason_triage` ------------------------------
    @staticmethod
    def _route_after_reason(state: _TriageState) -> str:
        if not state.get("error") and isinstance(state.get("result"), TriageResult):
            if _is_valid_triage_result(state["result"]):  # type: ignore[index]
                return END
        return NODE_FALLBACK_RULE_BASED

    # --- Nodo 3: fallback_rule_based -----------------------------------------
    def _fallback_rule_based(self, state: _TriageState) -> dict[str, Any]:
        """`RuleBasedTriageClassifier`/`classify_incident_report`; `strategy="heuristic_fallback"`,`similar=[]`,`1.0`."""
        return {
            "error": None,
            "result": self._fallback_result(
                incident_id=state.get("incident_id", ""),
                raw_text=state.get("raw_text", ""),
            ),
        }

    def _fallback_result(self, incident_id: str, raw_text: str) -> TriageResult:
        base = self._fallback.classify(incident_id=incident_id, raw_text=raw_text)
        return replace(
            base,
            strategy=STRATEGY_HEURISTIC_FALLBACK,
            similar_incident_ids=(),
            consistency_ratio=1.0,
        )


def _build_default_reason_runnable() -> _ReasonRunnable:
    """`ChatGoogleGenerativeAI` + `.with_structured_output(...)`; `GEMINI_*` sólo outbound."""
    llm = ChatGoogleGenerativeAI(
        model=os.environ.get(GEMINI_MODEL_ENV, DEFAULT_GEMINI_MODEL),
        google_api_key=os.environ.get(GEMINI_API_KEY_ENV),
    )
    return llm.with_structured_output(_TriageOutput)  # type: ignore[return-value]


def _build_prompt(incident_id: str, raw_text: str, similar: tuple[str, ...]) -> str:
    """Prompt estructurado; no pide `strategy`/`similar`/`triage_strategy`; `raw_text` no en salida."""
    lines = [
        "Eres un clasificador de triaje de incidentes.",
        "Entiende el problema REAL aunque no use palabras clave literales (no exigir `502`/`urgente`).",
        "Devuelve `severity` (P0|P1|P2|P3), `component` no vacío, `recommended_team` "
        "(Backend-Core|Platform-SRE|Data-DBA|Security-IAM), `duplicate_group_key`, `rationale`.",
        "NO devuelvas `strategy`, `similar_incident_ids`, `triage_strategy`, `consistency_ratio`, "
        "`raw_text`, `title`, `incident_id`. NO inventes historial. El historial es contexto, no playbook, no duplicado.",
        "",
        f"incident_id: {incident_id}",
        "raw_text:",
        raw_text,
        "",
        "incidentes similares reales (sólo contexto; ids):",
        ", ".join(similar) if similar else "(ninguno)",
    ]
    return "\n".join(lines)


def _candidate_to_triage_result(
    verdict: object,
    incident_id: str,
    similar_incident_ids: tuple[str, ...],
) -> Optional[TriageResult]:
    """Valida salida; `strategy="langgraph_agent"`,`similar` de recuperación,`1.0`. No `triage_strategy`. No provider `strategy`."""
    data = _coerce_mapping(verdict)
    if data is None:
        return None

    # `triage_strategy` rechazado; `strategy` no provider-controlled; `similar` no provider.
    if _NO_TRIAGE_STRATEGY in data:
        return None

    severity = data.get("severity")
    component = data.get("component")
    recommended_team = data.get("recommended_team")
    duplicate_group_key = data.get("duplicate_group_key")
    rationale = data.get("rationale", "")

    if severity not in _VALID_SEVERITIES:
        return None
    if recommended_team not in _VALID_TEAMS:
        return None
    if not isinstance(component, str) or not component.strip():
        return None
    if not isinstance(duplicate_group_key, str) or not duplicate_group_key.strip():
        return None
    if not isinstance(rationale, str):
        return None

    return TriageResult(
        incident_id=incident_id,
        severity=severity,  # type: ignore[arg-type]
        component=component.strip(),
        recommended_team=recommended_team,  # type: ignore[arg-type]
        duplicate_group_key=duplicate_group_key.strip(),
        rationale=rationale,
        consistency_ratio=1.0,
        strategy=STRATEGY_LANGGRAPH_AGENT,
        similar_incident_ids=similar_incident_ids,
    )


def _coerce_mapping(verdict: object) -> Optional[dict[str, Any]]:
    """`dict`, `Pydantic` `_TriageOutput`, o `__dict__`; sin `None`; sin `raw_text`/`triage_strategy` confiable."""
    if verdict is None:
        return None
    if isinstance(verdict, dict):
        data: dict[str, Any] = dict(verdict)
    elif isinstance(verdict, _TriageOutput):
        data = verdict.model_dump()
    else:
        dumped = getattr(verdict, "model_dump", None)
        if callable(dumped):
            data = dict(dumped())
        elif hasattr(verdict, "__dict__"):
            data = {k: v for k, v in vars(verdict).items() if not k.startswith("_")}
        else:
            return None
    # `strategy`/`similar`/`consistency`/`triage_strategy`/`raw` no se toman del proveedor.
    return data


def _extract_similar_incident_ids(matches: object, limit: int) -> tuple[str, ...]:
    """`SimilarIncidentMatch.incident_id` reales; ≤3; orden DESC; no `None`; no inventado; no `raw_text`."""
    if not isinstance(matches, (list, tuple)):
        return ()
    ordered = sorted(
        (m for m in matches if isinstance(m, SimilarIncidentMatch)),
        key=lambda m: m.similarity_score,
        reverse=True,
    )
    ids: list[str] = []
    seen: set[str] = set()
    for match in ordered:
        incident_id = match.incident_id
        if not isinstance(incident_id, str):
            continue
        clean = incident_id.strip()
        if not clean or clean in seen:
            continue
        seen.add(clean)
        ids.append(clean)
        if len(ids) >= limit:
            break
    return tuple(ids)


def _is_valid_triage_result(result: TriageResult) -> bool:
    """`SeverityLevel`,`RecommendedTeam`,`component`,`duplicate_group_key`,`rationale`,`strategy`,`similar`,`1.0` válidos."""
    if not isinstance(result, TriageResult):
        return False
    if result.severity not in _VALID_SEVERITIES:
        return False
    if result.recommended_team not in _VALID_TEAMS:
        return False
    if not isinstance(result.component, str) or not result.component.strip():
        return False
    if not isinstance(result.duplicate_group_key, str) or not result.duplicate_group_key.strip():
        return False
    if not isinstance(result.rationale, str):
        return False
    if result.strategy not in VALID_STRATEGIES:
        return False
    if result.consistency_ratio != 1.0:
        return False
    similar = result.similar_incident_ids
    if not isinstance(similar, tuple):
        return False
    if len(similar) > SEMANTIC_LIMIT:
        return False
    if any(not isinstance(x, str) or not x for x in similar):
        return False
    if _NO_TRIAGE_STRATEGY == result.strategy:
        return False
    return True
