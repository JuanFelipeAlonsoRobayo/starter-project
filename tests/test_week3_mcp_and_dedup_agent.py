"""Semana 3 · Bloque 2.4 · Punto 1 — pruebas 100% offline.

Cubre el adaptador primario MCP (`src.adapters.inbound.mcp_server`) y el detector
de duplicados con agente (`src.adapters.outbound.langgraph_duplicate_detector.
LangGraphDuplicateDetector`).

Garantías de aislamiento (sin red, sin Docker, sin PostgreSQL, sin Gemini):
- Persistencia: SQLite en memoria vía `src.adapters.outbound.factory.
  create_repository("sqlite:///:memory:")`.
- Búsqueda semántica: `InMemorySemanticSearchStore`, doble en memoria de
  `IncidentSemanticSearchPort` que indexa incidentes y devuelve
  `SimilarIncidentMatch` deterministas (sin embeddings, sin pgvector).
- Verificador/LLM: `FakeVerifier`, determinista, inyectado en
  `LangGraphDuplicateDetector(verifier=...)`; cuenta cuántas veces se invocó
  (`llm_calls`) y nunca llama a `ChatGoogleGenerativeAI`.
- Sin `GEMINI_API_KEY`, sin `DATABASE_URL`, sin `mcp.run()` (tools invocadas
  directamente en proceso; `@mcp.tool()` devuelve la función sin envolver).

Fronteras hexagonales respetadas: las dependencias apuntan hacia dentro; los
puertos son `typing.Protocol` de `src.application`; los dobles viven aquí (no en
`src/`); ninguna regla de negocio se reimplementa: la clasificación y el SLA los
sigue resolviendo `src.domain`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from src.adapters.inbound import mcp_server
from src.adapters.outbound import langgraph_duplicate_detector
from src.adapters.outbound.factory import create_repository
from src.adapters.outbound.langgraph_duplicate_detector import (
    STRATEGY_HEURISTIC_FALLBACK,
    STRATEGY_LANGGRAPH_SEMANTIC_LLM,
    STRATEGY_SEMANTIC_SHORT_CIRCUIT,
    LangGraphDuplicateDetector,
)
from src.application.ports import IncidentRepositoryPort, IncidentSemanticSearchPort
from src.application.services import IncidentService
from src.domain.models import (
    OPEN_DUPLICATE_STATUSES,
    IncidentStatus,
    SimilarIncidentMatch,
)

# --- Datos deterministas (Semana 3 · Bloque 2.4 · punto 1) --------------------
INC_3201_ID = "INC-3201"
INC_3201_TITLE = "Error 502 en pasarela de pagos"
INC_3201_RAW = "URGENTE: El gateway de pagos devuelve HTTP 502 Bad Gateway en cobros con tarjeta."

INC_3202_ID = "INC-3202"
INC_3202_TITLE = "Fallo al finalizar compra en checkout"
INC_3202_RAW = (
    "Los clientes reportan que no pueden completar compras con tarjeta "
    "en la tienda web desde hace 10 minutos."
)

INC_3203_ID = "INC-3203"
INC_3203_TITLE = "Saturación de tokens JWT en Redis"
INC_3203_RAW = (
    "El gateway de pagos responde normal, pero el caché Redis de sesiones "
    "está rechazando tokens JWT por memoria llena."
)

# Claves deterministas que produce `src.domain.triage_rules.classify_incident_report`.
KEY_3201 = "payments-gateway:http-502-outage"
KEY_3202 = "reporting-api:general-inquiry"
KEY_3203 = "reporting-api:general-inquiry"

SNIPPET_MAX_LEN = 200
SQLITE_MEMORY_URL = "sqlite:///:memory:"
GEMINI_API_KEY_ENV = "GEMINI_API_KEY"
CREATED_AT = "2026-11-28T09:00:00"
REFERENCE_TIME = "2026-11-28T10:30:00"


# --- Doble en memoria de `IncidentSemanticSearchPort` -------------------------
@dataclass
class _IndexedIncident:
    incident_id: str
    title: str
    raw_text: str
    component: str
    status: IncidentStatus


class InMemorySemanticSearchStore(IncidentSemanticSearchPort):
    """Doble en memoria de `IncidentSemanticSearchPort` (sin embeddings ni red).

    `index_incident` hace upsert; `search_similar` devuelve `SimilarIncidentMatch`
    **deterministas**: `similarity_score=SCORE` constante, orden de inserción
    estable, `snippet` compacto truncado, filtros `only_open` /
    `exclude_incident_id` / `min_similarity`, `limit`. Reemplaza a
    pgvector + Gemini; la decisión de duplicado se delega al verificador
    inyectado, no a la puntuación.
    """

    SCORE = 1.0

    def __init__(self, score: float = SCORE) -> None:
        self._score = score
        self._order: list[str] = []
        self._entries: dict[str, _IndexedIncident] = {}

    def index_incident(
        self, incident_id: str, title: str, raw_text: str, component: str, status: IncidentStatus
    ) -> None:
        if incident_id not in self._entries:
            self._order.append(incident_id)
        self._entries[incident_id] = _IndexedIncident(
            incident_id=incident_id,
            title=title,
            raw_text=raw_text,
            component=component,
            status=status,
        )

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: str | None = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        if self._score < min_similarity:
            return []
        matches: list[SimilarIncidentMatch] = []
        for incident_id in self._order:
            entry = self._entries[incident_id]
            if exclude_incident_id is not None and incident_id == exclude_incident_id:
                continue
            if only_open and entry.status not in OPEN_DUPLICATE_STATUSES:
                continue
            matches.append(
                SimilarIncidentMatch(
                    incident_id=entry.incident_id,
                    title=entry.title,
                    component=entry.component,
                    status=entry.status,
                    similarity_score=self._score,
                    snippet=_snippet(entry.raw_text),
                )
            )
        return matches[: max(0, limit)]


def _snippet(raw_text: str, max_len: int = SNIPPET_MAX_LEN) -> str:
    collapsed = " ".join(raw_text.split())
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 1].rstrip() + "…"


# --- Verificador/LLM falso determinista --------------------------------------
@dataclass
class FakeVerifier:
    """Verificador estructurado compatible con `_Verifier.invoke`, 100% offline.

    Devuelve un veredicto determinista `{"duplicate_incident_ids", "rationale"}`;
    `error` (si se inyecta) se lanza en `invoke`. Cuenta invocaciones en
    `llm_calls` y guarda los prompts recibidos en `received_prompts`. Nunca
    construye ni llama a `ChatGoogleGenerativeAI`.
    """

    duplicate_incident_ids: list[str] = field(default_factory=list)
    rationale: str = "fake-verifier: veredicto determinista offline"
    error: Exception | None = None
    llm_calls: int = 0
    received_prompts: list[object] = field(default_factory=list)

    def invoke(self, input: object) -> object:
        self.llm_calls += 1
        self.received_prompts.append(input)
        if self.error is not None:
            raise self.error
        return {
            "duplicate_incident_ids": list(self.duplicate_incident_ids),
            "rationale": self.rationale,
        }


# --- Composición de prueba ----------------------------------------------------
def _build_service(
    *,
    semantic_store: IncidentSemanticSearchPort,
    verifier: FakeVerifier | None,
    repository: IncidentRepositoryPort,
) -> IncidentService:
    """`IncidentService` + SQLite memoria + doble semántico + `LangGraphDuplicateDetector`."""
    detector = LangGraphDuplicateDetector(
        semantic_store=semantic_store,
        repository=repository,
        verifier=verifier,
    )
    return IncidentService(
        incident_repository=repository,
        semantic_store=semantic_store,
        duplicate_detector=detector,
    )


def _memory_repository() -> IncidentRepositoryPort:
    return create_repository(SQLITE_MEMORY_URL)


def _create_payments_incident(
    service: IncidentService, *, incident_id: str, title: str, raw_text: str
) -> None:
    service.create_incident(title=title, raw_text=raw_text, incident_id=incident_id)


# =============================================================================
# 1) Duplicado parafraseado
# =============================================================================
def test_duplicado_parafraseado_marca_duplicate_aunque_distinta_duplicate_group_key() -> None:
    """Registrar INC-3201 y luego INC-3202 (parafraseado) marca duplicado vía semántica + verificador.

    Aunque `duplicate_group_key` difiera, `is_duplicate=True`, `duplicate_of=["INC-3201"]`.
    """
    semantic_store = InMemorySemanticSearchStore()
    verifier = FakeVerifier(duplicate_incident_ids=[INC_3201_ID])
    service = _build_service(
        semantic_store=semantic_store, verifier=verifier, repository=_memory_repository()
    )

    result_3201 = service.create_incident(
        title=INC_3201_TITLE, raw_text=INC_3201_RAW, incident_id=INC_3201_ID
    )
    result_3202 = service.create_incident(
        title=INC_3202_TITLE, raw_text=INC_3202_RAW, incident_id=INC_3202_ID
    )

    # El incidente original no es duplicado.
    assert result_3201.is_duplicate is False
    assert result_3201.duplicate_of == []

    # Distinta `duplicate_group_key` (no es un duplicado heurístico por clave)...
    assert result_3201.duplicate_group_key == KEY_3201
    assert result_3202.duplicate_group_key == KEY_3202
    assert result_3201.duplicate_group_key != result_3202.duplicate_group_key

    # ...pero el agente semántico + verificador SÍ lo marca como duplicado.
    assert result_3202.is_duplicate is True
    assert result_3202.duplicate_of == [INC_3201_ID]

    # El verificador se invocó exactamente una vez: sólo cuando hubo candidatos (INC-3202).
    assert verifier.llm_calls == 1
    prompt = verifier.received_prompts[-1]
    assert isinstance(prompt, list)  # SystemMessage + HumanMessage (contenido no confiable)
    prompt_text = "\n".join(
        str(getattr(message, "content", "")) for message in prompt
    )
    assert "no confiable" in prompt_text  # instrucción antiinyección en SystemMessage
    assert INC_3201_ID in prompt_text  # INC-3201 fue candidato recuperado
    assert INC_3202_ID in prompt_text  # el incidente nuevo se pasa al verificador


# =============================================================================
# 2) Falso positivo descartado
# =============================================================================
def test_falso_positivo_descartado_inc3203_no_es_duplicado_de_los_incidentes_de_pagos() -> None:
    """Registrar INC-3203 (Redis/JWT) no lo marca como duplicado de los incidentes de pagos."""
    semantic_store = InMemorySemanticSearchStore()
    verifier = FakeVerifier(duplicate_incident_ids=[])  # verificador rechaza falsos positivos
    service = _build_service(
        semantic_store=semantic_store, verifier=verifier, repository=_memory_repository()
    )

    _create_payments_incident(
        service, incident_id=INC_3201_ID, title=INC_3201_TITLE, raw_text=INC_3201_RAW
    )
    _create_payments_incident(
        service, incident_id=INC_3202_ID, title=INC_3202_TITLE, raw_text=INC_3202_RAW
    )

    result_3203 = service.create_incident(
        title=INC_3203_TITLE, raw_text=INC_3203_RAW, incident_id=INC_3203_ID
    )

    assert result_3203.is_duplicate is False
    assert result_3203.duplicate_of == []

    # Hubo candidatos de pagos (el verificador SÍ se invocó) pero se descartaron como falsos positivos.
    assert verifier.llm_calls >= 1
    assert result_3203.duplicate_group_key == KEY_3203
    assert INC_3201_ID not in result_3203.duplicate_of


# =============================================================================
# 3) Cortocircuito sin candidatos (llm_calls == 0)
# =============================================================================
def test_cortocircuito_sin_candidatos_termina_sin_invocar_verificador_llm_calls_cero() -> None:
    """Si la búsqueda semántica devuelve lista vacía, el grafo termina sin invocar al verificador/LLM."""
    semantic_store = InMemorySemanticSearchStore()  # vacío: sin candidatos
    verifier = FakeVerifier(duplicate_incident_ids=[INC_3201_ID])  # no debe invocarse nunca
    detector = LangGraphDuplicateDetector(
        semantic_store=semantic_store, repository=_memory_repository(), verifier=verifier
    )

    result = detector.detect_open_duplicates(
        incident_id="INC-NUEVO",
        title="cualquiera",
        raw_text="sin incidentes previos indexados",
        duplicate_group_key="componente:sintoma",
    )

    assert verifier.llm_calls == 0
    assert result.is_duplicate is False
    assert result.duplicate_of == []
    assert result.candidate_ids == []
    assert result.strategy == STRATEGY_SEMANTIC_SHORT_CIRCUIT


# =============================================================================
# 4) Fallback heurístico
# =============================================================================
def _seed_payments_duplicate(service: IncidentService) -> None:
    """Registra un incidente de pagos P0 que sirve de candidato semántico + misma clave heurística."""
    service.create_incident(title=INC_3201_TITLE, raw_text=INC_3201_RAW, incident_id=INC_3201_ID)


def test_fallback_heuristico_si_verificador_falla_no_rompe_create_incident_ni_lanza(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Si el verificador/LLM lanza, degrada a heurístico; `create_incident` no se rompe ni lanza."""
    monkeypatch.delenv(GEMINI_API_KEY_ENV, raising=False)
    semantic_store = InMemorySemanticSearchStore()
    verifier = FakeVerifier(error=RuntimeError("Gemini timeout / fallo del verificador"))
    service = _build_service(
        semantic_store=semantic_store, verifier=verifier, repository=_memory_repository()
    )

    _seed_payments_duplicate(service)

    # No lanza ninguna excepción; `create_incident` sigue funcionando.
    result = service.create_incident(
        title="Otro HTTP 502 Bad Gateway en pagos con tarjeta",
        raw_text="De nuevo HTTP 502 en pagos con tarjeta.",
        incident_id="INC-3201-B",
    )

    assert verifier.llm_calls == 1  # el verificador se intentó...
    assert result.incident_id == "INC-3201-B"  # ...y aun así la creación no se rompe


def test_fallback_heuristico_si_no_hay_gemini_api_key_degrada_limpiamente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin `GEMINI_API_KEY` y sin verificador inyectado, degrada a heurístico sin romper `create_incident`."""
    monkeypatch.delenv(GEMINI_API_KEY_ENV, raising=False)
    semantic_store = InMemorySemanticSearchStore()
    service = _build_service(
        semantic_store=semantic_store, verifier=None, repository=_memory_repository()
    )

    _seed_payments_duplicate(service)

    result = service.create_incident(  # no lanza
        title="Otro HTTP 502 Bad Gateway en pagos con tarjeta",
        raw_text="De nuevo HTTP 502 en pagos con tarjeta.",
        incident_id="INC-3201-B",
    )

    assert result.incident_id == "INC-3201-B"


def test_fallback_heuristico_estrategia_heuristic_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """A nivel de grafo, un verificador que falla produce `strategy=heuristic_fallback`."""
    monkeypatch.delenv(GEMINI_API_KEY_ENV, raising=False)
    semantic_store = InMemorySemanticSearchStore()
    repository = _memory_repository()
    verifier = FakeVerifier(error=RuntimeError("LLM caído"))

    # Incidente previo con la misma clave heurística + candidato semántico.
    service = _build_service(semantic_store=semantic_store, verifier=verifier, repository=repository)
    _seed_payments_duplicate(service)

    detector = LangGraphDuplicateDetector(
        semantic_store=semantic_store, repository=repository, verifier=verifier
    )
    result = detector.detect_open_duplicates(  # no lanza
        incident_id="INC-3201-B",
        title="Otro HTTP 502 Bad Gateway en pagos con tarjeta",
        raw_text="De nuevo HTTP 502 en pagos con tarjeta.",
        duplicate_group_key=KEY_3201,
    )

    assert result.strategy == STRATEGY_HEURISTIC_FALLBACK
    assert result.is_duplicate is True  # heurística por `duplicate_group_key` idéntica
    assert result.duplicate_of == [INC_3201_ID]


def test_fallback_heuristico_sin_gemini_api_key_no_construye_llm_real(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin `GEMINI_API_KEY` y sin verificador, no se construye `ChatGoogleGenerativeAI`; fallback heurístico."""
    monkeypatch.delenv(GEMINI_API_KEY_ENV, raising=False)

    def _fail_build_default_verifier() -> object:  # pragma: no cover - no debe llamarse
        raise AssertionError("no debe construirse el verificador real (ChatGoogleGenerativeAI) offline")

    monkeypatch.setattr(
        langgraph_duplicate_detector, "_build_default_verifier", _fail_build_default_verifier
    )
    semantic_store = InMemorySemanticSearchStore()
    repository = _memory_repository()

    service = _build_service(semantic_store=semantic_store, verifier=None, repository=repository)
    _seed_payments_duplicate(service)

    detector = LangGraphDuplicateDetector(
        semantic_store=semantic_store, repository=repository, verifier=None
    )
    result = detector.detect_open_duplicates(  # no lanza
        incident_id="INC-3201-B",
        title="Otro HTTP 502 Bad Gateway en pagos con tarjeta",
        raw_text="De nuevo HTTP 502 en pagos con tarjeta.",
        duplicate_group_key=KEY_3201,
    )

    assert result.strategy == STRATEGY_HEURISTIC_FALLBACK


# =============================================================================
# 5) Filtrado de IDs inventados
# =============================================================================
def test_filtrado_de_ids_inventados_descarta_ids_fuera_de_candidatos() -> None:
    """Un `incident_id` devuelto por el verificador que no estaba entre los candidatos se descarta."""
    semantic_store = InMemorySemanticSearchStore()
    semantic_store.index_incident(
        incident_id=INC_3201_ID,
        title=INC_3201_TITLE,
        raw_text=INC_3201_RAW,
        component="payments-gateway",
        status="OPEN",
    )
    verifier = FakeVerifier(duplicate_incident_ids=["INC-9999", INC_3201_ID])  # INC-9999 inventado
    detector = LangGraphDuplicateDetector(
        semantic_store=semantic_store, repository=_memory_repository(), verifier=verifier
    )

    result = detector.detect_open_duplicates(
        incident_id=INC_3202_ID,
        title=INC_3202_TITLE,
        raw_text=INC_3202_RAW,
        duplicate_group_key=KEY_3202,
    )

    assert result.strategy == STRATEGY_LANGGRAPH_SEMANTIC_LLM
    assert result.candidate_ids == [INC_3201_ID]
    assert result.duplicate_of == [INC_3201_ID]  # INC-9999 descartado
    assert "INC-9999" not in result.duplicate_of


def test_filtrado_de_ids_inventados_solo_id_inventado_no_marca_duplicado() -> None:
    """Si el verificador sólo devuelve IDs inventados (no candidatos), `duplicate_of=[]`, `is_duplicate=False`."""
    semantic_store = InMemorySemanticSearchStore()
    semantic_store.index_incident(
        incident_id=INC_3201_ID,
        title=INC_3201_TITLE,
        raw_text=INC_3201_RAW,
        component="payments-gateway",
        status="OPEN",
    )
    verifier = FakeVerifier(duplicate_incident_ids=["INC-9999", "NO-EXISTE"])
    detector = LangGraphDuplicateDetector(
        semantic_store=semantic_store, repository=_memory_repository(), verifier=verifier
    )

    result = detector.detect_open_duplicates(
        incident_id=INC_3202_ID,
        title=INC_3202_TITLE,
        raw_text=INC_3202_RAW,
        duplicate_group_key=KEY_3202,
    )

    assert result.is_duplicate is False
    assert result.duplicate_of == []
    assert result.candidate_ids == [INC_3201_ID]


# =============================================================================
# 6) Invocación directa de herramientas MCP (in-process, offline)
# =============================================================================
def _mcp_service(semantic_store: InMemorySemanticSearchStore, repository: IncidentRepositoryPort) -> IncidentService:
    verifier = FakeVerifier(duplicate_incident_ids=[])  # offline; sin Gemini
    return _build_service(semantic_store=semantic_store, verifier=verifier, repository=repository)


def test_mcp_tools_invocacion_directa_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Las 6 tools MCP se invocan en proceso con `IncidentService` + SQLite memoria + doble semántico."""
    monkeypatch.delenv(GEMINI_API_KEY_ENV, raising=False)
    semantic_store = InMemorySemanticSearchStore()
    repository = _memory_repository()
    service = _mcp_service(semantic_store, repository)
    monkeypatch.setattr(mcp_server, "_service", service)

    # --- create_incident -----------------------------------------------------
    created_3201 = mcp_server.create_incident(
        title=INC_3201_TITLE,
        raw_text=INC_3201_RAW,
        incident_id=INC_3201_ID,
        created_at=CREATED_AT,
    )
    assert set(created_3201) == {
        "incident_id",
        "severity",
        "component",
        "recommended_team",
        "duplicate_group_key",
        "rationale",
        "is_duplicate",
        "duplicate_of",
        "strategy",
        "similar_incident_ids",
    }
    assert created_3201["incident_id"] == INC_3201_ID
    assert created_3201["is_duplicate"] is False
    assert created_3201["duplicate_of"] == []

    created_3202 = mcp_server.create_incident(
        title=INC_3202_TITLE,
        raw_text=INC_3202_RAW,
        incident_id=INC_3202_ID,
        created_at=CREATED_AT,
    )
    assert created_3202["incident_id"] == INC_3202_ID

    # --- triage_incident (solo lectura, no persiste) -------------------------
    triaged = mcp_server.triage_incident(incident_id="INC-TRIAGE", raw_text=INC_3201_RAW)
    assert set(triaged) == {
        "incident_id",
        "severity",
        "component",
        "recommended_team",
        "duplicate_group_key",
        "rationale",
        "strategy",
        "similar_incident_ids",
    }
    assert triaged["incident_id"] == "INC-TRIAGE"
    assert triaged["severity"] == "P0"

    # --- search_similar_incidents -------------------------------------------
    search = mcp_server.search_similar_incidents(
        query="no pasan los pagos con tarjeta en checkout", limit=5, only_open=True
    )
    assert set(search) == {"query", "count", "only_open", "results"}
    assert search["query"] == "no pasan los pagos con tarjeta en checkout"
    assert search["only_open"] is True
    assert search["count"] == len(search["results"])
    assert search["count"] >= 1
    ids = {match["incident_id"] for match in search["results"]}
    assert INC_3201_ID in ids
    for match in search["results"]:
        assert set(match) == {
            "incident_id",
            "title",
            "component",
            "status",
            "similarity_score",
            "snippet",
            "untrusted_content_warning",
        }

    # --- get_active_incidents_summary ---------------------------------------
    summary = mcp_server.get_active_incidents_summary(
        component=None, reference_time=REFERENCE_TIME
    )
    assert set(summary) == {
        "reference_time",
        "component",
        "total_active",
        "breached_count",
        "untrusted_content_warning",
        "incidents",
    }
    assert summary["total_active"] >= 2
    for incident in summary["incidents"]:
        assert set(incident) == {
            "incident_id",
            "title",
            "component",
            "severity",
            "status",
            "elapsed_minutes",
            "is_breached",
            "requires_escalation",
        }

    # --- evaluate_incident_sla ----------------------------------------------
    sla = mcp_server.evaluate_incident_sla(incident_id=INC_3201_ID, reference_time=REFERENCE_TIME)
    assert set(sla) == {
        "incident_id",
        "severity",
        "elapsed_minutes",
        "allowed_minutes",
        "remaining_minutes",
        "is_breached",
        "requires_escalation",
    }
    assert sla["incident_id"] == INC_3201_ID

    # --- check_health --------------------------------------------------------
    health = mcp_server.check_health()
    assert health == {"status": "ok", "database": "connected"}


def test_mcp_tools_estan_registradas_en_el_servidor_mcp() -> None:
    """Las 6 tools esperadas están registradas en `mcp` (además de ser invocables directamente)."""
    import asyncio

    tools = asyncio.run(mcp_server.mcp.list_tools())
    names = {tool.name for tool in tools}
    assert {
        "create_incident",
        "search_similar_incidents",
        "triage_incident",
        "get_active_incidents_summary",
        "evaluate_incident_sla",
        "check_health",
    } <= names
