# Contract — Runner `run_triage_eval.py`

**Feature**: `specs/008-triage-agent-evals/spec.md` (FR-018–FR-027, FR-033)
**Artifact**: `evals/run_triage_eval.py`
**Entry point**: `uv run python -m evals.run_triage_eval [--skip-judge]`
**Date**: 2026-12-06

## Variables de entorno

| Variable | Obligatoria | Valor |
|---|---|---|
| `GEMINI_API_KEY` | Sí | no vacía y distinta de `tu_api_key_de_google_ai_studio` |
| `EVAL_DATABASE_URL` | Sí | PostgreSQL, base terminada en `_eval`, distinta de `DATABASE_URL` |
| `MLFLOW_TRACKING_URI` | No | por defecto `http://localhost:5000` |
| `GEMINI_JUDGE_MODEL` | No | si está vacía, `gemini-3.5-flash-lite` |

`load_dotenv_if_needed()` se invoca una vez al inicio (no-op bajo pytest y nunca sobrescribe variables ya definidas). Sólo se usa `EVAL_DATABASE_URL`; `DATABASE_URL` se consulta únicamente para comprobar que son distintas.

## Flujo de ejecución

1. `load_dotenv_if_needed()`.
2. `_require_gemini_api_key()`: falla antes de medir si falta, está vacía o es la plantilla.
3. `resolve_eval_database_url()`: valida PostgreSQL, sufijo `_eval` y DSN distinto del operativo.
4. Si el juez está activo: `_require_litellm()` y resolución del modelo (`GEMINI_JUDGE_MODEL` o `DEFAULT_JUDGE_MODEL`); con `--skip-judge` se omite por completo y `judge_model = "none"`.
5. `prepare_eval_environment()` **una sola vez**, antes de cualquier corrida.
6. `mlflow.set_tracking_uri(...)` y `mlflow.set_experiment("incidentops-triage-evals")`.
7. `load_triage_dataset()` valida el dataset y devuelve filas con `inputs`/`expectations`.
8. Para cada corrida de `RUN_SPECS` (en orden): `mlflow.start_run(run_name=...)`, `mlflow.log_params(...)`, `mlflow.genai.evaluate(data=dataset, scorers=..., predict_fn=...)`, guardar `result.metrics`.
9. `_print_summary(metrics)` con la comparación por corrida.
10. Devolver `dict[str, dict[str, float]]`.

## Corridas

| `run_name` | Constructor | `strategy` esperado |
|---|---|---|
| `triage_rules_baseline` | `RuleBasedTriageClassifier(strategy="heuristic")` | `heuristic` |
| `triage_langgraph_agent` | `LangGraphTriageAgent(semantic_store=PgVectorIncidentSemanticStore(dsn=eval_dsn), fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback"))` | `langgraph_agent`; `heuristic_fallback` si degrada |

- Ambas invocan exclusivamente `classifier.classify(incident_id=..., raw_text=...)`.
- No se accede a `_retrieve_similar_incidents`, `_reason_triage` ni `_fallback_rule_based`.
- El agente agéntico nunca se construye con `reason_runnable` real: usa el proveedor por defecto del adaptador.
- `PgVectorIncidentSemanticStore` se cierra al final de cada predicción con `_close_quietly`.

## Función de predicción

```python
def make_predict_fn(kind: str, eval_dsn: str) -> Callable[..., dict[str, Any]]
```

- `kind` ∈ `{"baseline", "agent"}`; cualquier otro valor lanza `EvalConfigurationError`.
- Firma interna: `predict_fn(incident_id: str, raw_text: str) -> dict[str, Any]`, que MLflow desempaqueta desde `inputs`.
- Salida mínima: `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale`, `strategy` (y `similar_incident_ids` como lista cuando el resultado lo exponga).
- No normaliza `strategy` ni literales de dominio: el valor del adaptador se entrega tal cual.

## Parámetros registrados por corrida

```python
{
    "classifier": "baseline" | "agent",
    "dataset": "triage_golden.json",
    "cases": 10,
    "corpus": "db-eval",
    "judge_enabled": bool,
    "judge_model": "<modelo>" | "none",
}
```

`judge_enabled` es verdadero en ambas corridas cuando el juez está activo, falso con `--skip-judge`.

## Scorers por corrida

- Siempre: `severity_exact_match`, `team_exact_match`, `domain_contract_and_strategy`.
- Juez activo: además `triage_rationale_quality` en ambas corridas.
- `--skip-judge`: jamás se añade el juez; el resumen muestra `triage_rationale_quality` como `no disponible`.

## CLI y códigos de salida

```text
uv run python -m evals.run_triage_eval [--skip-judge]
```

| Código | Situación |
|---|---|
| `0` | ambas corridas terminaron y se imprimió el resumen |
| `1` | `EvalConfigurationError`: dataset inválido, `GEMINI_API_KEY` ausente/plantilla, `EVAL_DATABASE_URL` insegura, `litellm` ausente con juez activo |
| `1` | error de infraestructura: MLflow, `db-eval` o proveedor no disponibles; mensaje accionable con sugerencia `docker compose --profile eval up -d --wait db-eval mlflow` |

Nunca se presenta una comparación parcial como completa: si una corrida falla, la ejecución termina con error y no se imprime un resumen que sugiera éxito.

## Resumen en consola

- Título: `Resumen comparativo de triaje`.
- Cabecera: `Corrida` + nombres de métricas ordenados.
- Una fila por corrida con las métricas disponibles.
- Métricas ausentes (incluida `triage_rationale_quality` omitida) se muestran como `no disponible`, sin romper la tabla.
- `--skip-judge` no elimina filas ni métricas deterministas.

## Aislamiento

- Sólo `db-eval` (perfil `eval`, puerto 5433) y `mlflow` (perfil `eval`, puerto 5000).
- No se lee, escribe ni trunca `db`; no se invoca `DATABASE_URL` como DSN de trabajo.
- No se escribe en `src/`; los artefactos quedan en MLflow y en memoria.
- La suite automatizada no ejecuta este flujo real: usa dobles de `mlflow`, `prepare_eval_environment`, clasificadores y `make_judge`.
