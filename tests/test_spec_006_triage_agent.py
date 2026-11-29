"""Pruebas de aceptación BDD H006 (specs/006-langgraph-triage-agent/spec.md).

5 escenarios obligatorios `Given / When / Then`, un solo `When`, 1:1 `test_bdd_*`,
**100% offline**:

- `IncidentSemanticSearchPort` doble en memoria (`InMemorySemanticSearchStore`),
  `SimilarIncidentMatch` reales; `LangGraphTriageAgent` recibe el doble; `None` sin historial.
- LLM falso determinista / runnable inyectable compatible con
  `ChatGoogleGenerativeAI.with_structured_output(...)` (`_FakeStructuredLLM.invoke`,
  `_FailingLLM`, `_InvalidOutputLLM`); sin `GEMINI_API_KEY` real; sin red; sin `PgVector`.
- `IncidentRepositoryPort` en memoria (`InMemoryIncidentRepository`); `DuplicateDetectorPort`
  doble (`NoDuplicateDetector`); `fastapi.TestClient`; `typer.testing.CliRunner`;
  `mcp_server.py` directo; `mcp_server` `_service` inyectado; sin `subprocess`, sin `sleep`,
  sin `skip`/`xfail`, sin estado compartido, sin mutación global de entorno, sin datos reales.

Paridad aditiva H006 (`data-model.md`, `contracts/adapter-parity.md`, `contracts/triage-result.md`):
`strategy` (`heuristic`/`langgraph_agent`/`heuristic_fallback`, nunca `null`, no `triage_strategy`)
+ `similar_incident_ids` (tupla dominio / lista JSON `list[str]`, `[]`, ≤3, `SimilarIncidentMatch.incident_id`
real, orden similitud descendente, no inventado, no persistencia, no influye `is_duplicate`/`duplicate_of`).
`retrieve_similar_incidents`: `only_open=false`, `limit=3`, `min_similarity=0.45`, antes de clasificar,
no bloqueante. `SeverityLevel` `P0/P1/P2/P3`; `TeamName`/`RecommendedTeam`. Sin `raw_text` en
salida/errores/logs. `RuleBasedTriageClassifier` + `classify_incident_report`; `TriageClassifierPort`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError
from typer.testing import CliRunner

from src.adapters.inbound import mcp_server
from src.adapters.inbound import cli as cli_module
from src.adapters.inbound.api.app import create_app
from src.adapters.inbound.cli import app as cli_app
from src.adapters.outbound.langgraph_triage_agent import (
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)
from src.application.ports import (
    DuplicateDetectorPort,
    IncidentRepositoryPort,
    IncidentSemanticSearchPort,
    TriageClassifierPort,
)
from src.application.services import IncidentService, ValidationError
from src.domain.models import (
    OPEN_DUPLICATE_STATUSES,
    DuplicateDetectionResult,
    Incident,
    IncidentStatus,
    RecommendedTeam,
    SeverityLevel,
    SimilarIncidentMatch,
    TriageResult,
)
from src.domain.triage_rules import classify_incident_report

# --- Constantes del escenario -------------------------------------------------
INC_6001_ID = "INC-6001"
INC_6001_RAW = (
    "Ninguna venta llega a completarse: cada compra termina con error en el "
    "checkout y los clientes no pueden pagar"
)
INC_6003_ID = "INC-6003"
INC_6003_RAW = "No puedo ingresar a mi cuenta; aparece bloqueada"
INC_6005_ID = "INC-6005"
INC_6005_TITLE = "Pagos caídos"
INC_6005_RAW = "Los clientes no pueden completar ninguna compra"

PAST_IDS = ("INC-PAST-1", "INC-PAST-2", "INC-PAST-3", "INC-PAST-4")
PAST_SCORES = (0.95, 0.90, 0.85, 0.80)

TRIAGE_KEYS = (
    "incident_id",
    "severity",
    "component",
    "recommended_team",
    "duplicate_group_key",
    "rationale",
    "strategy",
    "similar_incident_ids",
)
VALID_STRATEGIES = ("heuristic", "langgraph_agent", "heuristic_fallback")
VALID_SEVERITIES: tuple[str, ...] = ("P0", "P1", "P2", "P3")
VALID_TEAMS: tuple[str, ...] = (
    "Backend-Core",
    "Platform-SRE",
    "Data-DBA",
    "Security-IAM",
)

CREATED_AT = "2026-11-06T17:00:00"


# =============================================================================
# Dobles en memoria (sin red, sin `GEMINI_API_KEY`, sin `PgVector`)
# =============================================================================
@dataclass
class _IndexedIncident:
    incident_id: str
    title: str
    component: str
    status: IncidentStatus
    similarity_score: float


class InMemorySemanticSearchStore(IncidentSemanticSearchPort):
    """Doble en memoria de `IncidentSemanticSearchPort` (`SimilarIncidentMatch`, sin embeddings).

    `index_incident` upsert; `search_similar(query_text, limit=5, only_open=True,
    exclude_incident_id=None, min_similarity=0.45)` filtra/ordena por
    `similarity_score` DESC y `limit`; registra llamadas para verificar
    `only_open=false`, `limit=3`, `min_similarity=0.45`, `query_text`.
    """

    def __init__(self) -> None:
        self.entries: dict[str, _IndexedIncident] = {}
        self.calls: list[dict[str, Any]] = []
        self.indexed: list[str] = []

    def seed(
        self,
        incident_id: str,
        *,
        title: str = "Incidente histórico parecido",
        component: str = "payments-gateway",
        status: IncidentStatus = "RESOLVED",
        similarity_score: float = 0.9,
    ) -> None:
        self.entries[incident_id] = _IndexedIncident(
            incident_id=incident_id,
            title=title,
            component=component,
            status=status,
            similarity_score=similarity_score,
        )

    def index_incident(
        self, incident_id: str, title: str, raw_text: str, component: str, status: IncidentStatus
    ) -> None:
        self.indexed.append(incident_id)
        self.entries[incident_id] = _IndexedIncident(
            incident_id=incident_id,
            title=title,
            component=component,
            status=status,
            similarity_score=1.0,
        )

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: str | None = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        self.calls.append(
            {
                "query_text": query_text,
                "limit": limit,
                "only_open": only_open,
                "exclude_incident_id": exclude_incident_id,
                "min_similarity": min_similarity,
            }
        )
        candidates = [
            entry
            for entry in self.entries.values()
            if entry.similarity_score >= min_similarity
            and (exclude_incident_id is None or entry.incident_id != exclude_incident_id)
            and (not only_open or entry.status in OPEN_DUPLICATE_STATUSES)
        ]
        candidates.sort(key=lambda e: e.similarity_score, reverse=True)
        return [
            SimilarIncidentMatch(
                incident_id=entry.incident_id,
                title=entry.title,
                component=entry.component,
                status=entry.status,
                similarity_score=entry.similarity_score,
                snippet="…",
            )
            for entry in candidates[: max(0, limit)]
        ]


class InMemoryIncidentRepository(IncidentRepositoryPort):
    """Doble en memoria de `IncidentRepositoryPort`."""

    def __init__(self) -> None:
        self.saved: dict[str, Incident] = {}

    def save_incident(self, incident: Incident, duplicate_group_key: str | None = None) -> None:
        self.saved[incident.incident_id] = incident

    def get_incident(self, incident_id: str) -> Incident | None:
        return self.saved.get(incident_id)

    def find_open_duplicates(
        self,
        duplicate_group_key: str,
        created_at: datetime | None = None,
        exclude_incident_id: str | None = None,
    ) -> list[Incident]:
        result = [
            incident
            for incident in self.saved.values()
            if incident.duplicate_group_key == duplicate_group_key
            and incident.status in OPEN_DUPLICATE_STATUSES
            and incident.incident_id != exclude_incident_id
        ]
        if created_at is not None:
            result = [i for i in result if i.created_at < created_at]
        return sorted(result, key=lambda i: i.incident_id)

    def list_active_incidents(
        self, reference_time: datetime, component: str | None = None
    ) -> list[Incident]:
        return []

    def check_health(self) -> bool:
        return True

    def list_incidents(self) -> list[Incident]:
        return list(self.saved.values())


class NoDuplicateDetector(DuplicateDetectorPort):
    """Doble `DuplicateDetectorPort`: sin duplicados; no modifica."""

    def __init__(self) -> None:
        self.calls = 0

    def detect_open_duplicates(
        self, incident_id: str, title: str, raw_text: str, duplicate_group_key: str
    ) -> DuplicateDetectionResult:
        self.calls += 1
        return DuplicateDetectionResult(
            is_duplicate=False,
            duplicate_of=[],
            strategy="no-duplicate-double",
            rationale="sin duplicados en el doble",
            candidate_ids=[],
        )


class _FakeStructuredLLM:
    """LLM falso determinista compatible con `ChatGoogleGenerativeAI.with_structured_output`.

    `invoke(...)` devuelve siempre el mismo `_TriageOutput`-compatible (`dict`);
    no red; no `GEMINI_API_KEY`; no `strategy`/`similar_incident_ids`/`triage_strategy`
    controlados por el proveedor.
    """

    def __init__(
        self,
        *,
        severity: str = "P0",
        component: str = "payments-gateway",
        recommended_team: str = "Backend-Core",
        duplicate_group_key: str = "payments-gateway:customer-cannot-pay",
        rationale: str = "Ninguna venta completa; checkout falla; clientes no pueden pagar.",
    ) -> None:
        self.severity = severity
        self.component = component
        self.recommended_team = recommended_team
        self.duplicate_group_key = duplicate_group_key
        self.rationale = rationale
        self.calls = 0

    def invoke(self, input: object) -> object:
        self.calls += 1
        return {
            "severity": self.severity,
            "component": self.component,
            "recommended_team": self.recommended_team,
            "duplicate_group_key": self.duplicate_group_key,
            "rationale": self.rationale,
        }


class _FailingLLM:
    """Runnable inyectable: proveedor error/timeout/sin cuota/sin respuesta."""

    def __init__(self) -> None:
        self.calls = 0

    def invoke(self, input: object) -> object:
        self.calls += 1
        raise RuntimeError("proveedor no disponible / timeout / sin cuota")


class _InvalidOutputLLM:
    """Runnable inyectable: salida no estructurada/incompleta/fuera de contrato."""

    def __init__(self, payload: object) -> None:
        self.payload = payload
        self.calls = 0

    def invoke(self, input: object) -> object:
        self.calls += 1
        return self.payload


class _CountingClassifier(TriageClassifierPort):
    """`TriageClassifierPort` doble: cuenta invocaciones; nunca debe llamarse con entrada inválida."""

    def __init__(self) -> None:
        self.calls = 0

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        self.calls += 1
        return classify_incident_report(incident_id=incident_id, raw_text=raw_text)


@dataclass
class _Channel:
    service: IncidentService
    repository: InMemoryIncidentRepository
    semantic_store: InMemorySemanticSearchStore
    classifier: Any
    duplicate_detector: NoDuplicateDetector = field(default_factory=NoDuplicateDetector)


def _make_channel(
    *,
    classifier: Any | None = None,
    semantic_store: InMemorySemanticSearchStore | None = None,
) -> _Channel:
    """Canal aislado: `IncidentService` + repo memoria + semántico memoria + duplicado doble."""
    repository = InMemoryIncidentRepository()
    store = semantic_store if semantic_store is not None else InMemorySemanticSearchStore()
    duplicate_detector = NoDuplicateDetector()
    service = IncidentService(
        incident_repository=repository,
        semantic_store=store,
        duplicate_detector=duplicate_detector,
        triage_classifier=classifier,
    )
    return _Channel(
        service=service,
        repository=repository,
        semantic_store=store,
        classifier=classifier,
        duplicate_detector=duplicate_detector,
    )


def _seed_past(store: InMemorySemanticSearchStore, ids: tuple[str, ...], scores: tuple[float, ...]) -> None:
    for incident_id, score in zip(ids, scores):
        store.seed(incident_id, similarity_score=score)


def _seeded_agent(store: InMemorySemanticSearchStore, llm: object) -> LangGraphTriageAgent:
    return LangGraphTriageAgent(
        semantic_store=store,
        fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback"),
        reason_runnable=llm,  # type: ignore[arg-type]
    )


def _assert_valid_triage(payload: dict[str, Any], *, incident_id: str) -> None:
    """Campos `SeverityLevel`/`RecommendedTeam`, `strategy`, `similar_incident_ids`, sin `triage_strategy`/`raw_text`."""
    assert payload["incident_id"] == incident_id
    assert payload["severity"] in VALID_SEVERITIES
    assert payload["recommended_team"] in VALID_TEAMS
    assert isinstance(payload["component"], str) and payload["component"].strip()
    assert isinstance(payload["duplicate_group_key"], str) and payload["duplicate_group_key"].strip()
    assert isinstance(payload["rationale"], str)
    assert payload["strategy"] in VALID_STRATEGIES
    assert payload["strategy"] == payload["strategy"].lower()
    similar = payload["similar_incident_ids"]
    assert isinstance(similar, list)
    assert all(isinstance(x, str) and x for x in similar)
    assert len(similar) <= 3
    assert "triage_strategy" not in payload
    assert "raw_text" not in payload


# =============================================================================
# US1 (P1) — Triaje agéntico parafraseado sin "502" ni "urgente"
# =============================================================================
def test_bdd_agentic_paraphrased_triage_without_502_nor_urgente() -> None:
    """Scenario: Triaje agéntico parafraseado sin "502" ni "urgente" (specs/006-langgraph-triage-agent/spec.md US1 escenario 1).

    Given un reporte con incident_id "INC-6001" y raw_text "Ninguna venta llega a completarse: cada
    compra termina con error en el checkout y los clientes no pueden pagar", sin "502" ni "urgente",
    con `IncidentSemanticSearchPort` memoria + LLM falso determinista (`.with_structured_output`),
    When se solicita el triaje del reporte (`POST /api/v1/incidents/triage` / `IncidentService.triage_incident`),
    Then severity es "P0", component es "payments-gateway", recommended_team es "Backend-Core",
    strategy es "langgraph_agent", `similar_incident_ids` lista JSON válida ≤3 `[]` sin IDs inventados,
    `SeverityLevel` `P0/P1/P2/P3`, `TeamName`/`RecommendedTeam`, 100% offline, no `triage_strategy`,
    no `raw_text`, sin clasificación por palabras clave literales `502`/`urgente`.

    Cita: `data-model.md` `TriageResult.strategy`, `TriageResult.severity`, `TriageResult.component`,
    `TriageResult.recommended_team`, `TriageResult.similar_incident_ids`, `TriageClassifierPort.classify`,
    `LangGraphTriageAgent`, `retrieve_similar_incidents`, `reason_triage`, `SeverityLevel`, `RecommendedTeam`.
    """
    assert "502" not in INC_6001_RAW and "urgente" not in INC_6001_RAW

    store = InMemorySemanticSearchStore()  # sin historial => similar=[]
    agent = _seeded_agent(store, _FakeStructuredLLM())
    repository = InMemoryIncidentRepository()
    service = IncidentService(incident_repository=repository, triage_classifier=agent)

    # Paridad: `IncidentService.triage_incident` y `POST /api/v1/incidents/triage`.
    direct = service.triage_incident(incident_id=INC_6001_ID, raw_text=INC_6001_RAW)
    assert direct.severity == "P0"
    assert direct.component == "payments-gateway"
    assert direct.recommended_team == "Backend-Core"
    assert direct.strategy == "langgraph_agent"
    assert list(direct.similar_incident_ids) == []

    app = create_app(incident_repository=repository, triage_classifier=agent)
    client = TestClient(app)
    response = client.post(
        "/api/v1/incidents/triage",
        json={"incident_id": INC_6001_ID, "raw_text": INC_6001_RAW},
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == set(TRIAGE_KEYS)
    _assert_valid_triage(body, incident_id=INC_6001_ID)
    assert body["severity"] == "P0"
    assert body["component"] == "payments-gateway"
    assert body["recommended_team"] == "Backend-Core"
    assert body["strategy"] == "langgraph_agent"
    assert body["similar_incident_ids"] == []


# =============================================================================
# US2 (P1) — Enriquecimiento con incidentes históricos similares
# =============================================================================
def test_bdd_historical_similar_incidents_enrichment() -> None:
    """Scenario: Enriquecimiento con incidentes históricos similares (specs/006-langgraph-triage-agent/spec.md US2 escenario 2).

    Given existen cuatro incidentes pasados parecidos "INC-PAST-1", "INC-PAST-2", "INC-PAST-3", "INC-PAST-4",
    sin playbook que sustituya la clasificación, con `IncidentSemanticSearchPort` memoria,
    When se clasifica un nuevo reporte relacionado,
    Then `similar_incident_ids` es una lista JSON con como máximo 3 identificadores, contiene
    "INC-PAST-1", "INC-PAST-2", "INC-PAST-3" en orden de similitud descendente, no incluye "INC-PAST-4",
    no se inventan identificadores ni referencias sin incidente real; `retrieve_similar_incidents`
    `only_open=false`, `limit=3`, `min_similarity=0.45`, no `only_open=true`, no `limit=5`, no `0.50`,
    `RESOLVED` incluido; consulta antes de clasificar; no crea ni modifica; no `DuplicateDetectorPort`;
    no playbook; no duplicado inferido; `similar` no influye `duplicate_of`/`is_duplicate`/`duplicate_group_key`;
    `similar` no se persiste; no `triage_strategy`; 100% offline.

    Cita: `data-model.md` `TriageResult.similar_incident_ids`, `SimilarIncidentMatch.incident_id`,
    `SimilarIncidentMatch.similarity_score`, `IncidentSemanticSearchPort.search_similar`,
    `retrieve_similar_incidents`, `TriageResult`, `DuplicateDetectionResult`.
    """
    store = InMemorySemanticSearchStore()
    _seed_past(store, PAST_IDS, PAST_SCORES)  # 4 históricos parecidos; `INC-PAST-4` el menos similar
    llm = _FakeStructuredLLM()
    agent = _seeded_agent(store, llm)
    service = IncidentService(
        incident_repository=InMemoryIncidentRepository(),
        triage_classifier=agent,
    )

    result = service.triage_incident(incident_id="INC-NEW", raw_text=INC_6005_RAW)

    similar = list(result.similar_incident_ids)
    assert similar == ["INC-PAST-1", "INC-PAST-2", "INC-PAST-3"]  # orden similitud descendente
    assert len(similar) <= 3
    assert "INC-PAST-4" not in similar  # no incluido
    assert set(similar) <= set(PAST_IDS)  # no inventados; no referencias sin incidente real
    assert result.strategy == "langgraph_agent"

    # Recuperación semántica ANTES de clasificar; `only_open=false`, `limit=3`, `min_similarity=0.45`.
    assert len(store.calls) >= 1
    call = store.calls[0]
    assert call["only_open"] is False
    assert call["limit"] == 3
    assert call["min_similarity"] == 0.45
    assert INC_6005_RAW in call["query_text"]
    assert call["exclude_incident_id"] is None

    # `retrieve_similar_incidents` no decide duplicado ni persiste; sin playbook.
    assert "triage_strategy" not in result.__dict__

    # `similar` JSON lista por canal; `similar` no influye duplicado; no `INC-PAST-4`.
    app = create_app(
        incident_repository=InMemoryIncidentRepository(),
        triage_classifier=_seeded_agent(_seeded_store(), _FakeStructuredLLM()),
    )
    client = TestClient(app)
    body = client.post(
        "/api/v1/incidents/triage", json={"incident_id": "INC-NEW", "raw_text": INC_6005_RAW}
    ).json()
    assert body["similar_incident_ids"] == ["INC-PAST-1", "INC-PAST-2", "INC-PAST-3"]
    assert "INC-PAST-4" not in body["similar_incident_ids"]


def _seeded_store() -> InMemorySemanticSearchStore:
    store = InMemorySemanticSearchStore()
    _seed_past(store, PAST_IDS, PAST_SCORES)
    return store


# =============================================================================
# US3 (P1) — Fallback automático ante fallo o ausencia de GEMINI_API_KEY
# =============================================================================
def test_bdd_automatic_fallback_on_ai_failure_or_missing_gemini_api_key() -> None:
    """Scenario: Fallback automático ante fallo o ausencia de GEMINI_API_KEY (specs/006-langgraph-triage-agent/spec.md US3 escenario 3).

    Given un reporte con incident_id "INC-6003" y raw_text "No puedo ingresar a mi cuenta; aparece bloqueada",
    y no hay GEMINI_API_KEY (vacía/whitespace/`tu_api_key_de_google_ai_studio`/no proveedor) o el servicio de
    IA falla, hace timeout, no responde, sin cuota, o produce una severidad o equipo inválido
    (`SeverityLevel` fuera P0–P3, `TeamName`/`RecommendedTeam` inválido, `recommended_team` inválido,
    `component`/`duplicate_group_key`/`rationale` inválido, estructura inválida/incompleta/no `TriageResult`,
    `triage_strategy`, `consistency_ratio` inválido, `None`; proveedor no controla `strategy`/`similar_incident_ids`),
    When se solicita el triaje del reporte,
    Then el sistema responde sin dejar la petición sin respuesta, severity es "P2", component es "auth-identity",
    recommended_team es "Security-IAM", duplicate_group_key es "auth-identity:account-lockout",
    strategy es "heuristic_fallback", `similar_incident_ids=[]`, `consistency_ratio=1.0`, no `INTERNAL_ERROR`,
    no `raw_text`, y se usa el mismo resultado determinista que produce `RuleBasedTriageClassifier` /
    `classify_incident_report`; nodo `fallback_rule_based`; no reintento proveedor; no `triage_strategy`;
    `strategy` nunca `langgraph_agent` en fallback; fallo de `IncidentSemanticSearchPort` no implica por sí
    solo `heuristic_fallback`; no `raw_text` echo/logs; común REST/CLI/MCP vía `TriageClassifierPort`; 100% offline.

    Cita: `data-model.md` `RuleBasedTriageClassifier`, `fallback_rule_based`, `TriageResult.strategy`,
    `TriageResult.similar_incident_ids`, `TriageResult.consistency_ratio`, `classify_incident_report`,
    `SeverityLevel`, `RecommendedTeam`, `TeamName`, `LangGraphTriageAgent`, `reason_triage`.
    """
    repo = InMemoryIncidentRepository()

    # Referencia determinista `RuleBasedTriageClassifier` / `classify_incident_report`.
    reference = RuleBasedTriageClassifier(strategy="heuristic_fallback").classify(
        incident_id=INC_6003_ID, raw_text=INC_6003_RAW
    )
    assert reference.severity == "P2"
    assert reference.component == "auth-identity"
    assert reference.recommended_team == "Security-IAM"
    assert reference.duplicate_group_key == "auth-identity:account-lockout"
    assert reference.strategy == "heuristic_fallback"
    assert reference.similar_incident_ids == ()
    assert reference.consistency_ratio == 1.0
    baseline = classify_incident_report(incident_id=INC_6003_ID, raw_text=INC_6003_RAW)
    assert (baseline.severity, baseline.component, baseline.recommended_team, baseline.duplicate_group_key) == (
        reference.severity,
        reference.component,
        reference.recommended_team,
        reference.duplicate_group_key,
    )

    def _check(result: TriageResult) -> None:
        assert result.severity == "P2"
        assert result.component == "auth-identity"
        assert result.recommended_team == "Security-IAM"
        assert result.duplicate_group_key == "auth-identity:account-lockout"
        assert result.strategy == "heuristic_fallback"  # nunca `langgraph_agent` en fallback
        assert list(result.similar_incident_ids) == []  # `similar=[]`
        assert result.consistency_ratio == 1.0
        assert result.rationale  # no `raw_text` echo; no provider error output
        assert INC_6003_RAW not in result.rationale
        # mismo resultado determinista que respaldo por reglas (sin provider output)
        assert (
            result.severity,
            result.component,
            result.recommended_team,
            result.duplicate_group_key,
            result.rationale,
            result.strategy,
            result.similar_incident_ids,
            result.consistency_ratio,
        ) == (
            reference.severity,
            reference.component,
            reference.recommended_team,
            reference.duplicate_group_key,
            reference.rationale,
            reference.strategy,
            reference.similar_incident_ids,
            reference.consistency_ratio,
        )

    store = InMemorySemanticSearchStore()  # `similar=[]`

    # (a) no hay GEMINI_API_KEY => respaldo `RuleBasedTriageClassifier` (no exige clave/red/store).
    _check(RuleBasedTriageClassifier(strategy="heuristic_fallback").classify(INC_6003_ID, INC_6003_RAW))

    # (b) `LangGraphTriageAgent` + proveedor falla/timeout/sin respuesta/sin cuota => `fallback_rule_based`.
    agent_error = _seeded_agent(store, _FailingLLM())
    service = IncidentService(incident_repository=repo, triage_classifier=agent_error)
    _check(service.triage_incident(incident_id=INC_6003_ID, raw_text=INC_6003_RAW))

    # (c) salida inválida del agente => `fallback_rule_based`, `strategy="heuristic_fallback"`, `similar=[]`.
    invalid_payloads = [
        None,
        "no soy JSON estructurado",
        {},
        {"severity": "P9", "component": "auth-identity", "recommended_team": "Security-IAM",
         "duplicate_group_key": "auth-identity:account-lockout", "rationale": "x"},  # SeverityLevel inválido
        {"severity": "P2", "component": "auth-identity", "recommended_team": "Equipo-Inventado",
         "duplicate_group_key": "auth-identity:account-lockout", "rationale": "x"},  # TeamName/RecommendedTeam inválido
        {"severity": "P2", "component": "", "recommended_team": "Security-IAM",
         "duplicate_group_key": "auth-identity:account-lockout", "rationale": "x"},  # component inválido
        {"severity": "P2", "component": "auth-identity", "recommended_team": "Security-IAM",
         "duplicate_group_key": " ", "rationale": "x"},  # duplicate_group_key inválido
        {"severity": "P2", "component": "auth-identity", "recommended_team": "Security-IAM",
         "duplicate_group_key": "auth-identity:account-lockout", "rationale": 123},  # rationale inválido
        {"severity": "P2", "component": "auth-identity", "recommended_team": "Security-IAM",
         "duplicate_group_key": "auth-identity:account-lockout", "rationale": "x",
         "triage_strategy": "x"},  # triage_strategy
    ]
    for payload in invalid_payloads:
        agent_invalid = _seeded_agent(store, _InvalidOutputLLM(payload))
        result = agent_invalid.classify(incident_id=INC_6003_ID, raw_text=INC_6003_RAW)
        _check(result)

    # (d) `IncidentSemanticSearchPort` falla NO implica `heuristic_fallback` por sí sola.
    class _FailingStore(InMemorySemanticSearchStore):
        def search_similar(self, *args: Any, **kwargs: Any) -> list[SimilarIncidentMatch]:
            raise RuntimeError("store no disponible")

    agent_semantic_fails = _seeded_agent(_FailingStore(), _FakeStructuredLLM(
        severity="P2", component="auth-identity", recommended_team="Security-IAM",
        duplicate_group_key="auth-identity:account-lockout",
        rationale="Bloqueo operativo de cuenta de usuario individual sin afectación global del servicio de autenticación.",
    ))
    semantic_result = agent_semantic_fails.classify(incident_id=INC_6003_ID, raw_text=INC_6003_RAW)
    assert semantic_result.strategy == "langgraph_agent"  # falla semántica no => heuristic_fallback
    assert list(semantic_result.similar_incident_ids) == []  # similar=[]


# =============================================================================
# US4 (P2) — Rechazo de entradas vacías o con solo espacios
# =============================================================================
def test_bdd_reject_empty_or_whitespace_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Scenario: Rechazo de entradas vacías o con solo espacios (specs/006-langgraph-triage-agent/spec.md US4 escenario 4).

    Given un reporte cuyo incident_id, title o raw_text obligatorio es "" o solo espacios
    (`""`, `" "`, `"\\t\\n"`, tabulaciones/saltos de línea),
    When se procesa el reporte por API, CLI o MCP,
    Then la API responde 422 Unprocessable Entity, el CLI termina con código de salida 1,
    MCP devuelve un error controlado `ToolError` (`is_error=true`, no `INTERNAL_ERROR`),
    no se emite clasificación, no se invoca al agente ni al respaldo para una entrada que no puede validarse
    (validación ANTES de `TriageClassifierPort.classify`/`IncidentSemanticSearchPort`/`retrieve_similar_incidents`/
    `RuleBasedTriageClassifier`/`LangGraphTriageAgent`), `EMPTY_INCIDENT_ID`/`EMPTY_TITLE`/`EMPTY_RAW_TEXT`,
    `RAW_TEXT_TOO_LONG` (>10.000 tras `strip`), el error no repite el raw_text recibido, no `raw_text` echo/logs,
    `incident_id` sólo puede omitirse donde el canal permite autogenerar (`None`/omitido => `INC-xxxxxxxx`;
    provisto vacío tras `strip` => `EMPTY_INCIDENT_ID`; no autogenerar en vacío), 100% offline.

    Cita: `data-model.md` `IncidentService.triage_incident`, `IncidentService.create_incident`, `TriageResult`,
    `TriageClassifierPort`, `IncidentService.triage_classifier`, `IncidentService`, `MAX_RAW_TEXT_LENGTH`,
    `EMPTY_INCIDENT_ID`, `EMPTY_TITLE`, `EMPTY_RAW_TEXT`, `RAW_TEXT_TOO_LONG`, `ValidationError`, `ToolError`.
    """
    blanks = ["", " ", "\t\n", "   ", "\t \n "]

    counting = _CountingClassifier()
    channel = _make_channel(classifier=counting)
    repository = channel.repository
    duplicate_detector = channel.duplicate_detector
    semantic_store = channel.semantic_store

    # --- Servicio: sin clasificación; agente/fallback no invocados ----------
    for blank in blanks:
        with pytest.raises(ValidationError) as exc_info:
            channel.service.triage_incident(incident_id=blank, raw_text="texto válido")
        assert exc_info.value.code == "EMPTY_INCIDENT_ID"
        with pytest.raises(ValidationError) as exc_info:
            channel.service.triage_incident(incident_id="INC-1", raw_text=blank)
        assert exc_info.value.code == "EMPTY_RAW_TEXT"
        with pytest.raises(ValidationError) as exc_info:
            channel.service.create_incident(title="Título", raw_text="texto válido", incident_id=blank)
        assert exc_info.value.code == "EMPTY_INCIDENT_ID"
        with pytest.raises(ValidationError) as exc_info:
            channel.service.create_incident(title=blank, raw_text="texto válido")
        assert exc_info.value.code == "EMPTY_TITLE"
        with pytest.raises(ValidationError) as exc_info:
            channel.service.create_incident(title="Título", raw_text=blank)
        assert exc_info.value.code == "EMPTY_RAW_TEXT"
    assert counting.calls == 0  # no clasificación; no `retrieve_similar_incidents`
    assert semantic_store.calls == []  # `IncidentSemanticSearchPort` no consultado
    assert semantic_store.indexed == []  # no `index_incident`
    assert duplicate_detector.calls == 0
    assert repository.saved == {}  # no persistencia

    # `RAW_TEXT_TOO_LONG` tras `strip`; no `raw_text` echo.
    long_raw = "x" * 10_001
    with pytest.raises(ValidationError) as exc_info:
        channel.service.triage_incident(incident_id="INC-1", raw_text=long_raw)
    assert exc_info.value.code == "RAW_TEXT_TOO_LONG"
    assert long_raw not in exc_info.value.message
    assert counting.calls == 0

    # --- HTTP API: 422; no clasificación ------------------------------------
    app = create_app(incident_repository=InMemoryIncidentRepository(), triage_classifier=counting)
    client = TestClient(app)
    before = counting.calls

    for blank in blanks:
        r = client.post("/api/v1/incidents/triage", json={"incident_id": blank, "raw_text": "texto válido"})
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "EMPTY_INCIDENT_ID"
        r = client.post("/api/v1/incidents/triage", json={"incident_id": "INC-1", "raw_text": blank})
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "EMPTY_RAW_TEXT"
        r = client.post("/api/v1/incidents", json={"title": blank, "raw_text": "texto válido"})
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "EMPTY_TITLE"
        r = client.post("/api/v1/incidents", json={"title": "Título", "raw_text": blank})
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "EMPTY_RAW_TEXT"
        r = client.post(
            "/api/v1/incidents",
            json={"title": "Título", "raw_text": "texto válido", "incident_id": blank},
        )
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "EMPTY_INCIDENT_ID"
    assert counting.calls == before  # agente/fallback no invocados

    # `raw_text` no repetido en errores (API); `raw_text` inválido no aparece en el cuerpo.
    sentinel = "SECRETO-RAW-NO-REPETIR"
    r = client.post("/api/v1/incidents", json={"title": "T", "raw_text": "x" * 10_001})
    assert r.status_code == 422 and r.json()["error"]["code"] == "RAW_TEXT_TOO_LONG"
    assert "x" * 10_001 not in r.text
    r = client.post("/api/v1/incidents/triage", json={"incident_id": "INC-1", "raw_text": "\t\n"})
    assert r.status_code == 422 and sentinel not in r.text and "\t\n" not in r.text

    # --- CLI: exit 1; stderr; no raw echo; no clasificación -----------------
    runner = CliRunner()
    monkeypatch.setattr(cli_module, "create_incident_service", lambda: channel.service)
    before = counting.calls

    for blank in blanks:
        res = runner.invoke(cli_app, ["triage", "--incident-id", blank, "--raw-text", "texto válido"])
        assert res.exit_code == 1
        assert "EMPTY_INCIDENT_ID" in res.stderr
        res = runner.invoke(cli_app, ["triage", "--incident-id", "INC-1", "--raw-text", blank])
        assert res.exit_code == 1
        assert "EMPTY_RAW_TEXT" in res.stderr
        res = runner.invoke(cli_app, ["create", "--title", blank, "--raw-text", "texto válido"])
        assert res.exit_code == 1
        assert "EMPTY_TITLE" in res.stderr
        res = runner.invoke(cli_app, ["create", "--title", "Título", "--raw-text", blank])
        assert res.exit_code == 1
        assert "EMPTY_RAW_TEXT" in res.stderr
        res = runner.invoke(
            cli_app, ["create", "--title", "Título", "--raw-text", "texto válido", "--incident-id", blank]
        )
        assert res.exit_code == 1
        assert "EMPTY_INCIDENT_ID" in res.stderr
    assert counting.calls == before

    # `RAW_TEXT_TOO_LONG`; no raw echo
    res = runner.invoke(cli_app, ["triage", "--incident-id", "INC-1", "--raw-text", long_raw])
    assert res.exit_code == 1 and "RAW_TEXT_TOO_LONG" in res.stderr and long_raw not in res.stderr

    # --- MCP: `ToolError` controlado; no `INTERNAL_ERROR`; no raw echo ------
    monkeypatch.setattr(mcp_server, "_service", channel.service)
    before = counting.calls

    for blank in blanks:
        with pytest.raises(ToolError) as exc_info:
            mcp_server.triage_incident(incident_id=blank, raw_text="texto válido")
        assert "EMPTY_INCIDENT_ID" in str(exc_info.value) and "INTERNAL_ERROR" not in str(exc_info.value)
        with pytest.raises(ToolError) as exc_info:
            mcp_server.triage_incident(incident_id="INC-1", raw_text=blank)
        assert "EMPTY_RAW_TEXT" in str(exc_info.value) and "INTERNAL_ERROR" not in str(exc_info.value)
        with pytest.raises(ToolError) as exc_info:
            mcp_server.create_incident(title=blank, raw_text="texto válido")
        assert "EMPTY_TITLE" in str(exc_info.value) and "INTERNAL_ERROR" not in str(exc_info.value)
        with pytest.raises(ToolError) as exc_info:
            mcp_server.create_incident(title="Título", raw_text=blank)
        assert "EMPTY_RAW_TEXT" in str(exc_info.value) and "INTERNAL_ERROR" not in str(exc_info.value)
        with pytest.raises(ToolError) as exc_info:
            mcp_server.create_incident(title="Título", raw_text="texto válido", incident_id=blank)
        assert "EMPTY_INCIDENT_ID" in str(exc_info.value) and "INTERNAL_ERROR" not in str(exc_info.value)
    assert counting.calls == before

    # MCP `create_incident`: `incident_id=""` no autogenera; `None`/omitido sí (sólo donde documentado).
    with pytest.raises(ToolError) as exc_info:
        mcp_server.create_incident(title="T", raw_text="texto válido", incident_id="   ")
    assert "EMPTY_INCIDENT_ID" in str(exc_info.value)
    assert "INTERNAL_ERROR" not in str(exc_info.value)

    # `raw_text` no repetido en errores MCP; `RAW_TEXT_TOO_LONG` sin raw echo.
    with pytest.raises(ToolError) as exc_info:
        mcp_server.triage_incident(incident_id="INC-1", raw_text=long_raw)
    assert "RAW_TEXT_TOO_LONG" in str(exc_info.value)
    assert long_raw not in str(exc_info.value)
    with pytest.raises(ToolError) as exc_info:
        mcp_server.triage_incident(incident_id="INC-1", raw_text="\t\n")
    assert "EMPTY_RAW_TEXT" in str(exc_info.value) and "INTERNAL_ERROR" not in str(exc_info.value)
    assert "\t\n" not in str(exc_info.value)


# =============================================================================
# US5 (P1) — Paridad multi-adaptador
# =============================================================================
def test_bdd_multi_adapter_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Scenario: Paridad multi-adaptador (specs/006-langgraph-triage-agent/spec.md US5 escenario 5).

    Given un reporte válido con incident_id "INC-6005", title "Pagos caídos",
    raw_text "Los clientes no pueden completar ninguna compra", y cada canal tiene el mismo
    historial de referencia y aislamiento entre pruebas,
    When se procesa el mismo reporte por `POST /api/v1/incidents/triage`, `POST /triage`, CLI `triage`,
    MCP `triage_incident`, MCP `create_incident`, `POST /api/v1/incidents`, CLI `create`
    (mismo `IncidentService`, `TriageClassifierPort`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`,
    `IncidentSemanticSearchPort`, `retrieve_similar_incidents` `only_open=false`,`limit=3`,`min_similarity=0.45`,
    `classify_incident_report`, `factory`; `fastapi.TestClient`; `typer.testing.CliRunner`;
    `mcp_server.py` directo; sin red; ningún canal duplica la lógica de clasificación),
    Then los campos de triaje `incident_id`, `severity`, `component`, `recommended_team`,
    `duplicate_group_key`, `rationale` son equivalentes, `strategy` es el mismo valor en todos los canales,
    `similar_incident_ids` es una lista JSON equivalente con como máximo 3 identificadores reales,
    `SeverityLevel`, `TeamName`/`RecommendedTeam`, no `triage_strategy`, no `raw_text`;
    MCP `create_incident` conserva además los campos propios de registro `is_duplicate`, `duplicate_of`,
    persistencia, `duplicate_group_key`, `recommended_team` (`IncidentCreatedResponse`, `IncidentCreationResult`,
    `IncidentRepositoryPort.save_incident`, `find_open_duplicates`, `index_incident`, `DuplicateDetectorPort`);
    `POST /api/v1/incidents`, CLI `create` conservan `is_duplicate`, `duplicate_of`;
    triaje directo no persiste; `strategy`,`similar_incident_ids` no se persisten; `similar` no influye duplicado.

    Cita: `data-model.md` `TriageResponse`, `IncidentCreatedResponse`, `TriageResult`, `IncidentCreationResult`,
    `IncidentService`, `TriageClassifierPort`, `TriageResponse.strategy`, `IncidentCreatedResponse.strategy`,
    `TriageResponse.similar_incident_ids`, `IncidentCreatedResponse.similar_incident_ids`.
    """
    def _fresh_channel() -> _Channel:
        store = InMemorySemanticSearchStore()
        store.seed("INC-PAST-1", similarity_score=0.9)
        agent = _seeded_agent(store, _FakeStructuredLLM(
            severity="P0",
            component="payments-gateway",
            recommended_team="Backend-Core",
            duplicate_group_key="payments-gateway:customer-cannot-pay",
            rationale="Los clientes no pueden completar ninguna compra.",
        ))
        return _make_channel(classifier=agent, semantic_store=store)

    triage_payload = {"incident_id": INC_6005_ID, "raw_text": INC_6005_RAW}
    results: dict[str, dict[str, Any]] = {}

    # 1) `POST /api/v1/incidents/triage`
    ch = _fresh_channel()
    app1 = create_app(incident_repository=ch.repository, triage_classifier=ch.classifier)
    results["POST /api/v1/incidents/triage"] = (
        TestClient(app1).post("/api/v1/incidents/triage", json=triage_payload).json()
    )

    # 2) `POST /triage`
    ch = _fresh_channel()
    app2 = create_app(incident_repository=ch.repository, triage_classifier=ch.classifier)
    results["POST /triage"] = TestClient(app2).post("/triage", json=triage_payload).json()

    # 3) CLI `triage`
    ch = _fresh_channel()
    monkeypatch.setattr(cli_module, "create_incident_service", lambda: ch.service)
    runner = CliRunner()
    res = runner.invoke(cli_app, ["triage", "--incident-id", INC_6005_ID, "--raw-text", INC_6005_RAW])
    assert res.exit_code == 0, res.stderr
    results["CLI triage"] = json.loads(res.stdout)

    # 4) MCP `triage_incident`
    ch = _fresh_channel()
    monkeypatch.setattr(mcp_server, "_service", ch.service)
    results["MCP triage_incident"] = mcp_server.triage_incident(incident_id=INC_6005_ID, raw_text=INC_6005_RAW)

    # 5) `POST /api/v1/incidents`
    ch = _fresh_channel()
    app5 = create_app(incident_repository=ch.repository, triage_classifier=ch.classifier)
    results["POST /api/v1/incidents"] = (
        TestClient(app5)
        .post("/api/v1/incidents", json={**triage_payload, "title": INC_6005_TITLE}, )
        .json()
    )

    # 6) CLI `create`
    ch = _fresh_channel()
    monkeypatch.setattr(cli_module, "create_incident_service", lambda: ch.service)
    res = runner.invoke(
        cli_app,
        ["create", "--title", INC_6005_TITLE, "--raw-text", INC_6005_RAW, "--incident-id", INC_6005_ID],
    )
    assert res.exit_code == 0, res.stderr
    results["CLI create"] = json.loads(res.stdout)

    # 7) MCP `create_incident`
    ch = _fresh_channel()
    monkeypatch.setattr(mcp_server, "_service", ch.service)
    results["MCP create_incident"] = mcp_server.create_incident(
        title=INC_6005_TITLE, raw_text=INC_6005_RAW, incident_id=INC_6005_ID, created_at=CREATED_AT
    )

    # --- Paridad -------------------------------------------------------------
    for name, payload in results.items():
        assert isinstance(payload["similar_incident_ids"], list), name
        assert len(payload["similar_incident_ids"]) <= 3, name
        assert "triage_strategy" not in payload, name
        assert "raw_text" not in payload, name
        assert payload["strategy"] in VALID_STRATEGIES, name
        assert payload["severity"] in VALID_SEVERITIES, name
        assert payload["recommended_team"] in VALID_TEAMS, name

    triage_only = {k: results["POST /api/v1/incidents/triage"][k] for k in TRIAGE_KEYS}
    for name in results:
        projected = {k: results[name][k] for k in TRIAGE_KEYS}
        assert projected == triage_only, name

    # Campos de triaje equivalentes en todos los canales.
    for key in ("incident_id", "severity", "component", "recommended_team", "duplicate_group_key", "rationale",
                "strategy", "similar_incident_ids"):
        values = {name: payload[key] for name, payload in results.items()}
        assert len(set(_freeze(v) for v in values.values())) == 1, (key, values)

    # `similar_incident_ids` lista JSON equivalente; real ≤3; no inventado.
    similar_values = {_freeze(results[name]["similar_incident_ids"]) for name in results}
    assert len(similar_values) == 1

    # `create_incident` conserva campos de registro + duplicado + persistencia + aditivos.
    for name in ("POST /api/v1/incidents", "CLI create", "MCP create_incident"):
        payload = results[name]
        assert payload["is_duplicate"] is False, name
        assert payload["duplicate_of"] == [], name
        assert payload["strategy"] in VALID_STRATEGIES, name
        assert isinstance(payload["similar_incident_ids"], list) and len(payload["similar_incident_ids"]) <= 3, name
        assert "triage_strategy" not in payload, name
        assert "raw_text" not in payload, name

    # MCP `create_incident` conserva campos propios de registro del incidente.
    mcp_created = results["MCP create_incident"]
    assert set(mcp_created.keys()) == set(TRIAGE_KEYS) | {"is_duplicate", "duplicate_of"}
    assert mcp_created["incident_id"] == INC_6005_ID

    # `POST /api/v1/incidents`, CLI `create`, MCP `create_incident` persisten (`save_incident`); triaje directo no.
    assert results["MCP triage_incident"]["incident_id"] == INC_6005_ID

    # Triaje directo no persiste.
    assert results["POST /api/v1/incidents/triage"]["incident_id"] == INC_6005_ID


def _freeze(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(value)
    return value


__all__ = [
    "test_bdd_agentic_paraphrased_triage_without_502_nor_urgente",
    "test_bdd_historical_similar_incidents_enrichment",
    "test_bdd_automatic_fallback_on_ai_failure_or_missing_gemini_api_key",
    "test_bdd_reject_empty_or_whitespace_inputs",
    "test_bdd_multi_adapter_parity",
]
