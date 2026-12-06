---
description: "Lista de tareas ordenadas para el arnés de evaluación de triaje (Hito 007)"
---

# Tasks: Evaluación comparativa del triaje agéntico con MLflow

**Input**: Design documents from `specs/008-triage-agent-evals/`

**Prerequisites**: `plan.md`, `spec.md`, `research.md`, `data-model.md`, `contracts/`, `quickstart.md`

**Tests**: incluidas porque FR-028 y SC-008 exigen cinco escenarios BDD verificados con una suite 100 % offline. Se escriben antes de la implementación correspondiente y deben fallar primero.

**Organization**: tareas agrupadas por historia de usuario para permitir implementación y verificación independientes. Todo el código nuevo vive en `evals/` y `tests/`; `src/` es estrictamente de solo lectura.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: puede ejecutarse en paralelo (archivos distintos, sin dependencia de tareas incompletas)
- **[Story]**: `[US1]` … `[US5]`, sólo en las fases de historia de usuario
- Todas las tareas incluyen una ruta de archivo exacta

## Path Conventions

- Proyecto único: `evals/` y `tests/` en la raíz del repositorio.
- `src/` no se crea, modifica ni elimina.
- `docker-compose.yml`, `evals/scorers/__init__.py`, `evals/seed_corpus.py`, `pyproject.toml`, Ruff y ADR-007 no se modifican.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: confirmar el estado de partida y las dependencias ya disponibles; no se escribe código de producción.

- [x] T001 Verificar el estado de partida y las dependencias de evaluación con `uv sync`, `uv run pytest -q` (50/50 esperadas) y revisión de `pyproject.toml` (`mlflow`, `litellm`) y `docker-compose.yml` (`db-eval` y `mlflow` bajo `profiles: ["eval"]`); no escribir archivos.
- [x] T002 [P] Revisar los patrones reutilizables de `evals/run_dedup_eval.py`, `evals/scorers/dedup_scorers.py`, `evals/seed_corpus.py` y `tests/test_week4_dedup_evals.py`: loader, juez, dobles offline, resumen y guardas de DSN; no modificar esos archivos.

**Checkpoint**: dependencias, perfil `eval` y patrón del arnés confirmados.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: esqueleto del módulo de scorers e infraestructura de pruebas compartida. Ninguna historia puede completarse sin estas bases.

**⚠️ CRITICAL**: no iniciar las historias hasta completar T003 y T004.

- [x] T003 Crear el esqueleto de `evals/scorers/triage_scorers.py` con docstring, imports (`os`, `Literal`, `Feedback`, `scorer`, `make_judge`) y constantes públicas `JUDGE_NAME`, `GEMINI_JUDGE_MODEL_ENV`, `DEFAULT_JUDGE_MODEL`, `SEVERITY_EXACT_MATCH_NAME`, `TEAM_EXACT_MATCH_NAME` y `DOMAIN_CONTRACT_AND_STRATEGY_NAME`, respetando `data-model.md` `JudgeConfig.name`, `JudgeConfig.model_name` y `ScorerVerdict.name`; no implementar todavía los scorers.
- [x] T004 [P] Crear en `tests/test_week4_triage_evals.py` la infraestructura offline compartida: doble de `mlflow` (`set_tracking_uri`, `set_experiment`, `start_run`, `log_params`, `genai.evaluate`), doble de `prepare_eval_environment`, dobles de clasificadores, doble de `make_judge` y helper `src_fingerprint()`; sin aserciones de escenarios todavía y sin red ni credenciales.

**Checkpoint**: módulo de scorers vacío y dobles compartidos listos; las historias pueden comenzar.

---

## Phase 3: User Story 1 - Validar el dataset dorado antes de medir (Priority: P1)

**Goal**: entregar `evals/datasets/triage_golden.json` con 10 casos y un cargador que rechace datasets incompletos antes de invocar MLflow o `db-eval`.

**Independent Test**: `uv run pytest -q tests/test_week4_triage_evals.py::test_bdd_dataset_dorado_completo` verifica 10 casos, identificadores, cobertura y claves exactas sin infraestructura.

### Tests for User Story 1 ⚠️

- [x] T005 [US1] Escribir `test_bdd_dataset_dorado_completo` en `tests/test_week4_triage_evals.py`: carga `load_triage_dataset`, exige 10 casos, los `case_id` esperados, cobertura de severidades y equipos, claves exactas y ausencia de `notes` dentro de `inputs`; debe fallar antes de T006 y T007. Cita `data-model.md` `GoldenDataset.cases` y `GoldenCase.case_id`.

### Implementation for User Story 1

- [x] T006 [P] [US1] Crear `evals/datasets/triage_golden.json` con los 10 casos `TRIAGE-01`–`TRIAGE-10`, respetando `data-model.md` `GoldenCase.case_id`, `GoldenCase.inputs`, `GoldenCase.expectations`, `GoldenInputs.incident_id`, `GoldenInputs.raw_text`, `GoldenExpectations.severity`, `GoldenExpectations.recommended_team`, `GoldenExpectations.expected_agent_strategy`, `GoldenExpectations.notes` y `GoldenDataset.cases`; reutilizar los textos reales de `data/sample_incidents.json` y los casos 2 y 5 de `TRIAGE_AGENT_LOG.md`, y añadir el caso de borde de Ingress.
- [x] T007 [P] [US1] Implementar `load_triage_dataset(path=DATASET_PATH)` en `evals/run_triage_eval.py` siguiendo `load_dedup_dataset`: validar estructura, número de casos, unicidad, literales y cobertura, y devolver sólo `inputs` y `expectations` por fila; respeta `data-model.md` `GoldenDataset.cases`, `GoldenCase.inputs`, `GoldenCase.expectations`, `GoldenInputs.incident_id`, `GoldenInputs.raw_text` y `GoldenExpectations.severity`, `GoldenExpectations.recommended_team`, `GoldenExpectations.expected_agent_strategy`, `GoldenExpectations.notes`.
- [x] T008 [US1] Ampliar `tests/test_week4_triage_evals.py` con casos negativos del cargador: archivo no-lista, 9 u 11 casos, clave extra o faltante, `case_id` duplicado, literal inválido, cobertura incompleta y texto vacío; cada uno debe producir `EvalConfigurationError` sin abrir MLflow ni `db-eval`, citando `data-model.md` `GoldenDataset.cases`, `GoldenInputs.raw_text` y `GoldenExpectations.severity`/`GoldenExpectations.recommended_team`.

**Checkpoint**: US1 completamente funcional y verificable por sí sola.

---

## Phase 4: User Story 2 - Medir exactitud de severidad y equipo (Priority: P1)

**Goal**: calcular las dos métricas primarias con comparación exacta y tolerancia a salidas malformadas.

**Independent Test**: `uv run pytest -q tests/test_week4_triage_evals.py::test_bdd_veredicto_exacto_severidad_y_equipo` cubre coincidencias, diferencias y salidas ausentes o con tipos inesperados.

### Tests for User Story 2 ⚠️

- [x] T009 [US2] Escribir `test_bdd_veredicto_exacto_severidad_y_equipo` parametrizado en `tests/test_week4_triage_evals.py`: `yes` sólo con igualdad exacta y literales válidos; `no` con justificación para valores distintos, ausentes, nulos o de tipo inesperado; cita `data-model.md` `ScorerVerdict.name`, `ScorerVerdict.value`, `ScorerVerdict.rationale`, `TriagePrediction.severity` y `TriagePrediction.recommended_team`.

### Implementation for User Story 2

- [x] T010 [US2] Implementar `severity_exact_match` con `@scorer` en `evals/scorers/triage_scorers.py`, devolviendo `Feedback` y sin lanzar excepciones, respetando `data-model.md` `TriagePrediction.severity`, `GoldenExpectations.severity`, `ScorerVerdict.name`, `ScorerVerdict.value` y `ScorerVerdict.rationale`.
- [x] T011 [US2] Implementar `team_exact_match` con `@scorer` en `evals/scorers/triage_scorers.py`, reutilizando el acceso defensivo y devolviendo `Feedback`, respetando `data-model.md` `TriagePrediction.recommended_team`, `GoldenExpectations.recommended_team`, `ScorerVerdict.name`, `ScorerVerdict.value` y `ScorerVerdict.rationale`.

**Checkpoint**: US1 y US2 funcionan de forma independiente.

---

## Phase 5: User Story 3 - Detectar incumplimientos del contrato y degradaciones (Priority: P1)

**Goal**: distinguir una clasificación correcta del baseline o de una degradación de una respuesta agéntica válida.

**Independent Test**: `uv run pytest -q tests/test_week4_triage_evals.py::test_bdd_contrato_dominio_y_estrategia` demuestra que `heuristic` y `heuristic_fallback` producen `no` aunque severidad y equipo coincidan.

### Tests for User Story 3 ⚠️

- [x] T012 [US3] Escribir `test_bdd_contrato_dominio_y_estrategia` parametrizado en `tests/test_week4_triage_evals.py`: `yes` sólo con los tres criterios válidos; `no` para `heuristic`, `heuristic_fallback`, estrategia desconocida, vacía o con mayúsculas, y para severidad o equipo inválidos; cita `data-model.md` `TriagePrediction.strategy`, `GoldenExpectations.expected_agent_strategy` y `ScorerVerdict.value`.

### Implementation for User Story 3

- [x] T013 [US3] Implementar `domain_contract_and_strategy` con `@scorer` en `evals/scorers/triage_scorers.py`, validando conjuntamente los literales de dominio y la estrategia exacta, con justificación que identifique el motivo; respeta `data-model.md` `TriagePrediction.severity`, `TriagePrediction.recommended_team`, `TriagePrediction.strategy`, `GoldenExpectations.severity`, `GoldenExpectations.recommended_team`, `GoldenExpectations.expected_agent_strategy` y `ScorerVerdict.name`/`ScorerVerdict.value`/`ScorerVerdict.rationale`.

**Checkpoint**: las tres métricas deterministas están completas y son independientes del juez.

---

## Phase 6: User Story 4 - Juzgar la calidad de la justificación técnica (Priority: P2)

**Goal**: construir offline el juez `triage_rationale_quality` con modelo configurable, sin invocarlo durante la construcción.

**Independent Test**: `uv run pytest -q tests/test_week4_triage_evals.py::test_bdd_construccion_offline_juez` inspecciona el objeto construido con `make_judge` monkeypatcheado, sin red.

### Tests for User Story 4 ⚠️

- [x] T014 [US4] Escribir `test_bdd_construccion_offline_juez` en `tests/test_week4_triage_evals.py`: verifica `name`, `model=f"gemini:/<modelo>"`, `feedback_value_type`, `generate_rationale_first`, las tres variables reservadas y la precedencia `judge_model` > `GEMINI_JUDGE_MODEL` > valor por defecto; cita `data-model.md` `JudgeConfig.name`, `JudgeConfig.model_name`, `JudgeConfig.model_uri`, `JudgeConfig.feedback_value_type`, `JudgeConfig.generate_rationale_first` y `JudgeConfig.template_vars`.

### Implementation for User Story 4

- [x] T015 [US4] Implementar `TRIAGE_RATIONALE_INSTRUCTIONS` y `build_triage_rationale_judge(judge_model=None)` en `evals/scorers/triage_scorers.py` con `make_judge(...)` y construcción 100 % offline, respetando `data-model.md` `JudgeConfig.name`, `JudgeConfig.model_name`, `JudgeConfig.model_uri`, `JudgeConfig.feedback_value_type`, `JudgeConfig.generate_rationale_first`, `JudgeConfig.template_vars` y `TriagePrediction.rationale`.

**Checkpoint**: juez construible y verificable sin credenciales ni red.

---

## Phase 7: User Story 5 - Comparar baseline y agente en el servidor local (Priority: P1)

**Goal**: ejecutar exactamente dos corridas comparables sobre el mismo dataset y `db-eval`, con el juez opcional, y mostrar el resumen sin tocar la base operativa ni `src/`.

**Independent Test**: `uv run pytest -q tests/test_week4_triage_evals.py::test_bdd_dos_corridas_comparables` usa dobles para comprobar las dos corridas, el mismo experimento, los parámetros y que `src/` no cambia; la corrida real queda como verificación manual.

> **Dependencia**: US5 integra el cargador de US1, los scorers de US2/US3 y el juez de US4. Por eso se implementa después de US4 aunque US5 sea P1.

### Tests for User Story 5 ⚠️

- [x] T016 [US5] Escribir `test_bdd_dos_corridas_comparables` en `tests/test_week4_triage_evals.py` con dobles de MLflow y de `prepare_eval_environment`: verifica experimento `incidentops-triage-evals`, corridas `triage_rules_baseline` y `triage_langgraph_agent`, parámetros, ejecución de los scorers, resumen en consola, huella de `src/` sin cambios y ausencia de acceso a `db`; cita `data-model.md` `EvalRun.run_name`, `EvalRun.classifier_kind`, `EvalRun.dataset`, `EvalRun.cases`, `EvalRun.environment`, `EvalRun.judge_enabled`, `EvalRun.judge_model` y `EvalRun.metrics`.

### Implementation for User Story 5

- [x] T017 [US5] Implementar `make_predict_fn(kind, eval_dsn)` en `evals/run_triage_eval.py` con los constructores reales `RuleBasedTriageClassifier(strategy="heuristic")` y `LangGraphTriageAgent(semantic_store=PgVectorIncidentSemanticStore(dsn=eval_dsn), fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback"))`, invocando sólo `classify(incident_id, raw_text)` y cerrando el store; respeta `data-model.md` `TriagePrediction.incident_id`, `TriagePrediction.severity`, `TriagePrediction.component`, `TriagePrediction.recommended_team`, `TriagePrediction.duplicate_group_key`, `TriagePrediction.rationale`, `TriagePrediction.strategy` y `TriagePrediction.similar_incident_ids`.
- [x] T018 [US5] Implementar en `evals/run_triage_eval.py` las guardas `_require_gemini_api_key`, `_require_litellm`, `_judge_model_name`, `_default_tracking_uri` y `_close_quietly`, reutilizando `load_dotenv_if_needed` y `resolve_eval_database_url`; respeta `data-model.md` `EvalEnvironment.eval_database_url`, `EvalEnvironment.tracking_uri`, `EvalEnvironment.gemini_api_key` y `EvalEnvironment.litellm_available`.
- [x] T019 [US5] Implementar `run_triage_eval(skip_judge=False)` en `evals/run_triage_eval.py`: carga el dataset, ejecuta `prepare_eval_environment()` una sola vez, configura tracking y experimento, construye el juez en ambas corridas cuando está activo, registra parámetros y ejecuta `mlflow.genai.evaluate` con las dos corridas de `RUN_SPECS`; respeta `data-model.md` `EvalRun.run_name`, `EvalRun.classifier_kind`, `EvalRun.dataset`, `EvalRun.cases`, `EvalRun.environment`, `EvalRun.judge_enabled`, `EvalRun.judge_model` y `EvalRun.metrics`.
- [x] T020 [US5] Implementar `main(argv)` con `argparse` y `--skip-judge`, más `_print_summary` y `_format_metric` en `evals/run_triage_eval.py`, con códigos de salida 0/1 y `triage_rationale_quality` como `no disponible` cuando se omite; respeta `data-model.md` `EvalRun.metrics`.
- [x] T021 [US5] Ampliar `tests/test_week4_triage_evals.py` con pruebas offline de `--skip-judge` (no construye juez, no exige `litellm`, conserva las dos corridas y las tres métricas), `GEMINI_API_KEY` ausente o de plantilla (falla antes de medir) y `EVAL_DATABASE_URL` insegura (se rechaza sin tocar `db`), citando `data-model.md` `EvalEnvironment.gemini_api_key`, `EvalEnvironment.litellm_available` y `EvalEnvironment.eval_database_url`.

**Checkpoint**: las cinco historias están implementadas y verificables; la corrida real queda pendiente de validación manual.

---

## Phase 8: Polish & Cross-Cutting Concerns

**Purpose**: validar el conjunto, confirmar fronteras y registrar evidencia real.

- [x] T022 [P] Ejecutar la suite enfocada y completa: `uv run pytest -q tests/test_week4_triage_evals.py` y `uv run pytest -q`; las cinco funciones BDD y toda la suite previa deben pasar sin `skip` ni `xfail`.
- [x] T023 [P] Ejecutar `uv run ruff check src/` y comprobar fronteras con `git status --porcelain src/`, ausencia de `mlflow` en `src/` y ausencia de cambios en `evals/scorers/__init__.py`, `evals/seed_corpus.py`, `docker-compose.yml` y `pyproject.toml`.
- [x] T024 Ejecutar la validación manual de `specs/008-triage-agent-evals/quickstart.md`: `docker compose --profile eval up -d --wait db-eval mlflow`, `uv run python -m evals.run_triage_eval --skip-judge` y `uv run python -m evals.run_triage_eval`; verificar las dos corridas en `http://localhost:5000` y que `db` operativa y `src/` quedan intactos.
- [x] T025 Actualizar la bitácora existente `EVALS_LOG.md` con los resultados reales de las corridas y la auditoría del juez en las secciones 1.2, 2 y 4.2; no crear archivos nuevos ni modificar código.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: sin dependencias; T001 y T002 pueden ejecutarse en paralelo.
- **Foundational (Phase 2)**: depende de T001; T003 y T004 pueden ejecutarse en paralelo y bloquean todas las historias.
- **User Stories (Phase 3–7)**: dependen de T003 y T004.
  - **US1**: depende de T004 para el archivo de pruebas y de T003 sólo por convención del módulo; no depende de otras historias.
  - **US2**: depende de T003 y T004; no depende de US1 ni de US3.
  - **US3**: depende de T003 y T004; comparte `triage_scorers.py` con US2, por lo que se ejecuta después de T011.
  - **US4**: depende de T003 y T004; comparte `triage_scorers.py` con US2/US3, por lo que se ejecuta después de T013.
  - **US5**: depende de US1 (T007), US2 (T010/T011), US3 (T013) y US4 (T015).
- **Polish (Phase 8)**: depende de todas las historias deseadas; T022 y T023 pueden ejecutarse en paralelo, T024 depende de ambas y T025 depende de T024.

### User Story Dependencies

- **US1 (P1)**: independiente; entrega el dataset y su validación.
- **US2 (P1)**: independiente de US1; entrega las métricas primarias.
- **US3 (P1)**: depende de los literales de dominio de US2 por reutilización del mismo módulo, no de su lógica.
- **US4 (P2)**: independiente de US1–US3; entrega el juez.
- **US5 (P1)**: integra US1–US4; es la única historia que produce la comparación completa.

### Within Each User Story

- La prueba BDD se escribe y falla antes de la implementación.
- Primero el cargador/dataset (US1), luego los scorers (US2), el contrato (US3), el juez (US4) y por último el runner (US5).
- US2, US3 y US4 comparten `evals/scorers/triage_scorers.py`: no se paralelizan entre sí sin violar el plan.
- US1 y US5 comparten `evals/run_triage_eval.py`: US5 se ejecuta después de T007 y T008.
- Todos los escenarios comparten `tests/test_week4_triage_evals.py`: las tareas de prueba no se paralelizan.

### Parallel Opportunities

- **Setup**: T001 y T002.
- **Foundational**: T003 y T004.
- **US1**: T006 (dataset) y T007 (cargador) tras T005.
- **Polish**: T022 y T023.
- **No paralelizar**: T010/T011 (mismo módulo), T013/T015 (mismo módulo), T017–T020 (mismo runner) y todas las tareas que editan el archivo de pruebas.

---

## Parallel Example: User Story 1

```bash
# Tras escribir y ver fallar T005, crear dataset y cargador en paralelo:
Task: "Crear evals/datasets/triage_golden.json con los 10 casos"
Task: "Implementar load_triage_dataset en evals/run_triage_eval.py"
```

## Parallel Example: Foundational

```bash
# Esqueleto del módulo y dobles de prueba en archivos distintos:
Task: "Crear el esqueleto de evals/scorers/triage_scorers.py"
Task: "Crear la infraestructura offline en tests/test_week4_triage_evals.py"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Completar Phase 1 y Phase 2.
2. Completar US1 (T005–T008).
3. **STOP and VALIDATE**: `uv run pytest -q tests/test_week4_triage_evals.py::test_bdd_dataset_dorado_completo`.
4. El dataset queda validado y listo para medir, aunque todavía sin métricas.

### Incremental Delivery

1. **US1** → dataset y cargador validados.
2. **US2** → exactitud de severidad y equipo; primer incremento con valor analítico.
3. **US3** → detección de baseline y degradaciones.
4. **US4** → juez de justificación construible offline.
5. **US5** → dos corridas comparables y resumen en MLflow.
6. **Polish** → suite completa, Ruff, corrida real y bitácora.

Cada incremento debe dejar la suite previa en verde y `src/` sin cambios.

### Parallel Team Strategy

El diseño concentra scorers y pruebas en un archivo por capa, por lo que el paralelismo real es limitado. Con varias personas:

1. Una persona completa Setup + Foundational.
2. Otra puede preparar el dataset (T006) mientras la primera implementa el cargador (T007).
3. A partir de US2, el trabajo debe serializarse en `triage_scorers.py` y `tests/test_week4_triage_evals.py`; dividir esos archivos introduciría cambios no previstos en el plan.

---

## Notes

- [P] sólo se aplica a tareas con archivos distintos y sin dependencias incompletas.
- Cada historia se valida con su función `test_bdd_*` antes de avanzar.
- No se admite `skip`, `xfail`, red, credenciales reales, `db-eval` ni servidor MLflow en la suite automatizada.
- No se modifica ningún archivo de `src/`; `mlflow` no se importa fuera de `evals/`.
- No se crean tablas, migraciones, rutas HTTP ni comandos del producto.
- La corrida real sólo se ejecuta en `db-eval` y `mlflow` del perfil `eval`; `db` permanece intacta.
