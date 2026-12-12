"""Trazabilidad opt-in con MLflow 3 para los adaptadores salientes.

Módulo de capa externa: `mlflow` se importa de forma perezosa y sólo aquí;
`src.domain`, `src.application` y los adaptadores inbound no lo conocen
(Ruff `TID251` en esas capas).

- `is_mlflow_tracing_enabled()`: lee `MLFLOW_TRACING_ENABLED` en cada llamada
  (`false` por defecto).
- `configure_mlflow_tracing()`: no-op si la trazabilidad está apagada; si está
  activa, configura URI/experimento y `mlflow.langchain.autolog(...)` una sola
  vez de forma idempotente, sin abortar la aplicación ante fallos de conexión.
  Acota los reintentos HTTP de MLflow con `setdefault` para que un backend caído
  no bloquee el arranque (el operador puede sobreescribirlo por entorno).
- `record_trace_attributes()`: adjunta atributos saneados al span activo, sin
  romper el flujo ni registrar secretos/`raw_text`.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

TRACING_ENABLED_ENV = "MLFLOW_TRACING_ENABLED"
TRACKING_URI_ENV = "MLFLOW_TRACKING_URI"
EXPERIMENT_NAME_ENV = "MLFLOW_EXPERIMENT_NAME"
DEFAULT_TRACKING_URI = "http://localhost:5000"
DEFAULT_EXPERIMENT_NAME = "incidentops-runtime-traces"

# Cotas de reintento HTTP para que un MLflow caído no bloquee el arranque:
# `setdefault` respeta cualquier valor explícito del operador/entorno.
HTTP_MAX_RETRIES_ENV = "MLFLOW_HTTP_REQUEST_MAX_RETRIES"
HTTP_TIMEOUT_ENV = "MLFLOW_HTTP_REQUEST_TIMEOUT"
HTTP_BACKOFF_FACTOR_ENV = "MLFLOW_HTTP_REQUEST_BACKOFF_FACTOR"
DEFAULT_HTTP_MAX_RETRIES = "1"
DEFAULT_HTTP_TIMEOUT = "5"
DEFAULT_HTTP_BACKOFF_FACTOR = "1"

_TRUTHY = frozenset({"true", "1", "yes", "on"})
_SCALAR_TYPES = (str, bool, int, float)
_SENSITIVE_KEY_PARTS = (
    "raw_text",
    "rawtext",
    "api_key",
    "apikey",
    "secret",
    "password",
    "token",
    "credential",
    "authorization",
)

_DROPPED = object()

_log = logging.getLogger("incidentops.observability")
_lock = threading.Lock()
_autolog_configured = False


def is_mlflow_tracing_enabled() -> bool:
    """`MLFLOW_TRACING_ENABLED` en `true`/`1`/`yes`/`on` (case-insensitive); default `False`."""
    return os.environ.get(TRACING_ENABLED_ENV, "").strip().casefold() in _TRUTHY


def configure_mlflow_tracing(
    tracking_uri: str | None = None,
    experiment_name: str | None = None,
) -> bool:
    """Activa el autolog de LangChain/LangGraph una sola vez si la traza está habilitada.

    Devuelve `True` si el autolog queda activo (aunque `set_experiment` falle por
    un servidor caído), `False` si la traza está deshabilitada o si el import, el
    tracking URI o el autolog fallan. Nunca propaga excepciones.
    """
    global _autolog_configured
    if not is_mlflow_tracing_enabled():
        return False
    with _lock:
        if _autolog_configured:
            return True
        _bound_mlflow_http_retries()
        try:
            import mlflow
        except Exception as exc:  # MLflow no instalado/no importable
            _log.warning("MLflow no disponible; trazabilidad desactivada (%s)", type(exc).__name__)
            return False

        resolved_tracking_uri = (
            tracking_uri
            or os.environ.get(TRACKING_URI_ENV, "").strip()
            or DEFAULT_TRACKING_URI
        )
        resolved_experiment = (
            experiment_name
            or os.environ.get(EXPERIMENT_NAME_ENV, "").strip()
            or DEFAULT_EXPERIMENT_NAME
        )

        try:
            mlflow.set_tracking_uri(resolved_tracking_uri)
        except Exception as exc:
            _log.warning(
                "No se pudo configurar el tracking URI de MLflow; trazabilidad desactivada (%s)",
                type(exc).__name__,
            )
            return False

        try:
            mlflow.set_experiment(resolved_experiment)
        except Exception as exc:
            # Servidor caído/no accesible: no aborta la app; el autolog sigue activo.
            _log.warning(
                "No se pudo crear/seleccionar el experimento '%s'; se intentará "
                "exportar igualmente (%s)",
                resolved_experiment,
                type(exc).__name__,
            )

        try:
            from mlflow import langchain as mlflow_langchain

            mlflow_langchain.autolog(log_traces=True, silent=True)
        except Exception as exc:
            _log.warning(
                "No se pudo activar mlflow.langchain.autolog (%s)", type(exc).__name__
            )
            return False

        _autolog_configured = True
        return True


def record_trace_attributes(attributes: dict[str, object]) -> None:
    """Adjunta atributos serializables y saneados al span activo (si existe).

    No-op si la trazabilidad está apagada o no hay span activo. Descarta claves
    sensibles (`raw_text`, `api_key`, `token`, ...) y valores no serializables.
    Cualquier excepción se captura en silencio: nunca rompe el flujo de negocio.
    """
    if not attributes or not is_mlflow_tracing_enabled():
        return
    try:
        import mlflow

        span = mlflow.get_current_active_span()
        if span is None:
            return
        sanitized = _sanitize_attributes(attributes)
        if sanitized:
            span.set_attributes(sanitized)
    except Exception:
        return


def _bound_mlflow_http_retries() -> None:
    os.environ.setdefault(HTTP_MAX_RETRIES_ENV, DEFAULT_HTTP_MAX_RETRIES)
    os.environ.setdefault(HTTP_TIMEOUT_ENV, DEFAULT_HTTP_TIMEOUT)
    os.environ.setdefault(HTTP_BACKOFF_FACTOR_ENV, DEFAULT_HTTP_BACKOFF_FACTOR)


def _sanitize_attributes(attributes: dict[str, object]) -> dict[str, Any]:
    sanitized: dict[str, Any] = {}
    for key, value in attributes.items():
        if not isinstance(key, str) or not key.strip() or _is_sensitive_key(key):
            continue
        clean = _sanitize_value(value)
        if clean is _DROPPED:
            continue
        sanitized[key] = clean
    return sanitized


def _sanitize_value(value: object) -> object:
    if isinstance(value, dict):
        nested: dict[str, Any] = {}
        for key, nested_value in value.items():
            if not isinstance(key, str):
                continue
            if _is_sensitive_key(key):
                nested[key] = "[REDACTED]"
                continue
            clean = _sanitize_value(nested_value)
            if clean is _DROPPED:
                continue
            nested[key] = clean
        return nested
    if isinstance(value, (list, tuple)):
        items: list[Any] = []
        for item in value:
            clean = _sanitize_value(item)
            if clean is _DROPPED:
                continue
            items.append(clean)
        return items
    if value is None or isinstance(value, _SCALAR_TYPES):
        return value
    if _is_json_serializable(value):
        return value
    return _DROPPED


def _is_sensitive_key(key: str) -> bool:
    folded = key.strip().casefold()
    return any(part in folded for part in _SENSITIVE_KEY_PARTS)


def _is_json_serializable(value: object) -> bool:
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return False
    return True
