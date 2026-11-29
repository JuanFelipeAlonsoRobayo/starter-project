"""Punto de composición de los adaptantes salientes de IncidentOps."""

import os
from pathlib import Path
import sys

from src.adapters.outbound.postgres_repository import PostgresIncidentRepository
from src.adapters.outbound.sqlite_repository import SqliteIncidentRepository
from src.application.ports import IncidentRepositoryPort
from src.application.services import IncidentService

DEFAULT_DATABASE_URL = "sqlite:///:memory:"
SQLITE_URL_PREFIX = "sqlite:///"
POSTGRES_URL_PREFIXES = ("postgres://", "postgresql://")
PROJECT_ROOT = Path(__file__).resolve().parents[3]

GEMINI_API_KEY_ENV = "GEMINI_API_KEY"
GEMINI_PLACEHOLDER_KEY = "tu_api_key_de_google_ai_studio"


def load_dotenv_if_needed() -> None:
    """Carga variables desde `.env` si no están definidas o quedaron como `{env:...}`."""
    env_path = PROJECT_ROOT / ".env"
    if not env_path.is_file():
        return
    in_pytest = "pytest" in sys.modules
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        current = os.environ.get(key, "").strip()
        if not current or current.startswith("{env:"):
            if key == "DATABASE_URL" and in_pytest and not current:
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
    """Compone `IncidentService` con salientes a partir de `DATABASE_URL`.

    Punto de composición para adaptadores primarios (HTTP, CLI, MCP): ningún
    adaptador construye repositorios concretos ni lee `DATABASE_URL`/`GEMINI_*`
    directamente. Mantiene `load_dotenv_if_needed()`.

    - **PostgreSQL** (`postgresql://`/`postgres://`) **+** `GEMINI_API_KEY`
      válida (no vacía ni placeholder `tu_api_key_de_google_ai_studio`):
      `PostgresIncidentRepository` + `PgVectorIncidentSemanticStore` +
      `LangGraphDuplicateDetector`; `semantic_store` conectado al mismo DSN.
    - **SQLite** o sin `GEMINI_API_KEY`: `semantic_store=None` +
      `HeuristicDuplicateDetector` (Semana 2 intacta).
    """
    load_dotenv_if_needed()
    database_url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    repository = create_repository(database_url)

    if _is_postgres(database_url) and _has_gemini_api_key():
        # Imports perezosos: evitan ciclo `factory <-> pgvector` (`load_dotenv_if_needed`).
        from src.adapters.outbound.langgraph_duplicate_detector import LangGraphDuplicateDetector
        from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore

        semantic_store = PgVectorIncidentSemanticStore(dsn=database_url)
        duplicate_detector = LangGraphDuplicateDetector(
            semantic_store=semantic_store,
            repository=repository,
        )
        return IncidentService(
            incident_repository=repository,
            semantic_store=semantic_store,
            duplicate_detector=duplicate_detector,
        )

    # Import perezoso: `HeuristicDuplicateDetector` vive en outbound; no hay ciclo.
    from src.adapters.outbound.langgraph_duplicate_detector import HeuristicDuplicateDetector

    return IncidentService(
        incident_repository=repository,
        semantic_store=None,
        duplicate_detector=HeuristicDuplicateDetector(repository),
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
