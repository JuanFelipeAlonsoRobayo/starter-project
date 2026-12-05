# Feature Specification: Evaluación comparativa de deduplicación con MLflow 3

**Feature Branch**: `007-dedup-evals-mlflow`

**Created**: 2026-12-05

**Status**: Draft

**Input**: User description: "Queremos medir, con un dataset dorado y dos corridas comparables, si el detector de duplicados agéntico decide mejor que el baseline heurístico, sin tocar los incidentes reales de la aplicación."

## Clarifications

### Session 2026-12-05

- Q: ¿Contra qué base de datos corre la evaluación? → A: Solo contra el contenedor aislado `db-eval` (`EVAL_DATABASE_URL`, base terminada en `_eval`, puerto 5433); la base de la aplicación (`db`, `DATABASE_URL`) no se lee, no se escribe y no se trunca.
- Q: ¿Cómo se alinean los valores de estrategia del detector con el dataset dorado? → A: El adaptador emite `langgraph_semantic_llm`; el dataset congela `langgraph_semantic_agent`. La traducción (`langgraph_semantic_llm` → `langgraph_semantic_agent`) vive en la capa de evaluación (`predict_fn`); `semantic_short_circuit`, `heuristic` y `heuristic_fallback` se conservan sin cambios. No se modifica `src/`.
- Q: ¿Cómo se ejecuta el juez de fundamentación sin proveedor nativo Gemini en MLflow? → A: `make_judge(model="gemini:/<modelo>")` requiere `litellm`; si no está disponible, el arnés sigue siendo utilizable con `--skip-judge` (solo scorers deterministas) y el juez falla con un mensaje accionable, no con un traceback opaco.
- Q: ¿Qué modelo usa el juez y con qué contrato de salida? → A: Lee `GEMINI_JUDGE_MODEL` (por defecto `gemini-2.5-flash`), `feedback_value_type=Literal["yes", "no"]` y `generate_rationale_first=True`; las instrucciones usan exclusivamente `{{ inputs }}`, `{{ outputs }}` y `{{ expectations }}`.
- Q: ¿Cómo se evita que MLflow paralelice predicciones sobre una conexión no segura entre hilos? → A: Cada predicción crea y cierra sus propios recursos de lectura (repositorio y store semántico); no se comparte una conexión `psycopg` entre filas.
- Q: ¿Se añaden pruebas a la suite existente? → A: La suite pasa de 50 a 50+ pruebas con `tests/test_spec_007_dedup_evals.py`; los escenarios BDD de esta spec son 100 % offline (sin servidor MLflow, sin `db-eval`, sin red, sin credenciales reales).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Sembrar un corpus dorado sin tocar la aplicación (Priority: P1)

Una persona del equipo de calidad prepara el entorno de evaluación con los ocho incidentes canónicos en la base aislada de evaluación y confirma que la base de la aplicación permanece intacta.

**Why this priority**: Sin aislamiento, una evaluación podría corromper los datos reales de incidentes.

**Independent Test**: Can be fully tested by preparing the evaluation environment twice and checking that the evaluation database holds exactly eight canonical incidents while the application database is never contacted.

**Acceptance Scenarios**:

```gherkin
Scenario: Corpus aislado y reproducible en la base de evaluación
  Given la base de evaluación termina en "_eval" y es distinta de la base de la aplicación
  And la base de evaluación ya contiene datos de una corrida anterior
  When se prepara el entorno de evaluación
  Then la base de evaluación contiene exactamente los 8 incidentes canónicos
  And contiene exactamente 8 embeddings indexados
  And "INC-1006" e "INC-1008" no forman parte del corpus sembrado
  And la base de la aplicación no se lee, no se escribe y no se trunca
  And una segunda preparación deja el mismo corpus de 8 incidentes sin duplicados
```

---

### User Story 2 - Decidir duplicados con comparación exacta (Priority: P1)

Una persona evalúa si el detector acertó la decisión de duplicado y el conjunto exacto de incidentes duplicados, con una justificación legible del acierto o del fallo.

**Why this priority**: Es la métrica principal del hito: decidir si hay duplicado y de cuál.

**Independent Test**: Can be fully tested by scoring one matching output and one mismatching output for the same expectation.

**Acceptance Scenarios**:

```gherkin
Scenario Outline: Veredicto exacto de duplicado
  Given una salida con is_duplicate "<salida_duplicado>" y duplicate_of "<salida_ids>"
  And una expectativa con is_duplicate "<esperado_duplicado>" y duplicate_of "<esperado_ids>"
  When se evalúa la decisión de duplicado
  Then el veredicto es "<veredicto>"
  And la justificación indica qué coincidió o qué falló

    Examples:
      | salida_duplicado | salida_ids   | esperado_duplicado | esperado_ids | veredicto |
      | true             | ["INC-1001"] | true               | ["INC-1001"] | yes       |
      | true             | ["INC-1002"] | true               | ["INC-1001"] | no        |
      | false            | []           | true               | ["INC-1001"] | no        |
```

---

### User Story 3 - Validar la estrategia del agente y el cortocircuito (Priority: P1)

Una persona confirma que la corrida agéntica alcanzó la estrategia esperada por caso y que nunca se contó como válida una degradación al respaldo heurístico.

**Why this priority**: Una decisión correcta obtenida por degradación no demuestra que el camino agéntico funcione.

**Independent Test**: Can be fully tested with one short-circuit case, one semantic-agent case, and one fallback output.

**Acceptance Scenarios**:

```gherkin
Scenario: Estrategia esperada por tipo de caso
  Given una salida con strategy "semantic_short_circuit" y una expectativa "semantic_short_circuit"
  And una salida con strategy "langgraph_semantic_agent" y una expectativa "langgraph_semantic_agent"
  And una salida con strategy "heuristic_fallback"
  When se evalúa la estrategia
  Then el veredicto es "yes" para el cortocircuito esperado
  And el veredicto es "yes" para la corrida agéntica esperada
  And el veredicto es "no" para la degradación al respaldo heurístico
```

---

### User Story 4 - Comparar baseline heurístico contra agente en MLflow (Priority: P1)

Una persona ejecuta dos corridas nombradas sobre el mismo dataset y consulta en MLflow y en consola qué detector acierta más.

**Why this priority**: La decisión del hito es comparativa, no una evaluación aislada.

**Independent Test**: Can be fully tested with a local MLflow server: the experiment contains two named runs with their parameters and metrics, and the console prints a comparative summary.

**Acceptance Scenarios**:

```gherkin
Scenario: Dos corridas comparables en el mismo experimento
  Given el servidor MLflow en "http://localhost:5000" y el experimento "incidentops-dedup-evals"
  And el dataset dorado con 8 casos balanceados
  When se ejecuta la evaluación de deduplicación
  Then existen las corridas "dedup_heuristic_baseline" y "dedup_langgraph_agent"
  And cada corrida registra sus parámetros y las métricas de sus scorers
  And la corrida heurística usa el detector por clave de correlación
  And la corrida agéntica usa el detector semántico con verificación
  And la consola imprime el resumen comparativo de métricas por corrida
```

---

### User Story 5 - Ejecución rápida sin juez y con juez opcional (Priority: P2)

Una persona puede correr solo las métricas deterministas para iterar rápido, o incluir el juez de fundamentación cuando quiere evaluar la calidad de la justificación.

**Why this priority**: El juez añade latencia y coste; el bucle de desarrollo necesita una ruta rápida y reproducible.

**Independent Test**: Can be fully tested by comparing a run with `--skip-judge` and a run with the judge enabled.

**Acceptance Scenarios**:

```gherkin
Scenario: Corrida rápida sin juez
  Given el flag "--skip-judge" desactiva el juez
  When se ejecuta la evaluación con "--skip-judge"
  Then las métricas incluyen solo los scorers deterministas
  And no se invoca ningún modelo juez

Scenario: Corrida con juez de fundamentación
  Given el juez evalúa coherencia, síntomas reales y falsos positivos
  And el modelo del juez proviene de "GEMINI_JUDGE_MODEL"
  When se ejecuta la evaluación sin "--skip-judge"
  Then las métricas incluyen el juez "dedup_rationale_groundedness"
  And el juez usa el modelo configurado en "GEMINI_JUDGE_MODEL"
```

---

### Edge Cases

- `EVAL_DATABASE_URL` ausente, vacía, no PostgreSQL o con una base cuyo nombre no termina en `_eval`.
- `EVAL_DATABASE_URL` idéntica a `DATABASE_URL` o a la misma base de aplicación con distinta ortografía.
- `db-eval` no está levantado o el servidor MLflow no responde.
- `GEMINI_API_KEY` ausente, vacía, con valor de plantilla o el proveedor falla durante la verificación; el detector real degrada a `heuristic_fallback`.
- `litellm` no está instalado y se ejecuta sin `--skip-judge`.
- Un incidente canónico falta en `data/sample_incidents.json` o un ID reservado aparece en la lista canónica.
- La salida del detector no incluye `is_duplicate`, `duplicate_of`, `strategy` o `rationale`, o los incluye con tipos inesperados.
- Un caso único (`INC-4102`, `INC-4103`) recupera candidatos semánticos por encima del umbral y no hace cortocircuito: la métrica de estrategia debe reflejarlo como fallo, no ocultarlo.
- `INC-1006` o `INC-1008` se cuelan en el corpus sembrado o en la limpieza de tablas.
- Las tablas `incident_embeddings` o `incidents` aún no existen en `db-eval` en la primera corrida.
- El resumen solicita una métrica que una corrida no produjo (por ejemplo, juez omitido): se muestra como no disponible, sin romper el resumen.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: El arnés de evaluación MUST residir en `evals/` y MUST NOT modificar ningún archivo de `src/`.
- **FR-002**: El dataset dorado MUST estar en `evals/datasets/dedup_golden.json` como arreglo JSON de exactamente 8 casos, 2 por cada categoría `lexical_duplicate`, `paraphrased_duplicate`, `false_positive_trap` y `unique_incident`.
- **FR-003**: Cada caso del dataset MUST tener exactamente las claves `case_id`, `category`, `inputs` y `expectations`; `inputs` MUST tener exactamente `incident_id`, `title`, `raw_text` y `duplicate_group_key`; `expectations` MUST tener exactamente `is_duplicate`, `duplicate_of`, `expected_agent_strategy` y `notes`.
- **FR-004**: Los casos `INC-1006` e `INC-1008` MUST reutilizar los textos reales de `data/sample_incidents.json`; los casos de la práctica guiada de Semana 3 MUST reutilizar sus textos reales; la `duplicate_group_key` de cada caso MUST coincidir con la que produce el motor determinista de triaje para su `raw_text`.
- **FR-005**: El corpus sembrado en `db-eval` MUST contener exactamente los 8 incidentes canónicos `INC-1001`, `INC-1002`, `INC-1003`, `INC-1004`, `INC-1005`, `INC-1007`, `INC-1009` e `INC-1010`, y MUST excluir explícitamente `INC-1006` e `INC-1008`.
- **FR-006**: La preparación del entorno MUST validar que `EVAL_DATABASE_URL` es PostgreSQL, que el nombre de la base termina en `_eval` y que no coincide con `DATABASE_URL`; un valor inválido MUST rechazarse con un error de configuración que no revele credenciales.
- **FR-007**: La preparación del entorno MUST limpiar únicamente las tablas `incident_embeddings` e `incidents` de `db-eval`, si existen, y MUST NOT truncar `sla_policies` ni tocar la base de la aplicación.
- **FR-008**: La preparación MUST ser idempotente: dos ejecuciones consecutivas dejan 8 incidentes y 8 embeddings, sin duplicados.
- **FR-009**: La siembra MUST persistir los 8 incidentes canónicos y, si hay store semántico, indexarlos; una falla de siembra o indexación MUST propagarse en lugar de dejar un corpus parcial silencioso.
- **FR-010**: El scorer `duplicate_decision_exact` MUST devolver `Feedback` con `value="yes"` solo cuando `bool(outputs["is_duplicate"]) == bool(expectations["is_duplicate"])` y `set(outputs["duplicate_of"]) == set(expectations["duplicate_of"])`.
- **FR-011**: El scorer `duplicate_decision_exact` MUST devolver `value="no"` en cualquier otro caso y MUST incluir una `rationale` que indique qué coincidió o qué falló, sin lanzar excepciones ante claves ausentes o valores malformados.
- **FR-012**: El scorer `short_circuit_strategy` MUST devolver `value="no"` cuando `outputs["strategy"]` sea `"heuristic_fallback"`.
- **FR-013**: `short_circuit_strategy` MUST exigir `"semantic_short_circuit"` cuando `expectations["expected_agent_strategy"]` sea `"semantic_short_circuit"` y `"langgraph_semantic_agent"` en cualquier otro caso; MUST devolver `"no"` si la estrategia observada difiere de la exigida.
- **FR-014**: La evaluación MUST exponer `build_dedup_rationale_judge(judge_model: str | None = None)` construido con `make_judge(name="dedup_rationale_groundedness", instructions=..., model=f"gemini:/{model_name}", feedback_value_type=Literal["yes", "no"], generate_rationale_first=True)`.
- **FR-015**: `build_dedup_rationale_judge` MUST leer `GEMINI_JUDGE_MODEL` cuando no reciba `judge_model`, con valor por defecto `gemini-2.5-flash`.
- **FR-016**: Las instrucciones del juez MUST usar únicamente las variables reservadas `{{ inputs }}`, `{{ outputs }}` y `{{ expectations }}`, y MUST evaluar coherencia entre decisión y justificación, citación de síntomas reales sin causas alucinadas y distinción explícita entre falsos positivos y duplicados reales.
- **FR-017**: La evaluación MUST cargar el dataset dorado y entregar a MLflow únicamente `inputs` y `expectations` por fila, sin `case_id` ni `category` dentro de `inputs`.
- **FR-018**: La función de predicción MUST tener los parámetros nombrados `incident_id`, `title`, `raw_text` y `duplicate_group_key`, de modo que MLflow pueda desempaquetar `inputs` con `**inputs`, y MUST devolver al menos `is_duplicate`, `duplicate_of`, `strategy` y `rationale`.
- **FR-019**: La función de predicción MUST normalizar `langgraph_semantic_llm` a `langgraph_semantic_agent` para alinear el vocabulario del adaptador con el dataset, sin modificar `src/`.
- **FR-020**: La evaluación MUST conectarse a `MLFLOW_TRACKING_URI` (por defecto `http://localhost:5000`) y seleccionar el experimento `incidentops-dedup-evals`.
- **FR-021**: La evaluación MUST preparar el entorno aislado de `db-eval` una sola vez antes de las dos corridas, de modo que ambas comparen el mismo corpus limpio.
- **FR-022**: La evaluación MUST ejecutar dos corridas nombradas con `with mlflow.start_run(run_name=...)`: `dedup_heuristic_baseline` con el detector heurístico y `dedup_langgraph_agent` con el detector semántico agéntico.
- **FR-023**: Cada corrida MUST registrar parámetros con `mlflow.log_params(...)` (detector, dataset, número de casos, corpus de evaluación y si el juez está activo) y MUST ejecutar `mlflow.genai.evaluate(...)` con sus scorers.
- **FR-024**: La corrida heurística MUST usar los scorers deterministas; la corrida agéntica MUST añadir el juez de fundamentación cuando no se use `--skip-judge`.
- **FR-025**: El arnés MUST soportar el flag CLI `--skip-judge` para ejecutar solo scorers deterministas y MUST imprimir al final el resumen comparativo de métricas por corrida.
- **FR-026**: Cada predicción MUST crear y cerrar sus propios recursos de lectura en `db-eval` para no compartir una conexión entre hilos de MLflow.
- **FR-027**: La evaluación MUST NOT persistir los incidentes de consulta ni modificar la base de datos de la aplicación.
- **FR-028**: Un fallo de configuración (DSN, credencial, servidor MLflow no disponible o `litellm` ausente con juez activo) MUST producir un mensaje accionable y un código de salida distinto de cero.
- **FR-029**: Los escenarios BDD de esta spec MUST verificarse con pruebas 100 % offline en `tests/` sin servidor MLflow, sin `db-eval`, sin red y sin credenciales reales; las corridas reales contra MLflow quedan como verificación manual documentada.
- **FR-030**: La incorporación de `evals/` MUST ser aditiva: la suite existente de 50 pruebas MUST seguir pasando sin cambios de comportamiento en los contratos previos.

### Key Entities

- **Dataset dorado**: arreglo de 8 casos balanceados con entradas del detector y expectativas de duplicado, estrategia y notas de referencia.
- **Caso dorado**: par de `inputs` (incidente, título, texto y clave de correlación) y `expectations` (decisión, duplicados esperados, estrategia esperada y notas).
- **Corpus de evaluación**: los 8 incidentes canónicos persistidos e indexados en `db-eval`, sin los IDs reservados `INC-1006` e `INC-1008`.
- **Scorer de decisión**: veredicto exacto `yes`/`no` sobre `is_duplicate` y el conjunto `duplicate_of`, con justificación.
- **Scorer de estrategia**: veredicto `yes`/`no` sobre la estrategia observada frente a la esperada, con el fallback como fallo.
- **Juez de fundamentación**: evaluador opcional de la calidad del `rationale` construido con MLflow GenAI y un modelo Gemini.
- **Corrida de evaluación**: registro nombrado en el experimento `incidentops-dedup-evals` con parámetros y métricas de sus scorers.
- **Entorno aislado**: base `db-eval` con guardas de esquema, sufijo `_eval` y no coincidencia con la base de la aplicación.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: El dataset tiene exactamente 8 casos, 2 por categoría, con las claves exactas y 8 `duplicate_group_key` iguales a la salida del motor determinista de triaje.
- **SC-002**: El 100 % de las preparaciones del entorno deja exactamente 8 incidentes y 8 embeddings en `db-eval`, sin `INC-1006` ni `INC-1008`, y nunca toca la base de la aplicación.
- **SC-003**: El 100 % de las comparaciones de decisión con `is_duplicate` y `duplicate_of` exactos devuelve `yes`; cualquier diferencia devuelve `no` con justificación explícita.
- **SC-004**: El 100 % de las salidas con `heuristic_fallback` devuelve `no` en el scorer de estrategia; el cortocircuito y la corrida agéntica esperados devuelven `yes`.
- **SC-005**: Una ejecución completa produce las dos corridas nombradas en `incidentops-dedup-evals` con parámetros y métricas consultables, y la consola muestra su comparación.
- **SC-006**: Con `--skip-judge` no se invoca ningún modelo juez y la corrida termina; sin el flag, la métrica `dedup_rationale_groundedness` está presente.
- **SC-007**: Las guardas de DSN rechazan el 100 % de los valores no PostgreSQL, sin sufijo `_eval` o coincidentes con `DATABASE_URL`.
- **SC-008**: La suite pasa completa (`50/50` pruebas previas sin regresión, más las nuevas pruebas offline) y `src/` permanece sin cambios.

## Assumptions

- Hito 007 se apoya en el arnés de siembra de `evals/seed_corpus.py` ya implementado (`resolve_eval_database_url`, `reset_eval_tables`, `prepare_eval_environment`) y no lo rediseña.
- El adaptador `LangGraphDuplicateDetector` emite `langgraph_semantic_llm`; la spec asume la traducción a `langgraph_semantic_agent` en la capa de evaluación, sin tocar `src/`.
- `mlflow` 3.18.0 y su API GenAI (`scorer`, `make_judge`, `mlflow.genai.evaluate`) están disponibles; el juez con proveedor Gemini requiere `litellm`, que no forma parte de las dependencias actuales.
- Las corridas reales requieren `docker compose --profile eval up -d --wait db-eval mlflow`, `EVAL_DATABASE_URL`, `GEMINI_API_KEY` y `MLFLOW_TRACKING_URI`; `.env` ya los define para el entorno local.
- Las expectativas del dataset son la verdad de referencia del hito; un cambio de modelo o de corpus puede alterar métricas sin invalidar el contrato del arnés.
- Los casos únicos que recuperen candidatos por encima del umbral producirán una estrategia distinta del cortocircuito; se reporta como métrica, no se corrige cambiando `src/` ni el dataset.
- La spec no crea por sí misma pruebas ni código; la trazabilidad BDD se materializa en `tests/test_spec_007_dedup_evals.py`.
