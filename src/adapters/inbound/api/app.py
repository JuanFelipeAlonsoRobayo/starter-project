"""Adaptador primario HTTP para incidentes de IncidentOps."""

from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from src.adapters.inbound.api.schemas import (
    ActiveIncidentItem,
    ActiveIncidentSummaryResponse,
    CreateIncidentRequest,
    HealthResponse,
    IncidentCreatedResponse,
    SLAEvaluationResponse,
    TriageRequest,
    TriageResponse,
)
from src.adapters.outbound.factory import create_incident_repository, create_incident_service
from src.application.ports import IncidentRepositoryPort, TriageClassifierPort
from src.application.services import IncidentNotFoundError, IncidentService, ValidationError

VALIDATION_STATUS = {
    "EMPTY_INCIDENT_ID": 422,
    "EMPTY_RAW_TEXT": 422,
    "RAW_TEXT_TOO_LONG": 422,
    "INVALID_REFERENCE_TIME": 422,
    "REFERENCE_TIME_BEFORE_CREATION": 400,
    "EMPTY_TITLE": 422,
    "INVALID_CREATED_AT": 422,
    "INVALID_STATUS": 422,
}


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


def create_app(
    incident_repository: IncidentRepositoryPort | None = None,
    triage_classifier: TriageClassifierPort | None = None,
) -> FastAPI:
    """Construye la aplicación HTTP como adaptador delgado sobre IncidentService.

    Outbound sólo vía `src.adapters.outbound.factory`. Sin `incident_repository`
    inyectado => `create_incident_service()` (compone `triage_classifier`, H006).
    `incident_repository` permite inyección de prueba; `triage_classifier`
    opcional; no concretos salientes; no `GEMINI_*` inbound; no `langchain`/`langgraph`.
    `RAW_TEXT_TOO_LONG` -> 422. `strategy` + `similar_incident_ids` aditivos.
    """
    app = FastAPI(title="IncidentOps API", version="0.1.0")
    if incident_repository is None and triage_classifier is None:
        service = create_incident_service()
    else:
        repository = (
            incident_repository
            if incident_repository is not None
            else create_incident_repository()
        )
        service = IncidentService(
            incident_repository=repository,
            triage_classifier=triage_classifier,
        )

    @app.middleware("http")
    async def require_json(request: Request, call_next: Any):
        if request.method == "POST" and request.url.path in ("/triage", "/api/v1/incidents/triage"):
            content_type = request.headers.get("content-type", "")
            if not content_type.lower().startswith("application/json"):
                return _error_response(
                    415,
                    "UNSUPPORTED_MEDIA_TYPE",
                    "El cuerpo debe enviarse como application/json.",
                )
        return await call_next(request)

    def _triage_response(result) -> TriageResponse:
        return TriageResponse(
            incident_id=result.incident_id,
            severity=result.severity,
            component=result.component,
            recommended_team=result.recommended_team,
            duplicate_group_key=result.duplicate_group_key,
            rationale=result.rationale,
            strategy=result.strategy,
            similar_incident_ids=list(result.similar_incident_ids),
        )

    def _triage(payload: TriageRequest) -> TriageResponse | JSONResponse:
        try:
            result = service.triage_incident(payload.incident_id, payload.raw_text)
        except ValidationError as exc:
            status_code = VALIDATION_STATUS.get(exc.code, 422)
            return _error_response(status_code, exc.code, exc.message)
        return _triage_response(result)

    # `POST /api/v1/incidents/triage` canónico (FR-031) + `POST /triage` compat (FR-032).
    @app.post("/api/v1/incidents/triage", response_model=TriageResponse)
    def triage_v1(payload: TriageRequest) -> TriageResponse | JSONResponse:
        return _triage(payload)

    @app.post("/triage", response_model=TriageResponse)
    def triage(payload: TriageRequest) -> TriageResponse | JSONResponse:
        return _triage(payload)

    @app.get(
        "/api/v1/incidents/summary",
        response_model=ActiveIncidentSummaryResponse,
    )
    def summary(
        component: str | None = Query(default=None),
        reference_time: str | None = Query(default=None),
    ) -> ActiveIncidentSummaryResponse | JSONResponse:
        """Devuelve el resumen determinista de incidentes activos."""
        try:
            result = service.get_active_incidents_summary(
                component_filter=component,
                reference_time=reference_time,
            )
        except ValidationError as exc:
            status_code = VALIDATION_STATUS.get(exc.code, 422)
            return _error_response(status_code, exc.code, exc.message)

        return ActiveIncidentSummaryResponse(
            reference_time=result.reference_time.isoformat(),
            component=result.component,
            total_active=result.total_active,
            breached_count=result.breached_count,
            incidents=[
                ActiveIncidentItem(
                    incident_id=incident.incident_id,
                    title=incident.title,
                    component=incident.component,
                    severity=incident.severity,
                    status=incident.status,
                    elapsed_minutes=incident.elapsed_minutes,
                    is_breached=incident.is_breached,
                    requires_escalation=incident.requires_escalation,
                )
                for incident in result.incidents
            ],
        )

    @app.post("/api/v1/incidents", response_model=IncidentCreatedResponse, status_code=201)
    def create_incident(payload: CreateIncidentRequest) -> IncidentCreatedResponse | JSONResponse:
        """Registra un incidente nuevo: clasificación + flags de duplicado."""
        try:
            result = service.create_incident(
                title=payload.title,
                raw_text=payload.raw_text,
                incident_id=payload.incident_id,
                created_at=payload.created_at,
                status=payload.status,
            )
        except ValidationError as exc:
            status_code = VALIDATION_STATUS.get(exc.code, 422)
            return _error_response(status_code, exc.code, exc.message)

        return IncidentCreatedResponse(
            incident_id=result.incident_id,
            severity=result.severity,
            component=result.component,
            recommended_team=result.recommended_team,
            duplicate_group_key=result.duplicate_group_key,
            rationale=result.rationale,
            is_duplicate=result.is_duplicate,
            duplicate_of=result.duplicate_of,
            strategy=result.strategy,
            similar_incident_ids=list(result.similar_incident_ids),
        )

    @app.get("/api/v1/incidents/{incident_id}/sla", response_model=SLAEvaluationResponse)
    def get_sla(
        incident_id: str,
        reference_time: str | None = Query(default=None),
    ) -> SLAEvaluationResponse | JSONResponse:
        """Audita el SLA de un incidente almacenado."""
        try:
            result = service.evaluate_incident_sla(
                incident_id=incident_id,
                reference_time=reference_time,
            )
        except IncidentNotFoundError:
            return _error_response(
                404,
                "INCIDENT_NOT_FOUND",
                f"El incidente {incident_id} no existe.",
            )
        except ValidationError as exc:
            status_code = (
                422
                if exc.code in ("REFERENCE_TIME_BEFORE_CREATION", "INVALID_REFERENCE_TIME")
                else VALIDATION_STATUS.get(exc.code, 422)
            )
            return _error_response(status_code, exc.code, exc.message)

        return SLAEvaluationResponse(
            incident_id=result.incident_id,
            severity=result.severity,
            elapsed_minutes=result.elapsed_minutes,
            allowed_minutes=result.allowed_minutes,
            remaining_minutes=result.remaining_minutes,
            is_breached=result.is_breached,
            requires_escalation=result.requires_escalation,
        )

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse | JSONResponse:
        """Chequeo de salud real de conectividad al motor de persistencia (per `contracts/health_endpoint_contract.md`)."""
        if service.check_health():
            return HealthResponse(status="ok", database="connected")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "database": "unavailable"},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return _error_response(
            422,
            "INVALID_REQUEST",
            "La solicitud no cumple el esquema esperado.",
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        return _error_response(500, "INTERNAL_ERROR", "Error interno inesperado.")

    return app


app = create_app()
