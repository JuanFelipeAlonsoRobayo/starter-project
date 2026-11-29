"""Casos de uso compartidos por los adaptadores de IncidentOps."""

import sys
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional, Union, get_args
from uuid import uuid4

from src.application.ports import (
    DuplicateDetectorPort,
    IncidentRepositoryPort,
    IncidentSemanticSearchPort,
    TriageClassifierPort,
)
from src.domain.active_summary import (
    ActiveIncidentSummary,
    build_active_incident_summary,
    normalize_component_filter,
)
from src.domain.models import (
    Incident,
    IncidentStatus,
    RecommendedTeam,
    SeverityLevel,
    SimilarIncidentMatch,
    TriageResult,
)
from src.domain.sla_calculator import (
    ReferenceTimeBeforeCreationError,
    SLAEvaluation,
    evaluate_sla_status,
    to_naive_utc,
)
from src.domain.triage_rules import classify_incident_report

MAX_RAW_TEXT_LENGTH = 10_000


class ValidationError(Exception):
    """Error de validación de entrada con un código estable para los adaptadores."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class IncidentCreationResult:
    """Resultado de la creación de un incidente: clasificación + flags de duplicado."""

    incident_id: str
    severity: SeverityLevel
    component: str
    recommended_team: RecommendedTeam
    duplicate_group_key: str
    rationale: str
    is_duplicate: bool
    duplicate_of: List[str]
    strategy: str = "heuristic"
    similar_incident_ids: tuple[str, ...] = ()


class IncidentNotFoundError(Exception):
    """El incidente solicitado no existe."""

    def __init__(self, incident_id: str) -> None:
        super().__init__(f"El incidente {incident_id} no existe.")
        self.incident_id = incident_id


class IncidentService:
    """Orquesta los casos de uso deterministas sin depender de frameworks ni de IO."""

    def __init__(
        self,
        incident_repository: Optional[IncidentRepositoryPort] = None,
        semantic_store: Optional[IncidentSemanticSearchPort] = None,
        duplicate_detector: Optional[DuplicateDetectorPort] = None,
        triage_classifier: Optional[TriageClassifierPort] = None,
    ) -> None:
        self._incident_repository = incident_repository
        self._semantic_store = semantic_store
        self._duplicate_detector = duplicate_detector
        self._triage_classifier = triage_classifier

    def check_health(self) -> bool:
        """Verifica el estado de operación del repositorio saliente."""
        if self._incident_repository is None:
            return False
        return self._incident_repository.check_health()

    def create_incident(
        self,
        title: str,
        raw_text: str,
        incident_id: Optional[str] = None,
        created_at: Optional[Union[str, datetime]] = None,
        status: Optional[IncidentStatus] = None,
    ) -> IncidentCreationResult:
        """Registra un incidente nuevo y calcula su indicación de duplicado."""
        if not isinstance(title, str) or not title.strip():
            raise ValidationError("EMPTY_TITLE", "title no puede estar vacío.")
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValidationError("EMPTY_RAW_TEXT", "raw_text no puede estar vacío.")

        clean_raw_text = raw_text.strip()
        if len(clean_raw_text) > MAX_RAW_TEXT_LENGTH:
            raise ValidationError(
                "RAW_TEXT_TOO_LONG",
                f"raw_text no puede superar {MAX_RAW_TEXT_LENGTH} caracteres.",
            )

        resolved_status: IncidentStatus = status if status else "OPEN"
        if resolved_status not in get_args(IncidentStatus):
            raise ValidationError("INVALID_STATUS", "status no es un estado válido.")

        # Validación ANTES de `triage_classifier` / `IncidentSemanticSearchPort` /
        # `retrieve_similar_incidents` / `RuleBasedTriageClassifier`. `incident_id`
        # provisto no vacío tras `strip`; `None`/omitido => autogenera; no `raw_text` echo.
        if incident_id is not None:
            if not isinstance(incident_id, str) or not incident_id.strip():
                raise ValidationError("EMPTY_INCIDENT_ID", "incident_id no puede estar vacío.")
            resolved_id = incident_id.strip()
        else:
            resolved_id = f"INC-{uuid4().hex[:8]}"
        resolved_created_at = self._resolve_creation_time(created_at)

        triage = self._classify(resolved_id, clean_raw_text)
        incident = Incident(
            incident_id=resolved_id,
            title=title.strip(),
            component=triage.component,
            severity=triage.severity,
            status=resolved_status,
            created_at=resolved_created_at,
            duplicate_group_key=triage.duplicate_group_key,
            recommended_team=triage.recommended_team,
        )

        if self._incident_repository is None:
            raise RuntimeError("El registro requiere un repositorio de incidentes configurado.")
        self._incident_repository.save_incident(incident, triage.duplicate_group_key)

        if self._duplicate_detector is not None:
            detection = self._duplicate_detector.detect_open_duplicates(
                incident_id=resolved_id,
                title=incident.title,
                raw_text=clean_raw_text,
                duplicate_group_key=triage.duplicate_group_key,
            )
            is_duplicate = bool(detection.is_duplicate)
            duplicate_of = list(detection.duplicate_of)
        else:
            duplicates = self._incident_repository.find_open_duplicates(
                duplicate_group_key=triage.duplicate_group_key,
                created_at=resolved_created_at,
                exclude_incident_id=resolved_id,
            )
            is_duplicate = bool(duplicates)
            duplicate_of = [duplicate.incident_id for duplicate in duplicates]

        if self._semantic_store is not None:
            try:
                self._semantic_store.index_incident(
                    incident_id=resolved_id,
                    title=incident.title,
                    raw_text=clean_raw_text,
                    component=incident.component,
                    status=resolved_status,
                )
            except Exception as exc:  # indexación best-effort; no aborta la creación
                print(
                    f"[IncidentOps] aviso: no se pudo indexar {resolved_id} "
                    f"en el store semántico: {exc}",
                    file=sys.stderr,
                )

        return IncidentCreationResult(
            incident_id=resolved_id,
            severity=triage.severity,
            component=triage.component,
            recommended_team=triage.recommended_team,
            duplicate_group_key=triage.duplicate_group_key,
            rationale=triage.rationale,
            is_duplicate=is_duplicate,
            duplicate_of=duplicate_of,
            strategy=triage.strategy,
            similar_incident_ids=triage.similar_incident_ids,
        )

    def search_similar_incidents(
        self, query: str, limit: int = 5, only_open: bool = True
    ) -> list[SimilarIncidentMatch]:
        """Búsqueda semántica de incidentes similares; solo lectura, no crea ni modifica.

        `query` no puede estar vacía tras `strip()` (`ValidationError("EMPTY_QUERY", ...)`);
        `limit` debe ser entero `> 0` (`ValidationError("INVALID_LIMIT", ...)`);
        requiere `semantic_store` configurado.
        """
        if not isinstance(query, str) or not query.strip():
            raise ValidationError("EMPTY_QUERY", "query no puede estar vacío.")
        if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            raise ValidationError("INVALID_LIMIT", "limit debe ser un entero mayor que 0.")
        if self._semantic_store is None:
            raise ValidationError(
                "SEMANTIC_STORE_NOT_CONFIGURED",
                "La búsqueda semántica requiere un store vectorial configurado.",
            )
        clean_query = query.strip()
        return list(
            self._semantic_store.search_similar(
                query_text=clean_query, limit=limit, only_open=only_open
            )
        )

    def evaluate_incident_sla(
        self,
        incident_id: str,
        reference_time: Optional[Union[str, datetime]] = None,
    ) -> SLAEvaluation:
        """Audita el SLA de un incidente almacenado."""
        if self._incident_repository is None:
            raise RuntimeError("El SLA requiere un repositorio de incidentes configurado.")

        resolved_reference_time = self._resolve_audit_time(reference_time)
        incident = self._incident_repository.get_incident(incident_id)
        if incident is None:
            raise IncidentNotFoundError(incident_id)

        try:
            return evaluate_sla_status(incident, resolved_reference_time)
        except ReferenceTimeBeforeCreationError as exc:
            raise ValidationError(
                "REFERENCE_TIME_BEFORE_CREATION",
                "reference_time no puede ser anterior a la creación del incidente.",
            ) from exc

    def triage_incident(self, incident_id: str, raw_text: str) -> TriageResult:
        """Valida el reporte (antes de IA) y delega en `TriageClassifierPort`.

        `incident_id` no vacío tras `strip` (`EMPTY_INCIDENT_ID`); `raw_text` no
        vacío tras `strip` (`EMPTY_RAW_TEXT`); `MAX_RAW_TEXT_LENGTH` tras
        `strip` (`RAW_TEXT_TOO_LONG`). No persiste. No `raw_text` echo. Sin
        `triage_classifier` => baseline pura `classify_incident_report`,
        `strategy="heuristic"`, `similar_incident_ids=()`, `consistency_ratio=1.0`.
        """
        if not isinstance(incident_id, str) or not incident_id.strip():
            raise ValidationError("EMPTY_INCIDENT_ID", "incident_id no puede estar vacío.")

        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValidationError("EMPTY_RAW_TEXT", "raw_text no puede estar vacío.")

        clean_raw_text = raw_text.strip()
        if len(clean_raw_text) > MAX_RAW_TEXT_LENGTH:
            raise ValidationError(
                "RAW_TEXT_TOO_LONG",
                f"raw_text no puede superar {MAX_RAW_TEXT_LENGTH} caracteres.",
            )

        return self._classify(incident_id=incident_id.strip(), raw_text=clean_raw_text)

    def _classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """`triage_classifier.classify` si está inyectado; si no, baseline pura."""
        if self._triage_classifier is not None:
            return self._triage_classifier.classify(incident_id=incident_id, raw_text=raw_text)
        return classify_incident_report(incident_id=incident_id, raw_text=raw_text)

    def summarize_active_incidents(
        self,
        component: Optional[str] = None,
        reference_time: Optional[Union[str, datetime]] = None,
    ) -> ActiveIncidentSummary:
        """Construye el resumen determinista de incidentes activos."""
        resolved_reference_time = self._resolve_reference_time(reference_time)

        if self._incident_repository is None:
            raise RuntimeError("El resumen requiere un repositorio de incidentes configurado.")

        try:
            incidents = self._incident_repository.list_incidents()
            return build_active_incident_summary(
                incidents=incidents,
                reference_time=resolved_reference_time,
                component=component,
            )
        except ReferenceTimeBeforeCreationError as exc:
            raise ValidationError(
                "REFERENCE_TIME_BEFORE_CREATION",
                "reference_time no puede ser anterior a la creación de un incidente activo.",
            ) from exc

    def get_active_incidents_summary(
        self,
        component_filter: Optional[str] = None,
        reference_time: Optional[Union[str, datetime]] = None,
    ) -> ActiveIncidentSummary:
        """Construye el resumen determinista de incidentes activos.

        Llamada al puerto `list_active_incidents` + dominio
        (`build_active_incident_summary`): SLA, orden y refiltro.
        """
        resolved_reference_time = self._resolve_reference_time(reference_time)

        if self._incident_repository is None:
            raise RuntimeError("El resumen requiere un repositorio de incidentes configurado.")

        try:
            incidents = self._incident_repository.list_active_incidents(
                reference_time=resolved_reference_time,
                component=normalize_component_filter(component_filter),
            )
            return build_active_incident_summary(
                incidents=incidents,
                reference_time=resolved_reference_time,
                component=component_filter,
            )
        except ReferenceTimeBeforeCreationError as exc:
            raise ValidationError(
                "REFERENCE_TIME_BEFORE_CREATION",
                "reference_time no puede ser anterior a la creación de un incidente activo.",
            ) from exc

    @staticmethod
    def _resolve_reference_time(
        value: Optional[Union[str, datetime]],
    ) -> datetime:
        """Normaliza el instante de referencia o falla con un código estable."""
        if value is None:
            return datetime.now().replace(microsecond=0)

        if isinstance(value, datetime):
            parsed = value
        else:
            raw_value = value.strip()
            if not raw_value:
                return datetime.now().replace(microsecond=0)
            try:
                parsed = datetime.fromisoformat(raw_value)
            except ValueError as exc:
                raise ValidationError(
                    "INVALID_REFERENCE_TIME",
                    "reference_time debe ser una fecha ISO-8601 válida sin zona horaria.",
                ) from exc

        if parsed.tzinfo is not None:
            raise ValidationError(
                "INVALID_REFERENCE_TIME",
                "reference_time debe ser una fecha ISO-8601 válida sin zona horaria.",
            )

        return parsed

    @staticmethod
    def _resolve_creation_time(value: Optional[Union[str, datetime]]) -> datetime:
        """Normaliza el instante de creación o falla con un código estable."""
        if value is None:
            return datetime.now().replace(microsecond=0)
        if isinstance(value, datetime):
            parsed = value
        else:
            raw_value = value.strip()
            if not raw_value:
                return datetime.now().replace(microsecond=0)
            try:
                parsed = datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValidationError(
                    "INVALID_CREATED_AT",
                    "created_at debe ser una fecha ISO-8601 válida.",
                ) from exc
        return to_naive_utc(parsed)

    @staticmethod
    def _resolve_audit_time(value: Optional[Union[str, datetime]]) -> datetime:
        """Normaliza el instante de auditoría (acepta naive o aware) o falla con un código estable."""
        if value is None:
            return datetime.now().replace(microsecond=0)
        if isinstance(value, datetime):
            parsed = value
        else:
            raw_value = value.strip()
            if not raw_value:
                return datetime.now().replace(microsecond=0)
            try:
                parsed = datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValidationError(
                    "INVALID_REFERENCE_TIME",
                    "reference_time debe ser una fecha ISO-8601 válida.",
                ) from exc
        return to_naive_utc(parsed)
