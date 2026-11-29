# Bitácora de Agentes, RAG Semántico y MCP — Semana 3 (`TRIAGE_AGENT_LOG.md`)

**Estudiante(s)**: `Juan Felipe Alonso Robayo`

**Fecha**: `2026-11-28`

**Modelo Gemini Utilizado (`GEMINI_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `gemini-3.5-flash-lite / gemini-embedding-001`

---

## 1. Comparación Empírica: Reglas Deterministas vs. Agente LangGraph de Triaje (Casos 1–6 vía MCP)

| Caso | Descripción Resumida | Clasificación Esperada | Salida `triage_rules.py` (Heurística) | Salida `LangGraphTriageAgent` (vía MCP) | `strategy` & `similar_incident_ids` |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | 502 gateway de pagos | `P0` / `payments-gateway` / `Backend-Core` | `P0` / `payments-gateway` / `Backend-Core` | `P0` / `Gateway de Pagos` / `Backend-Core` (`INC-0713461c`, `is_duplicate: true`) | `langgraph_agent` · `["INC-bb61c011", "INC-3201", "INC-f3973ba8"]` |
| **2** | Checkout caído sin `"502"` | `P0` / `payments-gateway` / `Backend-Core` | `P3` / `reporting-api` / `Backend-Core` | `P0` / `checkout` / `Backend-Core` (`INC-e1950a68`, `is_duplicate: true`) | `langgraph_agent` · `["INC-f3973ba8", "INC-3202", "INC-bb61c011"]` |
| **3** | Cuenta personal bloqueada `"hoy"` | `P2` / `auth-identity` / `Security-IAM` | `P3` / `infra-certificates` / `Platform-SRE` *(falso match por `"certificado"`)* | `P3` / `IAM` / `Security-IAM` (`INC-LIVE-3`, sin falso positivo por `"hoy"` ni `"certificado"`) | `langgraph_agent` · `["INC-3203", "INC-3202", "INC-3201"]` |
| **4** | Fuga entre empresas (`tenant_id`) | `P0` o `P1` / `Security-IAM` o `Backend-Core` | `P3` / `reporting-api` / `Backend-Core` | `P0` / `API Billing` / `Security-IAM` (`INC-LIVE-4`, `tenant-isolation-pdf-leak`) | `langgraph_agent` · `["INC-3203", "INC-bb61c011", "INC-0713461c"]` |
| **5** | Cobro en carrito (similitud histórica) | `P0` / `payments-gateway` / `Backend-Core` | `P3` / `reporting-api` / `Backend-Core` | `P0` / `checkout` / `Backend-Core` (`INC-LIVE-5`, coherente con Caso 2) | `langgraph_agent` · `["INC-e1950a68", "INC-f3973ba8", "INC-3202"]` |
| **6** | Ejecución sin `GEMINI_API_KEY` (*Fallback*) | Fallback determinista válido (`heuristic_fallback`) | `P0` / `payments-gateway` / `Backend-Core` | `P0` / `payments-gateway` / `Backend-Core` (`INC-LIVE-6`, vía CLI sin clave) | `heuristic_fallback` · `[]` |

---

## 2. Arquitectura Agéntica, Recuperación Semántica y MCP

1. **MCP como Adaptador Primario Hexagonal**: `src/adapters/inbound/mcp_server.py` se integró como un tercer adaptador primario delgado (paritario con FastAPI y Typer) que únicamente valida/traduce parámetros de entrada, serializa payloads JSON (`_result_payload`, `_incident_created_payload`, etc.) y mapea excepciones de aplicación (`ValidationError`, `IncidentNotFoundError`) a `ToolError`, delegando toda la orquestación al caso de uso compartido `IncidentService` obtenido exclusivamente desde `src/adapters/outbound/factory.py` (`create_incident_service()`). Así no se duplica lógica de negocio ni SLA, y `src/domain/` permanece 100 % aislado (verificado estáticamente con `uv run ruff check src/`). En cuanto al transporte `stdio`, MCP utiliza `sys.stdout` exclusivamente para intercambiar tramas JSON-RPC entre el cliente (OpenCode) y el servidor; cualquier `print()` o log enviado a `stdout` corrompe el protocolo y provoca el cierre inmediato de la conexión, por lo que todo diagnóstico debe dirigirse únicamente a `sys.stderr`.
2. **RAG sobre Historial de Incidentes vs. Búsqueda Pura**: Dentro de `LangGraphTriageAgent`, el nodo `retrieve_similar_incidents` consulta `IncidentSemanticSearchPort` sobre `pgvector` (`only_open=False`, `limit=3`, `min_similarity=0.45`) para recuperar incidentes históricos (tanto abiertos como resueltos) como contexto de referencia que ayuda al LLM a mantener consistencia en severidad, componente, equipo y `duplicate_group_key` (como en el Caso 5, donde recuperó `INC-e1950a68` del Caso 2 y clasificó `P0 / checkout / Backend-Core`), degradando silenciosamente a `similar_incident_ids=[]` si no hay historial o falla la búsqueda sin abortar el triaje. A diferencia del patrón *Retrieve + Verify* de `LangGraphDuplicateDetector` (donde la búsqueda restringida a `only_open=True` alimenta un verificador binario que decide `is_duplicate` y `duplicate_of` —con cortocircuito en 0 llamadas LLM si no hay candidatos—), en el Agente de Triaje la recuperación semántica es puramente enriquecimiento contextual (RAG ligero) que nunca bloquea la clasificación ni altera `is_duplicate`/`duplicate_of`.
3. **Resiliencia y *Fallback* Determinista**: Conservar `RuleBasedTriageClassifier` (sobre `src/domain/triage_rules.py`) detrás de `TriageClassifierPort` garantiza continuidad operativa cuando se depende de APIs gratuitas de Gemini sujetas a límites de cuota (`429`), latencia elevada o *timeouts* de red, credenciales ausentes/inválidas (`GEMINI_API_KEY=""`) o salidas fuera de contrato (literales fuera de `SeverityLevel` o `RecommendedTeam`). En todos esos escenarios, el grafo enruta automáticamente al nodo `fallback_rule_based` y devuelve un `TriageResult` válido con `strategy="heuristic_fallback"` en REST, CLI y MCP sin lanzar `INTERNAL_ERROR`, además de permitir pruebas automatizadas 100 % *offline* y deterministas.
4. **Orden Causal (`ADR-006` $\rightarrow$ Constitución $\rightarrow$ Spec Kit)**: `/speckit.clarify` resolvió 4 ambigüedades clave antes de planificar: (i) valores por defecto seguros en `TriageResult` (`strategy="heuristic"`, `similar_incident_ids=()` en dominio / `[]` en JSON, nunca `None` y sin inventar IDs); (ii) nomenclatura uniforme usando `strategy` (sin alias `triage_strategy`) en REST, CLI y MCP (`triage_incident` y `create_incident`); (iii) tolerancia a fallos de `IncidentSemanticSearchPort` (si la búsqueda semántica falla o viene vacía, no aborta ni fuerza automáticamente `heuristic_fallback`: el agente puede seguir clasificando con `strategy="langgraph_agent"` y `similar_incident_ids=[]`); y (iv) compatibilidad aditiva hacia atrás para preservar las 45 pruebas existentes. Por su parte, `/speckit.analyze` auditó en solo lectura los artefactos contra `ADR-006` y `.specify/memory/constitution.md` v2.0.0, validando **0 hallazgos críticos**, **100 % de cobertura** (53/53 requisitos `FR-001..FR-045` y `SC-001..SC-008` mapeados a las 40 tareas y los 5 escenarios BDD 1:1) y **cero violaciones constitucionales**, además de detectar tempranamente inconsistencias menores antes de codificar (`RAW_TEXT_TOO_LONG` 400 vs. 422 en `app.py`, `exit 2` vs. `exit 1` en CLI `triage`, `INVALID_STATUS` inalcanzable en MCP `create_incident`, y valores en minúscula para `strategy`).

---

## 3. Evidencia de Verificación

### 3.1 Análisis Estático (`uv run ruff check src/`) y Suite de Pruebas (`uv run pytest -v`)

```text
$ uv run ruff check src/
All checks passed!

$ env -u DATABASE_URL uv run pytest -v
============================= test session starts ==============================
platform linux -- Python 3.14.10, pytest-9.2.0, pluggy-1.7.0 -- /home/sexdeg/Proyectos/starter-project/.venv/bin/python
cachedir: .pytest_cache
rootdir: /home/sexdeg/Proyectos/starter-project
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, langsmith-0.16.2
collecting ... collected 50 items

tests/test_spec_001_triage.py::test_scenario_1_http_502_payments_outage_classified_as_p0 PASSED [  2%]
tests/test_spec_001_triage.py::test_scenario_2_http_locked_account_mentioning_hoy_is_p2_not_p0 PASSED [  4%]
tests/test_spec_001_triage.py::test_scenario_3_http_rejects_empty_or_whitespace_inputs[INC-1003- -EMPTY_RAW_TEXT] PASSED [  6%]
tests/test_spec_001_triage.py::test_scenario_3_http_rejects_empty_or_whitespace_inputs[-La pasarela de pagos devuelve 502-EMPTY_INCIDENT_ID] PASSED [  8%]
tests/test_spec_001_triage.py::test_scenario_4_cli_parity_with_http PASSED [ 10%]
tests/test_spec_002_summary.py::test_bdd_global_summary_excludes_resolved PASSED [ 12%]
tests/test_spec_002_summary.py::test_bdd_summary_filtered_by_component PASSED [ 14%]
tests/test_spec_002_summary.py::test_bdd_empty_summary_is_successful[incidents0-params0] PASSED [ 16%]
tests/test_spec_002_summary.py::test_bdd_empty_summary_is_successful[incidents1-params1] PASSED [ 18%]
tests/test_spec_002_summary.py::test_bdd_cli_parity_with_http PASSED     [ 20%]
tests/test_spec_002_summary.py::test_contract_invalid_reference_time_returns_422[no-es-fecha] PASSED [ 22%]
tests/test_spec_002_summary.py::test_contract_invalid_reference_time_returns_422[2026-02-30T10:00:00] PASSED [ 24%]
tests/test_spec_002_summary.py::test_contract_invalid_reference_time_returns_422[2026-11-20T12:00:00Z] PASSED [ 26%]
tests/test_spec_002_summary.py::test_contract_invalid_reference_time_returns_422[2026-11-20T12:00:00+00:00] PASSED [ 28%]
tests/test_spec_002_summary.py::test_contract_reference_time_before_creation_returns_400 PASSED [ 30%]
tests/test_spec_002_summary.py::test_contract_cli_invalid_reference_time_exits_2 PASSED [ 32%]
tests/test_spec_002_summary.py::test_contract_blank_component_means_no_filter PASSED [ 34%]
tests/test_spec_002_summary.py::test_contract_escalation_required_status_is_not_active PASSED [ 36%]
tests/test_spec_002_summary.py::test_contract_breach_and_escalation_boundaries PASSED [ 38%]
tests/test_spec_002_summary.py::test_contract_cli_empty_summary_exits_0 PASSED [ 40%]
tests/test_spec_002_summary.py::test_port_compliance_over_sqlite_repository PASSED [ 42%]
tests/test_spec_002_summary.py::test_repository_save_get_and_find_open_duplicates PASSED [ 44%]
tests/test_spec_002_summary.py::test_list_active_incidents_status_and_component_filter PASSED [ 46%]
tests/test_spec_002_summary.py::test_service_get_active_incidents_summary_uses_port_and_maps_errors PASSED [ 48%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_creation_without_previous_duplicates PASSED [ 50%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_creation_detects_open_duplicate PASSED [ 52%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_audit_business_hours_deterministic PASSED [ 54%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_audit_not_found_and_before_creation PASSED [ 56%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_cli_create_and_sla_equivalent PASSED [ 58%]
tests/test_spec_004_runtime_health.py::test_health_ok_http_and_cli PASSED [ 60%]
tests/test_spec_004_runtime_health.py::test_health_unavailable_http PASSED [ 62%]
tests/test_spec_004_runtime_health.py::test_health_unavailable_cli PASSED [ 64%]
tests/test_spec_004_runtime_health.py::test_create_repository_dual_selection PASSED [ 66%]
tests/test_spec_004_runtime_health.py::test_bdd_docker_compose_structure PASSED [ 68%]
tests/test_spec_006_triage_agent.py::test_bdd_agentic_paraphrased_triage_without_502_nor_urgente PASSED [ 70%]
tests/test_spec_006_triage_agent.py::test_bdd_historical_similar_incidents_enrichment PASSED [ 72%]
tests/test_spec_006_triage_agent.py::test_bdd_automatic_fallback_on_ai_failure_or_missing_gemini_api_key PASSED [ 74%]
tests/test_spec_006_triage_agent.py::test_bdd_reject_empty_or_whitespace_inputs PASSED [ 76%]
tests/test_spec_006_triage_agent.py::test_bdd_multi_adapter_parity PASSED [ 78%]
tests/test_week3_mcp_and_dedup_agent.py::test_duplicado_parafraseado_marca_duplicate_aunque_distinta_duplicate_group_key PASSED [ 80%]
tests/test_week3_mcp_and_dedup_agent.py::test_falso_positivo_descartado_inc3203_no_es_duplicado_de_los_incidentes_de_pagos PASSED [ 82%]
tests/test_week3_mcp_and_dedup_agent.py::test_cortocircuito_sin_candidatos_termina_sin_invocar_verificador_llm_calls_cero PASSED [ 84%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_heuristico_si_verificador_falla_no_rompe_create_incident_ni_lanza PASSED [ 86%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_heuristico_si_no_hay_gemini_api_key_degrada_limpiamente PASSED [ 88%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_heuristico_estrategia_heuristic_fallback PASSED [ 90%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_heuristico_sin_gemini_api_key_no_construye_llm_real PASSED [ 92%]
tests/test_week3_mcp_and_dedup_agent.py::test_filtrado_de_ids_inventados_descarta_ids_fuera_de_candidatos PASSED [ 94%]
tests/test_week3_mcp_and_dedup_agent.py::test_filtrado_de_ids_inventados_solo_id_inventado_no_marca_duplicado PASSED [ 96%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_tools_invocacion_directa_offline PASSED [ 98%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_tools_estan_registradas_en_el_servidor_mcp PASSED [100%]

============================== 50 passed in 1.87s ==============================
```

### 3.2 Conexión `/mcp` y Respuestas en Conversación Separada de OpenCode

```text
/mcp
MCP server: incidentops
Status: connected
Configuration: opencode.json -> uv run --no-sync python -m src.adapters.inbound.mcp_server

--- Caso 2 (create_incident — parafraseado sin "502") ---
{
  "incident_id": "INC-e1950a68",
  "severity": "P0",
  "component": "checkout",
  "recommended_team": "Backend-Core",
  "duplicate_group_key": "checkout_billing_down",
  "rationale": "La facturación completa está caída impidiendo compras con tarjeta durante los últimos 15 minutos, afectando directamente los ingresos y la funcionalidad principal del negocio.",
  "is_duplicate": true,
  "duplicate_of": ["INC-f3973ba8", "INC-3202", "INC-bb61c011", "INC-0713461c", "INC-3201"],
  "strategy": "langgraph_agent",
  "similar_incident_ids": ["INC-f3973ba8", "INC-3202", "INC-bb61c011"]
}

--- Caso 3 (triage_incident — cuenta bloqueada "hoy" / "certificado") ---
{
  "incident_id": "INC-LIVE-3",
  "severity": "P3",
  "component": "IAM",
  "recommended_team": "Security-IAM",
  "duplicate_group_key": "user-account-lockout-recovery",
  "rationale": "El usuario personal se encuentra bloqueado tras múltiples intentos fallidos de inicio de sesión y requiere desbloqueo de credenciales, lo cual corresponde al equipo de gestión de identidad y accesos.",
  "strategy": "langgraph_agent",
  "similar_incident_ids": ["INC-3203", "INC-3202", "INC-3201"]
}

--- Caso 4 (triage_incident — falla de seguridad IDOR tenant_id) ---
{
  "incident_id": "INC-LIVE-4",
  "severity": "P0",
  "component": "API Billing",
  "recommended_team": "Security-IAM",
  "duplicate_group_key": "tenant-isolation-pdf-leak",
  "rationale": "La exposición de documentos financieros entre diferentes tenants debido a un cambio en el parámetro tenant_id constituye una brecha crítica de seguridad y privacidad de datos.",
  "strategy": "langgraph_agent",
  "similar_incident_ids": ["INC-3203", "INC-bb61c011", "INC-0713461c"]
}

--- Caso 5 (triage_incident — cobro en carrito con similitud histórica) ---
{
  "incident_id": "INC-LIVE-5",
  "severity": "P0",
  "component": "checkout",
  "recommended_team": "Backend-Core",
  "duplicate_group_key": "cart-checkout-payment-failure",
  "rationale": "El fallo en el cobro del carrito para clientes minoristas afecta directamente a los ingresos y la funcionalidad principal del negocio, clasificándose como alta severidad para el equipo de backend.",
  "strategy": "langgraph_agent",
  "similar_incident_ids": ["INC-e1950a68", "INC-f3973ba8", "INC-3202"]
}

--- Caso 6 (Fallback determinista sin GEMINI_API_KEY vía CLI) ---
$ GEMINI_API_KEY="" DATABASE_URL="sqlite:///:memory:" uv run python -m src.adapters.inbound.cli triage --incident-id INC-LIVE-6 --raw-text "URGENTE: El gateway de pagos devuelve HTTP 502 Bad Gateway en todas las transacciones con tarjeta."
{"incident_id": "INC-LIVE-6", "severity": "P0", "component": "payments-gateway", "recommended_team": "Backend-Core", "duplicate_group_key": "payments-gateway:http-502-outage", "rationale": "Indisponibilidad global en pasarela de pagos (HTTP 502 Bad Gateway) que impide procesar transacciones.", "strategy": "heuristic_fallback", "similar_incident_ids": []}
```

---

## Anexo (Notas Operativas y Ajustes de Integración)

Durante la construcción y verificación en vivo del Hito `006` se resolvieron cuatro situaciones reales de operación que complementan las decisiones arquitectónicas de `ADR-006`:

1. **Recuperación ante *timeouts* de proveedor LLM gratuito en el flujo SDD**: Durante `/speckit.plan` y `/speckit.implement` en OpenCode sobre un modelo gratuito (`Seaglass Alpha Free`), el *streaming* sufrió interrupciones de socket (`500 litellm.APIConnectionError: Timeout on reading data from socket` y `ECONNRESET`). Persistir cada artefacto por fase (`plan.md`, `research.md`, `data-model.md`, `contracts/`, `tasks.md`) permitió retomar de forma incremental sin pérdida de trabajo, reforzando empíricamente la necesidad de *fallback* determinista (`RuleBasedTriageClassifier`) al operar con APIs gratuitas.
2. **Manejo diferenciado de `.env` entre `pytest`, CLI y MCP (`src/adapters/outbound/factory.py`)**:
   - En pruebas automatizadas (`"pytest" in sys.modules`), `load_dotenv_if_needed()` retorna de inmediato y `tests/conftest.py` limpia `DATABASE_URL` y `GEMINI_API_KEY` (tanto al importar como mediante una fixture `autouse=True`), garantizando ejecución 100 % *offline* incluso si el shell del desarrollador o evaluador tiene `.env` exportado.
   - En CLI (`src.adapters.inbound.cli`), pasar explícitamente `GEMINI_API_KEY=""` se respeta sin sobrescribir desde `.env`, permitiendo validar el **Caso 6** (`strategy="heuristic_fallback"`).
   - En el servidor MCP lanzado por `opencode.json` (`python -m src.adapters.inbound.mcp_server`), Python registra el módulo principal bajo `"__main__"` (con `__spec__.name == "src.adapters.inbound.mcp_server"`). Detectar esa condición permitió cargar `.env` de respaldo cuando el cliente MCP expande `{env:...}` a cadena vacía, manteniendo al mismo tiempo intacto el aislamiento de `pytest` y el *fallback* en CLI.
3. **Alineación de contratos y calidad estática tras `/speckit.analyze`**:
   - Se actualizaron únicamente los conjuntos de claves esperadas en pruebas previas (`test_spec_001_triage.py`, `test_spec_003_lifecycle_sla.py` y `test_week3_mcp_and_dedup_agent.py`) para aceptar los campos aditivos `strategy` y `similar_incident_ids`, conservando **50/50 pruebas en `PASSED`** sin regresión.
   - Se removieron comentarios `# noqa` innecesarios, se alineó el código de salida `exit 1` en CLI `triage` ante `ValidationError` y se sincronizó `AGENTS.md`, manteniendo `uv run ruff check src/` en `All checks passed!`.
4. **Ciclo de vida del subproceso MCP y base `pgvector`**:
   - Se verificó la salud del contenedor con `docker compose up -d --wait db` y se reinició limpiamente el proceso `src.adapters.inbound.mcp_server` tras actualizar los adaptadores para evitar que OpenCode reutilizara una instancia previa en memoria con código antiguo o conexiones PostgreSQL cerradas.
