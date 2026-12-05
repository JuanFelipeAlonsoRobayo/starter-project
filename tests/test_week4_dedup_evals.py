"""Pruebas offline del arnés de evaluación de deduplicación (Semana 4).

Cubren seis bloques: corpus canónico, guardas del DSN de evaluación, dataset
dorado, scorers deterministas, construcción del juez y renderizado Markdown.

**100 % offline**: no se llama a Gemini, Docker, PostgreSQL ni al servidor
MLflow. El repositorio y el store semántico se sustituyen por dobles en
memoria, y `make_judge` se monkeypatchea para verificar la URI construida sin
abrir conexiones.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from evals import inspect_eval
from evals.scorers import dedup_scorers
from evals.scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.seed_corpus import (
    CANONICAL_INCIDENT_IDS,
    EXCLUDED_INCIDENT_IDS,
    EvalConfigurationError,
    load_sample_records,
    resolve_eval_database_url,
    seed_eval_corpus,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = PROJECT_ROOT / "evals" / "datasets" / "dedup_golden.json"
SAMPLE_PATH = PROJECT_ROOT / "data" / "sample_incidents.json"

EVAL_DSN = "postgresql://incidentops:incidentops@db-eval:5433/incidentops_eval"
OPERATIONAL_DSN = "postgresql://incidentops:incidentops@db:5432/incidentops"


class _InMemoryRepository:
    """Doble en memoria de `IncidentRepositoryPort` con upsert por ID."""

    def __init__(self) -> None:
        self.saved: dict[str, tuple[object, str | None]] = {}

    def save_incident(self, incident, duplicate_group_key=None) -> None:
        self.saved[incident.incident_id] = (incident, duplicate_group_key)


class _InMemorySemanticStore:
    """Doble en memoria de `IncidentSemanticSearchPort` con upsert por ID."""

    def __init__(self) -> None:
        self.indexed: dict[str, dict[str, Any]] = {}

    def index_incident(
        self,
        *,
        incident_id,
        title,
        raw_text,
        component,
        status,
    ) -> None:
        self.indexed[incident_id] = {
            "title": title,
            "raw_text": raw_text,
            "component": component,
            "status": status,
        }


def _golden_cases() -> list[dict[str, Any]]:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


# =============================================================================
# Bloque 1 — Corpus canónico de 8 incidentes y siembra con dobles en memoria
# =============================================================================
def test_load_sample_records_carga_ocho_incidentes_y_excluye_consultas() -> None:
    """Solo los 8 incidentes canónicos, sin INC-1006 ni INC-1008."""
    sample_ids = {item["id"] for item in json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))}
    assert set(EXCLUDED_INCIDENT_IDS) <= sample_ids

    records = load_sample_records()
    incident_ids = [record.incident.incident_id for record in records]

    assert len(records) == 8
    assert incident_ids == list(CANONICAL_INCIDENT_IDS)
    assert set(incident_ids).isdisjoint(EXCLUDED_INCIDENT_IDS)
    for record in records:
        assert record.raw_text.strip()
        assert record.incident.title
        assert record.incident.status == "OPEN"
        assert record.incident.duplicate_group_key


def test_seed_eval_corpus_usa_dobles_en_memoria_y_es_idempotente() -> None:
    """Persiste los 8 registros e indexa el mismo corpus dos veces sin duplicar."""
    repository = _InMemoryRepository()
    semantic_store = _InMemorySemanticStore()

    first = seed_eval_corpus(repository, semantic_store)
    second = seed_eval_corpus(repository, semantic_store)

    assert first == second == list(CANONICAL_INCIDENT_IDS)
    assert len(first) == 8
    assert set(repository.saved) == set(CANONICAL_INCIDENT_IDS)
    assert len(repository.saved) == 8
    assert set(semantic_store.indexed) == set(CANONICAL_INCIDENT_IDS)
    assert len(semantic_store.indexed) == 8

    for incident_id, (incident, group_key) in repository.saved.items():
        assert incident.incident_id == incident_id
        assert group_key == incident.duplicate_group_key
        indexed = semantic_store.indexed[incident_id]
        assert indexed["title"] == incident.title
        assert indexed["raw_text"].strip()
        assert indexed["component"] == incident.component
        assert indexed["status"] == incident.status


# =============================================================================
# Bloque 2 — Guardas del DSN de evaluación (`db-eval`, nunca la base operativa)
# =============================================================================
def test_resolve_eval_database_url_acepta_db_eval(monkeypatch: pytest.MonkeyPatch) -> None:
    """Acepta el DSN aislado de `db-eval` en el puerto 5433."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("EVAL_DATABASE_URL", EVAL_DSN)

    assert resolve_eval_database_url() == EVAL_DSN


@pytest.mark.parametrize("dsn", ["", "   "])
def test_resolve_eval_database_url_rechaza_vacia(
    monkeypatch: pytest.MonkeyPatch,
    dsn: str,
) -> None:
    """Una `EVAL_DATABASE_URL` vacía o en blanco es un error de configuración."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("EVAL_DATABASE_URL", dsn)

    with pytest.raises(ValueError):
        resolve_eval_database_url()


def test_resolve_eval_database_url_rechaza_base_operativa(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La base operativa `incidentops` no puede usarse como base de evaluación."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("EVAL_DATABASE_URL", OPERATIONAL_DSN)

    with pytest.raises(ValueError):
        resolve_eval_database_url()
    with pytest.raises(EvalConfigurationError, match="_eval"):
        resolve_eval_database_url()


# =============================================================================
# Bloque 3 — Dataset dorado: 8 casos válidos y 2 por categoría
# =============================================================================
def test_golden_dataset_tiene_ocho_casos_validos_y_balanceados() -> None:
    """Valida estructura, IDs únicos y balance 2/2/2/2 por categoría."""
    cases = _golden_cases()

    assert len(cases) == 8
    assert [case["case_id"] for case in cases] == [
        "DEDUP-01",
        "DEDUP-02",
        "DEDUP-03",
        "DEDUP-04",
        "DEDUP-05",
        "DEDUP-06",
        "DEDUP-07",
        "DEDUP-08",
    ]

    for case in cases:
        assert set(case) == {"case_id", "category", "inputs", "expectations"}
        assert set(case["inputs"]) == {
            "incident_id",
            "title",
            "raw_text",
            "duplicate_group_key",
        }
        assert set(case["expectations"]) == {
            "is_duplicate",
            "duplicate_of",
            "expected_agent_strategy",
            "notes",
        }

        inputs = case["inputs"]
        expectations = case["expectations"]
        assert inputs["incident_id"].startswith("INC-")
        assert inputs["title"].strip()
        assert inputs["raw_text"].strip()
        assert inputs["duplicate_group_key"].strip()
        assert isinstance(expectations["is_duplicate"], bool)
        assert isinstance(expectations["duplicate_of"], list)
        assert all(isinstance(item, str) for item in expectations["duplicate_of"])
        assert expectations["expected_agent_strategy"] in {
            dedup_scorers.STRATEGY_LANGGRAPH_SEMANTIC_AGENT,
            dedup_scorers.STRATEGY_SEMANTIC_SHORT_CIRCUIT,
        }
        assert expectations["notes"].strip()
        if expectations["is_duplicate"]:
            assert expectations["duplicate_of"]
        else:
            assert expectations["duplicate_of"] == []

    assert Counter(case["category"] for case in cases) == Counter(
        {
            "lexical_duplicate": 2,
            "paraphrased_duplicate": 2,
            "false_positive_trap": 2,
            "unique_incident": 2,
        }
    )
    assert len({case["case_id"] for case in cases}) == 8
    assert len({case["inputs"]["incident_id"] for case in cases}) == 8


# =============================================================================
# Bloque 4 — Scorers deterministas con veredictos "yes" y "no"
# =============================================================================
def test_duplicate_decision_exact_positivo_y_negativo() -> None:
    """Coincide en decisión e IDs => yes; cualquier divergencia => no."""
    positive = duplicate_decision_exact(
        outputs={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
        expectations={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
    )
    negative_by_ids = duplicate_decision_exact(
        outputs={"is_duplicate": True, "duplicate_of": ["INC-1002"]},
        expectations={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
    )
    negative_by_decision = duplicate_decision_exact(
        outputs={"is_duplicate": False, "duplicate_of": []},
        expectations={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
    )

    assert positive.name == "duplicate_decision_exact"
    assert positive.value == "yes"
    assert positive.rationale.startswith("Coincide")
    assert negative_by_ids.value == "no"
    assert negative_by_ids.rationale.startswith("No coincide")
    assert negative_by_decision.value == "no"
    assert negative_by_decision.rationale.startswith("No coincide")


def test_short_circuit_strategy_positivo_y_negativo() -> None:
    """Estrategia esperada => yes; fallback o estrategia distinta => no."""
    short_circuit = short_circuit_strategy(
        outputs={"strategy": "semantic_short_circuit"},
        expectations={"expected_agent_strategy": "semantic_short_circuit"},
    )
    agent = short_circuit_strategy(
        outputs={"strategy": "langgraph_semantic_agent"},
        expectations={"expected_agent_strategy": "langgraph_semantic_agent"},
    )
    fallback = short_circuit_strategy(
        outputs={"strategy": "heuristic_fallback"},
        expectations={"expected_agent_strategy": "langgraph_semantic_agent"},
    )
    wrong_strategy = short_circuit_strategy(
        outputs={"strategy": "semantic_short_circuit"},
        expectations={"expected_agent_strategy": "langgraph_semantic_agent"},
    )

    assert short_circuit.name == "short_circuit_strategy"
    assert short_circuit.value == "yes"
    assert agent.value == "yes"
    assert fallback.value == "no"
    assert "heuristic_fallback" in (fallback.rationale or "")
    assert wrong_strategy.value == "no"
    assert wrong_strategy.rationale.startswith("No coincide")


# =============================================================================
# Bloque 5 — Construcción del juez Gemini sin llamadas de red
# =============================================================================
def test_build_dedup_rationale_judge_construye_uri_sin_red(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El juez se construye como `gemini:/<modelo>` y no ejecuta el modelo."""
    captured: dict[str, Any] = {}
    sentinel = object()

    def fake_make_judge(**kwargs: Any) -> object:
        captured.update(kwargs)
        return sentinel

    monkeypatch.setattr(dedup_scorers, "make_judge", fake_make_judge)

    judge = build_dedup_rationale_judge(judge_model="gemini-2.5-flash")

    assert judge is sentinel
    assert captured["name"] == dedup_scorers.JUDGE_NAME
    assert captured["model"] == "gemini:/gemini-2.5-flash"
    assert captured["generate_rationale_first"] is True
    assert {key for key in captured if key in {"name", "model"}} == {"name", "model"}


# =============================================================================
# Bloque 6 — Renderizado Markdown comparativo y detalle con Feedback
# =============================================================================
def _sample_runs() -> list[dict[str, Any]]:
    return [
        {
            "run_id": "run-heuristic",
            "run_name": "dedup_heuristic_baseline",
            "start_time": "2026-12-05 14:51:09 UTC",
            "metrics": {
                "duplicate_decision_exact/mean": 0.875,
                "short_circuit_strategy/mean": 0.0,
                "duplicate_decision_exact/count": 8,
            },
            "params": {"detector": "heuristic"},
        },
        {
            "run_id": "run-agent",
            "run_name": "dedup_langgraph_agent",
            "start_time": "2026-12-05 14:51:13 UTC",
            "metrics": {
                "duplicate_decision_exact/mean": 1.0,
                "short_circuit_strategy/mean": 0.75,
                "dedup_rationale_groundedness/mean": 1.0,
            },
            "params": {"detector": "agent"},
        },
    ]


def _sample_cases() -> dict[str, list[dict[str, Any]]]:
    return {
        "dedup_heuristic_baseline": [
            {
                "incident_id": "INC-4103",
                "trace_id": "trace-h-2",
                "outputs": {
                    "is_duplicate": False,
                    "duplicate_of": [],
                    "strategy": "heuristic",
                    "rationale": "Sin candidatos con la misma clave.",
                },
                "rationale": "Sin candidatos con la misma clave.",
                "expectations": {
                    "is_duplicate": False,
                    "duplicate_of": [],
                    "notes": "Incidente único.",
                },
                "feedbacks": [
                    {
                        "name": "duplicate_decision_exact",
                        "value": "yes",
                        "rationale": "Coincide: decisión y conjunto vacío.",
                    },
                    {
                        "name": "short_circuit_strategy",
                        "value": "no",
                        "rationale": "No coincide: se esperaba el agente semántico.",
                    },
                ],
            },
            {
                "incident_id": "INC-1006",
                "trace_id": "trace-h-1",
                "outputs": {
                    "is_duplicate": True,
                    "duplicate_of": ["INC-1001"],
                    "strategy": "heuristic",
                    "rationale": "Misma clave de duplicación.",
                },
                "rationale": "Misma clave de duplicación.",
                "expectations": {
                    "is_duplicate": True,
                    "duplicate_of": ["INC-1001"],
                    "expected_agent_strategy": "langgraph_semantic_agent",
                },
                "feedbacks": [
                    {
                        "name": "duplicate_decision_exact",
                        "value": "yes",
                        "rationale": "Coincide: is_duplicate=True y duplicate_of=[INC-1001].",
                    },
                ],
            },
        ],
        "dedup_langgraph_agent": [
            {
                "incident_id": "INC-1006",
                "trace_id": "trace-a-1",
                "outputs": {
                    "is_duplicate": True,
                    "duplicate_of": ["INC-1001"],
                    "strategy": "langgraph_semantic_agent",
                    "rationale": "Misma pasarela con error 502.",
                },
                "rationale": "Misma pasarela con error 502.",
                "expectations": {
                    "is_duplicate": True,
                    "duplicate_of": ["INC-1001"],
                    "expected_agent_strategy": "langgraph_semantic_agent",
                },
                "feedbacks": [
                    {
                        "name": "dedup_rationale_groundedness",
                        "value": "yes",
                        "rationale": "Bien fundamentado en los síntomas del incidente.",
                    },
                ],
            }
        ],
    }


def test_render_experiment_markdown_formatea_tabla_y_detalle_por_caso() -> None:
    """Tabla `*/mean` comparativa más detalle ordenado con Feedback visible."""
    report = inspect_eval.render_experiment_markdown(
        "incidentops-dedup-evals",
        _sample_runs(),
        _sample_cases(),
    )

    assert report.startswith("# Inspección de evaluación: `incidentops-dedup-evals`")
    assert "## Comparativa de métricas `*/mean`" in report
    assert (
        "| Métrica | dedup_heuristic_baseline | dedup_langgraph_agent |"
        in report
    )
    assert "| `duplicate_decision_exact/mean` | 0.875 | 1.000 |" in report
    assert "| `short_circuit_strategy/mean` | 0.000 | 0.750 |" in report
    assert "| `dedup_rationale_groundedness/mean` | — | 1.000 |" in report
    assert "duplicate_decision_exact/count" not in report

    assert report.index("### INC-1006") < report.index("### INC-4103")
    assert "#### dedup_heuristic_baseline" in report
    assert "#### dedup_langgraph_agent" in report
    assert "**Salida estructurada**" in report
    assert '"incident_id"' not in report
    assert "**Rationale del sistema**" in report
    assert "**Expectations**" in report
    assert "**Feedback**" in report
    assert "| `duplicate_decision_exact` | yes |" in report
    assert "| `short_circuit_strategy` | no |" in report
    assert "| `dedup_rationale_groundedness` | yes |" in report
    assert "Bien fundamentado en los síntomas del incidente." in report
    assert "Incidente único." in report
    assert report.endswith("\n")


def test_render_experiment_markdown_sin_corridas() -> None:
    """Sin corridas el reporte es válido y no inventa tablas ni casos."""
    report = inspect_eval.render_experiment_markdown("experimento-vacío", [], {})

    assert "_No hay corridas para mostrar._" in report
    assert "## Detalle por caso" not in report
    assert report.endswith("\n")
