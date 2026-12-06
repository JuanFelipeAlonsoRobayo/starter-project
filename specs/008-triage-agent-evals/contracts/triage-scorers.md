# Contract — Scorers y juez `triage_scorers.py`

**Feature**: `specs/008-triage-agent-evals/spec.md` (FR-009–FR-017, FR-022)
**Artifact**: `evals/scorers/triage_scorers.py`
**Date**: 2026-12-06

Módulo nuevo importado de forma directa (`from evals.scorers.triage_scorers import ...`). No modifica `evals/scorers/__init__.py` ni `src/`.

## Superficie pública

```python
JUDGE_NAME: str = "triage_rationale_quality"
GEMINI_JUDGE_MODEL_ENV: str = "GEMINI_JUDGE_MODEL"
DEFAULT_JUDGE_MODEL: str = "gemini-3.5-flash-lite"
TRIAGE_RATIONALE_INSTRUCTIONS: str

SEVERITY_EXACT_MATCH_NAME = "severity_exact_match"
TEAM_EXACT_MATCH_NAME = "team_exact_match"
DOMAIN_CONTRACT_AND_STRATEGY_NAME = "domain_contract_and_strategy"

@scorer
def severity_exact_match(*, outputs=None, expectations=None) -> Feedback: ...

@scorer
def team_exact_match(*, outputs=None, expectations=None) -> Feedback: ...

@scorer
def domain_contract_and_strategy(*, outputs=None, expectations=None) -> Feedback: ...

def build_triage_rationale_judge(judge_model: str | None = None): ...
```

`mlflow` sólo se importa en este módulo (y en `evals/run_triage_eval.py`), nunca en capas hexagonales.

## Scorers deterministas

### `severity_exact_match`

- `yes` sólo si `outputs["severity"] == expectations["severity"]` **y** el valor observado es `P0`–`P3`.
- `no` con `rationale` que muestre observado y esperado en cualquier otro caso (ausente, nulo, tipo inesperado, literal inválido).
- No lanza excepción: accede con `_get(payload, key)` defensivo.

### `team_exact_match`

- `yes` sólo si `outputs["recommended_team"] == expectations["recommended_team"]` **y** el observado es uno de `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`.
- `no` con `rationale` observable en cualquier otro caso.

### `domain_contract_and_strategy`

Valida **conjuntamente**:

1. `outputs["severity"]` ∈ `P0`–`P3`.
2. `outputs["recommended_team"]` ∈ los cuatro equipos.
3. `outputs["strategy"] == expectations["expected_agent_strategy"]` (exacto, sin normalizar).

Veredictos:

| Situación | Valor | `rationale` |
|---|---|---|
| Los tres criterios se cumplen (`strategy == "langgraph_agent"`) | `yes` | contrato y estrategia válidos |
| `strategy == "heuristic"` | `no` | identifica baseline determinista |
| `strategy == "heuristic_fallback"` | `no` | identifica degradación automática |
| `severity` o `recommended_team` inválidos | `no` | identifica literal o equipo inválido |
| `strategy` ausente, desconocida, vacía o con mayúsculas/espacios | `no` | identifica estrategia incumplida |

No se normalizan mayúsculas, espacios, alias ni sinónimos (FR-032). El baseline obtiene `no` por diseño: la métrica mide cumplimiento del contrato agéntico, no la calidad de sus reglas.

### Forma del veredicto

Los tres devuelven `mlflow.entities.Feedback(name=<scorer>, value="yes"|"no", rationale=<str>)`. Nunca elevan excepciones ante `outputs`/`expectations` ausentes o malformados.

## Juez `triage_rationale_quality`

```python
def build_triage_rationale_judge(judge_model: str | None = None):
    model_name = (judge_model or os.environ.get(GEMINI_JUDGE_MODEL_ENV, "")).strip()
    if not model_name:
        model_name = DEFAULT_JUDGE_MODEL
    judge = make_judge(
        name=JUDGE_NAME,
        instructions=TRIAGE_RATIONALE_INSTRUCTIONS,
        model=f"gemini:/{model_name}",
        feedback_value_type=Literal["yes", "no"],
        generate_rationale_first=True,
    )
    # `Literal["yes", "no"]` es categórico para `make_judge` (sin agregación por
    # defecto): se fija la media para que la métrica del juez exista.
    judge.aggregations = ["mean"]
    return judge
```

- `judge_model` explícito tiene prioridad; si es `None`/vacío, se usa `GEMINI_JUDGE_MODEL`; si también está vacío, `gemini-3.5-flash-lite`.
- `judge.aggregations = ["mean"]` es obligatorio: con `feedback_value_type=Literal["yes", "no"]`, `make_judge` no agrega por defecto y `triage_rationale_quality/mean` no aparecería en MLflow (FR-022, FR-025, SC-006).
- Construcción 100 % offline: no resuelve el modelo ni abre red ni exige credenciales.
- `TRIAGE_RATIONALE_INSTRUCTIONS` usa **exclusivamente** `{{ inputs }}`, `{{ outputs }}` y `{{ expectations }}`, y evalúa:
  - coherencia entre decisión (`severity`, `recommended_team`) y `rationale`;
  - citación de síntomas reales del `raw_text`;
  - ausencia de causas, componentes o identificadores inventados;
  - distinción entre severidad justificada y gravedad aparente.
- Devuelve un objeto juez de MLflow GenAI; no se invoca en la construcción.

## Consumo por el runner

- Ambas corridas usan la lista determinista `[severity_exact_match, team_exact_match, domain_contract_and_strategy]`.
- Sin `--skip-judge`, esa misma lista se amplía con el objeto devuelto por `build_triage_rationale_judge()` en **ambas** corridas.
- Con `--skip-judge`, el juez no se construye y `triage_rationale_quality` se reporta como no disponible.

## Invariantes

- Sin dependencias nuevas: `mlflow`, `litellm` (sólo runtime del juez) y biblioteca estándar.
- Sin acceso a `src/` para reimplementar reglas: los scorers sólo comparan literales de la salida pública.
- Sin `raw_text` en logs, errores o `rationale` de los veredictos deterministas más allá de lo imprescindible.
