# Data Model — Evaluación comparativa del triaje agéntico

**Feature**: `specs/008-triage-agent-evals/spec.md`
**Date**: 2026-12-06

Este diseño no crea entidades persistentes, tablas, migraciones ni cambios en `TriageResult`. Todos los datos viven en archivos de `evals/`, en memoria durante la corrida y en el almacén de MLflow.

## GoldenCase

Un caso dorado representa un reporte de incidente y la verdad de referencia de su triaje.

| Campo | Tipo | Obligatorio | Regla |
|---|---|---|---|
| `case_id` | `str` | Sí | Formato `TRIAGE-NN`; único; `TRIAGE-01`–`TRIAGE-10`. |
| `inputs` | `GoldenInputs` | Sí | Entrada exacta al clasificador. |
| `expectations` | `GoldenExpectations` | Sí | Verdad de referencia de los scorers. |

### GoldenInputs

| Campo | Tipo | Obligatorio | Regla |
|---|---|---|---|
| `incident_id` | `str` | Sí | No vacío; identificador del reporte. |
| `raw_text` | `str` | Sí | No vacío; texto representativo del incidente. |

No se admite `title`, `component` ni `duplicate_group_key` en `inputs`: el contrato `classify(incident_id, raw_text)` no los recibe.

### GoldenExpectations

| Campo | Tipo | Obligatorio | Regla |
|---|---|---|---|
| `severity` | `str` | Sí | Literal `P0`, `P1`, `P2` o `P3`. |
| `recommended_team` | `str` | Sí | Literal `Backend-Core`, `Platform-SRE`, `Data-DBA` o `Security-IAM`. |
| `expected_agent_strategy` | `str` | Sí | Literal `"langgraph_agent"` en los 10 casos. |
| `notes` | `str` | Sí | Texto libre de referencia; no lo evalúa ningún scorer ni se incluye en `inputs`. |

## GoldenDataset

| Campo | Tipo | Regla |
|---|---|---|
| `cases` | `list[GoldenCase]` | Exactamente 10 elementos, en orden `TRIAGE-01`–`TRIAGE-10`, sin duplicados. |
| Cobertura de severidad | invariante | `P0`, `P1`, `P2` y `P3` presentes. |
| Cobertura de equipo | invariante | `Backend-Core`, `Platform-SRE`, `Data-DBA` y `Security-IAM` presentes. |
| Cobertura de estrategia | invariante | Los 10 casos declaran `"langgraph_agent"`. |

Distribución de referencia:

| Caso | `incident_id` | Severidad | Equipo |
|---|---|---|---|
| `TRIAGE-01` | `INC-1001` | `P0` | `Backend-Core` |
| `TRIAGE-02` | `INC-1002` | `P2` | `Security-IAM` |
| `TRIAGE-03` | `INC-1003` | `P2` | `Backend-Core` |
| `TRIAGE-04` | `INC-1004` | `P3` | `Backend-Core` |
| `TRIAGE-05` | `INC-1005` | `P1` | `Data-DBA` |
| `TRIAGE-06` | `INC-1007` | `P0` | `Security-IAM` |
| `TRIAGE-07` | `INC-1010` | `P3` | `Platform-SRE` |
| `TRIAGE-08` | `INC-e1950a68` | `P0` | `Backend-Core` |
| `TRIAGE-09` | `INC-LIVE-5` | `P0` | `Backend-Core` |
| `TRIAGE-10` | `INC-1100` | `P1` | `Platform-SRE` |

## TriagePrediction

Salida observable de un clasificador para un caso. Es un subconjunto de `TriageResult`; no se persiste ni se modifica el modelo de dominio.

| Campo | Tipo | Obligatorio | Uso |
|---|---|---|---|
| `incident_id` | `str` | Sí | Trazabilidad de la predicción. |
| `severity` | `str` | Sí | `severity_exact_match` y `domain_contract_and_strategy`. |
| `component` | `str` | Sí | Contrato de salida; no se compara en esta spec. |
| `recommended_team` | `str` | Sí | `team_exact_match` y `domain_contract_and_strategy`. |
| `duplicate_group_key` | `str` | Sí | Contrato de salida; no se compara en esta spec. |
| `rationale` | `str` | Sí | Juez `triage_rationale_quality`. |
| `strategy` | `str` | Sí | `domain_contract_and_strategy`; `heuristic`, `langgraph_agent` o `heuristic_fallback`. |
| `similar_incident_ids` | `list[str]` | No | Metadato del agente; no se evalúa en este hito. |

## ScorerVerdict

| Campo | Tipo | Regla |
|---|---|---|
| `name` | `str` | Igual al nombre del scorer: `severity_exact_match`, `team_exact_match` o `domain_contract_and_strategy`. |
| `value` | `Literal["yes", "no"]` | `yes` sólo si se cumple la condición exacta; cualquier ausencia, tipo inesperado o diferencia produce `no`. |
| `rationale` | `str` | Explica qué coincidió o qué falló; no expone `raw_text` innecesariamente. |

## JudgeConfig

| Campo | Tipo | Regla |
|---|---|---|
| `name` | `str` | `triage_rationale_quality`. |
| `model_name` | `str` | `GEMINI_JUDGE_MODEL` no vacío o `gemini-3.5-flash-lite`. |
| `model_uri` | `str` | `gemini:/<model_name>`. |
| `feedback_value_type` | `Literal["yes", "no"]` | Veredicto binario. |
| `generate_rationale_first` | `bool` | `True`. |
| `template_vars` | `tuple[str, ...]` | Exactamente `{{ inputs }}`, `{{ outputs }}` y `{{ expectations }}`. |

La construcción del juez no resuelve el modelo ni abre red. La invocación real ocurre sólo cuando el juez está activo y MLflow evalúa la corrida.

## EvalRun

| Campo | Tipo | Regla |
|---|---|---|
| `run_name` | `str` | `triage_rules_baseline` o `triage_langgraph_agent`. |
| `classifier_kind` | `Literal["baseline", "agent"]` | Selecciona el constructor real del clasificador. |
| `dataset` | `str` | `triage_golden.json`. |
| `cases` | `int` | 10. |
| `environment` | `str` | `db-eval`. |
| `judge_enabled` | `bool` | Verdadero sólo sin `--skip-judge`. |
| `judge_model` | `str` | Modelo resuelto o `none` si el juez está omitido. |
| `metrics` | `dict[str, float]` | Métricas devueltas por `mlflow.genai.evaluate`. |

## EvalEnvironment

| Campo | Tipo | Regla |
|---|---|---|
| `eval_database_url` | `str` | PostgreSQL, nombre de base terminado en `_eval`, distinto de `DATABASE_URL`. |
| `tracking_uri` | `str` | `MLFLOW_TRACKING_URI` o `http://localhost:5000`. |
| `gemini_api_key` | `str` | No vacía y distinta de `tu_api_key_de_google_ai_studio`. |
| `litellm_available` | `bool` | Requerido sólo sin `--skip-judge`. |

## Ciclo de vida de una evaluación

1. **Validación**: se carga el dataset, se verifican 10 casos, claves, literales, cobertura y unicidad.
2. **Preparación**: `prepare_eval_environment()` deja `db-eval` listo una sola vez.
3. **Corrida baseline**: `RuleBasedTriageClassifier(strategy="heuristic")` produce las predicciones y se calculan los scorers.
4. **Corrida agéntica**: `LangGraphTriageAgent(...)` produce las predicciones y se calculan los mismos scorers más el juez, si está activo.
5. **Resumen**: se imprimen las métricas por corrida; la métrica del juez omitida se marca como no disponible.

Un fallo de validación, preparación o infraestructura detiene el flujo con error accionable; no se presenta una comparación parcial como completa.

## Invariantes de frontera

- Ninguna entidad se persiste en `src/` ni en la base operativa `db`.
- `TriageResult`, `Incident`, `SeverityLevel`, `RecommendedTeam` y la política de SLA no cambian.
- No se crea tabla, columna, índice ni migración.
- El dataset y los resultados pertenecen al plano de evaluación; no se convierten en estado del producto.
- El baseline obtiene `domain_contract_and_strategy = no` en todos los casos porque su `strategy` es `"heuristic"`; es una medida de cumplimiento del contrato agéntico, no un defecto del baseline.
