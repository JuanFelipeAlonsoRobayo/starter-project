"""Punto de composición de los adaptantes salientes de IncidentOps."""

import os
from pathlib import Path
import sys

from src.adapters.outbound.observability import configure_mlflow_tracing
from src.adapters.outbound.postgres_repository import PostgresIncidentRepository
from src.adapters.outbound.sqlite_repository import SqliteIncidentRepository
from src.application.ports import DuplicateDetectorPort, IncidentRepositoryPort, TriageClassifierPort
from src.application.services import IncidentService

DEFAULT_DATABASE_URL = "sqlite:///:memory:"
SQLITE_URL_PREFIX = "sqlite:///"
POSTGRES_URL_PREFIXES = ("postgres://", "postgresql://")
PROJECT_ROOT = Path(__file__).resolve().parents[3]

GEMINI_API_KEY_ENV = "GEMINI_API_KEY"
GEMINI_PLACEHOLDER_KEY = "tu_api_key_de_google_ai_studio"


def load_dotenv_if_needed() -> None:
    """Carga variables desde `.env` si no están definidas o quedaron como `{env:...}`.

    - Si `"pytest" in sys.modules`, retorna de inmediato sin cargar `.env`
      (las pruebas nunca leen `GEMINI_API_KEY` ni `DATABASE_URL` del `.env`).
    - Si `key in os.environ` (incluso con valor vacío explícito, p. ej.
      `GEMINI_API_KEY=""` en CLI para probar fallback), **no** se sobrescribe
      con `.env`, salvo que su valor empiece por `"{env:"`.
    """
    if "pytest" in sys.modules:
        return
    env_path = PROJECT_ROOT / ".env"
    if not env_path.is_file():
        return
    main_mod = sys.modules.get("__main__")
    main_spec = getattr(main_mod, "__spec__", None)
    in_mcp = (
        "src.adapters.inbound.mcp_server" in sys.modules
        or getattr(main_spec, "name", None) == "src.adapters.inbound.mcp_server"
    )
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key in os.environ:
            current = os.environ[key].strip()
            if current and not current.startswith("{env:"):
                continue
            if not current and not in_mcp and key != "DATABASE_URL":
                continue
        os.environ[key] = value


def create_repository(database_url: str) -> IncidentRepositoryPort:
    """Selecciona el adaptante saliente según la URL.

    URLs PostgreSQL (`postgres://`/`postgresql://`) → `PostgresIncidentRepository`;
    el resto se resuelve como SQLite: una ruta directa (`/ruta/incidentops.db`),
    una URL SQLite (`sqlite:///ruta/incidentops.db`) o `sqlite:///:memory:`
    (default).
    """
    if database_url.startswith(POSTGRES_URL_PREFIXES):
        return PostgresIncidentRepository(database_url)
    return SqliteIncidentRepository(_resolve_sqlite_path(database_url))


def create_incident_repository() -> IncidentRepositoryPort:
    """Selecciona el adaptante saliente a partir de `DATABASE_URL` (wrapper de compatibilidad)."""
    load_dotenv_if_needed()
    database_url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    return create_repository(database_url)


def create_incident_service() -> IncidentService:
    """Compone `IncidentService` con salientes a partir de `DATABASE_URL` + `GEMINI_API_KEY`.

    Punto de composición para adaptadores primarios (HTTP, CLI, MCP): ningún
    adaptador construye repositorios concretos ni lee `DATABASE_URL`/`GEMINI_*`
    directamente. Mantiene `load_dotenv_if_needed()`. Sólo outbound lee
    `GEMINI_API_KEY`/`GEMINI_MODEL`/`GEMINI_EMBEDDING_MODEL`. `GEMINI_API_KEY`
    `strip`, no vacía, no `tu_api_key_de_google_ai_studio`; no `GEMINI_MODEL`/
    `GEMINI_EMBEDDING_MODEL` como key; no domain/app/inbound.

    - `triage_classifier` (`TriageClassifierPort`, H006): `GEMINI_API_KEY` válida
      => `LangGraphTriageAgent(semantic_store=IncidentSemanticSearchPort...,
      fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback"))`;
      sin clave => `RuleBasedTriageClassifier(strategy="heuristic_fallback")`.
      `RuleBasedTriageClassifier` no requiere clave/red/store; `strategy` minúscula.
    - **PostgreSQL** (`postgresql://`/`postgres://`) **+** `GEMINI_API_KEY`
      válida: `PostgresIncidentRepository` + `PgVectorIncidentSemanticStore` +
      `LangGraphDuplicateDetector`; `semantic_store` mismo DSN (reutilizado por
      `LangGraphTriageAgent`; sin store => sin historial, **no** sin respuesta).
    - **SQLite** o sin `GEMINI_API_KEY`: `semantic_store=None` +
      `HeuristicDuplicateDetector`; no `LangGraphTriageAgent` sin clave. SLA,
      duplicados, `IncidentSemanticSearchPort`, `PgVector`, `IncidentRepositoryPort`
      intactos; no `triage_strategy`; no `raw_text`. `factory` sole selection.
    """
    load_dotenv_if_needed()
    configure_mlflow_tracing()
    database_url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    repository = create_repository(database_url)

    # Imports perezosos: evitan ciclo `factory <-> ...` (`load_dotenv_if_needed`).
    from src.adapters.outbound.langgraph_duplicate_detector import HeuristicDuplicateDetector
    from src.adapters.outbound.langgraph_triage_agent import (
        LangGraphTriageAgent,
        RuleBasedTriageClassifier,
    )

    has_gemini = _has_gemini_api_key()
    semantic_store = None
    duplicate_detector: DuplicateDetectorPort

    if _is_postgres(database_url) and has_gemini:
        from src.adapters.outbound.langgraph_duplicate_detector import LangGraphDuplicateDetector
        from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore

        semantic_store = PgVectorIncidentSemanticStore(dsn=database_url)
        duplicate_detector = LangGraphDuplicateDetector(
            semantic_store=semantic_store,
            repository=repository,
        )
    else:
        duplicate_detector = HeuristicDuplicateDetector(repository)

    fallback_classifier = RuleBasedTriageClassifier(strategy="heuristic_fallback")
    if has_gemini:
        triage_classifier: TriageClassifierPort = LangGraphTriageAgent(
            semantic_store=semantic_store,
            fallback=fallback_classifier,
        )
    else:
        triage_classifier = fallback_classifier

    return IncidentService(
        incident_repository=repository,
        semantic_store=semantic_store,
        duplicate_detector=duplicate_detector,
        triage_classifier=triage_classifier,
    )


def _is_postgres(database_url: str) -> bool:
    return database_url.startswith(POSTGRES_URL_PREFIXES)


def _has_gemini_api_key() -> bool:
    key = os.environ.get(GEMINI_API_KEY_ENV, "").strip()
    return bool(key) and key != GEMINI_PLACEHOLDER_KEY


def _resolve_sqlite_path(database_url: str) -> str:
    if database_url.startswith(SQLITE_URL_PREFIX):
        return database_url[len(SQLITE_URL_PREFIX):]
    if database_url.startswith("sqlite://"):
        return database_url[len("sqlite://"):]
    return database_url
