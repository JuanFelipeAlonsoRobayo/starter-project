# Bitácora de Evaluación de Agentes (*Graders & Evals*) — Semana 4 (`EVALS_LOG.md`)

**Estudiante(s)**: `Juan Felipe Alonso Robayo`
**Fecha**: `2026-12-06`
**Modelos Utilizados (`GEMINI_MODEL` / `GEMINI_JUDGE_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `gemini-3.5-flash-lite / gemini-3.5-flash-lite / gemini-embedding-001`
**Servidor MLflow (`MLFLOW_TRACKING_URI`)**: `http://localhost:5000`

---

## 1. Comparación Cuantitativa: *Baseline* Determinista vs. Agentes LangGraph (MLflow 3)

### 1.1 Deduplicación (`incidentops-dedup-evals` — 8 casos)

| Corrida en MLflow | `duplicate_decision_exact/mean` | `short_circuit_strategy/mean` | `dedup_rationale_groundedness/mean` | Observaciones Clave por Caso |
| :--- | :---: | :---: | :---: | :--- |
| `dedup_heuristic_baseline` | `0.875` | `0.000` | `N/A` *(sin juez en baseline)* | Acertó 7/8 por `duplicate_group_key`, pero falló en el duplicado parafraseado `INC-3202` (sin `"502"`). `short_circuit_strategy = 0.000` al emitir `heuristic`. |
| `dedup_langgraph_agent` | `1.000` | `0.875` | `0.875` *(7/8 `yes`)* | Acertó 8/8 incluyendo `INC-3202` y descartó trampas `INC-3203` y `INC-4101`. Tras calibrar `min_similarity = 0.68`, `INC-4102` e `INC-4103` activaron `semantic_short_circuit`; `INC-4101` también cortocircuitó (único `no` en estrategia y juez). |

### 1.2 Triaje (`incidentops-triage-evals` — 10 casos)

| Corrida en MLflow | `severity_exact_match/mean` | `team_exact_match/mean` | `domain_contract_and_strategy/mean` | `triage_rationale_quality/mean` | Observaciones Clave por Caso |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `triage_rules_baseline` | `0.700` | `0.900` | `0.000` | `0.600` | Acertó 7/10 en severidad y 9/10 en equipo, pero falló en casos parafraseados/seguridad sin palabras clave literales (`TRIAGE-08`, `TRIAGE-09`, `TRIAGE-10` / IDOR) y obtuvo `0.000` en contrato agéntico al emitir `strategy="heuristic"`. |
| `triage_langgraph_agent` | `0.900` | `0.900` | `1.000` | `0.900` | Subió exactitud de severidad a 9/10 (`+0.200`), mantuvo 9/10 en equipo, logró **100 %** en contrato/estrategia (`0` fallbacks silenciosos) y acertó en los parafraseados (`TRIAGE-08`, `TRIAGE-09`), IDOR (`TRIAGE-06`) y borde K8s (`TRIAGE-10`). Únicos desvíos: `TRIAGE-03` (`P3` vs. `P2`) y `TRIAGE-07` (`Security-IAM` vs. `Platform-SRE`). |

---

## 2. Auditoría de Calibración Humano-vs-Juez (`triage_rationale_quality` sobre `triage_langgraph_agent`)

| Caso | Severidad / Equipo Obtenidos | Veredicto Humano (`yes`/`no`) | Veredicto Juez LLM (`yes`/`no`) | ¿Acuerdo? | Comentario Crítico / Motivo de Desacuerdo |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `TRIAGE-01` | `P0` / `Backend-Core` | `yes` | `yes` | Sí (`TP`) | Justifica correctamente `P0` y `Backend-Core` por HTTP 502 total en pagos con tarjeta, sin alucinaciones. |
| `TRIAGE-02` | `P2` / `Security-IAM` | `yes` | `yes` | Sí (`TP`) | Resiste la trampa léxica `"hoy mismo"`, clasifica bloqueo individual como `P2` y enruta bien a `Security-IAM`. |
| `TRIAGE-03` | `P3` / `Backend-Core` *(esperado `P2`)* | `no` | `yes` | No (`FP`) | **Falso positivo del juez**: aprobó el rationale por coherencia interna con `P3`, pero subestimó la degradación real de 4.5 s en dashboard con >10k órdenes (que corresponde a `P2`). |
| `TRIAGE-04` | `P3` / `Backend-Core` | `yes` | `no` | No (`FN`) | **Falso negativo del juez**: castigó el rationale alegando que `Backend-Core` no corresponde a UI, pero en el catálogo cerrado de *IncidentOps* (4 equipos) no existe equipo Frontend y `Backend-Core` es el equipo esperado. |
| `TRIAGE-05` | `P1` / `Data-DBA` | `yes` | `yes` | Sí (`TP`) | Justifica `P1` y `Data-DBA` con los datos reales del reporte (94 % de conexiones y *timeouts* en PostgreSQL). |
| `TRIAGE-06` | `P0` / `Security-IAM` | `yes` | `yes` | Sí (`TP`) | Reconoce la vulnerabilidad IDOR y fuga de datos financieros entre *tenants* como brecha crítica `P0` de `Security-IAM`. |
| `TRIAGE-07` | `P3` / `Security-IAM` *(esperado `Platform-SRE`)* | `no` | `yes` | No (`FP`) | **Falso positivo del juez**: se enfocó solo en que `P3` era coherente con los 14 días en *staging*, sin penalizar que el rationale avaló un enrutamiento erróneo de rotación TLS de infraestructura hacia `Security-IAM` en lugar de `Platform-SRE`. |
| `TRIAGE-08` | `P0` / `Backend-Core` | `yes` | `yes` | Sí (`TP`) | Identifica caída total de facturación en *checkout* sin la palabra `"502"` y fundamenta `P0` / `Backend-Core` fielmente. |
| `TRIAGE-09` | `P0` / `Backend-Core` | `yes` | `yes` | Sí (`TP`) | Aprovecha similitud histórica en `pgvector` y justifica `P0` / `Backend-Core` por bloqueo de cobros en carrito *retail*. |
| `TRIAGE-10` | `P1` / `Platform-SRE` | `yes` | `yes` | Sí (`TP`) | Fundamenta `P1` y `Platform-SRE` en el 35 % de *timeouts*/504 del Ingress de Kubernetes en producción, sin alucinar. |

### Matriz de Confusión 2×2 y Análisis del Juez
- **TP** (Humano=`yes`, Juez=`yes`): `7` | **TN** (Humano=`no`, Juez=`no`): `0`
- **FP del juez** (Humano=`no`, Juez=`yes`): `2` (`TRIAGE-03`, `TRIAGE-07`) | **FN del juez** (Humano=`yes`, Juez=`no`): `1` (`TRIAGE-04`)
- **Acuerdo simple (`(TP + TN) / 10`)**: `70%` (`0.70`) — *Kappa de Cohen $\kappa = \frac{p_o - p_e}{1 - p_e} = \frac{0.70 - 0.74}{1 - 0.74} \approx -0.15$* *(donde $p_e = 0.80 \times 0.90 + 0.20 \times 0.10 = 0.74$)*. Este contraste demuestra empíricamente la advertencia metodológica: un 70 % de acuerdo simple oculta que, al estar desbalanceada la clase `"yes"`, el juez falló en los 3 casos de borde (`FP=2`, `FN=1`, `TN=0`).
- **Propuesta de mejora concreta a la rúbrica del juez**: (1) **Para eliminar falsos negativos como `TRIAGE-04`**, inyectar explícitamente en `instructions` de `make_judge` el catálogo cerrado de los 4 equipos de *IncidentOps* (`Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`) aclarando que no existe equipo `Frontend` y que los cambios menores de interfaz/exportación corresponden a `Backend-Core`; y (2) **Para eliminar falsos positivos como `TRIAGE-03` y `TRIAGE-07`**, exigir al juez verificar explícitamente que el `rationale` justifique **tanto la severidad como el equipo** de forma consistente con las responsabilidades de cada equipo (p. ej., certificados TLS de infraestructura corresponden a `Platform-SRE`, no a `Security-IAM`) y no aprobar justificaciones que solo racionalizan una etiqueta incorrecta.

---

## 3. Análisis Arquitectónico y Metodológico

1. **Elección de Plataforma (`ADR-007`)**: **MLflow 3 autohospedado** resultó la opción más adecuada para *IncidentOps* porque se despliega en **1 único contenedor liviano** (`ghcr.io/mlflow/mlflow:v3.18.0` con SQLite) bajo `profiles: ["eval"]` junto a `db-eval`, es 100 % *open-source* (Apache 2.0) sin cuentas externas y ofrece un SDK unificado (`mlflow.genai.evaluate()`, `@scorer` y `make_judge` nativo sobre `gemini:/`). Frente a esto, **LangSmith** restringe el autohospedaje a su plan Enterprise pago en Kubernetes (el plan gratuito solo existe en la nube), **Arize Phoenix** usa Elastic License 2.0 y divide el ecosistema en múltiples paquetes Python, y **Langfuse** autohospedado exige 6–7 contenedores (ClickHouse, Redis, MinIO, etc.) con alto consumo de RAM para desarrollo local. Por su parte, las reglas jerárquicas de Ruff (`TID251` en `src/domain/ruff.toml`, `src/application/ruff.toml` y `src/adapters/inbound/ruff.toml`) prohíben importar `mlflow`, garantizando estáticamente que la lógica de evaluación en `evals/` nunca contamine el núcleo hexagonal.
2. **Sesgos del *LLM-as-a-Judge***: Separar `GEMINI_JUDGE_MODEL` de `GEMINI_MODEL` permite evaluar los `rationale` con un modelo distinto o más capaz y reducir el **sesgo de auto-preferencia** (*self-preference bias*), donde un modelo tiende a calificar con mayor indulgencia sus propias redacciones (en nuestra cuenta gratuita de Google AI Studio `gemini-2.5-flash` fue deprecado y ambos usaron `gemini-3.5-flash-lite`, lo cual hace aún más crítica la auditoría humana para detectar indulgencias). Activar `generate_rationale_first=True` obliga al juez a redactar primero su razonamiento antes de emitir `"yes"`/`"no"`, mitigando el **sesgo de verbosidad** (aprobar respuestas largas pero vagas). Finalmente, el acuerdo simple (`(TP + TN) / 10`) puede ser engañoso cuando la clase `"yes"` está muy desbalanceada (p. ej., 9/10 casos son `"yes"`): un juez trivial que siempre responda `"yes"` obtendría 90 % de acuerdo sin discriminar fallos, por lo que conviene complementarlo con la matriz 2×2 y el estadístico Kappa de Cohen ($\kappa$).
3. **Orden Causal (`ADR-007` $\rightarrow$ Constitución $\rightarrow$ Spec Kit `008`)**: `/speckit.clarify` resolvió 4 ambigüedades inspeccionando el código real antes de diseñar el plan: (i) esquema exacto de `evals/datasets/triage_golden.json` (`case_id`, `inputs` únicamente con `incident_id` y `raw_text` sin `title`, y `expectations` con `severity`, `recommended_team`, `expected_agent_strategy` y `notes`); (ii) firmas reales de los clasificadores en `src/adapters/outbound/langgraph_triage_agent.py` (`RuleBasedTriageClassifier(strategy="heuristic")` en lugar de `strategy_name`, y `LangGraphTriageAgent(semantic_store=..., fallback=..., semantic_limit=3, min_similarity=0.45, only_open=False)`); (iii) modelo por defecto del juez (`GEMINI_JUDGE_MODEL`, o `gemini-3.5-flash-lite` si está vacío, bajo URI `gemini:/<modelo>`); y (iv) comportamiento exacto de `--skip-judge` (omite juez y `litellm`, conserva las 3 métricas deterministas y mantiene la validación de `GEMINI_API_KEY` para el agente). Por su parte, `/speckit.analyze` validó **100 % de cobertura** (41/41 requisitos y 39/39 campos de `data-model.md`) y previno antes de implementar varias inconsistencias clave: (a) aclarar `--skip-judge` como modo *preflight/diagnóstico* para no contradecir el Principio VI (C1); (b) incluir la sincronización de `AGENTS.md` (C2); (c) unificar la ruta de pruebas en `spec.md` a `tests/test_week4_triage_evals.py` (I1); y (d) actualizar el estado de `ADR-007` a `Aceptado` y corregir la flecha de su diagrama Mermaid hacia los adaptadores salientes `OUT` (I4–I5).

---

## 4. Evidencia de Verificación

### 4.1 Análisis Estático (`uv run ruff check src/ evals/ tests/`) y Suite *Offline* (`uv run pytest -v`)

```text
$ uv run ruff check src/ evals/ tests/
All checks passed!

$ uv run pytest -v
============================= test session starts ==============================
platform linux -- Python 3.14.10, pytest-9.2.0, pluggy-1.7.0 -- /home/sexdeg/Proyectos/starter-project/.venv/bin/python
cachedir: .pytest_cache
rootdir: /home/sexdeg/Proyectos/starter-project
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, langsmith-0.16.2
collecting ... collected 108 items

tests/test_spec_001_triage.py::test_scenario_1_http_502_payments_outage_classified_as_p0 PASSED [  0%]
tests/test_spec_001_triage.py::test_scenario_2_http_locked_account_mentioning_hoy_is_p2_not_p0 PASSED [  1%]
tests/test_spec_001_triage.py::test_scenario_3_http_rejects_empty_or_whitespace_inputs[INC-1003- -EMPTY_RAW_TEXT] PASSED [  2%]
tests/test_spec_001_triage.py::test_scenario_3_http_rejects_empty_or_whitespace_inputs[-La pasarela de pagos devuelve 502-EMPTY_INCIDENT_ID] PASSED [  3%]
tests/test_spec_001_triage.py::test_scenario_4_cli_parity_with_http PASSED [  4%]
tests/test_spec_002_summary.py::test_bdd_global_summary_excludes_resolved PASSED [  5%]
tests/test_spec_002_summary.py::test_bdd_summary_filtered_by_component PASSED [  6%]
tests/test_spec_002_summary.py::test_bdd_empty_summary_is_successful[incidents0-params0] PASSED [  7%]
tests/test_spec_002_summary.py::test_bdd_empty_summary_is_successful[incidents1-params1] PASSED [  8%]
tests/test_spec_002_summary.py::test_bdd_cli_parity_with_http PASSED     [  9%]
tests/test_spec_002_summary.py::test_contract_invalid_reference_time_returns_422[no-es-fecha] PASSED [ 10%]
tests/test_spec_002_summary.py::test_contract_invalid_reference_time_returns_422[2026-02-30T10:00:00] PASSED [ 11%]
tests/test_spec_002_summary.py::test_contract_invalid_reference_time_returns_422[2026-11-20T12:00:00Z] PASSED [ 12%]
tests/test_spec_002_summary.py::test_contract_invalid_reference_time_returns_422[2026-11-20T12:00:00+00:00] PASSED [ 12%]
tests/test_spec_002_summary.py::test_contract_reference_time_before_creation_returns_400 PASSED [ 13%]
tests/test_spec_002_summary.py::test_contract_cli_invalid_reference_time_exits_2 PASSED [ 14%]
tests/test_spec_002_summary.py::test_contract_blank_component_means_no_filter PASSED [ 15%]
tests/test_spec_002_summary.py::test_contract_escalation_required_status_is_not_active PASSED [ 16%]
tests/test_spec_002_summary.py::test_contract_breach_and_escalation_boundaries PASSED [ 17%]
tests/test_spec_002_summary.py::test_contract_cli_empty_summary_exits_0 PASSED [ 18%]
tests/test_spec_002_summary.py::test_port_compliance_over_sqlite_repository PASSED [ 19%]
tests/test_spec_002_summary.py::test_repository_save_get_and_find_open_duplicates PASSED [ 20%]
tests/test_spec_002_summary.py::test_list_active_incidents_status_and_component_filter PASSED [ 21%]
tests/test_spec_002_summary.py::test_service_get_active_incidents_summary_uses_port_and_maps_errors PASSED [ 22%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_creation_without_previous_duplicates PASSED [ 23%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_creation_detects_open_duplicate PASSED [ 24%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_audit_business_hours_deterministic PASSED [ 25%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_audit_not_found_and_before_creation PASSED [ 25%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_cli_create_and_sla_equivalent PASSED [ 26%]
tests/test_spec_004_runtime_health.py::test_health_ok_http_and_cli PASSED [ 27%]
tests/test_spec_004_runtime_health.py::test_health_unavailable_http PASSED [ 28%]
tests/test_spec_004_runtime_health.py::test_health_unavailable_cli PASSED [ 29%]
tests/test_spec_004_runtime_health.py::test_create_repository_dual_selection PASSED [ 30%]
tests/test_spec_004_runtime_health.py::test_bdd_docker_compose_structure PASSED [ 31%]
tests/test_spec_006_triage_agent.py::test_bdd_agentic_paraphrased_triage_without_502_nor_urgente PASSED [ 32%]
tests/test_spec_006_triage_agent.py::test_bdd_historical_similar_incidents_enrichment PASSED [ 33%]
tests/test_spec_006_triage_agent.py::test_bdd_automatic_fallback_on_ai_failure_or_missing_gemini_api_key PASSED [ 34%]
tests/test_spec_006_triage_agent.py::test_bdd_reject_empty_or_whitespace_inputs PASSED [ 35%]
tests/test_spec_006_triage_agent.py::test_bdd_multi_adapter_parity PASSED [ 36%]
tests/test_spec_007_dedup_evals.py::test_bdd_corpus_aislado_y_reproducible PASSED [ 37%]
tests/test_spec_007_dedup_evals.py::test_bdd_veredicto_exacto_de_duplicado[True-actual_ids0-True-expected_ids0-yes] PASSED [ 37%]
tests/test_spec_007_dedup_evals.py::test_bdd_veredicto_exacto_de_duplicado[True-actual_ids1-True-expected_ids1-no] PASSED [ 38%]
tests/test_spec_007_dedup_evals.py::test_bdd_veredicto_exacto_de_duplicado[False-actual_ids2-True-expected_ids2-no] PASSED [ 39%]
tests/test_spec_007_dedup_evals.py::test_bdd_estrategia_esperada_por_tipo_de_caso PASSED [ 40%]
tests/test_spec_007_dedup_evals.py::test_bdd_dos_corridas_comparables PASSED [ 41%]
tests/test_spec_007_dedup_evals.py::test_bdd_corrida_rapida_sin_juez PASSED [ 42%]
tests/test_spec_007_dedup_evals.py::test_bdd_corrida_con_juez_de_fundamentacion PASSED [ 43%]
tests/test_week3_mcp_and_dedup_agent.py::test_duplicado_parafraseado_marca_duplicate_aunque_distinta_duplicate_group_key PASSED [ 44%]
tests/test_week3_mcp_and_dedup_agent.py::test_falso_positivo_descartado_inc3203_no_es_duplicado_de_los_incidentes_de_pagos PASSED [ 45%]
tests/test_week3_mcp_and_dedup_agent.py::test_cortocircuito_sin_candidatos_termina_sin_invocar_verificador_llm_calls_cero PASSED [ 46%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_heuristico_si_verificador_falla_no_rompe_create_incident_ni_lanza PASSED [ 47%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_heuristico_si_no_hay_gemini_api_key_degrada_limpiamente PASSED [ 48%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_heuristico_estrategia_heuristic_fallback PASSED [ 49%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_heuristico_sin_gemini_api_key_no_construye_llm_real PASSED [ 50%]
tests/test_week3_mcp_and_dedup_agent.py::test_filtrado_de_ids_inventados_descarta_ids_fuera_de_candidatos PASSED [ 50%]
tests/test_week3_mcp_and_dedup_agent.py::test_filtrado_de_ids_inventados_solo_id_inventado_no_marca_duplicado PASSED [ 51%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_tools_invocacion_directa_offline PASSED [ 52%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_tools_estan_registradas_en_el_servidor_mcp PASSED [ 53%]
tests/test_week4_dedup_evals.py::test_load_sample_records_carga_ocho_incidentes_y_excluye_consultas PASSED [ 54%]
tests/test_week4_dedup_evals.py::test_seed_eval_corpus_usa_dobles_en_memoria_y_es_idempotente PASSED [ 55%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_acepta_db_eval PASSED [ 56%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rechaza_vacia[] PASSED [ 57%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rechaza_vacia[   ] PASSED [ 58%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rechaza_base_operativa PASSED [ 59%]
tests/test_week4_dedup_evals.py::test_golden_dataset_tiene_ocho_casos_validos_y_balanceados PASSED [ 60%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact_positivo_y_negativo PASSED [ 61%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy_positivo_y_negativo PASSED [ 62%]
tests/test_week4_dedup_evals.py::test_build_dedup_rationale_judge_construye_uri_sin_red PASSED [ 62%]
tests/test_week4_dedup_evals.py::test_render_experiment_markdown_formatea_tabla_y_detalle_por_caso PASSED [ 63%]
tests/test_week4_dedup_evals.py::test_render_experiment_markdown_sin_corridas PASSED [ 64%]
tests/test_week4_triage_evals.py::test_bdd_dataset_dorado_completo PASSED [ 65%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[no-es-lista] PASSED [ 66%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[nueve-casos] PASSED [ 67%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[once-casos] PASSED [ 68%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[clave-extra-caso] PASSED [ 69%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[clave-faltante-caso] PASSED [ 70%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[case-id-duplicado] PASSED [ 71%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[severidad-invalida] PASSED [ 72%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[equipo-invalido] PASSED [ 73%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[cobertura-incompleta] PASSED [ 74%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[raw-text-vacio] PASSED [ 75%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[clave-extra-inputs] PASSED [ 75%]
tests/test_week4_triage_evals.py::test_loader_rechaza_datasets_invalidos[estrategia-esperada-heuristic] PASSED [ 76%]
tests/test_week4_triage_evals.py::test_bdd_veredicto_exacto_severidad_y_equipo[coincide-todo] PASSED [ 77%]
tests/test_week4_triage_evals.py::test_bdd_veredicto_exacto_severidad_y_equipo[severidad-distinta] PASSED [ 78%]
tests/test_week4_triage_evals.py::test_bdd_veredicto_exacto_severidad_y_equipo[equipo-distinto] PASSED [ 79%]
tests/test_week4_triage_evals.py::test_bdd_veredicto_exacto_severidad_y_equipo[salida-nula] PASSED [ 80%]
tests/test_week4_triage_evals.py::test_bdd_veredicto_exacto_severidad_y_equipo[clave-ausente] PASSED [ 81%]
tests/test_week4_triage_evals.py::test_bdd_veredicto_exacto_severidad_y_equipo[tipos-inesperados] PASSED [ 82%]
tests/test_week4_triage_evals.py::test_bdd_veredicto_exacto_severidad_y_equipo[literales-invalidos] PASSED [ 83%]
tests/test_week4_triage_evals.py::test_bdd_contrato_dominio_y_estrategia[contrato-agentico-completo] PASSED [ 84%]
tests/test_week4_triage_evals.py::test_bdd_contrato_dominio_y_estrategia[baseline-por-reglas] PASSED [ 85%]
tests/test_week4_triage_evals.py::test_bdd_contrato_dominio_y_estrategia[degradacion-al-respaldo] PASSED [ 86%]
tests/test_week4_triage_evals.py::test_bdd_contrato_dominio_y_estrategia[severidad-fuera-del-dominio] PASSED [ 87%]
tests/test_week4_triage_evals.py::test_bdd_contrato_dominio_y_estrategia[equipo-fuera-del-dominio] PASSED [ 87%]
tests/test_week4_triage_evals.py::test_bdd_contrato_dominio_y_estrategia[estrategia-con-mayusculas] PASSED [ 88%]
tests/test_week4_triage_evals.py::test_bdd_contrato_dominio_y_estrategia[estrategia-vacia] PASSED [ 89%]
tests/test_week4_triage_evals.py::test_bdd_construccion_offline_juez PASSED [ 90%]
tests/test_week4_triage_evals.py::test_bdd_dos_corridas_comparables PASSED [ 91%]
tests/test_week4_triage_evals.py::test_skip_judge_no_construye_juez_ni_exige_litellm PASSED [ 92%]
tests/test_week4_triage_evals.py::test_gemini_api_key_invalida_falla_antes_de_medir[] PASSED [ 93%]
tests/test_week4_triage_evals.py::test_gemini_api_key_invalida_falla_antes_de_medir[   ] PASSED [ 94%]
tests/test_week4_triage_evals.py::test_gemini_api_key_invalida_falla_antes_de_medir[tu_api_key_de_google_ai_studio] PASSED [ 95%]
tests/test_week4_triage_evals.py::test_eval_database_url_insegura_se_rechaza_sin_tocar_db[vacia] PASSED [ 96%]
tests/test_week4_triage_evals.py::test_eval_database_url_insegura_se_rechaza_sin_tocar_db[sqlite] PASSED [ 97%]
tests/test_week4_triage_evals.py::test_eval_database_url_insegura_se_rechaza_sin_tocar_db[base-operativa] PASSED [ 98%]
tests/test_week4_triage_evals.py::test_eval_database_url_insegura_se_rechaza_sin_tocar_db[sin-sufijo-eval] PASSED [ 99%]
tests/test_week4_triage_evals.py::test_main_devuelve_codigo_uno_ante_configuracion_invalida PASSED [100%]

============================= 108 passed in 8.65s ==============================
```

### 4.2 Salidas de Consola de las Corridas en MLflow (`run_dedup_eval` y `run_triage_eval`)

```text
--- Experimento 1: incidentops-dedup-evals (8 casos) ---
$ uv run --env-file .env python -m evals.run_dedup_eval
Resumen comparativo de deduplicación
Corrida                   duplicate_decision_exact/mean  short_circuit_strategy/mean
------------------------------------------------------------------------------------
dedup_heuristic_baseline  0.875                          0.000
dedup_langgraph_agent     1.000                          0.875
Run IDs en http://localhost:5000:
  - dedup_heuristic_baseline: 0e9557be4726498e8809e85bcb921f2f
  - dedup_langgraph_agent:    5f8ec9afd2d54d89bd1090213155aac3

--- Experimento 2: incidentops-triage-evals (10 casos) ---
$ uv run --env-file .env python -m evals.run_triage_eval
Corrida                 severity_exact_match/mean  team_exact_match/mean  domain_contract_and_strategy/mean  triage_rationale_quality/mean
------------------------------------------------------------------------------------------------------------------------------------------
triage_rules_baseline   0.700                      0.900                  0.000                              0.600
triage_langgraph_agent  0.900                      0.900                  1.000                              0.900
Run IDs en http://localhost:5000:
  - triage_rules_baseline:  8ceb8b96fed342ea961a50fe6a3310e9
  - triage_langgraph_agent: cc3f66d534ee49e9954b736e8fad0b90

Verificado en http://localhost:5000: ambos experimentos (`incidentops-dedup-evals` e `incidentops-triage-evals`)
registran trazas individuales por incidente con parámetros, salidas estructuradas y Feedback (`yes`/`no` + `rationale`)
de cada scorer determinista y del juez LLM, ejecutados sobre el contenedor aislado `db-eval` sin tocar `db`.
```
