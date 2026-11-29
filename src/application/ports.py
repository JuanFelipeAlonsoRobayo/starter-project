"""Puertos secundarios de la aplicación IncidentOps."""

from datetime import datetime
from typing import Protocol, runtime_checkable

from src.domain.models import (
    DuplicateDetectionResult,
    Incident,
    IncidentStatus,
    SimilarIncidentMatch,
    TriageResult,
)


class IncidentReadPort(Protocol):
    """Puerto de solo lectura para obtener los incidentes registrados."""

    def list_incidents(self) -> list[Incident]:
        """Devuelve todos los incidentes registrados, sin filtrar por estado."""
        ...


@runtime_checkable
class IncidentRepositoryPort(Protocol):
    """Puerto de repositorio de incidentes y políticas de SLA definido por la aplicación.

    Supersedes a `IncidentReadPort` (cubre `list_incidents`); se verifica de
    forma dinámica con `isinstance` sobre el adaptante saliente.
    """

    def save_incident(
        self, incident: Incident, duplicate_group_key: str | None = None
    ) -> None:
        """Persiste un incidente (insert-or-replace); `duplicate_group_key` es forward-looking (H003)."""
        ...

    def get_incident(self, incident_id: str) -> Incident | None:
        """Devuelve el incidente por ID persistente, o None si no existe."""
        ...

    def find_open_duplicates(
        self, duplicate_group_key: str, created_at: datetime | None = None, exclude_incident_id: str | None = None
    ) -> list[Incident]:
        """Incidentes con estado en `OPEN_DUPLICATE_STATUSES` (`src/domain/models.py`) con el mismo grupo de duplicados; excluye el ID dado.

        `created_at=None` (default) no filtra por antigüedad; con valor, solo incidentes creados antes de `created_at`.
        """
        ...

    def list_active_incidents(
        self, reference_time: datetime, component: str | None = None
    ) -> list[Incident]:
        """Devuelve incidentes activos (OPEN/IN_PROGRESS); opcionalmente acotados a componente. El dominio refiltra/ordena."""
        ...

    def check_health(self) -> bool:
        """Verifica el estado de operación del adaptante saliente."""
        ...

    def list_incidents(self) -> list[Incident]:
        """Devuelve todos los incidentes (para la ruta de triaje)."""
        ...


@runtime_checkable
class IncidentSemanticSearchPort(Protocol):
    """Puerto de búsqueda semántica/vectorial de incidentes (definido por la aplicación)."""

    def index_incident(
        self, incident_id: str, title: str, raw_text: str, component: str, status: IncidentStatus
    ) -> None:
        """Indexa (upsert) un incidente como embedding para búsqueda de similitud."""
        ...

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: str | None = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        """Devuelve incidentes similares por similitud coseno, ordenados por `similarity_score` DESC."""
        ...


@runtime_checkable
class TriageClassifierPort(Protocol):
    """Puerto de clasificación de triaje definido por la aplicación.

    `classify(incident_id, raw_text) -> TriageResult`. No `async`; no `title`; no
    `raw_text` en salida ni error; no `triage_strategy`; no `strategy` /
    `similar_incident_ids` como argumento; no `GEMINI_API_KEY`; no
    `IncidentSemanticSearchPort` en el puerto (se inyecta aparte al adaptador
    saliente); no `langchain`/`langgraph`/MCP/Pydantic/SQL/`src.adapters`.
    `src.application` no importa `RuleBasedTriageClassifier`/`LangGraphTriageAgent`.
    """

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """Clasifica un reporte en un `TriageResult` válido; respaldo determinista garantizado."""
        ...


@runtime_checkable
class DuplicateDetectorPort(Protocol):
    """Puerto de detección de duplicados abiertos; no persiste ni modifica nada."""

    def detect_open_duplicates(
        self, incident_id: str, title: str, raw_text: str, duplicate_group_key: str
    ) -> DuplicateDetectionResult:
        """Detecta duplicados abiertos del incidente."""
        ...
