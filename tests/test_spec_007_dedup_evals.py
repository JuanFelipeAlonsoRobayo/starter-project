"""Pruebas de aceptación BDD H007 (specs/007-dedup-evals-mlflow/spec.md).

6 escenarios `Given / When / Then`, un solo `When`, 1:1 `test_bdd_*`,
**100 % offline**: sin servidor MLflow, sin `db-eval`, sin red y sin
credenciales reales. Las corridas reales contra MLflow quedan como verificación
manual documentada en la spec.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Literal

import pytest

from evals import run_dedup_eval as run_module
from evals import seed_corpus
from evals.scorers import dedup_scorers
from evals.scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.seed_corpus import (
    EvalConfigurationError,
    reset_eval_tables,
    resolve_eval_database_url,
    seed_eval_corpus,
)

SYNTHETIC_EVAL_DSN = "postgresql://eval:eval@localhost:5433/incidentops_eval"


class _InMemoryRepository:
    """Doble en memoria de `IncidentRepositoryPort` con upsert por ID."""

    def __init__(self) -> None:
        self.saved: dict[str, object] = {}

    def save_incident(self, incident, duplicate_group_key=None) -> None:
        self.saved[incident.incident_id] = incident


class _InMemorySemanticStore:
    """Doble en memoria de `IncidentSemanticSearchPort` con upsert por ID."""

    def __init__(self) -> None:
        self.indexed: dict[str, str] = {}

    def index_incident(self, incident_id, title, raw_text, component, status) -> None:
        self.indexed[incident_id] = raw_text


def _stub_orchestration(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """Sustituye MLflow, siembra y entorno para ejercer la orquestación offline."""
    calls: dict[str, object] = {
        "runs": [],
        "params": {},
        "scorers": {},
        "tracking": [],
        "experiments": [],
        "prepare": 0,
    }

    monkeypatch.setattr(run_module, "load_dotenv_if_needed", lambda: None)
    monkeypatch.setattr(run_module, "_require_gemini_api_key", lambda: None)
    monkeypatch.setattr(run_module, "resolve_eval_database_url", lambda: SYNTHETIC_EVAL_DSN)

    def fake_prepare() -> list[str]:
        calls["prepare"] = int(calls["prepare"]) + 1
        return list(seed_corpus.CANONICAL_INCIDENT_IDS)

    monkeypatch.setattr(run_module, "prepare_eval_environment", fake_prepare)
    monkeypatch.setattr(
        run_module.mlflow,
        "set_tracking_uri",
        lambda uri: calls["tracking"].append(uri),
    )
    monkeypatch.setattr(
        run_module.mlflow,
        "set_experiment",
        lambda name: calls["experiments"].append(name),
    )

    @contextmanager
    def fake_start_run(run_name=None):
        calls["runs"].append(run_name)
        yield

    monkeypatch.setattr(run_module.mlflow, "start_run", fake_start_run)
    monkeypatch.setattr(
        run_module.mlflow,
        "log_params",
        lambda params: calls["params"].__setitem__(calls["runs"][-1], dict(params)),
    )

    def fake_evaluate(*, data, scorers, predict_fn):
        calls["scorers"][calls["runs"][-1]] = list(scorers)
        assert len(data) == 8
        assert callable(predict_fn)
        return SimpleNamespace(
            metrics={
                "duplicate_decision_exact/mean": 0.875,
                "short_circuit_strategy/mean": 0.5,
            }
        )

    monkeypatch.setattr(run_module.mlflow.genai, "evaluate", fake_evaluate)
    return calls


def _scorer_names(scorers: list[object]) -> list[str]:
    return [getattr(scorer, "name", type(scorer).__name__) for scorer in scorers]


# =============================================================================
# Escenario 1 — Corpus aislado y reproducible en la base de evaluación
# =============================================================================
def test_bdd_corpus_aislado_y_reproducible(monkeypatch: pytest.MonkeyPatch) -> None:
    """Escenario 1 — Corpus aislado y reproducible (specs/007-dedup-evals-mlflow/spec.md)."""
    repository = _InMemoryRepository()
    semantic_store = _InMemorySemanticStore()

    first = seed_eval_corpus(repository, semantic_store)
    second = seed_eval_corpus(repository, semantic_store)

    assert len(first) == 8
    assert first == second
    assert set(repository.saved) == set(seed_corpus.CANONICAL_INCIDENT_IDS)
    assert len(semantic_store.indexed) == 8
    assert "INC-1006" not in repository.saved
    assert "INC-1008" not in repository.saved

    monkeypatch.setenv(
        "DATABASE_URL", "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval"
    )
    monkeypatch.setenv("EVAL_DATABASE_URL", "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval")
    with pytest.raises(EvalConfigurationError, match="no puede coincidir"):
        resolve_eval_database_url()
    with pytest.raises(EvalConfigurationError, match="_eval"):
        reset_eval_tables("postgresql://incidentops:incidentops@localhost:5433/incidentops")
    with pytest.raises(EvalConfigurationError, match="PostgreSQL"):
        reset_eval_tables("sqlite:///incidentops_eval.db")


# =============================================================================
# Escenario 2 — Veredicto exacto de duplicado
# =============================================================================
@pytest.mark.parametrize(
    ("actual_duplicate", "actual_ids", "expected_duplicate", "expected_ids", "verdict"),
    [
        (True, ["INC-1001"], True, ["INC-1001"], "yes"),
        (True, ["INC-1002"], True, ["INC-1001"], "no"),
        (False, [], True, ["INC-1001"], "no"),
    ],
)
def test_bdd_veredicto_exacto_de_duplicado(
    actual_duplicate: bool,
    actual_ids: list[str],
    expected_duplicate: bool,
    expected_ids: list[str],
    verdict: str,
) -> None:
    """Escenario 2 — Veredicto exacto de duplicado (specs/007-dedup-evals-mlflow/spec.md)."""
    feedback = duplicate_decision_exact(
        outputs={"is_duplicate": actual_duplicate, "duplicate_of": actual_ids},
        expectations={"is_duplicate": expected_duplicate, "duplicate_of": expected_ids},
    )

    assert feedback.value == verdict
    assert feedback.rationale
    if verdict == "yes":
        assert feedback.rationale.startswith("Coincide")
    else:
        assert feedback.rationale.startswith("No coincide")


# =============================================================================
# Escenario 3 — Estrategia esperada por tipo de caso
# =============================================================================
def test_bdd_estrategia_esperada_por_tipo_de_caso() -> None:
    """Escenario 3 — Estrategia esperada por tipo de caso (specs/007-dedup-evals-mlflow/spec.md)."""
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

    assert short_circuit.value == "yes"
    assert agent.value == "yes"
    assert fallback.value == "no"
    assert "heuristic_fallback" in (fallback.rationale or "")


# =============================================================================
# Escenario 4 — Dos corridas comparables en el mismo experimento
# =============================================================================
def test_bdd_dos_corridas_comparables(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Escenario 4 — Dos corridas comparables (specs/007-dedup-evals-mlflow/spec.md)."""
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    calls = _stub_orchestration(monkeypatch)

    metrics = run_module.run_dedup_eval(skip_judge=True)

    assert calls["prepare"] == 1
    assert calls["runs"] == ["dedup_heuristic_baseline", "dedup_langgraph_agent"]
    assert calls["tracking"] == [run_module.DEFAULT_TRACKING_URI]
    assert calls["experiments"] == [run_module.EXPERIMENT_NAME]
    assert calls["params"]["dedup_heuristic_baseline"]["detector"] == "heuristic"
    assert calls["params"]["dedup_langgraph_agent"]["detector"] == "agent"
    assert calls["params"]["dedup_heuristic_baseline"]["corpus"] == "db-eval"
    assert calls["params"]["dedup_heuristic_baseline"]["cases"] == 8
    assert set(metrics) == {"dedup_heuristic_baseline", "dedup_langgraph_agent"}

    summary = capsys.readouterr().out
    assert "dedup_heuristic_baseline" in summary
    assert "dedup_langgraph_agent" in summary
    assert "duplicate_decision_exact/mean" in summary


# =============================================================================
# Escenario 5 — Corrida rápida sin juez
# =============================================================================
def test_bdd_corrida_rapida_sin_juez(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Escenario 5 — Corrida rápida sin juez (specs/007-dedup-evals-mlflow/spec.md)."""
    calls = _stub_orchestration(monkeypatch)

    def fail_judge(*args, **kwargs):
        raise AssertionError("El juez no debe construirse con --skip-judge")

    def fail_litellm() -> None:
        raise AssertionError("LiteLLM no debe requerirse con --skip-judge")

    monkeypatch.setattr(run_module, "build_dedup_rationale_judge", fail_judge)
    monkeypatch.setattr(run_module, "_require_litellm", fail_litellm)

    run_module.run_dedup_eval(skip_judge=True)

    deterministic = {"duplicate_decision_exact", "short_circuit_strategy"}
    assert set(_scorer_names(calls["scorers"]["dedup_heuristic_baseline"])) == deterministic
    assert set(_scorer_names(calls["scorers"]["dedup_langgraph_agent"])) == deterministic


# =============================================================================
# Escenario 6 — Corrida con juez de fundamentación
# =============================================================================
def test_bdd_corrida_con_juez_de_fundamentacion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Escenario 6 — Corrida con juez de fundamentación (specs/007-dedup-evals-mlflow/spec.md)."""
    calls = _stub_orchestration(monkeypatch)
    monkeypatch.setattr(run_module, "_require_litellm", lambda: None)
    monkeypatch.setenv("GEMINI_JUDGE_MODEL", "gemini-test")
    sentinel_judge = SimpleNamespace(name=dedup_scorers.JUDGE_NAME)
    monkeypatch.setattr(
        run_module, "build_dedup_rationale_judge", lambda: sentinel_judge
    )

    run_module.run_dedup_eval(skip_judge=False)

    assert sentinel_judge in calls["scorers"]["dedup_langgraph_agent"]
    assert sentinel_judge not in calls["scorers"]["dedup_heuristic_baseline"]
    assert calls["params"]["dedup_langgraph_agent"]["judge_enabled"] is True
    assert calls["params"]["dedup_langgraph_agent"]["judge_model"] == "gemini-test"

    captured: dict[str, object] = {}

    def fake_make_judge(**kwargs):
        captured.update(kwargs)
        return sentinel_judge

    monkeypatch.setattr(dedup_scorers, "make_judge", fake_make_judge)
    build_dedup_rationale_judge()

    assert captured["name"] == "dedup_rationale_groundedness"
    assert captured["model"] == "gemini:/gemini-test"
    assert captured["generate_rationale_first"] is True
    assert captured["feedback_value_type"] == Literal["yes", "no"]

    template_variables = set(
        re.findall(r"\{\{\s*([a-zA-Z_]+)\s*\}\}", str(captured["instructions"]))
    )
    assert template_variables == {"inputs", "outputs", "expectations"}
