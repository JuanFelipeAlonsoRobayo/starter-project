"""Pruebas offline del arnés de evaluación de triaje (Semana 4, Hito 007).

Cubren los cinco escenarios BDD de `specs/008-triage-agent-evals/spec.md` más
las guardas del cargador y del runner.

**100 % offline**: no se llama a Gemini, Docker, PostgreSQL ni al servidor
MLflow. `mlflow`, `prepare_eval_environment()`, los clasificadores y
`make_judge` se sustituyen por dobles; el dataset se valida desde el archivo
real del repositorio.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

import pytest

from evals import run_triage_eval
from evals.scorers import triage_scorers
from evals.scorers.triage_scorers import (
    DEFAULT_JUDGE_MODEL,
    DOMAIN_CONTRACT_AND_STRATEGY_NAME,
    GEMINI_JUDGE_MODEL_ENV,
    JUDGE_NAME,
    SEVERITY_EXACT_MATCH_NAME,
    TEAM_EXACT_MATCH_NAME,
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from evals.seed_corpus import EvalConfigurationError
from src.domain.models import TriageResult

PROJECT_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = PROJECT_ROOT / "evals" / "datasets" / "triage_golden.json"

EVAL_DSN = "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval"
OPERATIONAL_DSN = "postgresql://incidentops:incidentops@localhost:5432/incidentops"
PLACEHOLDER_KEY = "tu_api_key_de_google_ai_studio"
TRACKING_URI = "http://localhost:5000"

EXPECTED_RUN_NAMES = ["triage_rules_baseline", "triage_langgraph_agent"]
EXPECTED_CASE_IDS = [f"TRIAGE-{index:02d}" for index in range(1, 11)]
VALID_SEVERITIES = {"P0", "P1", "P2", "P3"}
VALID_TEAMS = {"Backend-Core", "Platform-SRE", "Data-DBA", "Security-IAM"}


# =============================================================================
# Infraestructura offline compartida (dobles de MLflow, entorno y clasificadores)
# =============================================================================
class _FakeClassifier:
    """Clasificador determinista mínimo que respeta `classify(incident_id, raw_text)`."""

    def __init__(self, strategy: str) -> None:
        self.strategy = strategy

    def classify(self, *, incident_id: str, raw_text: str) -> TriageResult:
        return TriageResult(
            incident_id=incident_id,
            severity="P0",
            component="payments-gateway",
            recommended_team="Backend-Core",
            duplicate_group_key="payments-gateway:http-502-outage",
            rationale="Caída total del cobro con tarjeta con impacto directo en ingresos.",
            strategy=self.strategy,
            similar_incident_ids=(),
        )


def src_fingerprint() -> str:
    """Huella de contenido de `src/` para demostrar que la evaluación no lo escribe."""
    digest = hashlib.sha256()
    for path in sorted((PROJECT_ROOT / "src").rglob("*.py")):
        digest.update(path.relative_to(PROJECT_ROOT).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _install_doubles(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Sustituye MLflow, el entorno aislado y los clasificadores por dobles."""
    records: dict[str, Any] = {
        "tracking_uri": None,
        "experiment": None,
        "runs": [],
        "params": [],
        "evaluations": [],
        "prepare_calls": 0,
        "litellm_calls": 0,
        "judge_calls": 0,
        "classifiers": [],
        "stores": [],
        "closed": 0,
        "judge": object(),
    }

    class _FakeRun:
        def __enter__(self) -> _FakeRun:
            return self

        def __exit__(self, exc_type, exc, traceback) -> bool:
            return False

    class _FakeGenai:
        def evaluate(self, *, data, scorers, predict_fn):
            records["evaluations"].append(
                {"data": data, "scorers": list(scorers), "predict_fn": predict_fn}
            )
            position = len(records["evaluations"])
            return SimpleNamespace(
                metrics={
                    "severity_exact_match/mean": 1.0,
                    "team_exact_match/mean": 1.0,
                    "domain_contract_and_strategy/mean": 0.0 if position == 1 else 1.0,
                }
            )

    class _FakeMlflow:
        def __init__(self) -> None:
            self.genai = _FakeGenai()

        def set_tracking_uri(self, uri: str) -> None:
            records["tracking_uri"] = uri

        def set_experiment(self, name: str) -> None:
            records["experiment"] = name

        def start_run(self, run_name: str) -> _FakeRun:
            records["runs"].append(run_name)
            return _FakeRun()

        def log_params(self, params: dict[str, Any]) -> None:
            records["params"].append(dict(params))

    class _FakeStore:
        def __init__(self, dsn: str) -> None:
            self.dsn = dsn
            self.closed = False
            records["stores"].append(self)

        def close(self) -> None:
            self.closed = True
            records["closed"] += 1

    def fake_prepare() -> list[str]:
        records["prepare_calls"] += 1
        return ["INC-1001"]

    def fake_litellm() -> None:
        records["litellm_calls"] += 1

    def fake_judge_factory(judge_model: str | None = None) -> object:
        records["judge_calls"] += 1
        return records["judge"]

    def fake_rules_factory(strategy: str = "heuristic") -> _FakeClassifier:
        records["classifiers"].append({"type": "rules", "strategy": strategy})
        return _FakeClassifier(strategy)

    def fake_agent_factory(*, semantic_store=None, fallback=None) -> _FakeClassifier:
        records["classifiers"].append(
            {"type": "agent", "store": semantic_store, "fallback": fallback}
        )
        return _FakeClassifier("langgraph_agent")

    monkeypatch.setattr(run_triage_eval, "mlflow", _FakeMlflow())
    monkeypatch.setattr(run_triage_eval, "prepare_eval_environment", fake_prepare)
    monkeypatch.setattr(run_triage_eval, "_require_litellm", fake_litellm)
    monkeypatch.setattr(
        run_triage_eval, "build_triage_rationale_judge", fake_judge_factory
    )
    monkeypatch.setattr(
        run_triage_eval, "RuleBasedTriageClassifier", fake_rules_factory
    )
    monkeypatch.setattr(run_triage_eval, "LangGraphTriageAgent", fake_agent_factory)
    monkeypatch.setattr(
        run_triage_eval, "PgVectorIncidentSemanticStore", _FakeStore
    )

    monkeypatch.setenv("EVAL_DATABASE_URL", EVAL_DSN)
    monkeypatch.setenv("DATABASE_URL", OPERATIONAL_DSN)
    monkeypatch.setenv("GEMINI_API_KEY", "clave-de-prueba")
    monkeypatch.setenv("MLFLOW_TRACKING_URI", TRACKING_URI)
    monkeypatch.delenv(GEMINI_JUDGE_MODEL_ENV, raising=False)
    return records


def _scorer_names(scorers: list[Any]) -> list[str | None]:
    return [getattr(scorer, "name", None) for scorer in scorers]


def _golden_cases() -> list[dict[str, Any]]:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


# =============================================================================
# BDD 1 — Dataset dorado completo y con cobertura de dominio
# =============================================================================
def test_bdd_dataset_dorado_completo() -> None:
    """10 casos TRIAGE-01..TRIAGE-10, claves exactas, literales y cobertura total."""
    cases = _golden_cases()
    dataset = run_triage_eval.load_triage_dataset()

    assert len(cases) == 10
    assert [case["case_id"] for case in cases] == EXPECTED_CASE_IDS
    assert len({case["case_id"] for case in cases}) == 10
    assert len(dataset) == 10

    for case, row in zip(cases, dataset):
        assert set(case) == {"case_id", "inputs", "expectations"}
        assert set(case["inputs"]) == {"incident_id", "raw_text"}
        assert set(case["expectations"]) == {
            "severity",
            "recommended_team",
            "expected_agent_strategy",
            "notes",
        }
        assert set(row) == {"inputs", "expectations"}
        assert set(row["inputs"]) == {"incident_id", "raw_text"}
        assert set(row["expectations"]) == set(case["expectations"])
        assert "notes" not in row["inputs"]
        assert "case_id" not in row["inputs"]

        inputs = case["inputs"]
        expectations = case["expectations"]
        assert inputs["incident_id"].startswith("INC-")
        assert inputs["raw_text"].strip()
        assert isinstance(expectations["notes"], str) and expectations["notes"].strip()
        assert expectations["expected_agent_strategy"] == "langgraph_agent"

    severities = {case["expectations"]["severity"] for case in cases}
    teams = {case["expectations"]["recommended_team"] for case in cases}
    assert severities == VALID_SEVERITIES
    assert teams == VALID_TEAMS


@pytest.mark.parametrize(
    "build_payload",
    [
        lambda: {"cases": _golden_cases()},
        lambda: _golden_cases()[:9],
        lambda: _golden_cases()
        + [dict(copy.deepcopy(_golden_cases()[-1]), case_id="TRIAGE-11")],
        lambda: _with_case_extra_key(),
        lambda: _with_case_missing_key(),
        lambda: _with_duplicate_case_id(),
        lambda: _with_invalid_severity(),
        lambda: _with_invalid_team(),
        lambda: _with_incomplete_coverage(),
        lambda: _with_empty_raw_text(),
        lambda: _with_extra_input_key(),
        lambda: _with_expected_heuristic_strategy(),
    ],
    ids=[
        "no-es-lista",
        "nueve-casos",
        "once-casos",
        "clave-extra-caso",
        "clave-faltante-caso",
        "case-id-duplicado",
        "severidad-invalida",
        "equipo-invalido",
        "cobertura-incompleta",
        "raw-text-vacio",
        "clave-extra-inputs",
        "estrategia-esperada-heuristic",
    ],
)
def test_loader_rechaza_datasets_invalidos(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    build_payload,
) -> None:
    """Cualquier violación estructural falla antes de abrir MLflow o `db-eval`."""
    records = _install_doubles(monkeypatch)
    path = tmp_path / "triage_golden.json"
    path.write_text(json.dumps(build_payload(), ensure_ascii=False), encoding="utf-8")

    with pytest.raises(EvalConfigurationError):
        run_triage_eval.load_triage_dataset(path)

    assert records["prepare_calls"] == 0
    assert records["runs"] == []
    assert records["evaluations"] == []


# =============================================================================
# BDD 2 — Veredicto exacto de severidad y equipo
# =============================================================================
@pytest.mark.parametrize(
    ("outputs", "expected_values", "veredicto_severidad", "veredicto_equipo"),
    [
        (
            {"severity": "P0", "recommended_team": "Backend-Core"},
            {"severity": "P0", "recommended_team": "Backend-Core"},
            "yes",
            "yes",
        ),
        (
            {"severity": "P1", "recommended_team": "Backend-Core"},
            {"severity": "P0", "recommended_team": "Backend-Core"},
            "no",
            "yes",
        ),
        (
            {"severity": "P0", "recommended_team": "Data-DBA"},
            {"severity": "P0", "recommended_team": "Backend-Core"},
            "yes",
            "no",
        ),
        (
            {"severity": None, "recommended_team": None},
            {"severity": "P0", "recommended_team": "Backend-Core"},
            "no",
            "no",
        ),
        (
            {"severity": "P0"},
            {"severity": "P0", "recommended_team": "Backend-Core"},
            "yes",
            "no",
        ),
        (
            {"severity": 0, "recommended_team": 42},
            {"severity": "P0", "recommended_team": "Backend-Core"},
            "no",
            "no",
        ),
        (
            {"severity": "P9", "recommended_team": "Platform-QA"},
            {"severity": "P0", "recommended_team": "Backend-Core"},
            "no",
            "no",
        ),
    ],
    ids=[
        "coincide-todo",
        "severidad-distinta",
        "equipo-distinto",
        "salida-nula",
        "clave-ausente",
        "tipos-inesperados",
        "literales-invalidos",
    ],
)
def test_bdd_veredicto_exacto_severidad_y_equipo(
    outputs: dict[str, Any],
    expected_values: dict[str, Any],
    veredicto_severidad: str,
    veredicto_equipo: str,
) -> None:
    """`yes` solo con igualdad exacta dentro del dominio; nunca lanza excepciones."""
    severity_feedback = severity_exact_match(outputs=outputs, expectations=expected_values)
    team_feedback = team_exact_match(outputs=outputs, expectations=expected_values)

    assert severity_feedback.name == SEVERITY_EXACT_MATCH_NAME
    assert severity_feedback.value == veredicto_severidad
    assert isinstance(severity_feedback.rationale, str) and severity_feedback.rationale

    assert team_feedback.name == TEAM_EXACT_MATCH_NAME
    assert team_feedback.value == veredicto_equipo
    assert isinstance(team_feedback.rationale, str) and team_feedback.rationale


# =============================================================================
# BDD 3 — Contrato de dominio y estrategia del agente
# =============================================================================
@pytest.mark.parametrize(
    ("outputs", "veredicto", "motivo"),
    [
        (
            {"severity": "P0", "recommended_team": "Backend-Core", "strategy": "langgraph_agent"},
            "yes",
            "contrato",
        ),
        (
            {"severity": "P0", "recommended_team": "Backend-Core", "strategy": "heuristic"},
            "no",
            "baseline por reglas",
        ),
        (
            {
                "severity": "P0",
                "recommended_team": "Backend-Core",
                "strategy": "heuristic_fallback",
            },
            "no",
            "degradación al respaldo",
        ),
        (
            {"severity": "P5", "recommended_team": "Backend-Core", "strategy": "langgraph_agent"},
            "no",
            "severidad",
        ),
        (
            {"severity": "P0", "recommended_team": "Platform-QA", "strategy": "langgraph_agent"},
            "no",
            "equipo",
        ),
        (
            {"severity": "P0", "recommended_team": "Backend-Core", "strategy": "LangGraph_Agent"},
            "no",
            "estrategia",
        ),
        (
            {"severity": "P0", "recommended_team": "Backend-Core", "strategy": ""},
            "no",
            "estrategia",
        ),
    ],
    ids=[
        "contrato-agentico-completo",
        "baseline-por-reglas",
        "degradacion-al-respaldo",
        "severidad-fuera-del-dominio",
        "equipo-fuera-del-dominio",
        "estrategia-con-mayusculas",
        "estrategia-vacia",
    ],
)
def test_bdd_contrato_dominio_y_estrategia(
    outputs: dict[str, Any],
    veredicto: str,
    motivo: str,
) -> None:
    """El baseline y el fallback producen `no` aunque severidad y equipo coincidan."""
    expectations = {
        "severity": "P0",
        "recommended_team": "Backend-Core",
        "expected_agent_strategy": "langgraph_agent",
    }
    feedback = domain_contract_and_strategy(outputs=outputs, expectations=expectations)

    assert feedback.name == DOMAIN_CONTRACT_AND_STRATEGY_NAME
    assert feedback.value == veredicto
    assert motivo in (feedback.rationale or "").lower()


# =============================================================================
# BDD 4 — Construcción offline del juez de calidad de justificación
# =============================================================================
def test_bdd_construccion_offline_juez(monkeypatch: pytest.MonkeyPatch) -> None:
    """El juez se construye como `gemini:/<modelo>` sin invocar ningún modelo."""
    captured: dict[str, Any] = {}
    sentinel = SimpleNamespace()

    def fake_make_judge(**kwargs: Any) -> object:
        captured.clear()
        captured.update(kwargs)
        return sentinel

    monkeypatch.setattr(triage_scorers, "make_judge", fake_make_judge)

    monkeypatch.setenv(GEMINI_JUDGE_MODEL_ENV, "gemini-3.5-flash-lite")
    judge = build_triage_rationale_judge()

    assert judge is sentinel
    assert judge.aggregations == ["mean"]
    assert captured["name"] == JUDGE_NAME == "triage_rationale_quality"
    assert captured["model"] == "gemini:/gemini-3.5-flash-lite"
    assert captured["feedback_value_type"] == Literal["yes", "no"]
    assert captured["generate_rationale_first"] is True

    instructions = captured["instructions"]
    variables = set(
        re.findall(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", instructions)
    )
    assert variables == {"inputs", "outputs", "expectations"}
    lowered = instructions.lower()
    for needle in ("coherente", "síntomas", "inventar", "gravedad aparente"):
        assert needle in lowered

    # Precedencia: argumento explícito > GEMINI_JUDGE_MODEL > valor por defecto.
    build_triage_rationale_judge("gemini-2.5-pro")
    assert captured["model"] == "gemini:/gemini-2.5-pro"

    monkeypatch.setenv(GEMINI_JUDGE_MODEL_ENV, "gemini-2.5-flash")
    build_triage_rationale_judge()
    assert captured["model"] == "gemini:/gemini-2.5-flash"

    monkeypatch.setenv(GEMINI_JUDGE_MODEL_ENV, "   ")
    build_triage_rationale_judge()
    assert DEFAULT_JUDGE_MODEL == "gemini-3.5-flash-lite"
    assert captured["model"] == f"gemini:/{DEFAULT_JUDGE_MODEL}"


# =============================================================================
# BDD 5 — Dos corridas comparables sobre el entorno aislado
# =============================================================================
def test_bdd_dos_corridas_comparables(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Dos corridas nombradas, mismo experimento, `db-eval` y `src/` intactos."""
    records = _install_doubles(monkeypatch)

    before = src_fingerprint()
    metrics = run_triage_eval.run_triage_eval()
    after = src_fingerprint()
    output = capsys.readouterr().out

    assert before == after
    assert records["experiment"] == "incidentops-triage-evals"
    assert records["tracking_uri"] == TRACKING_URI
    assert records["prepare_calls"] == 1
    assert records["runs"] == EXPECTED_RUN_NAMES
    assert records["litellm_calls"] == 1
    assert records["judge_calls"] == 1

    assert len(records["params"]) == 2
    baseline_params, agent_params = records["params"]
    assert baseline_params["classifier"] == "baseline"
    assert agent_params["classifier"] == "agent"
    for params in records["params"]:
        assert params["dataset"] == "triage_golden.json"
        assert params["cases"] == 10
        assert params["corpus"] == "db-eval"
        assert params["judge_enabled"] is True
        assert params["judge_model"] == DEFAULT_JUDGE_MODEL

    assert len(records["evaluations"]) == 2
    for evaluation in records["evaluations"]:
        assert len(evaluation["data"]) == 10
        names = _scorer_names(evaluation["scorers"])
        assert SEVERITY_EXACT_MATCH_NAME in names
        assert TEAM_EXACT_MATCH_NAME in names
        assert DOMAIN_CONTRACT_AND_STRATEGY_NAME in names
        assert records["judge"] in evaluation["scorers"]

    baseline_eval, agent_eval = records["evaluations"]
    baseline_output = baseline_eval["predict_fn"](
        incident_id="INC-1001", raw_text="URGENTE: gateway de pagos con HTTP 502."
    )
    agent_output = agent_eval["predict_fn"](
        incident_id="INC-e1950a68", raw_text="Los clientes no pueden pagar en checkout."
    )

    assert baseline_output["strategy"] == "heuristic"
    assert agent_output["strategy"] == "langgraph_agent"
    assert set(baseline_output) >= {
        "incident_id",
        "severity",
        "component",
        "recommended_team",
        "duplicate_group_key",
        "rationale",
        "strategy",
        "similar_incident_ids",
    }
    assert baseline_output["similar_incident_ids"] == []

    kinds = [entry["type"] for entry in records["classifiers"]]
    assert kinds == ["rules", "rules", "agent"]
    assert records["classifiers"][0]["strategy"] == "heuristic"
    assert records["classifiers"][1]["strategy"] == "heuristic_fallback"
    agent_entry = records["classifiers"][2]
    assert agent_entry["store"] is records["stores"][0]
    assert agent_entry["store"].dsn == EVAL_DSN
    assert agent_entry["fallback"].strategy == "heuristic_fallback"
    assert all(store.closed for store in records["stores"])

    assert metrics[EXPECTED_RUN_NAMES[0]]["domain_contract_and_strategy/mean"] == 0.0
    assert metrics[EXPECTED_RUN_NAMES[1]]["domain_contract_and_strategy/mean"] == 1.0
    assert "Resumen comparativo de triaje" in output
    assert EXPECTED_RUN_NAMES[0] in output
    assert EXPECTED_RUN_NAMES[1] in output


# =============================================================================
# Guardas del runner: `--skip-judge`, `GEMINI_API_KEY` y DSN de evaluación
# =============================================================================
def test_skip_judge_no_construye_juez_ni_exige_litellm(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """El preflight conserva las dos corridas y las tres métricas deterministas."""
    records = _install_doubles(monkeypatch)

    run_triage_eval.run_triage_eval(skip_judge=True)
    output = capsys.readouterr().out

    assert records["judge_calls"] == 0
    assert records["litellm_calls"] == 0
    assert records["runs"] == EXPECTED_RUN_NAMES
    assert len(records["evaluations"]) == 2
    for evaluation in records["evaluations"]:
        names = _scorer_names(evaluation["scorers"])
        assert names == [
            SEVERITY_EXACT_MATCH_NAME,
            TEAM_EXACT_MATCH_NAME,
            DOMAIN_CONTRACT_AND_STRATEGY_NAME,
        ]
        assert records["judge"] not in evaluation["scorers"]
    for params in records["params"]:
        assert params["judge_enabled"] is False
        assert params["judge_model"] == "none"
    assert "Resumen comparativo de triaje" in output
    assert "no disponible" in output


@pytest.mark.parametrize("key", ["", "   ", PLACEHOLDER_KEY])
def test_gemini_api_key_invalida_falla_antes_de_medir(
    monkeypatch: pytest.MonkeyPatch,
    key: str,
) -> None:
    """Sin clave válida no se prepara `db-eval` ni se abre ninguna corrida."""
    records = _install_doubles(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", key)

    with pytest.raises(EvalConfigurationError):
        run_triage_eval.run_triage_eval()

    assert records["prepare_calls"] == 0
    assert records["runs"] == []
    assert records["evaluations"] == []


@pytest.mark.parametrize(
    "dsn",
    [
        "",
        "sqlite:///:memory:",
        OPERATIONAL_DSN,
        "postgresql://incidentops:incidentops@localhost:5433/incidentops",
    ],
    ids=["vacia", "sqlite", "base-operativa", "sin-sufijo-eval"],
)
def test_eval_database_url_insegura_se_rechaza_sin_tocar_db(
    monkeypatch: pytest.MonkeyPatch,
    dsn: str,
) -> None:
    """Una base que no sea `_eval` o que coincida con la operativa se rechaza."""
    records = _install_doubles(monkeypatch)
    monkeypatch.setenv("EVAL_DATABASE_URL", dsn)

    with pytest.raises(EvalConfigurationError):
        run_triage_eval.run_triage_eval()

    assert records["prepare_calls"] == 0
    assert records["runs"] == []
    assert records["stores"] == []


def test_main_devuelve_codigo_uno_ante_configuracion_invalida(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`main` traduce `EvalConfigurationError` a stderr y código 1."""
    _install_doubles(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", PLACEHOLDER_KEY)

    assert run_triage_eval.main(["--skip-judge"]) == 1
    assert "GEMINI_API_KEY" in capsys.readouterr().err


# =============================================================================
# Utilidades de construcción de datasets inválidos
# =============================================================================
def _with_case_extra_key() -> list[dict[str, Any]]:
    cases = _golden_cases()
    cases[0]["extra"] = True
    return cases


def _with_case_missing_key() -> list[dict[str, Any]]:
    cases = _golden_cases()
    del cases[0]["expectations"]
    return cases


def _with_duplicate_case_id() -> list[dict[str, Any]]:
    cases = _golden_cases()
    cases[1]["case_id"] = "TRIAGE-01"
    return cases


def _with_invalid_severity() -> list[dict[str, Any]]:
    cases = _golden_cases()
    cases[0]["expectations"]["severity"] = "P9"
    return cases


def _with_invalid_team() -> list[dict[str, Any]]:
    cases = _golden_cases()
    cases[0]["expectations"]["recommended_team"] = "Platform-QA"
    return cases


def _with_incomplete_coverage() -> list[dict[str, Any]]:
    cases = _golden_cases()
    for case in cases:
        case["expectations"]["severity"] = "P0"
    return cases


def _with_empty_raw_text() -> list[dict[str, Any]]:
    cases = _golden_cases()
    cases[0]["inputs"]["raw_text"] = "   "
    return cases


def _with_extra_input_key() -> list[dict[str, Any]]:
    cases = _golden_cases()
    cases[0]["inputs"]["title"] = "Título no admitido"
    return cases


def _with_expected_heuristic_strategy() -> list[dict[str, Any]]:
    cases = _golden_cases()
    cases[0]["expectations"]["expected_agent_strategy"] = "heuristic"
    return cases
