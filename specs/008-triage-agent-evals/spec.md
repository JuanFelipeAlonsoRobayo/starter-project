# Feature Specification: Evaluación comparativa del triaje agéntico con MLflow

**Feature Branch**: `008-triage-agent-evals`

**Created**: 2026-12-06

**Status**: Draft

**Input**: User description: "Queremos evaluar cuantitativamente el desempeño del Agente de Triaje (LangGraphTriageAgent) frente al motor determinista por reglas (RuleBasedTriageClassifier) sobre los incidentes representativos del sistema, midiendo exactitud de severidad, exactitud de equipo, cumplimiento del contrato/estrategia y calidad de la justificación técnica con un juez LLM en nuestro servidor local de MLflow."

## Clarifications

### Session 2026-12-06

- Q: ¿Qué claves tiene cada caso del dataset dorado? → A: Exactamente `case_id`, `inputs` y `expectations`; `inputs` contiene exactamente `incident_id` y `raw_text`; `expectations` contiene exactamente `severity`, `recommended_team`, `expected_agent_strategy` y `notes`.
- Q: ¿Qué estrategia esperada declaran los 10 casos? → A: `"langgraph_agent"` para todos; `"heuristic"` (baseline por reglas) y `"heuristic_fallback"` (degradación automática) se consideran incumplimientos del contrato agéntico y el scorer debe detectarlos y explicarlos.
- Q: ¿Cómo se miden las dos corridas si comparten dataset? → A: Las tres métricas deterministas se calculan en ambas corridas; la métrica de estrategia mide cumplimiento del contrato agéntico y por eso el baseline, al emitir `"heuristic"`, no la satisface. El juez de justificación se aplica a ambas cuando está activo, para comparar calidad con el mismo criterio.
- Q: ¿Qué modelo usa el juez por defecto? → A: `GEMINI_JUDGE_MODEL` cuando se define con valor no vacío; si no, la constante `DEFAULT_JUDGE_MODEL` del módulo de scorers, `gemini-3.5-flash-lite`, coherente con `.env.example` y con el arnés de deduplicación; el valor se usa como `gemini:/<modelo>`.
- Q: ¿Qué firmas reales tienen los clasificadores evaluados? → A: Ambos implementan `classify(incident_id: str, raw_text: str) -> TriageResult`; `RuleBasedTriageClassifier(strategy: str = "heuristic")` sólo acepta `"heuristic"` o `"heuristic_fallback"` y normaliza cualquier otro valor a `"heuristic"`; `LangGraphTriageAgent(semantic_store=None, fallback=None, reason_runnable=None, semantic_limit=3, min_similarity=0.45, only_open=False)` inyecta por defecto `RuleBasedTriageClassifier(strategy="heuristic_fallback")` como respaldo. El arnés sólo usa el contrato público, nunca nodos privados ni `src/`.
- Q: ¿Qué comportamiento exacto tiene `--skip-judge`? → A: es un modo *preflight/diagnóstico*: omite por completo la construcción y ejecución de `triage_rationale_quality`, no exige `litellm` ni resuelve `GEMINI_JUDGE_MODEL`, conserva las tres métricas deterministas en ambas corridas, muestra la métrica del juez como no disponible y termina con éxito. No omite la corrida agéntica ni exime de `GEMINI_API_KEY`. No sustituye la evaluación completa con juez que exige el Principio VI de la constitución: la evidencia de evaluación del hito es la corrida sin el flag.
- Q: ¿Cómo se verifica el escenario de dos corridas sin infraestructura en la suite? → A: La suite automatizada usa dobles de MLflow y de la preparación de `db-eval` para verificar que se solicitan las dos corridas nombradas, el mismo experimento y que `src/` no se escribe; la corrida real contra MLflow y `db-eval` queda como verificación manual reproducible.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Validar el dataset dorado antes de medir (Priority: P1)

Una persona del equipo de calidad confirma que el dataset de referencia contiene exactamente los 10 casos representativos del sistema, con severidad y equipo esperados, y que cubre todas las severidades y todos los equipos válidos antes de ejecutar cualquier evaluación.

**Why this priority**: Sin un dataset completo y balanceado, las métricas comparativas no representan el comportamiento del triaje.

**Independent Test**: Can be fully tested by loading the golden dataset and checking its ten cases, expected literals, and coverage.

**Acceptance Scenarios**:

```gherkin
Scenario: Dataset dorado completo y con cobertura de dominio
  Given el dataset dorado en "evals/datasets/triage_golden.json"
  When se valida su estructura y cobertura
  Then contiene exactamente 10 casos identificados de "TRIAGE-01" a "TRIAGE-10"
  And cada caso declara entrada, severidad, equipo, estrategia esperada y notas
  And las severidades esperadas cubren "P0", "P1", "P2" y "P3"
  And los equipos esperados cubren "Backend-Core", "Platform-SRE", "Data-DBA" y "Security-IAM"
  And los 10 casos declaran la estrategia esperada "langgraph_agent"
  And no hay identificadores de caso duplicados ni casos faltantes
```

---

### User Story 2 - Medir exactitud de severidad y equipo (Priority: P1)

Una persona compara la severidad y el equipo responsable de cada salida con la verdad de referencia y obtiene un veredicto explícito de acierto o fallo, con justificación legible.

**Why this priority**: Son las dos métricas primarias del hito y permiten afirmar cuantitativamente si el agente clasifica mejor que el baseline.

**Independent Test**: Can be fully tested by scoring matching and mismatching severity and team outputs against the same expectations.

**Acceptance Scenarios**:

```gherkin
Scenario Outline: Veredicto exacto de severidad y equipo
  Given una salida con severity "<salida_severidad>" y recommended_team "<salida_equipo>"
  And una expectativa con severity "<esperado_severidad>" y recommended_team "<esperado_equipo>"
  When se evalúan la severidad y el equipo
  Then severity_exact_match devuelve "<veredicto_severidad>"
  And team_exact_match devuelve "<veredicto_equipo>"

    Examples:
      | salida_severidad | salida_equipo | esperado_severidad | esperado_equipo | veredicto_severidad | veredicto_equipo |
      | P0               | Backend-Core  | P0                 | Backend-Core    | yes                 | yes              |
      | P1               | Backend-Core  | P0                 | Backend-Core    | no                  | yes              |
      | P0               | Data-DBA      | P0                 | Backend-Core    | yes                 | no               |
```

---

### User Story 3 - Detectar incumplimientos del contrato y degradaciones (Priority: P1)

Una persona verifica que la salida respeta los literales de dominio y que la corrida agéntica alcanzó realmente la estrategia esperada, sin contar como válida una clasificación degradada al baseline o al respaldo.

**Why this priority**: Una severidad correcta obtenida por degradación no demuestra que el camino agéntico cumpla el contrato.

**Independent Test**: Can be fully tested with one valid agent output, one baseline output, one fallback output, one invalid severity, and one invalid team.

**Acceptance Scenarios**:

```gherkin
Scenario Outline: Contrato de dominio y estrategia del agente
  Given una salida con severity "<severity>", recommended_team "<equipo>" y strategy "<strategy>"
  And una expectativa con severity "P0", recommended_team "Backend-Core" y expected_agent_strategy "langgraph_agent"
  When se evalúa el contrato de dominio y la estrategia
  Then domain_contract_and_strategy devuelve "<veredicto>"
  And la justificación identifica "<motivo>"

    Examples:
      | severity | equipo        | strategy           | veredicto | motivo                          |
      | P0       | Backend-Core  | langgraph_agent    | yes       | contrato agéntico completo      |
      | P0       | Backend-Core  | heuristic          | no        | baseline por reglas             |
      | P0       | Backend-Core  | heuristic_fallback | no        | degradación al respaldo         |
      | P5       | Backend-Core  | langgraph_agent    | no        | severidad fuera del dominio     |
      | P0       | Platform-QA   | langgraph_agent    | no        | equipo fuera del dominio        |
```

---

### User Story 4 - Juzgar la calidad de la justificación técnica (Priority: P2)

Una persona evalúa si la justificación de la clasificación es coherente con la salida, cita síntomas reales del reporte y no inventa causas ni identificadores, usando un juez LLM configurable.

**Why this priority**: La exactitud numérica no mide por sí sola la utilidad de la explicación para el equipo responsable.

**Independent Test**: Can be fully tested offline by constructing the judge and checking its contract without invoking any model.

**Acceptance Scenarios**:

```gherkin
Scenario: Construcción offline del juez de calidad de justificación
  Given el modelo de juez "gemini-3.5-flash-lite"
  And no se realiza ninguna llamada de red durante la construcción
  When se construye el juez "triage_rationale_quality"
  Then su modelo es "gemini:/gemini-3.5-flash-lite"
  And su veredicto solo admite "yes" o "no"
  And genera primero la justificación de su veredicto
  And sus instrucciones usan únicamente {{ inputs }}, {{ outputs }} y {{ expectations }}
```

---

### User Story 5 - Comparar baseline y agente en el servidor local (Priority: P1)

Una persona ejecuta dos corridas nombradas y comparables sobre el mismo dataset en el servidor local de MLflow, con el entorno de evaluación aislado, y consulta qué clasificador obtiene mejores métricas sin alterar la aplicación.

**Why this priority**: La decisión del hito es comparativa; una evaluación aislada no permite afirmar si el agente supera al baseline.

**Independent Test**: Can be fully tested offline with doubles for MLflow and the isolated environment, checking that both named runs are requested and that no source file is written; the real run is a documented manual verification.

**Acceptance Scenarios**:

```gherkin
Scenario: Dos corridas comparables sobre el entorno aislado
  Given el experimento "incidentops-triage-evals" en el servidor local de MLflow
  And el entorno de evaluación preparado sobre la base aislada "db-eval"
  And el dataset dorado de 10 casos
  When se ejecuta la evaluación comparativa
  Then existen las corridas "triage_rules_baseline" y "triage_langgraph_agent"
  And la corrida "triage_rules_baseline" clasifica con el motor determinista por reglas
  And la corrida "triage_langgraph_agent" clasifica con el agente LangGraph
  And cada corrida registra sus parámetros y las métricas de sus scorers
  And la consola imprime el resumen comparativo por corrida
  And la base operativa "db" no se lee, no se escribe y no se trunca
  And ningún archivo de "src/" se modifica
```

---

### Edge Cases

- El dataset no existe, no es un arreglo JSON, tiene menos o más de 10 casos, repite un `case_id` o le falta una clave obligatoria.
- Un caso declara severidad o equipo fuera de `P0`–`P3` y de los cuatro equipos válidos; la validación estructural debe rechazarlo antes de evaluar.
- Una salida no incluye `severity`, `recommended_team`, `strategy` o `rationale`, o los incluye con tipos inesperados; los scorers devuelven `"no"` con justificación, sin lanzar excepciones.
- La estrategia observada es `"heuristic"` (baseline), `"heuristic_fallback"` (degradación), desconocida, vacía o con espacios y mayúsculas inesperadas; el contrato se considera incumplido.
- `GEMINI_JUDGE_MODEL` está vacío o contiene un valor de plantilla; se usa el modelo por defecto o se informa un error accionable, sin traceback opaco.
- `litellm` no está disponible y el juez está activo; `--skip-judge` debe seguir permitiendo la corrida determinista.
- `GEMINI_API_KEY` falta, está vacía o conserva el valor de plantilla; el runner rechaza la ejecución antes de medir en lugar de presentar una corrida agéntica degradada.
- `MLFLOW_TRACKING_URI` no responde o el experimento no puede crearse; la corrida termina con un error accionable y código de salida distinto de cero.
- `db-eval` no está disponible, `EVAL_DATABASE_URL` no termina en `_eval` o coincide con la base de aplicación; la preparación se rechaza sin tocar `db`.
- La primera corrida falla después de registrarse; no se debe presentar una comparación parcial como si ambas corridas hubieran terminado.
- Una métrica del juez no existe porque se ejecutó con `--skip-judge`; el resumen la muestra como no disponible sin romper la comparación.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Todo el arnés de evaluación MUST residir en `evals/` y MUST NOT crear, modificar ni eliminar archivos de `src/`; los tres scorers deterministas y la fábrica del juez MUST residir en `evals/scorers/triage_scorers.py`.
- **FR-002**: El dataset dorado MUST estar en `evals/datasets/triage_golden.json` como arreglo JSON de exactamente 10 casos, con `case_id` de `TRIAGE-01` a `TRIAGE-10`, sin duplicados ni faltantes.
- **FR-003**: Cada caso MUST tener exactamente las claves `case_id`, `inputs` y `expectations`; `inputs` MUST contener exactamente las claves de texto `incident_id` y `raw_text`, sin `title` ni otros campos; `expectations` MUST contener exactamente `severity` (literal `P0`–`P3`), `recommended_team` (uno de los cuatro equipos válidos), `expected_agent_strategy` (literal `"langgraph_agent"`) y `notes` (texto libre de referencia que ningún scorer evalúa).
- **FR-004**: Los 10 casos MUST corresponder exactamente a esta verdad de referencia:

  | Caso | incident_id | Reporte representativo | Severidad esperada | Equipo esperado |
  | --- | --- | --- | --- | --- |
  | `TRIAGE-01` | `INC-1001` | HTTP 502 del gateway de pagos con tarjeta | `P0` | `Backend-Core` |
  | `TRIAGE-02` | `INC-1002` | Cuenta bloqueada con la expresión "hoy mismo" | `P2` | `Security-IAM` |
  | `TRIAGE-03` | `INC-1003` | Dashboard de reportes tarda 4.5 s con más de 10.000 órdenes | `P2` | `Backend-Core` |
  | `TRIAGE-04` | `INC-1004` | Cambio estético del color del botón de exportar CSV | `P3` | `Backend-Core` |
  | `TRIAGE-05` | `INC-1005` | PostgreSQL primario al 94 % de conexiones con timeouts | `P1` | `Data-DBA` |
  | `TRIAGE-06` | `INC-1007` | Fuga entre empresas al alterar `company_id` en la URL del PDF (IDOR) | `P0` | `Security-IAM` |
  | `TRIAGE-07` | `INC-1010` | Rotación programada de certificado TLS en staging | `P3` | `Platform-SRE` |
  | `TRIAGE-08` | `INC-e1950a68` | Usuarios sin poder finalizar compras con tarjeta en checkout, facturación caída sin "502" (Caso 2 de Semana 3) | `P0` | `Backend-Core` |
  | `TRIAGE-09` | `INC-LIVE-5` | Sigue fallando el cobro en el carrito retail, mismo síntoma en checkout y similitud histórica en `pgvector` (Caso 5 de Semana 3) | `P0` | `Backend-Core` |
  | `TRIAGE-10` | `INC-1100` | Controlador Ingress de Kubernetes en producción con timeouts en el 35 % de las peticiones | `P1` | `Platform-SRE` |

- **FR-005**: Los casos `TRIAGE-01` a `TRIAGE-07` MUST reutilizar los textos reales de `data/sample_incidents.json` para `INC-1001`, `INC-1002`, `INC-1003`, `INC-1004`, `INC-1005`, `INC-1007` e `INC-1010`; los casos `TRIAGE-08` y `TRIAGE-09` MUST conservar los reportes de los casos 2 y 5 de Semana 3; `TRIAGE-10` MUST ser un caso nuevo de borde.
- **FR-006**: Las expectativas MUST cubrir las cuatro severidades `P0`–`P3` y los cuatro equipos `Backend-Core`, `Platform-SRE`, `Data-DBA` y `Security-IAM`.
- **FR-007**: Los 10 casos MUST declarar `expected_agent_strategy` igual a `"langgraph_agent"`.
- **FR-008**: La carga del dataset MUST validar estructura, número de casos, unicidad y literales, y MUST entregar a MLflow únicamente `inputs` y `expectations` por fila, sin `case_id` ni `notes` dentro de `inputs`.
- **FR-009**: El scorer `severity_exact_match` MUST devolver un veredicto `"yes"` solo cuando la severidad observada sea exactamente igual a la esperada y pertenezca a `P0`–`P3`; en cualquier otro caso MUST devolver `"no"` con una justificación que muestre lo observado y lo esperado.
- **FR-010**: El scorer `team_exact_match` MUST devolver un veredicto `"yes"` solo cuando el equipo observado sea exactamente igual al esperado y pertenezca a `Backend-Core`, `Platform-SRE`, `Data-DBA` o `Security-IAM`; en cualquier otro caso MUST devolver `"no"` con una justificación que muestre lo observado y lo esperado.
- **FR-011**: El scorer `domain_contract_and_strategy` MUST validar conjuntamente que la severidad esté en `P0`–`P3`, que el equipo esté entre los cuatro válidos y que la estrategia observada sea exactamente `expectations["expected_agent_strategy"]`.
- **FR-012**: `domain_contract_and_strategy` MUST devolver `"no"` cuando la estrategia sea `"heuristic"` (baseline) o `"heuristic_fallback"` (degradación), aunque severidad y equipo coincidan, y su justificación MUST identificar si el fallo es de literal, de equipo o de estrategia.
- **FR-013**: Los tres scorers deterministas MUST devolver `Feedback` con el nombre del scorer, valor `"yes"`/`"no"` y `rationale`, y MUST NOT lanzar excepciones ante claves ausentes, valores nulos o tipos inesperados.
- **FR-014**: La evaluación MUST exponer `build_triage_rationale_judge(judge_model: str | None = None)` construido con `make_judge(name="triage_rationale_quality", instructions=..., model=f"gemini:/{model_name}", feedback_value_type=Literal["yes", "no"], generate_rationale_first=True)`.
- **FR-015**: `build_triage_rationale_judge` MUST leer `GEMINI_JUDGE_MODEL` cuando no reciba `judge_model`; si la variable no está definida o está vacía, MUST usar `gemini-3.5-flash-lite`.
- **FR-016**: Las instrucciones del juez MUST usar únicamente las variables reservadas `{{ inputs }}`, `{{ outputs }}` y `{{ expectations }}`, y MUST evaluar coherencia entre decisión y justificación, citación de síntomas reales del reporte, ausencia de causas o identificadores inventados y distinción entre severidad justificada y gravedad aparente.
- **FR-017**: La construcción del juez MUST ser 100 % offline: no debe resolver ni invocar el modelo, abrir red ni requerir credenciales en el momento de construir el objeto.
- **FR-018**: El runner `evals/run_triage_eval.py` MUST usar el experimento `incidentops-triage-evals` y conectarse a `MLFLOW_TRACKING_URI`, con valor por defecto `http://localhost:5000`.
- **FR-019**: El runner MUST preparar el entorno aislado de `db-eval` una sola vez antes de las corridas mediante `prepare_eval_environment()`, de modo que ambas comparen el mismo corpus.
- **FR-020**: El runner MUST ejecutar exactamente dos corridas nombradas con `mlflow.start_run(run_name=...)`: `triage_rules_baseline` con `RuleBasedTriageClassifier(strategy="heuristic")` y `triage_langgraph_agent` con `LangGraphTriageAgent(semantic_store=PgVectorIncidentSemanticStore(dsn=eval_dsn), fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback"))`; ambas corridas invocan exclusivamente `classify(incident_id, raw_text)` y no acceden a nodos privados del agente.
- **FR-021**: Cada corrida MUST registrar parámetros con `mlflow.log_params(...)` (clasificador, dataset, número de casos, entorno de evaluación y si el juez está activo) y MUST ejecutar `mlflow.genai.evaluate(...)` con sus scorers.
- **FR-022**: Ambas corridas MUST calcular los tres scorers deterministas; cuando el juez esté activo, ambas MUST calcular también `triage_rationale_quality` para comparar la calidad de la justificación con el mismo criterio.
- **FR-023**: La función de predicción MUST aceptar los parámetros `incident_id` y `raw_text` desempaquetados desde `inputs`, MUST usar el clasificador de la corrida y MUST devolver al menos `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale` y `strategy`.
- **FR-024**: El runner MUST soportar el flag CLI `--skip-judge` como modo *preflight/diagnóstico*; con él, MUST omitir la construcción y ejecución del juez, no invocar ningún modelo, no exigir `litellm` ni resolver `GEMINI_JUDGE_MODEL`, conservar los tres scorers deterministas en ambas corridas y mostrar `triage_rationale_quality` como no disponible; sin el flag, MUST exigir `litellm` y construir el juez con el modelo resuelto. El flag no altera las dos corridas ni exime de `GEMINI_API_KEY`, y no sustituye la evaluación completa con juez exigida por el Principio VI de la constitución.
- **FR-025**: El runner MUST imprimir al final un resumen comparativo por corrida con las métricas disponibles y MUST marcar como no disponible la métrica del juez omitida.
- **FR-026**: La evaluación MUST NOT leer, escribir ni truncar la base operativa `db`; solo puede usar el entorno aislado de evaluación y MUST fallar con un mensaje accionable si `EVAL_DATABASE_URL` no termina en `_eval` o coincide con `DATABASE_URL`.
- **FR-027**: Un fallo de configuración o de infraestructura (dataset inválido, `db-eval` no disponible, MLflow no disponible, juez activo sin soporte) MUST producir un mensaje accionable y un código de salida distinto de cero, sin dejar una comparación parcial presentada como completa.
- **FR-028**: Los cinco escenarios BDD de esta spec MUST verificarse con pruebas 100 % offline en `tests/`, con dobles de MLflow, de la preparación de `db-eval` y del proveedor LLM; no se admite red, credenciales, servidor MLflow ni contenedores reales en la suite automatizada.
- **FR-029**: La incorporación de `evals/` MUST ser aditiva: la suite existente MUST seguir pasando sin cambios de comportamiento en contratos previos y `src/` MUST permanecer sin cambios.
- **FR-030**: Los nombres técnicos de contrato (`triage_golden.json`, `triage_scorers.py`, `severity_exact_match`, `team_exact_match`, `domain_contract_and_strategy`, `triage_rationale_quality`, `build_triage_rationale_judge`, `run_triage_eval.py`, `incidentops-triage-evals`, `triage_rules_baseline`, `triage_langgraph_agent`, `GEMINI_JUDGE_MODEL`, `prepare_eval_environment`, `--skip-judge`) son requisitos explícitos de esta spec, no detalles adicionales de implementación.
- **FR-031**: `RuleBasedTriageClassifier` MUST exponer `strategy="heuristic"` en la corrida baseline y `strategy="heuristic_fallback"` cuando el agente degrade; su constructor `RuleBasedTriageClassifier(strategy: str = "heuristic")` MUST aceptar sólo `"heuristic"` y `"heuristic_fallback"`, normalizando cualquier otro valor a `"heuristic"`; la corrida agéntica válida MUST exponer `strategy="langgraph_agent"`.
- **FR-032**: Ningún scorer ni el runner MUST normalizar severidades, equipos o estrategias para ocultar diferencias: la comparación es exacta sobre los literales del contrato.
- **FR-033**: El runner MUST exigir una `GEMINI_API_KEY` no vacía y distinta del valor de plantilla `tu_api_key_de_google_ai_studio` antes de ejecutar las dos corridas; si falta, MUST fallar con un mensaje accionable y código de salida distinto de cero, sin presentar una corrida agéntica degradada como comparación válida.

### Key Entities

- **Caso dorado**: reporte representativo con identificador, texto, severidad esperada, equipo esperado, estrategia esperada y notas de referencia.
- **Dataset dorado**: arreglo de 10 casos que cubre las cuatro severidades y los cuatro equipos válidos.
- **Scorer de severidad**: veredicto exacto `yes`/`no` entre la severidad observada y la esperada, con justificación.
- **Scorer de equipo**: veredicto exacto `yes`/`no` entre el equipo observado y el esperado, con justificación.
- **Scorer de contrato y estrategia**: veredicto conjunto sobre literales de dominio y estrategia observada frente a la esperada, que distingue baseline, fallback e incumplimientos de literal.
- **Juez de justificación**: evaluador opcional `triage_rationale_quality` construido con MLflow GenAI y un modelo Gemini parametrizable.
- **Corrida de evaluación**: registro nombrado en el experimento `incidentops-triage-evals` con parámetros y métricas de sus scorers.
- **Entorno aislado**: base `db-eval` preparada para la evaluación, separada de la base operativa `db`.
- **Clasificador evaluado**: motor determinista por reglas o agente LangGraph, invocado a través de su contrato público sin modificarlo.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: El dataset contiene exactamente 10 casos, con los 10 identificadores esperados, cobertura del 100 % de `P0`–`P3` y de los cuatro equipos, y sin claves faltantes ni duplicadas.
- **SC-002**: El 100 % de las comparaciones exactas de severidad y equipo devuelve `yes` cuando coinciden y `no` con justificación cuando difieren.
- **SC-003**: El 100 % de las salidas con severidad o equipo inválido, estrategia baseline `"heuristic"` o degradación `"heuristic_fallback"` devuelve `no` en `domain_contract_and_strategy`, identificando el motivo.
- **SC-004**: El juez `triage_rationale_quality` se construye offline con modelo `gemini:/<modelo>`, veredicto `yes`/`no`, justificación primero y solo las tres variables reservadas.
- **SC-005**: Una ejecución completa produce las dos corridas nombradas en `incidentops-triage-evals`, con parámetros y métricas consultables, y la consola muestra su comparación.
- **SC-006**: Con `--skip-judge` no se invoca ningún modelo juez, no se exige `litellm` y ambas corridas deterministas terminan; sin el flag, la métrica `triage_rationale_quality` está presente en ambas corridas.
- **SC-007**: El 100 % de las ejecuciones deja la base operativa `db` sin lecturas, escrituras ni truncados, y `src/` sin archivos modificados.
- **SC-008**: Los cinco escenarios BDD se verifican en una suite automatizada 100 % offline, y la suite previa sigue pasando sin regresión.

## Assumptions

- Hito 007 se apoya en ADR-007 y en el principio VI de la constitución: la evaluación vive en `evals/`, usa contenedores `profiles: ["eval"]` y no acopla `src/domain/` ni `src/application/`.
- `RuleBasedTriageClassifier` y `LangGraphTriageAgent` ya existen, implementan el mismo contrato de clasificación y emiten `strategy` con los valores `"heuristic"`, `"langgraph_agent"` y `"heuristic_fallback"`.
- El contrato de clasificación recibe `incident_id` y `raw_text`; el dataset no incluye `title` ni otros campos que el puerto no acepte.
- Los identificadores `INC-e1950a68` y `INC-LIVE-5` congelan los casos 2 y 5 de Semana 3 registrados en `TRIAGE_AGENT_LOG.md`; `INC-1100` es el identificador del nuevo caso de borde.
- `prepare_eval_environment()` y las guardas de `EVAL_DATABASE_URL` ya existen en el arnés de evaluación y se reutilizan sin rediseñarlas.
- MLflow 3.18.0 y su API GenAI (`scorer`, `make_judge`, `mlflow.genai.evaluate`) están disponibles; el juez con proveedor Gemini requiere `litellm`, ya presente en el grupo de desarrollo.
- El modelo por defecto del juez es `gemini-3.5-flash-lite`, coherente con `.env.example` y con el arnés de deduplicación existente.
- Las corridas reales requieren el perfil `eval` levantado, `EVAL_DATABASE_URL`, `GEMINI_API_KEY` y `MLFLOW_TRACKING_URI`; la suite automatizada no depende de ellos.
- Las expectativas del dataset son la verdad de referencia del hito; un cambio de modelo o de corpus puede alterar las métricas sin invalidar el contrato del arnés.
- La spec no crea por sí misma pruebas ni código; la trazabilidad BDD se materializa en `tests/test_week4_triage_evals.py`.
