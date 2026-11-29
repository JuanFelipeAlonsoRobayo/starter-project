# Quickstart — validación offline Hito 006

**Feature**: Triaje agéntico con LangGraph y respaldo determinista (`strategy`, `similar_incident_ids`)
**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md) · **ADR**: `docs/adr/006-agente-triaje-langgraph-con-fallback.md`
**Contratos**: [contracts/triage-result.md](contracts/triage-result.md) · [contracts/triage-classifier-port.md](contracts/triage-classifier-port.md) · [contracts/adapter-parity.md](contracts/adapter-parity.md)
**Modelo**: [data-model.md](data-model.md) · **Investigación**: [research.md](research.md)

Esta guía es **solo de ejecución/validación**: no contiene código de implementación,
cuerpos de modelo/servicio/controlador, migraciones ni suites completas. Los detalles
estructurales están en `data-model.md`, los contratos de salida en `contracts/`, y la
tareas de implementación (fase 2 `/speckit.tasks`) en `tasks.md` (no creado por `/speckit.plan`).

---

## 1. Objetivo

Demostrar que Hito 006 funciona **100% offline**:

- `TriageResult` (dominio) incorpora `strategy: str = "heuristic"` y `similar_incident_ids: tuple[str, ...] = ()`, sin `triage_strategy`, sin `None`, sin persistencia nueva, sin tocar `Incident`, duplicados ni SLA.
- `strategy` ∈ `{"heuristic", "langgraph_agent", "heuristic_fallback"}`; `similar_incident_ids` lista JSON máximo 3 IDs reales (orden similitud descendente, `[]` por defecto, sin IDs inventados).
- `TriageClassifierPort.classify(incident_id, raw_text) -> TriageResult`; `triage_classifier: Optional[TriageClassifierPort] = None` inyectado en `IncidentService`, usado por `triage_incident` y `create_incident`.
- `RuleBasedTriageClassifier` (determinista sobre `classify_incident_report`) + `LangGraphTriageAgent` (`StateGraph`, nodos `retrieve_similar_incidents` → `reason_triage` → `fallback_rule_based`, aristas condicionales, `ChatGoogleGenerativeAI.with_structured_output(...)`) sólo salientes; fallback automático `strategy="heuristic_fallback"`.
- `IncidentSemanticSearchPort.search_similar(query_text=..., only_open=false, limit=3, min_similarity=0.45)`; recuperación no bloqueante; falla/vacío ⇒ `similar=[]`, no `heuristic_fallback` por sí solo.
- Paridad REST/CLI/MCP aditiva (`strategy`, `similar_incident_ids`) sin duplicar lógica; validación antes de invocar IA; **45/45** pruebas previas sin regresión + **5/5** H006.

## 2. Prerequisitos

- Python `>=3.10`, `uv`; repositorio en raíz (no paquete instalable).
- `uv sync`.
- **No** se requiere `GEMINI_API_KEY`, red, proveedor real, `PgVector`, PostgreSQL, `DATABASE_URL` externa, ni `langchain-google-genai` real: la verificación H006 es **100% offline** con dobles. Sin `GEMINI_API_KEY`, `create_incident_service()` inyecta `RuleBasedTriageClassifier` (`strategy="heuristic_fallback"`).
- SQLite en memoria (`sqlite:///:memory:` / `:memory:`) o repositorios en memoria de prueba; no se toca la base del repositorio.
- (Smoke manual opcional, no parte de la puerta): `GEMINI_API_KEY` real + `GEMINI_MODEL` + `GEMINI_EMBEDDING_MODEL` para `LangGraphTriageAgent` real; no usar secretos en comandos compartidos ni en logs; `raw_text` no se registra. **No** se requiere para esta guía.

## 3. Puertas de calidad (orden)

```bash
uv sync

# 1) Fronteras hexagonales estáticas (Principio IV). Debe pasar sin errores.
uv run ruff check src/

# 2) Suite H006 offline: exactamente 5 escenarios BDD, sin red/credenciales/servicios.
uv run pytest -q tests/test_spec_006_triage_agent.py        # 5/5

# 3) Regresión completa. 45 previos sin regresión + 5 H006.
uv run pytest -q                                             # 45/45 + 5/5 = 50 total

# 4) Demos deterministas del núcleo (obligatorias si se tocan models/triage/sla).
uv run python -m src.domain.sla_calculator
uv run python -m src.domain.triage_rules

# 5) Ejecución individual por escenario (aislamiento total).
uv run pytest -q tests/test_spec_006_triage_agent.py -k bdd

# 6) Higiene de diff.
git diff --check
```

No se usa `skip`, `xfail`, aserciones condicionales, estado compartido, orden entre pruebas, `subprocess`,
servidor real, `sleep`, ni mutación global de entorno. La única concesión permitida sobre pruebas previas
es añadir aditivamente `strategy`/`similar_incident_ids` en comparaciones de conjunto exacto de claves
de respuestas de triaje (FR-045/FR-037); no se reescriben aserciones antiguas para ocultar cambios.

## 4. Los 5 escenarios BDD obligatorios (trazabilidad 1:1)

Cada escenario (`Given / When / Then`, un solo `When`) vive en [spec.md](spec.md) §*User Scenarios & Testing*;
su forma de salida en `contracts/`. En la fase de implementación, **exactamente una** función `test_bdd_*`
por escenario en `tests/test_spec_006_triage_agent.py`, con docstring que cita el escenario y la spec.
Aquí sólo se valida qué se ejecuta y qué se espera, sin duplicar los criterios completos ni código.

| # | Escenario (spec.md) | Prueba (1:1) | Canal exercido | Resultado esperado (resumen) |
|---|---|---|---|---|
| 1 | Triaje agéntico parafraseado sin `"502"` ni `"urgente"` | `test_bdd_agentic_paraphrased_triage_without_502_nor_urgente` | triaje directo (`POST /api/v1/incidents/triage`; compatibilidad `POST /triage`) | `P0`, `payments-gateway`, `Backend-Core`, `strategy="langgraph_agent"`; texto sin `502`/`urgente`; LLM falso determinista; `similar_incident_ids` válido |
| 2 | Enriquecimiento con incidentes históricos similares | `test_bdd_historical_similar_incidents_enrichment` | triaje + `IncidentSemanticSearchPort` | 4 históricos ⇒ `similar_incident_ids` ⊆ 3 reales `INC-PAST-1/2/3`, orden descendente, sin `INC-PAST-4`, sin inventados, sin playbook; retrieval `only_open=false`, `limit=3`, `min_similarity=0.45` |
| 3 | Fallback automático ante fallo o ausencia de `GEMINI_API_KEY` | `test_bdd_automatic_fallback_on_ai_failure_or_missing_gemini_api_key` | triaje sin clave / proveedor que falla / timeout / salida inválida | respuesta válida; `P2`, `auth-identity`, `Security-IAM`, `auth-identity:account-lockout`, `strategy="heuristic_fallback"`, mismo resultado que `RuleBasedTriageClassifier`/`classify_incident_report`; `similar_incident_ids=[]`; no `INTERNAL_ERROR` |
| 4 | Rechazo de entradas vacías o con solo espacios | `test_bdd_reject_empty_or_whitespace_inputs` | API + CLI + MCP | `""`/`" "`/`"\t\n"` en `incident_id`/`title`/`raw_text` ⇒ API `422`, CLI `exit 1`, MCP `ToolError` controlado (`is_error=true`, sin `INTERNAL_ERROR`); sin clasificación; **no** se invoca agente ni fallback; `EMPTY_INCIDENT_ID`/`EMPTY_TITLE`/`EMPTY_RAW_TEXT`; `raw_text` no repetido; `incident_id` sólo puede omitirse donde el canal permite autogenerar |
| 5 | Paridad multi-adaptador | `test_bdd_multi_adapter_parity` | `POST /api/v1/incidents/triage`, `POST /triage`, CLI `triage`, `mcp_server.triage_incident`, `mcp_server.create_incident`, `POST /api/v1/incidents`, CLI `create` | misma entrada + mismo historial ⇒ `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale` equivalentes; mismo `strategy`; `similar_incident_ids` lista JSON equivalente ≤3; `create_incident` conserva campos propios (`is_duplicate`, `duplicate_of`, persistencia, `duplicate_group_key`, `recommended_team`); `strategy`+`similar_incident_ids`, no `triage_strategy`; **ningún canal duplica lógica**; paridad directa sobre `mcp_server.py` |

Detalle exacto `Given/When/Then`, códigos de error y conjuntos de claves: `spec.md`, `contracts/*`. No se reescriben aquí.

### Cómo se ejercen offline (sin red)

- **`IncidentSemanticSearchPort`**: doble en memoria implementando `index_incident` + `search_similar(query_text, limit=5, only_open=True, exclude_incident_id=None, min_similarity=0.45)`; devuelve `SimilarIncidentMatch` reales; una variante vacía y una variante que lanza excepción/timeout verifican `similar=[]` sin abortar y sin `heuristic_fallback` por sí solo. `LangGraphTriageAgent` recibe el doble inyectado; `None` ⇒ sin historial.
- **LLM falso determinista**: runnable inyectable compatible con `.with_structured_output(...)`; devuelve `SeverityLevel`/`RecommendedTeam` válidos de forma fija; variantes para (a) `P0/payments-gateway/Backend-Core`, (b) error/timeout/excepción, (c) salida inválida (severidad/equipo/estructura fuera de contrato, `triage_strategy`, `similar` inventado, `strategy` desconocida, `None`) para forzar `fallback_rule_based`. Sin `GEMINI_API_KEY`, sin red, sin cuota, sin `langchain_google_genai` real, sin `PgVector`.
- **Repositorio**: `IncidentRepositoryPort` en memoria o SQLite `:memory:`; `DuplicateDetectorPort` doble; `index_incident` best-effort no aborta `create_incident`.
- **Inbound en proceso**: `fastapi.TestClient`; `typer.testing.CliRunner`; `mcp_server` llamado directamente (`triage_incident`, `create_incident`); sin `uvicorn`, sin red.
- **Factory**: `create_incident_service()` construye `LangGraphTriageAgent` si `_has_gemini_api_key()` (no vacía tras `strip`, no `tu_api_key_de_google_ai_studio`) o `RuleBasedTriageClassifier(strategy="heuristic_fallback")` si falta; `GEMINI_*` sólo leídos en `src.adapters.outbound`; en pruebas no se requiere clave real. `triage_classifier=None` ⇒ baseline pura `classify_incident_report`, `strategy="heuristic"`, `similar=()`.

## 5. Resultados esperados (contrato verificable)

- Triaje válido siempre responde. `strategy`: `"heuristic"` (baseline `classify_incident_report`, sin IA/fallback; `triage_classifier=None`; `RuleBasedTriageClassifier` modo baseline), `"langgraph_agent"` (clasificación agéntica válida, incluso sin historial), `"heuristic_fallback"` (respaldo tras no disponibilidad/error/timeout/salida inválida de IA, o `RuleBasedTriageClassifier` modo fallback/`factory` sin clave). `triage_strategy` no existe. `strategy` nunca `null`.
- `similar_incident_ids`: `tuple` inmutable en `TriageResult`; JSON `list[str]`, `[]`, `()`→`[]`; ≤3; IDs reales `SimilarIncidentMatch.incident_id`; orden similitud descendente; `[]` si no hay historial / no hay store / falla / timeout / datos inválidos; no `None`; no confundir con `duplicate_of`/`duplicate_group_key`/`is_duplicate`; no persistencia; no playbook. Falla semántica **no** implica por sí sola `heuristic_fallback`.
- `severity` ∈ `P0/P1/P2/P3`; `recommended_team` ∈ `Backend-Core/Platform-SRE/Data-DBA/Security-IAM` (`TeamName` = `RecommendedTeam` actual, sin ampliar); `component` no vacío; `duplicate_group_key`, `rationale` válidos; `consistency_ratio=1.0` se conserva (no se añade a transporte donde no estaba). `raw_text` nunca en salida, errores ni logs; sin secretos (`GEMINI_API_KEY`, `DATABASE_URL`).
- Salidas aditivas `TriageResponse`, `IncidentCreatedResponse`, `IncidentCreationResult`, CLI JSON, MCP; conserva campos previos, errores, comandos, rutas, estados, duplicados, SLA, persistencia. `POST /api/v1/incidents/triage` (canónico) + `POST /triage` + `POST /api/v1/incidents` + CLI `triage`/`create` + MCP `triage_incident`/`create_incident`.
- Validación obligatoria no vacía (tras `strip`) de `raw_text` (≤10.000 tras `strip`, `RAW_TEXT_TOO_LONG`), `title`, `incident_id` si provisto; **antes** de `retrieve_similar_incidents`/agente/fallback; API `422`, CLI `1`, MCP `ToolError` controlado; sin `raw_text` en errores; sin fallback para entrada inválida; `incident_id` sólo omitible donde el canal documenta autogeneración `INC-xxxxxxxx`. MCP `create_incident` `title`+`raw_text`, sin `status`.
- `retrieve_similar_incidents` antes de clasificar; `query_text` = reporte + `title` si aplica; `only_open=false`, `limit=3`, `min_similarity=0.45`; no crea/modifica; no `DuplicateDetectorPort`; `index_incident` posterior separado/best-effort.
- Docstrings detallados de `triage_incident` y `create_incident` en `mcp_server.py` actualizados (uso, efectos, args, returns con `strategy`/`similar_incident_ids`, errores, `ToolError`, `IncidentService`, `TriageClassifierPort`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `IncidentSemanticSearchPort`, `DuplicateDetectorPort`, `IncidentRepositoryPort`, `classify_incident_report`, `retrieve_similar_incidents`, `GEMINI_API_KEY`, `heuristic`/`langgraph_agent`/`heuristic_fallback`, `P0–P3`, `TeamName`/`RecommendedTeam`, no `triage_strategy`, no `raw_text` echo).

## 6. Fronteras (skill `hexagonal-architecture` + constitución + ADR-006)

- `src.domain`: 100% puro/stdlib; sin `langchain`, `langchain-google-genai`, `langgraph`, MCP, LLM, `Pydantic`, FastAPI, Typer, IO, `os.environ`, red, BD, reloj, `src.application`, `src.adapters`. `classify_incident_report` intacta. Sólo se añaden dos campos a `TriageResult`.
- `src.application`: sólo stdlib + `src.domain`; `TriageClassifierPort(Protocol)`; sin `src.adapters`, sin `RuleBasedTriageClassifier`/`LangGraphTriageAgent`, sin proveedor, sin `GEMINI_API_KEY`, sin LangChain/LangGraph/MCP, sin Pydantic/SQL. `IncidentService` sólo `Optional[TriageClassifierPort]`.
- `src.adapters.inbound`: delgados; sólo `factory.create_incident_service()`; sin drivers BD ni concretos salientes; sin `langchain`/`langgraph`/`GEMINI`; `Pydantic` sólo contrato HTTP. No duplicar clasificación/fallback.
- `src.adapters.outbound`: implementan puertos; `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `ChatGoogleGenerativeAI`, `StateGraph`, `PgVector`, `os.environ`/`GEMINI_*`, `langchain`/`langgraph`, esquema `Pydantic` de salida estructurada sólo aquí; `factory` único punto de composición; no reimplementar reglas del dominio; no inbound.
- Puerta: `uv run ruff check src/` sin errores; `typing.Protocol`; imports absolutos; sin `TID251/TID252`; sin `noqa`; `extend` + `extend-banned-api` por capa; no debilitar Ruff. No añade dependencia.
- **ADR-006** (Opción B) y constitución prevalecen; no se reescriben ADR/constitución; no `triage_strategy`; no `TeamName`; no cambios SLA (ADR-002)/duplicados (`DuplicateDetectorPort`)/`IncidentSemanticSearchPort`/`PgVector`; no persistencia de `strategy`/`similar_incident_ids`; `AGENTS.md` se sincroniza en la fase de implementación si cambian comandos/estado. Fallback determinista común REST/CLI/MCP, no por canal.

## 7. Si algo falla

- Fronteras Ruff: import prohibido en capa → invertir dependencia con puerto; no `noqa`; no `banned-api` reemplazando herencia; `extend` presente. No `langchain`/`langgraph` en `src.domain`/`src.application`.
- `raw_text`/`title`/`incident_id` vacío tras `strip`: código estable sin repetir `raw_text`; API `422`, CLI `1`, MCP `ToolError`. `RAW_TEXT_TOO_LONG` >10.000. `RAW_TEXT_TOO_LONG`, `EMPTY_*`, `INVALID_CREATED_AT`, `INVALID_STATUS`, `INTERNAL_ERROR`, `INVALID_REQUEST`, `INVALID_REFERENCE_TIME`, `REFERENCE_TIME_BEFORE_CREATION`, `INCIDENT_NOT_FOUND` se conservan. No `triage_strategy`.
- `strategy` inesperado o `similar_incident_ids` inventado/no válido: `RuleBasedTriageClassifier` + `classify_incident_report`, `strategy="heuristic_fallback"`, `similar=[]`. `raw_text` no en errores/logs.
- Sin `GEMINI_API_KEY`, proveedor caído, timeout, sin cuota, salida no estructurada/inválida, `SeverityLevel`/`TeamName` inválido: `fallback_rule_based`, respuesta válida, no `INTERNAL_ERROR`, no `raw_text` echo.
- `IncidentSemanticSearchPort` vacío/falla/timeout/datos inválidos/no store: `similar=[]`, seguir clasificando; no abortar; no inventar IDs; no `heuristic_fallback` sólo por semántica. `index_incident` best-effort no aborta `create_incident`. `only_open=false`, `limit=3`, `min_similarity=0.45`. `RuleBasedTriageClassifier` no requiere store ni clave.
- Regresión `45/45`: sólo ajuste aditivo de claves `strategy`/`similar_incident_ids` en respuestas de triaje; no eliminar/renombrar/reordenar; no `skip`/`xfail`; no silenciar.
- Si el paso de prueba falla por red/credenciales reales: H006 es offline; usar dobles. No mutar `.env`/entorno global en pruebas.

## 8. Referencias

- [spec.md](spec.md): clarificaciones, FR-001–FR-045, SC-001–SC-008, 5 escenarios, compatibilidad 45.
- [plan.md](plan.md): resumen, contexto, Constitution Check, fronteras, estructura.
- [research.md](research.md): decisiones `Decision`/`Rationale`/`Alternatives considered`; sin `[NEEDS CLARIFICATION]`.
- [data-model.md](data-model.md): `TriageResult`, `TriageClassifierPort`, `IncidentSemanticSearchPort`, `SimilarIncidentMatch`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `IncidentService`, `IncidentCreationResult`, `TriageResponse`, `IncidentCreatedResponse`, `Incident`.
- [contracts/triage-result.md](contracts/triage-result.md), [contracts/triage-classifier-port.md](contracts/triage-classifier-port.md), [contracts/adapter-parity.md](contracts/adapter-parity.md).
- `docs/adr/006-agente-triaje-langgraph-con-fallback.md`, `docs/adr/003-arquitectura-hexagonal.md`, `docs/adr/002-calculo-sla-horario-habil.md`, `.specify/memory/constitution.md`, `AGENTS.md`.
- Skills: `hexagonal-architecture`, `bdd-acceptance`.
