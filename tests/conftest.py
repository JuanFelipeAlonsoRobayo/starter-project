"""Fixtures compartidos para las pruebas de aceptación BDD de IncidentOps."""

import os

# Garantiza aislamiento offline antes de importar `app.py` (que evalúa `create_app()`).
os.environ.pop("DATABASE_URL", None)
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("MLFLOW_TRACING_ENABLED", None)

from fastapi.testclient import TestClient
import pytest
from typer.testing import CliRunner

from src.adapters.inbound.api.app import create_app


@pytest.fixture(autouse=True)
def _isolate_offline_test_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Garantiza pruebas 100% offline aunque el shell tenga `.env` exportado."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("MLFLOW_TRACING_ENABLED", raising=False)


@pytest.fixture()
def api_client() -> TestClient:
    """Cliente HTTP en proceso sobre el adaptador FastAPI."""
    return TestClient(create_app())


@pytest.fixture()
def cli_runner() -> CliRunner:
    """Ejecutor en proceso para el adaptador CLI de Typer."""
    return CliRunner()
