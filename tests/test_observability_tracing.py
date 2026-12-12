"""Pruebas offline del soporte de trazabilidad opt-in con MLflow 3.

Ninguna prueba importa el `mlflow` real ni abre red: se inyecta un doble en
`sys.modules` y se resetea el flag de idempotencia por prueba.
"""

from __future__ import annotations

import sys
from typing import Any

import pytest

from src.adapters.outbound import (
    factory,
    langgraph_duplicate_detector,
    langgraph_triage_agent,
    observability,
)


class _FakeSpan:
    def __init__(self) -> None:
        self.attributes: dict[str, Any] | None = None

    def set_attributes(self, attributes: dict[str, Any]) -> None:
        self.attributes = dict(attributes)


class _FakeLangchain:
    def __init__(self, parent: "FakeMlflow") -> None:
        self._parent = parent

    def autolog(self, **kwargs: Any) -> None:
        self._parent.autolog_calls.append(kwargs)
        if self._parent.autolog_error is not None:
            raise self._parent.autolog_error


class FakeMlflow:
    """Doble mínimo de `mlflow` con la superficie usada por observability."""

    def __init__(self) -> None:
        self.tracking_uris: list[str] = []
        self.experiments: list[str] = []
        self.autolog_calls: list[dict[str, Any]] = []
        self.span: _FakeSpan | None = None
        self.tracking_error: Exception | None = None
        self.experiment_error: Exception | None = None
        self.autolog_error: Exception | None = None
        self.span_error: Exception | None = None
        self.langchain = _FakeLangchain(self)

    def set_tracking_uri(self, uri: str) -> None:
        if self.tracking_error is not None:
            raise self.tracking_error
        self.tracking_uris.append(uri)

    def set_experiment(self, name: str) -> None:
        if self.experiment_error is not None:
            raise self.experiment_error
        self.experiments.append(name)

    def get_current_active_span(self) -> _FakeSpan | None:
        if self.span_error is not None:
            raise self.span_error
        return self.span


@pytest.fixture(autouse=True)
def _reset_observability(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(observability, "_autolog_configured", False)
    monkeypatch.delenv(observability.TRACING_ENABLED_ENV, raising=False)
    monkeypatch.delenv(observability.HTTP_MAX_RETRIES_ENV, raising=False)
    monkeypatch.delenv(observability.HTTP_TIMEOUT_ENV, raising=False)
    monkeypatch.delenv(observability.HTTP_BACKOFF_FACTOR_ENV, raising=False)


def _install_fake_mlflow(monkeypatch: pytest.MonkeyPatch) -> FakeMlflow:
    fake = FakeMlflow()
    monkeypatch.setitem(sys.modules, "mlflow", fake)
    return fake


# --- `is_mlflow_tracing_enabled` ---------------------------------------------


@pytest.mark.parametrize("value", ["true", "TRUE", " True ", "1", "yes", "On"])
def test_is_mlflow_tracing_enabled_accepts_truthy(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv(observability.TRACING_ENABLED_ENV, value)
    assert observability.is_mlflow_tracing_enabled() is True


@pytest.mark.parametrize("value", ["", "false", "0", "no", "off", "sí", "maybe"])
def test_is_mlflow_tracing_enabled_rejects_other_values(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv(observability.TRACING_ENABLED_ENV, value)
    assert observability.is_mlflow_tracing_enabled() is False


def test_is_mlflow_tracing_enabled_defaults_to_false() -> None:
    assert observability.is_mlflow_tracing_enabled() is False


# --- `configure_mlflow_tracing` ----------------------------------------------


def test_configure_is_noop_and_does_not_import_mlflow_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delitem(sys.modules, "mlflow", raising=False)
    monkeypatch.delenv(observability.TRACING_ENABLED_ENV, raising=False)

    assert observability.configure_mlflow_tracing() is False
    assert "mlflow" not in sys.modules


def test_configure_uses_defaults_and_enables_autolog_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(observability.TRACING_ENABLED_ENV, "true")
    monkeypatch.delenv(observability.TRACKING_URI_ENV, raising=False)
    monkeypatch.delenv(observability.EXPERIMENT_NAME_ENV, raising=False)
    fake = _install_fake_mlflow(monkeypatch)

    assert observability.configure_mlflow_tracing() is True
    assert observability.configure_mlflow_tracing() is True

    assert fake.tracking_uris == [observability.DEFAULT_TRACKING_URI]
    assert fake.experiments == [observability.DEFAULT_EXPERIMENT_NAME]
    assert fake.autolog_calls == [{"log_traces": True, "silent": True}]


def test_configure_prefers_arguments_then_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(observability.TRACING_ENABLED_ENV, "1")
    monkeypatch.setenv(observability.TRACKING_URI_ENV, "http://env:5000")
    monkeypatch.setenv(observability.EXPERIMENT_NAME_ENV, "env-experiment")
    fake = _install_fake_mlflow(monkeypatch)

    assert observability.configure_mlflow_tracing(
        tracking_uri="http://arg:5000", experiment_name="arg-experiment"
    ) is True
    assert fake.tracking_uris == ["http://arg:5000"]
    assert fake.experiments == ["arg-experiment"]

    monkeypatch.setattr(observability, "_autolog_configured", False)
    assert observability.configure_mlflow_tracing() is True
    assert fake.tracking_uris == ["http://arg:5000", "http://env:5000"]
    assert fake.experiments == ["arg-experiment", "env-experiment"]
    assert len(fake.autolog_calls) == 2


def test_configure_survives_experiment_connection_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(observability.TRACING_ENABLED_ENV, "true")
    fake = _install_fake_mlflow(monkeypatch)
    fake.experiment_error = ConnectionError("servidor caído")

    assert observability.configure_mlflow_tracing() is True
    assert fake.experiments == []
    assert fake.autolog_calls == [{"log_traces": True, "silent": True}]


def test_configure_bounds_http_retries_without_overriding_user_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(observability.TRACING_ENABLED_ENV, "true")
    _install_fake_mlflow(monkeypatch)

    assert observability.configure_mlflow_tracing() is True
    assert observability.os.environ[observability.HTTP_MAX_RETRIES_ENV] == "1"
    assert observability.os.environ[observability.HTTP_TIMEOUT_ENV] == "5"
    assert observability.os.environ[observability.HTTP_BACKOFF_FACTOR_ENV] == "1"

    monkeypatch.setattr(observability, "_autolog_configured", False)
    monkeypatch.setenv(observability.HTTP_MAX_RETRIES_ENV, "4")
    assert observability.configure_mlflow_tracing() is True
    assert observability.os.environ[observability.HTTP_MAX_RETRIES_ENV] == "4"


def test_configure_returns_false_when_tracking_uri_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(observability.TRACING_ENABLED_ENV, "true")
    fake = _install_fake_mlflow(monkeypatch)
    fake.tracking_error = ValueError("uri inválido")

    assert observability.configure_mlflow_tracing() is False
    assert fake.autolog_calls == []
    assert observability._autolog_configured is False


def test_configure_returns_false_when_autolog_fails_and_can_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(observability.TRACING_ENABLED_ENV, "true")
    fake = _install_fake_mlflow(monkeypatch)
    fake.autolog_error = RuntimeError("autolog roto")

    assert observability.configure_mlflow_tracing() is False
    assert observability._autolog_configured is False

    fake.autolog_error = None
    assert observability.configure_mlflow_tracing() is True
    assert observability._autolog_configured is True
    assert len(fake.autolog_calls) == 2


# --- `record_trace_attributes` ----------------------------------------------


def test_record_trace_attributes_is_noop_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_mlflow(monkeypatch)
    fake.span = _FakeSpan()

    observability.record_trace_attributes({"incident_id": "INC-1"})
    assert fake.span.attributes is None


def test_record_trace_attributes_is_noop_without_active_span(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(observability.TRACING_ENABLED_ENV, "true")
    fake = _install_fake_mlflow(monkeypatch)
    fake.span = None

    observability.record_trace_attributes({"incident_id": "INC-1"})
    assert fake.span is None


def test_record_trace_attributes_sanitizes_and_sets_attributes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(observability.TRACING_ENABLED_ENV, "true")
    fake = _install_fake_mlflow(monkeypatch)
    fake.span = _FakeSpan()

    observability.record_trace_attributes(
        {
            "incident_id": "INC-1",
            "strategy": "langgraph_agent",
            "similar_count": 2,
            "score": 0.5,
            "enabled": True,
            "raw_text": "contenido sensible",
            "api_key": "secreto",
            "nested": {"token": "secreto", "team": "Platform-SRE"},
            "tags": ["a", 1, object()],
            "unsupported": object(),
            "": "clave vacía",
        }
    )

    assert fake.span.attributes == {
        "incident_id": "INC-1",
        "strategy": "langgraph_agent",
        "similar_count": 2,
        "score": 0.5,
        "enabled": True,
        "nested": {"token": "[REDACTED]", "team": "Platform-SRE"},
        "tags": ["a", 1],
    }


def test_record_trace_attributes_swallows_span_lookup_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(observability.TRACING_ENABLED_ENV, "true")
    fake = _install_fake_mlflow(monkeypatch)
    fake.span_error = RuntimeError("sin contexto de traza")

    observability.record_trace_attributes({"incident_id": "INC-1"})


# --- Integración con los puntos de composición -------------------------------


class _NoopRunnable:
    def invoke(self, input: object) -> object:
        return None


class _NoopDetector:
    def detect_open_duplicates(self, **kwargs: Any) -> object:
        return None


def test_triage_agent_configures_tracing_before_building_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        langgraph_triage_agent, "configure_mlflow_tracing", lambda: calls.append("triage")
    )

    langgraph_triage_agent.LangGraphTriageAgent(reason_runnable=_NoopRunnable())

    assert calls == ["triage"]


def test_duplicate_detector_configures_tracing_before_building_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        langgraph_duplicate_detector,
        "configure_mlflow_tracing",
        lambda: calls.append("duplicates"),
    )

    langgraph_duplicate_detector.LangGraphDuplicateDetector(
        semantic_store=object(),  # type: ignore[arg-type]
        fallback_detector=_NoopDetector(),  # type: ignore[arg-type]
    )

    assert calls == ["duplicates"]


def test_factory_configures_tracing_when_composing_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(factory, "configure_mlflow_tracing", lambda: calls.append("factory"))

    factory.create_incident_service()

    assert calls == ["factory"]
