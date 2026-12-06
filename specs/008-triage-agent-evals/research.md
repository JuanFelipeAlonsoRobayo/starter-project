# Research — Evaluación comparativa del triaje agéntico

**Feature**: Hito 007, `specs/008-triage-agent-evals/spec.md`
**Date**: 2026-12-06

No hay `[NEEDS CLARIFICATION]`. La investigación se resolvió contra la constitución, ADR-007, la spec y el código existente.

## R1. Esquema del dataset dorado

- **Decision**: `evals/datasets/triage_golden.json` es un arreglo de exactamente 10 objetos con `case_id`, `inputs` y `expectations`. `inputs` tiene exactamente `incident_id` y `raw_text`; `expectations` tiene exactamente `severity`, `recommended_team`, `expected_agent_strategy` y `notes`.
- **Rationale**: coincide con `TriageClassifierPort.classify(incident_id, raw_text)`, que no acepta `title` ni otros campos. La separación entrada/expectativa permite entregar a MLflow `inputs` y `expectations` sin filtrar metadatos de caso. `notes` documenta la intención del caso y no se evalúa.
- **Alternatives considered**: incluir `title` (rechazado: el puerto no lo recibe); incluir `category` (rechazado: no aporta a estas métricas y complica el contrato); anidar `expected_agent_strategy` en una sección distinta (rechazado: rompe la simetría con los demás scorers).

## R2. Contenido y cobertura del dataset

- **Decision**: los 10 casos `TRIAGE-01`–`TRIAGE-10` usan la verdad de referencia de la spec: P0 (01, 06, 08, 09), P1 (05, 10), P2 (02, 03) y P3 (04, 07); equipos `Backend-Core`, `Security-IAM`, `Data-DBA` y `Platform-SRE`. Los casos 01–07 reutilizan textos reales de `data/sample_incidents.json`; 08 y 09 conservan los casos 2 y 5 de Semana 3; 10 es un borde nuevo de Ingress.
- **Rationale**: garantiza cobertura de las cuatro severidades y los cuatro equipos, incluye paráfrasis y trampas de urgencia subjetiva, y permite comparar el baseline determinista con el agente sobre el mismo corpus.
- **Alternatives considered**: dataset sintético sin relación con el historial real (rechazado: no representa el sistema); sólo casos canónicos (rechazado: no cubre paráfrasis ni borde de infraestructura); más de 10 casos (rechazado: el hito fija 10).

## R3. Invocación real de los clasificadores

- **Decision**: el runner usa `RuleBasedTriageClassifier(strategy="heuristic")` para la corrida baseline y `LangGraphTriageAgent(semantic_store=PgVectorIncidentSemanticStore(dsn=eval_dsn), fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback"))` para la agéntica. Ambos se invocan sólo mediante `classify(incident_id, raw_text)`.
- **Rationale**: son las firmas reales de `src/adapters/outbound/langgraph_triage_agent.py`. `RuleBasedTriageClassifier` acepta únicamente `"heuristic"` y `"heuristic_fallback"`; `LangGraphTriageAgent` inyecta por defecto el fallback determinista si no se le pasa uno. No se accede a `_retrieve_similar_incidents`, `_reason_triage` ni `_fallback_rule_based`, y no se modifica `src/`.
- **Alternatives considered**: construir el agente sin `semantic_store` (rechazado: el caso 09 depende de similitud histórica y el hito la declara); usar los nodos privados (rechazado: acopla la evaluación a detalles internos); duplicar las reglas deterministas en `evals/` (rechazado: viola el Principio VI y falsea la comparación).

## R4. Orquestación de las dos corridas

- **Decision**: `evals/run_triage_eval.py` define el experimento `incidentops-triage-evals`, prepara `db-eval` una sola vez con `prepare_eval_environment()`, y ejecuta con `mlflow.start_run(run_name=...)` las corridas `triage_rules_baseline` y `triage_langgraph_agent`. Cada corrida registra parámetros con `mlflow.log_params(...)` y ejecuta `mlflow.genai.evaluate(...)` sobre el mismo dataset.
- **Rationale**: el mismo corpus y el mismo dataset hacen comparables las métricas. La preparación única evita que la segunda corrida vea un corpus distinto. El patrón ya está probado en `evals/run_dedup_eval.py`.
- **Alternatives considered**: una sola corrida con ambos clasificadores (rechazado: MLflow no separa métricas por clasificador con claridad); preparar el entorno por corrida (rechazado: introduce variación y duplica trabajo); reutilizar el experimento de deduplicación (rechazado: mezcla hitos y métricas).

## R5. Scorers deterministas

- **Decision**: `severity_exact_match` y `team_exact_match` comparan igualdad exacta y devuelven `Feedback(name=<scorer>, value="yes"|"no", rationale=...)`. `domain_contract_and_strategy` valida simultáneamente `severity` en `P0`–`P3`, `recommended_team` en los cuatro equipos y `strategy == expected_agent_strategy`; devuelve `no` si la estrategia es `"heuristic"` o `"heuristic_fallback"`, explicando el motivo.
- **Rationale**: la exactitud es el contrato del hito y evita normalizaciones que oculten diferencias. La tercera métrica distingue una clasificación correcta del baseline de una respuesta agéntica válida. Los tres son tolerantes a claves ausentes o malformadas: fallo observable, no excepción.
- **Alternatives considered**: comparación case-insensitive (rechazado: los literales de dominio son exactos); una métrica combinada de severidad/equipo (rechazado: impide diagnosticar qué falló); marcar el fallback como `yes` si acierta severidad (rechazado: oculta la degradación que el hito quiere medir).

## R6. Juez de calidad de justificación

- **Decision**: `build_triage_rationale_judge(judge_model=None)` usa `make_judge(name="triage_rationale_quality", instructions=..., model=f"gemini:/{model_name}", feedback_value_type=Literal["yes", "no"], generate_rationale_first=True)`. El modelo se toma de `GEMINI_JUDGE_MODEL` si no está vacío; si no, `gemini-3.5-flash-lite`. Las instrucciones usan exclusivamente `{{ inputs }}`, `{{ outputs }}` y `{{ expectations }}`.
- **Rationale**: permite comparar la calidad de la explicación del baseline y del agente con el mismo criterio, sin acoplar `src/` al juez. El modelo por defecto coincide con `.env.example` y con `DEFAULT_JUDGE_MODEL` del arnés de deduplicación. La construcción no invoca el modelo ni requiere red.
- **Alternatives considered**: juez sólo en la corrida agéntica (rechazado: impide comparar calidad con el baseline); modelo fijo sin variable de entorno (rechazado: la spec exige parametrización); proveedor distinto de Gemini (rechazado: no hay credencial ni integración local equivalentes).

## R7. Comportamiento de `--skip-judge`

- **Decision**: con `--skip-judge` el runner no construye ni ejecuta `triage_rationale_quality`, no exige `litellm` ni resuelve `GEMINI_JUDGE_MODEL`, conserva los tres scorers deterministas en ambas corridas y muestra la métrica del juez como no disponible. Sin el flag, exige `litellm` y construye el juez. El flag no omite la corrida agéntica ni exime de `GEMINI_API_KEY`.
- **Rationale**: permite iterar rápido sin coste de cuota sin cambiar el contrato de las dos corridas; el agente sigue necesitando proveedor para medirse. Coincide con el patrón de `run_dedup_eval.py`.
- **Alternatives considered**: `--skip-judge` que también omita la corrida agéntica (rechazado: deja de ser una comparación); permitir juez sin `litellm` (rechazado: falla con un traceback opaco); usar un juez local simulado en producción (rechazado: no mide calidad real).

## R8. Pruebas 100 % offline y ausencia de escritura en `src/`

**Nombre del archivo**: la spec menciona `tests/test_spec_008_triage_evals.py` en su última asunción; la planificación adopta `tests/test_week4_triage_evals.py`, solicitado explícitamente y alineado con `tests/test_week4_dedup_evals.py`. El contenido y la trazabilidad BDD son idénticos; no se modifica la spec en esta fase.


- **Decision**: `tests/test_week4_triage_evals.py` contiene cinco funciones `test_bdd_*`, una por escenario, con `Scenario Outline` parametrizado donde aplica. Sustituye por dobles `mlflow.set_tracking_uri`, `mlflow.set_experiment`, `mlflow.start_run`, `mlflow.log_params`, `mlflow.genai.evaluate`, `prepare_eval_environment()`, los clasificadores y `make_judge`. Verifica además que `src/` no cambia (huella de archivos antes/después) durante la orquestación simulada.
- **Rationale**: cumple los Principios V y VI: los escenarios son el contrato y la evidencia no depende de proveedores, contenedores ni credenciales. La comprobación de `src/` convierte la restricción del hito en una aserción.
- **Alternatives considered**: pruebas de integración contra MLflow real (rechazado: no son offline ni reproducibles en CI local); mock global de red (rechazado: oculta dependencias accidentales); confiar sólo en revisión manual de `git status` (rechazado: no es una prueba).

## R9. Aislamiento y errores operativos

- **Decision**: la corrida real sólo usa `EVAL_DATABASE_URL` (sufijo `_eval`, distinto de `DATABASE_URL`) y contenedores `profiles: ["eval"]`. El runner exige `GEMINI_API_KEY` válida antes de las corridas y devuelve código distinto de cero con mensaje accionable ante configuración inválida, MLflow o `db-eval` no disponibles, `litellm` ausente con juez activo, o dataset inválido. Nunca presenta una comparación parcial como completa.
- **Rationale**: cumple ADR-007 y el Principio VI sin tocar la base operativa. El fallo rápido evita medir una corrida agéntica degradada por falta de credencial.
- **Alternatives considered**: permitir la corrida sin clave y medir el fallback (rechazado: confunde ausencia de proveedor con calidad del agente); usar `DATABASE_URL` (rechazado: riesgo para datos operativos); continuar tras un fallo de una corrida (rechazado: comparación inválida).

## R10. Conjunto exacto de archivos

- **Decision**: sólo se crean `evals/datasets/triage_golden.json`, `evals/scorers/triage_scorers.py`, `evals/run_triage_eval.py` y `tests/test_week4_triage_evals.py`. `evals/scorers/__init__.py` no se modifica; los imports son directos al módulo nuevo. `evals/seed_corpus.py`, `docker-compose.yml`, Ruff y `src/` quedan intactos.
- **Rationale**: respeta la instrucción explícita de planificación y minimiza el diff. El import directo evita un cambio adicional no solicitado.
- **Alternatives considered**: exportar los nuevos scorers desde `evals/scorers/__init__.py` (rechazado: quinto archivo modificado); añadir un módulo de utilidades compartidas (rechazado: no es necesario para 10 casos); tocar `src/` para exponer helpers (rechazado: viola el Principio VI).

## R11. Nombres canónicos y consistencia

- **Decision**: `strategy` sólo admite `"heuristic"`, `"langgraph_agent"` y `"heuristic_fallback"`; el dataset espera `"langgraph_agent"`; el baseline produce `"heuristic"` y el fallback `"heuristic_fallback"`. El experimento es `incidentops-triage-evals`; las corridas son `triage_rules_baseline` y `triage_langgraph_agent`; el juez es `triage_rationale_quality`.
- **Rationale**: elimina sinónimos ambiguos y permite que los scorers comparen literales sin normalización. `triage_strategy` no se usa.
- **Alternatives considered**: aceptar alias como `"agent"` o `"rules"` (rechazado: rompe el contrato del dominio); renombrar las corridas (rechazado: la spec fija los nombres).
