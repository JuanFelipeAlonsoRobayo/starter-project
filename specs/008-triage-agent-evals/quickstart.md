# Quickstart — Verificación del arnés de evaluación de triaje

**Feature**: `specs/008-triage-agent-evals/spec.md` (Hito 007)
**Date**: 2026-12-06

Guía de validación: cubre la suite offline obligatoria y la corrida real reproducible contra el perfil `eval`. Los detalles de estructura están en [data-model.md](data-model.md) y en [contracts/](contracts/); la implementación pertenece a `/speckit.tasks` y no se ejecuta aquí.

## Prerrequisitos

- Python gestionado con `uv` (sin instalación editable; `[tool.uv] package = false`).
- Dependencias sincronizadas: `uv sync`.
- Docker con Compose para la corrida real.
- Para la corrida real: `GEMINI_API_KEY` válida, `EVAL_DATABASE_URL` y, opcionalmente, `MLFLOW_TRACKING_URI` y `GEMINI_JUDGE_MODEL`.

Variables relevantes de `.env`:

```dotenv
DATABASE_URL=postgresql://incidentops:incidentops@localhost:5432/incidentops
EVAL_DATABASE_URL=postgresql://incidentops:incidentops@localhost:5433/incidentops_eval
GEMINI_JUDGE_MODEL=gemini-3.5-flash-lite
MLFLOW_TRACKING_URI=http://localhost:5000
```

`EVAL_DATABASE_URL` debe terminar en `_eval` y ser distinta de `DATABASE_URL`; el arnés rechaza cualquier otra cosa antes de tocar datos.

## 1. Verificación offline (obligatoria)

```bash
uv run pytest -q tests/test_week4_triage_evals.py
```

Esperado: **5 funciones `test_bdd_*`** en verde, sin `skip` ni `xfail`, sin red, sin credenciales, sin contenedores y sin servidor MLflow.

| Escenario de la spec | Prueba | Qué demuestra |
|---|---|---|
| Dataset dorado completo y con cobertura | `test_bdd_dataset_dorado_completo` | 10 casos, claves exactas, literales, cobertura y `notes` fuera de `inputs` |
| Veredicto exacto de severidad y equipo | `test_bdd_veredicto_exacto_severidad_y_equipo` | `yes`/`no` exactos y tolerancia a salidas malformadas |
| Contrato de dominio y estrategia | `test_bdd_contrato_dominio_y_estrategia` | `heuristic`/`heuristic_fallback`/desconocidas → `no` con motivo |
| Construcción offline del juez | `test_bdd_construccion_offline_juez` | `gemini:/<modelo>`, `yes`/`no`, justificación primero, tres variables |
| Dos corridas comparables | `test_bdd_dos_corridas_comparables` | `triage_rules_baseline` + `triage_langgraph_agent`, mismo experimento, `src/` intacto |

Los dobles sustituyen `mlflow.set_tracking_uri`, `mlflow.set_experiment`, `mlflow.start_run`, `mlflow.log_params`, `mlflow.genai.evaluate`, `prepare_eval_environment()`, los clasificadores y `make_judge`. La prueba de las dos corridas calcula una huella de `src/` antes y después para demostrar que no se escribe.

Suite completa sin regresión:

```bash
uv run pytest -q
uv run ruff check src/
```

Esperado: toda la suite previa sigue pasando (50 pruebas de Hitos 001–006 más las nuevas) y Ruff no reporta violaciones. `mlflow` no aparece en `src/`.

## 2. Preparar el entorno aislado

```bash
docker compose --profile eval up -d --wait db-eval mlflow
```

Esperado:

- `incidentops-db-eval` saludable en `localhost:5433`, base `incidentops_eval`.
- `incidentops-mlflow` saludable en `http://localhost:5000`.

El contenedor operativo `db` del puerto 5432 no se levantará ni se tocará si sólo se activa el perfil `eval`. No ejecutes `docker compose down -v` ni truncados manuales: el arnés limpia únicamente `incident_embeddings` e `incidents` de `db-eval`.

## 3. Corrida real comparativa

Sin juez (rápida, sin coste de cuota del juez):

```bash
uv run python -m evals.run_triage_eval --skip-judge
```

Con juez de calidad de justificación:

```bash
uv run python -m evals.run_triage_eval
```

Esperado en ambos casos:

1. `prepare_eval_environment()` se ejecuta una sola vez y siembra el corpus canónico en `db-eval`.
2. Se crean dos corridas en el experimento `incidentops-triage-evals`: `triage_rules_baseline` y `triage_langgraph_agent`.
3. Cada corrida registra `classifier`, `dataset`, `cases`, `corpus`, `judge_enabled` y `judge_model`.
4. Se calculan `severity_exact_match`, `team_exact_match` y `domain_contract_and_strategy` en ambas corridas.
5. Sin `--skip-judge`, ambas corridas incluyen además `triage_rationale_quality`; con el flag, el resumen la muestra como `no disponible`.
6. La consola imprime el resumen comparativo por corrida.

Lectura esperada:

- `triage_rules_baseline` obtiene `domain_contract_and_strategy = no` en los 10 casos porque emite `strategy="heuristic"`; sus métricas de severidad, equipo y justificación siguen siendo válidas.
- `triage_langgraph_agent` obtiene `yes` en contrato cuando responde `strategy="langgraph_agent"`; si degrada, obtiene `no` y la justificación del scorer nombra `heuristic_fallback`.

## 4. Inspeccionar MLflow

Abre `http://localhost:5000` y verifica:

- Experimento `incidentops-triage-evals` con exactamente dos corridas.
- Parámetros y métricas por corrida, comparables entre sí.
- Con `--skip-judge`, ausencia de la métrica del juez; sin el flag, presencia en ambas corridas.

## 5. Comprobar aislamiento

```bash
git status --porcelain src/
docker compose ps
```

Esperado:

- `git status --porcelain src/` sin salida: ningún archivo de `src/` creado, modificado ni eliminado.
- `db` operativa sin lecturas, escrituras ni truncados por parte del arnés; sólo `db-eval` y `mlflow` participan.
- `evals/scorers/__init__.py`, `docker-compose.yml`, Ruff, ADR-007 y la constitución sin cambios.

## Fallos esperados y acción

| Síntoma | Causa | Acción |
|---|---|---|
| `GEMINI_API_KEY es obligatoria...` | falta, vacía o es la plantilla | define una clave real en `.env` |
| `EVAL_DATABASE_URL ...` | ausente, no PostgreSQL, sin sufijo `_eval` o igual a `DATABASE_URL` | corrige el DSN de evaluación |
| `El juez ... LiteLLM ...` | juez activo sin `litellm` | `uv sync` o ejecuta con `--skip-judge` |
| Error de conexión a MLflow | servidor no levantado | `docker compose --profile eval up -d --wait mlflow` |
| Error de conexión a `db-eval` | contenedor no levantado o puerto ocupado | `docker compose --profile eval up -d --wait db-eval` |
| Dataset inválido | caso, clave o literal incorrecto | corrige `evals/datasets/triage_golden.json` según el contrato |

Todos los fallos terminan con código distinto de cero y un mensaje accionable; ninguno presenta una comparación parcial como completa.

## Referencias

- [spec.md](spec.md) — requisitos y escenarios BDD.
- [plan.md](plan.md) — enfoque técnico y Constitution Check.
- [research.md](research.md) — decisiones y alternativas.
- [data-model.md](data-model.md) — entidades e invariantes.
- [contracts/triage-golden-dataset.md](contracts/triage-golden-dataset.md)
- [contracts/triage-scorers.md](contracts/triage-scorers.md)
- [contracts/triage-eval-runner.md](contracts/triage-eval-runner.md)
