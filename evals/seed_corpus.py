"""Siembra reproducible del corpus de evaluación sobre el contenedor `db-eval`.

Este módulo vive fuera de `src/` (arnés de evaluación, no capa de la
aplicación) y consume contratos existentes: `Incident`, `IncidentRepositoryPort`,
`IncidentSemanticSearchPort`, `classify_incident_report` y el punto de
composición `create_repository`.

Reglas de seguridad no negociables:

- Solo se siembra una base PostgreSQL cuyo nombre termine en `_eval`.
- `EVAL_DATABASE_URL` nunca puede coincidir con `DATABASE_URL`.
- Solo se truncan `incident_embeddings` e `incidents` (allowlist fija); jamás
  `sla_policies` y jamás la base de la aplicación.
- Ningún mensaje de error imprime credenciales del DSN.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import psycopg

from src.adapters.outbound.factory import (
    GEMINI_API_KEY_ENV,
    GEMINI_PLACEHOLDER_KEY,
    POSTGRES_URL_PREFIXES,
    create_repository,
    load_dotenv_if_needed,
)
from src.application.ports import IncidentRepositoryPort, IncidentSemanticSearchPort
from src.domain.models import Incident, IncidentStatus
from src.domain.triage_rules import classify_incident_report

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLE_PATH = PROJECT_ROOT / "data" / "sample_incidents.json"

# Los 8 incidentes canónicos del corpus (orden de siembra y de salida).
CANONICAL_INCIDENT_IDS: tuple[str, ...] = (
    "INC-1001",
    "INC-1002",
    "INC-1003",
    "INC-1004",
    "INC-1005",
    "INC-1007",
    "INC-1009",
    "INC-1010",
)

# Reservados como consultas de duplicación: nunca se siembran.
EXCLUDED_INCIDENT_IDS: tuple[str, ...] = ("INC-1006", "INC-1008")

# Allowlist fija de tablas truncables (nunca `sla_policies`, nunca input externo).
EVAL_TABLES: tuple[str, ...] = ("incident_embeddings", "incidents")

DB_NAME_SUFFIX = "_eval"
EVAL_DATABASE_URL_ENV = "EVAL_DATABASE_URL"
DATABASE_URL_ENV = "DATABASE_URL"

CANONICAL_TITLES: dict[str, str] = {
    "INC-1001": "Pasarela de pagos devuelve HTTP 502 en todas las transacciones con tarjeta",
    "INC-1002": "Cuenta de usuario bloqueada tras varios intentos de acceso",
    "INC-1003": "Dashboard de reportes históricos lento con más de 10.000 órdenes",
    "INC-1004": "Solicitud cosmética: color del botón de exportar CSV",
    "INC-1005": "Saturación de conexiones al 94% en el nodo primario de PostgreSQL",
    "INC-1007": "IDOR en company_id expone facturas de otra organización",
    "INC-1009": "Exportación mensual a Excel tarda unos 20 segundos",
    "INC-1010": "Certificado TLS de staging vence en 14 días",
}

CANONICAL_STATUS: IncidentStatus = "OPEN"


class EvalConfigurationError(ValueError):
    """Configuración ausente o insegura para el entorno de evaluación."""


@dataclass(frozen=True)
class SeedRecord:
    """Incidente canónico más el `raw_text` necesario para indexarlo."""

    incident: Incident
    raw_text: str


def resolve_eval_database_url() -> str:
    """Devuelve `EVAL_DATABASE_URL` validada (PostgreSQL, sufijo `_eval`, distinta de `DATABASE_URL`)."""
    dsn = os.environ.get(EVAL_DATABASE_URL_ENV, "").strip()
    _assert_safe_eval_dsn(dsn)
    return dsn


def reset_eval_tables(eval_dsn: str) -> list[str]:
    """Trunca `incident_embeddings` e `incidents` en `db-eval` si existen.

    Re-valida la guarda aunque el DSN no venga de `resolve_eval_database_url()`,
    de modo que ninguna ruta pueda truncar la base de la aplicación. Devuelve
    las tablas efectivamente truncadas; si aún no existen, no hace nada.
    """
    _assert_safe_eval_dsn(eval_dsn)
    with psycopg.connect(eval_dsn, autocommit=True) as conn:
        existing = [
            table
            for table in EVAL_TABLES
            if conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0] is not None
        ]
        if existing:
            # Nombres provenientes de la allowlist fija `EVAL_TABLES`.
            conn.execute(f"TRUNCATE TABLE {', '.join(existing)}")
    return existing


def load_sample_records(sample_path: Path | str = DEFAULT_SAMPLE_PATH) -> list[SeedRecord]:
    """Lee el JSON de muestra y construye los 8 registros canónicos.

    Los metadatos de clasificación se derivan de `classify_incident_report`
    (única fuente de verdad); solo `title` y `status` son literales. `INC-1006`
    e `INC-1008` quedan excluidos por construcción y se verifica que no se
    cuelen en la lista canónica.
    """
    if set(EXCLUDED_INCIDENT_IDS) & set(CANONICAL_INCIDENT_IDS):
        raise EvalConfigurationError(
            "La lista canónica contiene IDs reservados para consultas de duplicación."
        )

    payload = Path(sample_path).read_text(encoding="utf-8")
    by_id = {item["id"]: item for item in json.loads(payload)}

    missing = [incident_id for incident_id in CANONICAL_INCIDENT_IDS if incident_id not in by_id]
    if missing:
        raise EvalConfigurationError(
            f"Faltan incidentes canónicos en {Path(sample_path).name}: {', '.join(missing)}."
        )

    records: list[SeedRecord] = []
    for incident_id in CANONICAL_INCIDENT_IDS:
        item = by_id[incident_id]
        raw_text = item["raw_text"]
        triage = classify_incident_report(incident_id, raw_text)
        incident = Incident(
            incident_id=incident_id,
            title=CANONICAL_TITLES[incident_id],
            component=triage.component,
            severity=triage.severity,
            status=CANONICAL_STATUS,
            created_at=datetime.fromisoformat(item["created_at"]),
            resolved_at=None,
            recommended_team=triage.recommended_team,
            duplicate_group_key=triage.duplicate_group_key,
        )
        records.append(SeedRecord(incident=incident, raw_text=raw_text))
    return records


def seed_eval_corpus(
    repository: IncidentRepositoryPort,
    semantic_store: IncidentSemanticSearchPort | None = None,
    sample_path: Path | str = DEFAULT_SAMPLE_PATH,
) -> list[str]:
    """Persiste e indexa los 8 incidentes canónicos; devuelve sus IDs.

    Inyectable con dobles en memoria (pruebas offline). A diferencia del flujo
    de creación best-effort, aquí una falla de indexación se propaga: un corpus
    incompleto invalidaría la evaluación.
    """
    records = load_sample_records(sample_path)
    for record in records:
        incident = record.incident
        repository.save_incident(incident, incident.duplicate_group_key)
    if semantic_store is not None:
        for record in records:
            incident = record.incident
            semantic_store.index_incident(
                incident_id=incident.incident_id,
                title=incident.title,
                raw_text=record.raw_text,
                component=incident.component,
                status=incident.status,
            )
    return [record.incident.incident_id for record in records]


def prepare_eval_environment(eval_dsn: str | None = None) -> list[str]:
    """Valida el DSN, limpia `db-eval` y siembra el corpus; devuelve los IDs indexados."""
    dsn = eval_dsn if eval_dsn is not None else resolve_eval_database_url()
    _assert_safe_eval_dsn(dsn)

    reset_eval_tables(dsn)

    # Imports perezosos: mantienen `seed_eval_corpus` libre de pgvector/Gemini.
    from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore

    repository = create_repository(dsn)
    semantic_store = PgVectorIncidentSemanticStore(dsn=dsn)
    try:
        return seed_eval_corpus(repository, semantic_store)
    finally:
        _close_quietly(semantic_store)
        _close_quietly(repository)


def main() -> int:
    """Siembra el corpus en `db-eval` e imprime los 8 IDs indexados."""
    load_dotenv_if_needed()
    try:
        _require_gemini_api_key()
        resolve_eval_database_url()
        incident_ids = prepare_eval_environment()
    except EvalConfigurationError as exc:
        print(f"[seed_corpus] {exc}", file=sys.stderr)
        return 1
    for incident_id in incident_ids:
        print(incident_id)
    print(
        f"[seed_corpus] {len(incident_ids)} incidentes indexados en db-eval.",
        file=sys.stderr,
    )
    return 0


def _assert_safe_eval_dsn(dsn: str) -> None:
    """Guarda de seguridad: PostgreSQL, base terminada en `_eval` y distinta de `DATABASE_URL`."""
    candidate = (dsn or "").strip()
    if not candidate:
        raise EvalConfigurationError(f"{EVAL_DATABASE_URL_ENV} no está definida.")

    parts = urlsplit(candidate)
    if not candidate.startswith(POSTGRES_URL_PREFIXES):
        raise EvalConfigurationError(
            f"{EVAL_DATABASE_URL_ENV} debe apuntar a PostgreSQL ({_redact_dsn(candidate)})."
        )

    database_name = parts.path.strip("/")
    if not database_name:
        raise EvalConfigurationError(
            f"{EVAL_DATABASE_URL_ENV} no incluye nombre de base de datos "
            f"({_redact_dsn(candidate)})."
        )
    if not database_name.endswith(DB_NAME_SUFFIX):
        raise EvalConfigurationError(
            f"El nombre de la base de evaluación debe terminar en '{DB_NAME_SUFFIX}' "
            f"({_redact_dsn(candidate)})."
        )

    app_dsn = os.environ.get(DATABASE_URL_ENV, "").strip()
    if app_dsn and (
        candidate.rstrip("/") == app_dsn.rstrip("/")
        or _db_identity(candidate) == _db_identity(app_dsn)
    ):
        raise EvalConfigurationError(
            f"{EVAL_DATABASE_URL_ENV} no puede coincidir con {DATABASE_URL_ENV}."
        )


def _db_identity(dsn: str) -> tuple[str, int | None, str] | None:
    """Identidad `(host, puerto, base)` de un DSN PostgreSQL, o None si no lo es."""
    if not dsn.startswith(POSTGRES_URL_PREFIXES):
        return None
    parts = urlsplit(dsn)
    return (parts.hostname or "", parts.port, parts.path.rstrip("/"))


def _redact_dsn(dsn: str) -> str:
    """Oculta la contraseña del DSN para no filtrarla en mensajes de error."""
    parts = urlsplit(dsn)
    if not parts.scheme or not parts.netloc:
        return "<dsn no reconocido>"
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port is not None else ""
    user = f"{parts.username}:***@" if parts.username else ""
    return f"{parts.scheme}://{user}{host}{port}{parts.path}"


def _require_gemini_api_key() -> None:
    """Exige una `GEMINI_API_KEY` válida (mismas reglas que `factory`)."""
    key = os.environ.get(GEMINI_API_KEY_ENV, "").strip()
    if not key or key == GEMINI_PLACEHOLDER_KEY:
        raise EvalConfigurationError(
            f"{GEMINI_API_KEY_ENV} es obligatoria para calcular embeddings reales."
        )


def _close_quietly(resource: object) -> None:
    """Cierra el recurso si expone `close()` (los puertos no lo declaran)."""
    close = getattr(resource, "close", None)
    if callable(close):
        close()


if __name__ == "__main__":
    raise SystemExit(main())
