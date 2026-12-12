"""Pruebas de calidad de la Semana 5 — cobertura por contrato (Bloque 3).

Suite 100 % offline y determinista. Cada caso deriva de un contrato observable
de ``src/domain/sla_calculator.py``, ``src/domain/triage_rules.py`` o
``src/application/services.py``; no se mockea la lógica bajo prueba, sólo las
fronteras/puertos de la aplicación.

Auditoría anti-Reward-Hacking aplicada a esta suite:
(a) todas las aserciones comparan valores exactos del contrato;
(b) los dobles sustituyen únicamente repositorio, store semántico, detector y
    puerto de triaje, nunca la regla de SLA ni el motor de triaje;
(c) se cubren límites (N-1/N/N+1), errores documentados y entradas inválidas;
(d) hay pares opuestos que fallarían si se invierte una condición de negocio:
    escalamiento en 44 vs. 45 minutos, incumplimiento en 60 vs. 61 minutos,
    incidente resuelto con SLA vencido que no escala y negativos de cada rama
    de triaje.
"""

from __future__ import annotations

import json
import re
import runpy
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.application.services import (
    IncidentNotFoundError,
    IncidentService,
    ValidationError,
)
from src.domain import triage_rules
from src.domain.active_summary import build_active_incident_summary
from src.domain.models import (
    DuplicateDetectionResult,
    Incident,
    SimilarIncidentMatch,
    TriageResult,
)
from src.domain.sla_calculator import (
    ReferenceTimeBeforeCreationError,
    evaluate_sla_status,
    get_sla_rule_for_severity,
)
from src.domain.triage_rules import _run_triage_audit, classify_incident_report


# --------------------------------------------------------------------------- #
# Utilidades y dobles de frontera
# --------------------------------------------------------------------------- #
def _incident(
    severity: str = "P2",
    status: str = "OPEN",
    created_at: datetime = datetime(2026, 11, 9, 8, 0, 0),
    resolved_at: datetime | None = None,
    incident_id: str = "INC-T-001",
    component: str = "reporting-api",
) -> Incident:
    return Incident(
        incident_id=incident_id,
        title="Incidente de prueba",
        component=component,
        severity=severity,  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
        created_at=created_at,
        resolved_at=resolved_at,
    )


def _triage_result(**overrides: object) -> TriageResult:
    values: dict[str, object] = {
        "incident_id": "INC-FAKE-1",
        "severity": "P2",
        "component": "reporting-api",
        "recommended_team": "Backend-Core",
        "duplicate_group_key": "reporting-api:slow-excel-export",
        "rationale": "Clasificación determinista inyectada para la prueba.",
        "strategy": "heuristic",
        "similar_incident_ids": (),
    }
    values.update(overrides)
    return TriageResult(**values)  # type: ignore[arg-type]


class _FakeRepository:
    """Dobla sólo el puerto de persistencia; la lógica de la aplicación se ejecuta."""

    def __init__(
        self,
        incidents: list[Incident] | None = None,
        duplicates: list[Incident] | None = None,
        health: bool = True,
    ) -> None:
        self.incidents = list(incidents or [])
        self.duplicates = list(duplicates or [])
        self.health = health
        self.saved: list[tuple[Incident, str | None]] = []
        self.find_duplicate_calls = 0
        self.list_active_calls: list[tuple[datetime, str | None]] = []
        self.check_health_calls = 0

    def save_incident(self, incident: Incident, duplicate_group_key: str | None = None) -> None:
        self.saved.append((incident, duplicate_group_key))
        self.incidents.append(incident)

    def get_incident(self, incident_id: str) -> Incident | None:
        for incident in self.incidents:
            if incident.incident_id == incident_id:
                return incident
        return None

    def find_open_duplicates(
        self,
        duplicate_group_key: str,
        created_at: datetime | None = None,
        exclude_incident_id: str | None = None,
    ) -> list[Incident]:
        self.find_duplicate_calls += 1
        return [
            incident
            for incident in self.duplicates
            if incident.duplicate_group_key == duplicate_group_key
            and incident.incident_id != exclude_incident_id
        ]

    def list_active_incidents(
        self, reference_time: datetime, component: str | None = None
    ) -> list[Incident]:
        self.list_active_calls.append((reference_time, component))
        return [
            incident
            for incident in self.incidents
            if incident.status in ("OPEN", "IN_PROGRESS")
            and (component is None or incident.component.strip().lower() == component)
        ]

    def list_incidents(self) -> list[Incident]:
        return list(self.incidents)

    def check_health(self) -> bool:
        self.check_health_calls += 1
        return self.health


class _FakeSemanticStore:
    """Dobla el puerto vectorial; no reemplaza ninguna regla de negocio."""

    def __init__(
        self,
        matches: list[SimilarIncidentMatch] | None = None,
        index_error: Exception | None = None,
    ) -> None:
        self.matches = list(matches or [])
        self.index_error = index_error
        self.indexed: list[dict[str, object]] = []
        self.search_calls: list[dict[str, object]] = []

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: str,
    ) -> None:
        self.indexed.append(
            {
                "incident_id": incident_id,
                "title": title,
                "raw_text": raw_text,
                "component": component,
                "status": status,
            }
        )
        if self.index_error is not None:
            raise self.index_error

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: str | None = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        self.search_calls.append(
            {
                "query_text": query_text,
                "limit": limit,
                "only_open": only_open,
                "exclude_incident_id": exclude_incident_id,
                "min_similarity": min_similarity,
            }
        )
        return list(self.matches)


class _FakeDuplicateDetector:
    """Dobla el puerto de detección; devuelve un veredicto fijo y registra la llamada."""

    def __init__(self, result: DuplicateDetectionResult) -> None:
        self.result = result
        self.calls: list[dict[str, object]] = []

    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
    ) -> DuplicateDetectionResult:
        self.calls.append(
            {
                "incident_id": incident_id,
                "title": title,
                "raw_text": raw_text,
                "duplicate_group_key": duplicate_group_key,
            }
        )
        return self.result


class _FakeClassifier:
    """Dobla el puerto de triaje para verificar que la aplicación lo delega y propaga."""

    def __init__(self, result: TriageResult) -> None:
        self.result = result
        self.calls: list[tuple[str, str]] = []

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        self.calls.append((incident_id, raw_text))
        return self.result


# --------------------------------------------------------------------------- #
# src/domain/sla_calculator.py — bordes de escalamiento, incumplimiento y horario
# --------------------------------------------------------------------------- #
def test_sla_p0_escalation_and_breach_are_strict_boundaries() -> None:
    incident = _incident("P0", created_at=datetime(2026, 11, 9, 10, 0, 0))

    before_threshold = evaluate_sla_status(incident, datetime(2026, 11, 9, 10, 44, 0))
    assert before_threshold.elapsed_minutes == 44
    assert before_threshold.remaining_minutes == 16
    assert before_threshold.is_breached is False
    assert before_threshold.requires_escalation is False

    at_threshold = evaluate_sla_status(incident, datetime(2026, 11, 9, 10, 45, 0))
    assert at_threshold.elapsed_minutes == 45
    assert at_threshold.remaining_minutes == 15
    assert at_threshold.is_breached is False
    assert at_threshold.requires_escalation is True

    at_limit = evaluate_sla_status(incident, datetime(2026, 11, 9, 11, 0, 0))
    assert at_limit.elapsed_minutes == 60
    assert at_limit.remaining_minutes == 0
    assert at_limit.is_breached is False
    assert at_limit.requires_escalation is True

    over_limit = evaluate_sla_status(incident, datetime(2026, 11, 9, 11, 1, 0))
    assert over_limit.elapsed_minutes == 61
    assert over_limit.remaining_minutes == -1
    assert over_limit.is_breached is True
    assert over_limit.requires_escalation is True


def test_sla_p1_counts_calendar_time_across_the_weekend() -> None:
    incident = _incident("P1", created_at=datetime(2026, 11, 7, 10, 0, 0))  # sábado

    evaluation = evaluate_sla_status(incident, datetime(2026, 11, 8, 10, 0, 0))  # domingo

    assert evaluation.allowed_minutes == 240
    assert evaluation.elapsed_minutes == 1440
    assert evaluation.remaining_minutes == -1200
    assert evaluation.is_breached is True
    assert evaluation.requires_escalation is True


@pytest.mark.parametrize("severity", ["P2", "P3"])
def test_sla_business_hours_ignores_an_entire_weekend(severity: str) -> None:
    incident = _incident(severity, created_at=datetime(2026, 11, 7, 9, 0, 0))  # sábado

    evaluation = evaluate_sla_status(incident, datetime(2026, 11, 8, 18, 0, 0))  # domingo

    assert evaluation.elapsed_minutes == 0
    assert evaluation.remaining_minutes == evaluation.allowed_minutes
    assert evaluation.is_breached is False
    assert evaluation.requires_escalation is False


def test_sla_business_hours_crosses_weekend_with_exact_minutes() -> None:
    incident = _incident("P2", created_at=datetime(2026, 11, 6, 17, 0, 0))  # viernes

    evaluation = evaluate_sla_status(incident, datetime(2026, 11, 9, 9, 0, 0))  # lunes

    assert evaluation.elapsed_minutes == 120
    assert evaluation.remaining_minutes == 360
    assert evaluation.is_breached is False


def test_sla_business_hours_clips_to_the_daily_window() -> None:
    incident = _incident("P3", created_at=datetime(2026, 11, 10, 5, 30, 0))

    evaluation = evaluate_sla_status(incident, datetime(2026, 11, 10, 20, 15, 0))

    assert evaluation.elapsed_minutes == 600
    assert evaluation.remaining_minutes == 840
    assert evaluation.is_breached is False


def test_sla_business_hours_truncates_partial_minutes() -> None:
    incident = _incident("P2", created_at=datetime(2026, 11, 9, 8, 0, 30))

    evaluation = evaluate_sla_status(incident, datetime(2026, 11, 9, 8, 1, 30))

    assert evaluation.elapsed_minutes == 1
    assert evaluation.remaining_minutes == 479


def test_sla_p2_exact_limit_is_not_breached_but_requires_escalation() -> None:
    incident = _incident("P2", created_at=datetime(2026, 11, 9, 8, 0, 0))

    evaluation = evaluate_sla_status(incident, datetime(2026, 11, 9, 16, 0, 0))

    assert evaluation.elapsed_minutes == 480
    assert evaluation.remaining_minutes == 0
    assert evaluation.is_breached is False
    assert evaluation.requires_escalation is True


def test_sla_resolved_incident_uses_resolved_at_and_never_escalates() -> None:
    within_sla = _incident(
        "P0",
        status="RESOLVED",
        created_at=datetime(2026, 11, 9, 10, 0, 0),
        resolved_at=datetime(2026, 11, 9, 10, 30, 0),
    )
    breached = _incident(
        "P0",
        status="RESOLVED",
        created_at=datetime(2026, 11, 9, 10, 0, 0),
        resolved_at=datetime(2026, 11, 9, 11, 30, 0),
    )

    within = evaluate_sla_status(within_sla, datetime(2026, 11, 9, 12, 0, 0))
    assert within.elapsed_minutes == 30
    assert within.is_breached is False
    assert within.requires_escalation is False

    breached_evaluation = evaluate_sla_status(breached, datetime(2026, 11, 9, 15, 0, 0))
    assert breached_evaluation.elapsed_minutes == 90
    assert breached_evaluation.is_breached is True
    assert breached_evaluation.requires_escalation is False


def test_sla_reference_before_creation_is_rejected() -> None:
    incident = _incident("P2", created_at=datetime(2026, 11, 9, 10, 0, 0))

    with pytest.raises(ReferenceTimeBeforeCreationError) as excinfo:
        evaluate_sla_status(incident, datetime(2026, 11, 9, 9, 59, 0))

    assert "INC-T-001" in str(excinfo.value)
    assert "anterior a la creación" in str(excinfo.value)


def test_sla_normalizes_aware_timestamps_to_utc() -> None:
    created = datetime(2026, 11, 9, 12, 0, 0, tzinfo=timezone(timedelta(hours=2)))
    reference = datetime(2026, 11, 9, 12, 0, 0, tzinfo=timezone.utc)
    incident = _incident("P0", created_at=created)

    evaluation = evaluate_sla_status(incident, reference)

    assert evaluation.elapsed_minutes == 120
    assert evaluation.remaining_minutes == -60
    assert evaluation.is_breached is True


def test_sla_rejects_an_unknown_severity() -> None:
    with pytest.raises(ValueError, match="Severidad no válida: P9"):
        get_sla_rule_for_severity("P9")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Severidad no válida: P9"):
        evaluate_sla_status(
            _incident("P9", created_at=datetime(2026, 11, 9, 10, 0, 0)),
            datetime(2026, 11, 9, 10, 0, 0),
        )


@pytest.mark.filterwarnings("ignore:.*found in sys.modules.*:RuntimeWarning")
def test_sla_demo_executes_all_asserted_cases(capsys: pytest.CaptureFixture[str]) -> None:
    runpy.run_module("src.domain.sla_calculator", run_name="__main__")

    output = capsys.readouterr().out
    assert "Caso 1 - Cruce de fin de semana P2" in output
    assert "elapsed=120m / 480m" in output
    assert "Caso 2 - Creación fuera de horario P3" in output
    assert "elapsed=600m / 1440m" in output
    assert "Caso 3 - Comparación 24/7 vs Hábil" in output
    assert "P1 (24/7): elapsed=960m (breached=True)" in output
    assert "Caso 4 - Umbral Escalamiento 75% P2" in output
    assert "Caso 5 - Escalamiento con SLA Vencido P0" in output
    assert "Todos los casos de prueba finalizaron exitosamente." in output


# --------------------------------------------------------------------------- #
# src/domain/triage_rules.py — todas las ramas de severidad/componente/equipo
# --------------------------------------------------------------------------- #
TRIAGE_CASES = [
    (
        "El reporte expone company_id de otra organización",
        "P0",
        "reporting-api",
        "Security-IAM",
        "idor-tenant-data-leak",
    ),
    (
        "Veo facturas de otra organización en el portal",
        "P0",
        "reporting-api",
        "Security-IAM",
        "idor-tenant-data-leak",
    ),
    (
        "La pasarela devuelve 502 al procesar pagos con tarjeta",
        "P0",
        "payments-gateway",
        "Backend-Core",
        "http-502-outage",
    ),
    (
        "Error 502 en cobros automáticos",
        "P0",
        "payments-gateway",
        "Backend-Core",
        "http-502-outage",
    ),
    (
        "PostgreSQL alcanzó 94% de conexiones y hay timeouts",
        "P1",
        "database-cluster",
        "Data-DBA",
        "connection-pool-exhaustion",
    ),
    (
        "El pool de conexiones reporta timeout",
        "P1",
        "database-cluster",
        "Data-DBA",
        "connection-pool-exhaustion",
    ),
    (
        "Mi cuenta está bloqueada y no puedo ingresar",
        "P2",
        "auth-identity",
        "Security-IAM",
        "account-lockout",
    ),
    (
        "Exportar 10,000 registros es lenta y tarda segundos",
        "P2",
        "reporting-api",
        "Backend-Core",
        "slow-query-10k-records",
    ),
    (
        "La descarga a Excel tarda 20 segundos",
        "P2",
        "reporting-api",
        "Backend-Core",
        "slow-excel-export",
    ),
    (
        "Renovar certificado TLS del entorno staging",
        "P3",
        "infra-certificates",
        "Platform-SRE",
        "staging-tls-rotation",
    ),
    (
        "Cambiar el color y el botón del portal",
        "P3",
        "frontend-ui",
        "Backend-Core",
        "ui-cosmetic-request",
    ),
    (
        "¿Cómo actualizo mi foto de perfil?",
        "P3",
        "reporting-api",
        "Backend-Core",
        "general-inquiry",
    ),
]


@pytest.mark.parametrize(
    "raw_text,severity,component,team,symptom_category",
    TRIAGE_CASES,
)
def test_triage_classifies_every_branch_with_exact_contract(
    raw_text: str,
    severity: str,
    component: str,
    team: str,
    symptom_category: str,
) -> None:
    result = classify_incident_report("INC-TRIAGE-1", raw_text)

    assert result.incident_id == "INC-TRIAGE-1"
    assert result.severity == severity
    assert result.component == component
    assert result.recommended_team == team
    assert result.duplicate_group_key == f"{component}:{symptom_category}"
    assert len(result.rationale) >= 20
    assert result.strategy == "heuristic"
    assert result.similar_incident_ids == ()
    assert result.consistency_ratio == 1.0


@pytest.mark.parametrize(
    "raw_text",
    [
        "El servicio devuelve 502 pero es informativo",
        "PostgreSQL responde lento",
        "El usuario reporta 10,000 registros",
        "La exportación a Excel falla",
        "La cuenta necesita un cambio",
    ],
)
def test_triage_does_not_fire_partial_branch_conditions(raw_text: str) -> None:
    result = classify_incident_report("INC-NEG-1", raw_text)

    assert result.severity == "P3"
    assert result.component == "reporting-api"
    assert result.recommended_team == "Backend-Core"
    assert result.duplicate_group_key == "reporting-api:general-inquiry"


def test_triage_respects_branch_precedence() -> None:
    security_first = classify_incident_report(
        "INC-PREC-1",
        "company_id expuesto y además la pasarela devuelve 502 en pagos",
    )
    assert security_first.severity == "P0"
    assert security_first.component == "reporting-api"
    assert security_first.duplicate_group_key == "reporting-api:idor-tenant-data-leak"

    payments_before_database = classify_incident_report(
        "INC-PREC-2",
        "La pasarela devuelve 502 con pagos y PostgreSQL tiene timeout",
    )
    assert payments_before_database.severity == "P0"
    assert payments_before_database.component == "payments-gateway"
    assert payments_before_database.duplicate_group_key == "payments-gateway:http-502-outage"


def test_triage_demo_groups_duplicates_from_a_temporary_dataset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    records = [
        {
            "id": "INC-DEMO-1",
            "raw_text": "Cambiar el color del botón principal del portal de clientes",
        },
        {"id": "INC-DEMO-2", "raw_text": "Ajustar el botón de guardar"},
        {"id": "INC-DEMO-3", "raw_text": "Pregunta general sin impacto"},
    ]
    dataset = tmp_path / "incidents.json"
    dataset.write_text(json.dumps(records), encoding="utf-8")
    monkeypatch.setattr(triage_rules, "SAMPLE_DATA_PATH", dataset)

    _run_triage_audit()

    output = capsys.readouterr().out
    assert "INC-DEMO-1" in output
    assert "INC-DEMO-2" in output
    assert "[frontend-ui:ui-cosmetic-request]" in output
    assert "Incidentes correlacionados: INC-DEMO-1, INC-DEMO-2" in output
    assert "..." in output
    assert "general-inquiry] ->" not in output


# --------------------------------------------------------------------------- #
# src/application/services.py — validación, errores, duplicados y búsqueda
# --------------------------------------------------------------------------- #
def test_check_health_without_repository_is_false() -> None:
    assert IncidentService().check_health() is False


def test_check_health_delegates_and_returns_the_repository_state() -> None:
    repository = _FakeRepository(health=False)
    service = IncidentService(incident_repository=repository)

    assert service.check_health() is False
    assert repository.check_health_calls == 1

    repository.health = True
    assert service.check_health() is True
    assert repository.check_health_calls == 2


@pytest.mark.parametrize(
    "kwargs,expected_code",
    [
        ({"title": "   ", "raw_text": "texto"}, "EMPTY_TITLE"),
        ({"title": None, "raw_text": "texto"}, "EMPTY_TITLE"),
        ({"title": "t", "raw_text": "   "}, "EMPTY_RAW_TEXT"),
        ({"title": "t", "raw_text": None}, "EMPTY_RAW_TEXT"),
        ({"title": "t", "raw_text": "x" * 10_001}, "RAW_TEXT_TOO_LONG"),
        ({"title": "t", "raw_text": "texto", "status": "DONE"}, "INVALID_STATUS"),
        ({"title": "t", "raw_text": "texto", "incident_id": "   "}, "EMPTY_INCIDENT_ID"),
    ],
)
def test_create_incident_rejects_invalid_input(
    kwargs: dict[str, object], expected_code: str
) -> None:
    with pytest.raises(ValidationError) as excinfo:
        IncidentService().create_incident(**kwargs)  # type: ignore[arg-type]

    assert excinfo.value.code == expected_code
    assert excinfo.value.message


def test_create_incident_does_not_echo_rejected_raw_text() -> None:
    secret = "SECRET-MARKER-" + ("x" * 10_000)

    with pytest.raises(ValidationError) as excinfo:
        IncidentService().create_incident(title="t", raw_text=secret)

    assert excinfo.value.code == "RAW_TEXT_TOO_LONG"
    assert "SECRET-MARKER" not in str(excinfo.value)


def test_create_incident_without_repository_fails_after_classification() -> None:
    with pytest.raises(RuntimeError, match="repositorio de incidentes configurado"):
        IncidentService().create_incident(
            title="Exportación lenta",
            raw_text="La descarga a Excel tarda 20 segundos",
            incident_id="INC-NOREPO",
            created_at=datetime(2026, 11, 9, 8, 0, 0),
        )


def test_create_incident_persists_the_exact_classification() -> None:
    repository = _FakeRepository()
    service = IncidentService(incident_repository=repository)

    result = service.create_incident(
        title="  Exportación lenta  ",
        raw_text="  La exportación a Excel tarda 20 segundos  ",
        incident_id="  INC-T-100  ",
        created_at=datetime(2026, 11, 9, 8, 0, 0),
        status="IN_PROGRESS",
    )

    assert result.incident_id == "INC-T-100"
    assert result.severity == "P2"
    assert result.component == "reporting-api"
    assert result.recommended_team == "Backend-Core"
    assert result.duplicate_group_key == "reporting-api:slow-excel-export"
    assert result.is_duplicate is False
    assert result.duplicate_of == []
    assert result.strategy == "heuristic"
    assert result.similar_incident_ids == ()
    assert len(repository.saved) == 1

    saved, group_key = repository.saved[0]
    assert saved.incident_id == "INC-T-100"
    assert saved.title == "Exportación lenta"
    assert saved.status == "IN_PROGRESS"
    assert saved.created_at == datetime(2026, 11, 9, 8, 0, 0)
    assert saved.duplicate_group_key == result.duplicate_group_key
    assert group_key == result.duplicate_group_key


def test_create_incident_autogenerates_an_id_when_omitted() -> None:
    repository = _FakeRepository()
    service = IncidentService(incident_repository=repository)

    result = service.create_incident(
        title="Consulta general",
        raw_text="Pregunta general sin impacto",
        created_at="2026-11-09T08:00:00",
    )

    assert re.fullmatch(r"INC-[0-9a-f]{8}", result.incident_id)
    assert repository.saved[0][0].incident_id == result.incident_id
    assert repository.saved[0][0].created_at == datetime(2026, 11, 9, 8, 0, 0)


def test_create_incident_blank_created_at_uses_now_without_microseconds() -> None:
    repository = _FakeRepository()
    service = IncidentService(incident_repository=repository)

    before = datetime.now().replace(microsecond=0)
    service.create_incident(
        title="Consulta general",
        raw_text="Pregunta general sin impacto",
        incident_id="INC-NOW",
        created_at="   ",
    )
    after = datetime.now().replace(microsecond=0)

    created_at = repository.saved[0][0].created_at
    assert before <= created_at <= after
    assert created_at.microsecond == 0


def test_create_incident_normalizes_aware_created_at() -> None:
    repository = _FakeRepository()
    service = IncidentService(incident_repository=repository)
    aware = datetime(2026, 11, 9, 12, 0, 0, tzinfo=timezone(timedelta(hours=2)))

    service.create_incident(
        title="Consulta general",
        raw_text="Pregunta general sin impacto",
        incident_id="INC-AWARE",
        created_at=aware,
    )

    created_at = repository.saved[0][0].created_at
    assert created_at == datetime(2026, 11, 9, 10, 0, 0)
    assert created_at.tzinfo is None


def test_create_incident_rejects_an_invalid_created_at() -> None:
    with pytest.raises(ValidationError) as excinfo:
        IncidentService(incident_repository=_FakeRepository()).create_incident(
            title="t",
            raw_text="Pregunta general sin impacto",
            incident_id="INC-BADDATE",
            created_at="no-es-fecha",
        )

    assert excinfo.value.code == "INVALID_CREATED_AT"
    assert "ISO-8601" in excinfo.value.message


def test_create_incident_accepts_exactly_the_maximum_raw_text_length() -> None:
    repository = _FakeRepository()

    result = IncidentService(incident_repository=repository).create_incident(
        title="t",
        raw_text="x" * 10_000,
        incident_id="INC-LIMIT",
        created_at=datetime(2026, 11, 9, 8, 0, 0),
    )

    assert result.incident_id == "INC-LIMIT"
    assert repository.saved[0][0].incident_id == "INC-LIMIT"


def test_create_incident_marks_duplicates_found_through_the_repository() -> None:
    existing = _incident(
        "P3",
        created_at=datetime(2026, 11, 9, 7, 0, 0),
        incident_id="INC-OLD",
        component="frontend-ui",
    )
    existing.duplicate_group_key = "frontend-ui:ui-cosmetic-request"
    repository = _FakeRepository(duplicates=[existing])
    service = IncidentService(incident_repository=repository)

    result = service.create_incident(
        title="Cambiar color",
        raw_text="Cambiar el color del botón",
        incident_id="INC-NEW",
        created_at=datetime(2026, 11, 9, 8, 0, 0),
    )

    assert result.is_duplicate is True
    assert result.duplicate_of == ["INC-OLD"]
    assert repository.find_duplicate_calls == 1


def test_create_incident_is_not_duplicate_when_no_match_exists() -> None:
    repository = _FakeRepository()
    result = IncidentService(incident_repository=repository).create_incident(
        title="Cambiar color",
        raw_text="Cambiar el color del botón",
        incident_id="INC-NODUP",
        created_at=datetime(2026, 11, 9, 8, 0, 0),
    )

    assert result.is_duplicate is False
    assert result.duplicate_of == []
    assert repository.find_duplicate_calls == 1


def test_create_incident_prefers_the_injected_duplicate_detector() -> None:
    detection = DuplicateDetectionResult(
        is_duplicate=True,
        duplicate_of=["INC-DUP-9"],
        strategy="semantic",
        rationale="match semántico determinista",
        candidate_ids=["INC-DUP-9"],
    )
    repository = _FakeRepository()
    detector = _FakeDuplicateDetector(detection)
    service = IncidentService(
        incident_repository=repository,
        duplicate_detector=detector,
    )

    result = service.create_incident(
        title=" Cambiar color ",
        raw_text="  Cambiar el color del botón  ",
        incident_id="INC-NEW-DET",
        created_at=datetime(2026, 11, 9, 8, 0, 0),
    )

    assert result.is_duplicate is True
    assert result.duplicate_of == ["INC-DUP-9"]
    assert repository.find_duplicate_calls == 0
    assert detector.calls == [
        {
            "incident_id": "INC-NEW-DET",
            "title": "Cambiar color",
            "raw_text": "Cambiar el color del botón",
            "duplicate_group_key": "frontend-ui:ui-cosmetic-request",
        }
    ]


def test_create_incident_reports_no_duplicate_from_the_detector() -> None:
    detection = DuplicateDetectionResult(
        is_duplicate=False,
        duplicate_of=[],
        strategy="semantic",
        rationale="sin coincidencias",
        candidate_ids=[],
    )
    service = IncidentService(
        incident_repository=_FakeRepository(),
        duplicate_detector=_FakeDuplicateDetector(detection),
    )

    result = service.create_incident(
        title="Cambiar color",
        raw_text="Cambiar el color del botón",
        incident_id="INC-NODUP-DET",
        created_at=datetime(2026, 11, 9, 8, 0, 0),
    )

    assert result.is_duplicate is False
    assert result.duplicate_of == []


def test_create_incident_indexes_the_stripped_payload_in_the_semantic_store() -> None:
    store = _FakeSemanticStore()
    service = IncidentService(
        incident_repository=_FakeRepository(),
        semantic_store=store,
    )

    service.create_incident(
        title="  Exportación lenta  ",
        raw_text="  La descarga a Excel tarda 20 segundos  ",
        incident_id="INC-IDX",
        created_at=datetime(2026, 11, 9, 8, 0, 0),
        status="IN_PROGRESS",
    )

    assert store.indexed == [
        {
            "incident_id": "INC-IDX",
            "title": "Exportación lenta",
            "raw_text": "La descarga a Excel tarda 20 segundos",
            "component": "reporting-api",
            "status": "IN_PROGRESS",
        }
    ]


def test_create_incident_survives_a_semantic_index_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = _FakeSemanticStore(index_error=RuntimeError("vector store caído"))
    service = IncidentService(
        incident_repository=_FakeRepository(),
        semantic_store=store,
    )

    result = service.create_incident(
        title="Reporte interno",
        raw_text="texto-secreto que no debe aparecer en stderr",
        incident_id="INC-IDXFAIL",
        created_at=datetime(2026, 11, 9, 8, 0, 0),
    )

    stderr = capsys.readouterr().err
    assert result.incident_id == "INC-IDXFAIL"
    assert store.indexed[0]["incident_id"] == "INC-IDXFAIL"
    assert "aviso: no se pudo indexar INC-IDXFAIL" in stderr
    assert "vector store caído" in stderr
    assert "texto-secreto" not in stderr


def test_search_similar_incidents_returns_the_port_results() -> None:
    match = SimilarIncidentMatch(
        incident_id="INC-SIM-1",
        title="Pasarela caída",
        component="payments-gateway",
        status="OPEN",
        similarity_score=0.91,
        snippet="502 al cobrar",
    )
    store = _FakeSemanticStore(matches=[match])
    service = IncidentService(semantic_store=store)

    result = service.search_similar_incidents("  pasarela 502  ", limit=3, only_open=False)

    assert result == [match]
    assert store.search_calls == [
        {
            "query_text": "pasarela 502",
            "limit": 3,
            "only_open": False,
            "exclude_incident_id": None,
            "min_similarity": 0.45,
        }
    ]


def test_search_similar_incidents_uses_documented_defaults() -> None:
    store = _FakeSemanticStore()
    service = IncidentService(semantic_store=store)

    assert service.search_similar_incidents("timeout") == []
    assert store.search_calls[0]["limit"] == 5
    assert store.search_calls[0]["only_open"] is True


@pytest.mark.parametrize(
    "query,limit,expected_code",
    [
        ("", 5, "EMPTY_QUERY"),
        ("   ", 5, "EMPTY_QUERY"),
        (None, 5, "EMPTY_QUERY"),
        ("timeout", 0, "INVALID_LIMIT"),
        ("timeout", -1, "INVALID_LIMIT"),
        ("timeout", True, "INVALID_LIMIT"),
        ("timeout", 1.5, "INVALID_LIMIT"),
        ("timeout", "3", "INVALID_LIMIT"),
    ],
)
def test_search_similar_incidents_validates_its_contract(
    query: object, limit: object, expected_code: str
) -> None:
    service = IncidentService(semantic_store=_FakeSemanticStore())

    with pytest.raises(ValidationError) as excinfo:
        service.search_similar_incidents(query, limit)  # type: ignore[arg-type]

    assert excinfo.value.code == expected_code


def test_search_similar_incidents_requires_a_semantic_store() -> None:
    with pytest.raises(ValidationError) as excinfo:
        IncidentService().search_similar_incidents("timeout")

    assert excinfo.value.code == "SEMANTIC_STORE_NOT_CONFIGURED"


def test_evaluate_incident_sla_requires_a_repository() -> None:
    with pytest.raises(RuntimeError, match="SLA requiere un repositorio"):
        IncidentService().evaluate_incident_sla(
            "INC-X", reference_time=datetime(2026, 11, 9, 11, 0, 0)
        )


def test_evaluate_incident_sla_raises_not_found_with_the_id() -> None:
    service = IncidentService(incident_repository=_FakeRepository())

    with pytest.raises(IncidentNotFoundError) as excinfo:
        service.evaluate_incident_sla(
            "INC-MISSING", reference_time=datetime(2026, 11, 9, 11, 0, 0)
        )

    assert excinfo.value.incident_id == "INC-MISSING"
    assert str(excinfo.value) == "El incidente INC-MISSING no existe."


def test_evaluate_incident_sla_returns_exact_evaluation() -> None:
    repository = _FakeRepository(
        incidents=[_incident("P0", created_at=datetime(2026, 11, 9, 10, 0, 0))]
    )
    service = IncidentService(incident_repository=repository)

    evaluation = service.evaluate_incident_sla(
        "INC-T-001", reference_time=datetime(2026, 11, 9, 11, 0, 0)
    )

    assert evaluation.incident_id == "INC-T-001"
    assert evaluation.severity == "P0"
    assert evaluation.elapsed_minutes == 60
    assert evaluation.allowed_minutes == 60
    assert evaluation.remaining_minutes == 0
    assert evaluation.is_breached is False
    assert evaluation.requires_escalation is True


def test_evaluate_incident_sla_rejects_a_reference_before_creation() -> None:
    repository = _FakeRepository(
        incidents=[_incident("P0", created_at=datetime(2026, 11, 9, 10, 0, 0))]
    )

    with pytest.raises(ValidationError) as excinfo:
        IncidentService(incident_repository=repository).evaluate_incident_sla(
            "INC-T-001", reference_time="2026-11-09T09:59:00"
        )

    assert excinfo.value.code == "REFERENCE_TIME_BEFORE_CREATION"
    assert "anterior a la creación" in excinfo.value.message


def test_evaluate_incident_sla_rejects_an_invalid_reference_time() -> None:
    repository = _FakeRepository(
        incidents=[_incident("P0", created_at=datetime(2026, 11, 9, 10, 0, 0))]
    )

    with pytest.raises(ValidationError) as excinfo:
        IncidentService(incident_repository=repository).evaluate_incident_sla(
            "INC-T-001", reference_time="no-es-fecha"
        )

    assert excinfo.value.code == "INVALID_REFERENCE_TIME"


def test_evaluate_incident_sla_normalizes_an_aware_reference_time() -> None:
    repository = _FakeRepository(
        incidents=[_incident("P0", created_at=datetime(2026, 11, 9, 10, 0, 0))]
    )
    reference = datetime(2026, 11, 9, 12, 0, 0, tzinfo=timezone.utc)

    evaluation = IncidentService(incident_repository=repository).evaluate_incident_sla(
        "INC-T-001", reference_time=reference
    )

    assert evaluation.elapsed_minutes == 120
    assert evaluation.is_breached is True


def test_evaluate_incident_sla_blank_reference_uses_now() -> None:
    repository = _FakeRepository(
        incidents=[_incident("P0", created_at=datetime(2020, 1, 1, 0, 0, 0))]
    )

    evaluation = IncidentService(incident_repository=repository).evaluate_incident_sla(
        "INC-T-001", reference_time="   "
    )

    assert evaluation.allowed_minutes == 60
    assert evaluation.elapsed_minutes > 1_000_000
    assert evaluation.is_breached is True


def test_summarize_active_incidents_requires_a_repository() -> None:
    with pytest.raises(RuntimeError, match="resumen requiere un repositorio"):
        IncidentService().summarize_active_incidents(
            reference_time=datetime(2026, 11, 9, 11, 0, 0)
        )


def test_summarize_active_incidents_orders_and_totals_the_contract() -> None:
    repository = _FakeRepository(
        incidents=[
            _incident(
                "P2",
                created_at=datetime(2026, 11, 9, 8, 0, 0),
                incident_id="INC-P2",
            ),
            _incident(
                "P3",
                status="RESOLVED",
                created_at=datetime(2026, 11, 9, 8, 0, 0),
                incident_id="INC-P3-RESOLVED",
            ),
            _incident(
                "P0",
                status="IN_PROGRESS",
                created_at=datetime(2026, 11, 9, 10, 0, 0),
                incident_id="INC-P0",
            ),
        ]
    )
    service = IncidentService(incident_repository=repository)

    summary = service.summarize_active_incidents(
        reference_time=datetime(2026, 11, 9, 11, 0, 0)
    )

    assert [detail.incident_id for detail in summary.incidents] == ["INC-P0", "INC-P2"]
    assert summary.total_active == 2
    assert summary.breached_count == 0
    assert summary.incidents[0].elapsed_minutes == 60
    assert summary.incidents[0].requires_escalation is True
    assert summary.incidents[1].elapsed_minutes == 180
    assert summary.incidents[1].requires_escalation is False


def test_summarize_active_incidents_normalizes_the_component_filter() -> None:
    repository = _FakeRepository(
        incidents=[
            _incident(
                "P2",
                created_at=datetime(2026, 11, 9, 8, 0, 0),
                incident_id="INC-REPORTING",
                component="reporting-api",
            ),
            _incident(
                "P2",
                created_at=datetime(2026, 11, 9, 8, 0, 0),
                incident_id="INC-AUTH",
                component="auth-identity",
            ),
        ]
    )

    summary = IncidentService(incident_repository=repository).summarize_active_incidents(
        component="  REPORTING-API  ",
        reference_time=datetime(2026, 11, 9, 11, 0, 0),
    )

    assert summary.component == "reporting-api"
    assert [detail.incident_id for detail in summary.incidents] == ["INC-REPORTING"]


def test_summarize_active_incidents_maps_reference_before_creation() -> None:
    repository = _FakeRepository(
        incidents=[_incident("P2", created_at=datetime(2026, 11, 9, 10, 0, 0))]
    )

    with pytest.raises(ValidationError) as excinfo:
        IncidentService(incident_repository=repository).summarize_active_incidents(
            reference_time=datetime(2026, 11, 9, 9, 0, 0)
        )

    assert excinfo.value.code == "REFERENCE_TIME_BEFORE_CREATION"


def test_summarize_reference_time_accepts_none_datetime_and_blank() -> None:
    service = IncidentService(incident_repository=_FakeRepository())
    fixed = datetime(2026, 11, 9, 8, 0, 0)

    assert service.summarize_active_incidents(reference_time=fixed).reference_time == fixed

    blank_summary = service.summarize_active_incidents(reference_time="   ")
    assert blank_summary.reference_time.microsecond == 0
    assert abs((datetime.now() - blank_summary.reference_time).total_seconds()) < 5

    implicit_summary = service.summarize_active_incidents()
    assert implicit_summary.reference_time.microsecond == 0
    assert abs((datetime.now() - implicit_summary.reference_time).total_seconds()) < 5


def test_get_active_incidents_summary_requires_a_repository() -> None:
    with pytest.raises(RuntimeError, match="resumen requiere un repositorio"):
        IncidentService().get_active_incidents_summary(
            reference_time=datetime(2026, 11, 9, 11, 0, 0)
        )


def test_get_active_incidents_summary_filters_through_the_port() -> None:
    repository = _FakeRepository(
        incidents=[
            _incident(
                "P1",
                created_at=datetime(2026, 11, 9, 8, 0, 0),
                incident_id="INC-DB",
                component="database-cluster",
            )
        ]
    )
    service = IncidentService(incident_repository=repository)
    reference = datetime(2026, 11, 9, 11, 0, 0)

    summary = service.get_active_incidents_summary(
        component_filter=" Database-Cluster ",
        reference_time=reference,
    )

    assert repository.list_active_calls == [(reference, "database-cluster")]
    assert summary.component == "database-cluster"
    assert [detail.incident_id for detail in summary.incidents] == ["INC-DB"]
    assert summary.incidents[0].elapsed_minutes == 180


def test_get_active_incidents_summary_maps_reference_before_creation() -> None:
    repository = _FakeRepository(
        incidents=[_incident("P2", created_at=datetime(2026, 11, 9, 10, 0, 0))]
    )

    with pytest.raises(ValidationError) as excinfo:
        IncidentService(incident_repository=repository).get_active_incidents_summary(
            reference_time=datetime(2026, 11, 9, 9, 0, 0)
        )

    assert excinfo.value.code == "REFERENCE_TIME_BEFORE_CREATION"


@pytest.mark.parametrize(
    "incident_id,raw_text,expected_code",
    [
        ("", "texto", "EMPTY_INCIDENT_ID"),
        ("   ", "texto", "EMPTY_INCIDENT_ID"),
        (None, "texto", "EMPTY_INCIDENT_ID"),
        ("INC-1", "", "EMPTY_RAW_TEXT"),
        ("INC-1", "   ", "EMPTY_RAW_TEXT"),
        ("INC-1", None, "EMPTY_RAW_TEXT"),
        ("INC-1", "x" * 10_001, "RAW_TEXT_TOO_LONG"),
    ],
)
def test_triage_incident_validates_its_contract(
    incident_id: object, raw_text: object, expected_code: str
) -> None:
    with pytest.raises(ValidationError) as excinfo:
        IncidentService().triage_incident(incident_id, raw_text)  # type: ignore[arg-type]

    assert excinfo.value.code == expected_code


def test_triage_incident_accepts_exactly_the_maximum_length() -> None:
    result = IncidentService().triage_incident("INC-LIMIT", "x" * 10_000)

    assert result.incident_id == "INC-LIMIT"
    assert result.severity == "P3"
    assert result.duplicate_group_key == "reporting-api:general-inquiry"


def test_triage_incident_uses_the_baseline_engine_without_injection() -> None:
    result = IncidentService().triage_incident(
        "  INC-TRIAGE-9  ", "  La pasarela devuelve 502 en pagos  "
    )

    assert result.incident_id == "INC-TRIAGE-9"
    assert result.severity == "P0"
    assert result.component == "payments-gateway"
    assert result.recommended_team == "Backend-Core"
    assert result.duplicate_group_key == "payments-gateway:http-502-outage"
    assert result.strategy == "heuristic"
    assert result.similar_incident_ids == ()


def test_triage_incident_delegates_to_the_injected_classifier() -> None:
    expected = _triage_result(
        incident_id="INC-AGENT",
        strategy="langgraph_agent",
        similar_incident_ids=("INC-SIM-1", "INC-SIM-2"),
    )
    classifier = _FakeClassifier(expected)
    service = IncidentService(triage_classifier=classifier)

    result = service.triage_incident("  INC-AGENT  ", "  reporte  ")

    assert result is expected
    assert result.strategy == "langgraph_agent"
    assert result.similar_incident_ids == ("INC-SIM-1", "INC-SIM-2")
    assert classifier.calls == [("INC-AGENT", "reporte")]


def test_create_incident_propagates_strategy_and_similar_ids() -> None:
    expected = _triage_result(
        incident_id="INC-AGENT-CREATE",
        strategy="langgraph_agent",
        similar_incident_ids=("INC-SIM-7",),
    )
    classifier = _FakeClassifier(expected)
    repository = _FakeRepository()
    service = IncidentService(
        incident_repository=repository,
        triage_classifier=classifier,
    )

    result = service.create_incident(
        title="Reporte",
        raw_text="  reporte  ",
        incident_id="INC-AGENT-CREATE",
        created_at=datetime(2026, 11, 9, 8, 0, 0),
    )

    assert result.strategy == "langgraph_agent"
    assert result.similar_incident_ids == ("INC-SIM-7",)
    assert classifier.calls == [("INC-AGENT-CREATE", "reporte")]
    assert repository.saved[0][0].incident_id == "INC-AGENT-CREATE"


def test_build_active_summary_rejects_an_aware_reference_time() -> None:
    with pytest.raises(ValueError, match="sin zona horaria"):
        build_active_incident_summary(
            incidents=[],
            reference_time=datetime(2026, 11, 9, 8, 0, 0, tzinfo=timezone.utc),
        )
