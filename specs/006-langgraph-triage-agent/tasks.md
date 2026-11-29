# Tasks: Triaje agéntico con LangGraph y respaldo determinista (Hito 006)

**Input**: Design documents from `/specs/006-langgraph-triage-agent/`

**Prerequisites**: `plan.md` (required), `spec.md` (required for user stories), `research.md`, `data-model.md`, `contracts/`, `quickstart.md`, `.specify/memory/constitution.md`, `docs/adr/006-agente-triaje-langgraph-con-fallback.md`

**Feature**: Hito 006. Triaje agéntico con LangGraph y respaldo determinista; `strategy`, `similar_incident_ids`. Constitución v2.0.0 (Principios I–V; **no** `triage_strategy`; `RecommendedTeam`/`TeamName`, `SeverityLevel` sin cambios; sin nueva dependencia; `src.domain` puro; **ADR-006** Opción B + supersession parcial; **no** se reescribe ADR/constitución). Skills: `hexagonal-architecture`, `bdd-acceptance`.

**Organization**: tareas agrupadas por **user story** (prioridad `spec.md`: US1 P1, US2 P1, US3 P1, US4 P2, US5 P1; orden de fase P1→P2 + orden de spec; **US1…US3 P1**, **US5 P1**, **US4 P2**; ver *Dependencies & Execution Order*). Cada fase es un incremento **independientemente testable**. Cambios **aditivos**; **45/45** sin regresión (`FR-037`,`FR-045`,`SC-008`; sólo ajuste aditivo de clave `strategy`+`similar_incident_ids` en comparaciones exactas de respuestas de triaje); **no** `skip`/`xfail`.

**Tests**: **incluidas** (explícitamente pedidas por `spec.md` FR-039/FR-040/SC-001 + constitución Principio V + `bdd-acceptance`): 5 escenarios BDD `Given/When/Then` (un solo `When`), 1:1 `test_bdd_*`, **100% offline** en `tests/test_spec_006_triage_agent.py`. **Test-first**: escribir test y ver que **falla** antes de implementar. `IncidentSemanticSearchPort` doble en memoria; `SimilarIncidentMatch`; **LLM falso determinista** / runnable inyectable compatible con `ChatGoogleGenerativeAI.with_structured_output`; `IncidentRepositoryPort` memoria/SQLite `:memory:`; `DuplicateDetectorPort` doble; `fastapi.TestClient`; `typer.testing.CliRunner`; **`mcp_server.py` directo**; sin red, sin `GEMINI_API_KEY` real, sin `PgVector`, sin `subprocess`, sin `sleep`, sin `skip`/`xfail`, sin estado compartido, sin mutación global de entorno, sin datos reales. (`quickstart.md` §4.)

**Constrained fields**: `data-model.md` es fuente canónica. Cada campo con restricción tiene cita `data-model.md` + `Entity.field` en ≥1 tarea implementadora; ver *Constrained field coverage*. No repetir restricciones sin cambio; **no** `triage_strategy`; **no** `TeamName`; **no** `raw_text` en salida/errores/logs; **no** persistencia de `strategy`/`similar_incident_ids`.

**Paths**: proyecto único `src/`, `tests/`. `src.domain`→nadie; `src.application`→`src.domain`; inbound→`src.application`+`src.domain`+`src.adapters.outbound.factory`; outbound→puertos+`src.domain`. Imports absolutos; sin `noqa`. `uv run ruff check src/`. No se añade dependencia (`pyproject.toml` sin cambios; `langchain-google-genai`, `langgraph`, `mcp[cli]`, `pgvector`, `psycopg[binary]`, `fastapi`, `pydantic`, `typer`, `SQLite3`, `pytest`, `httpx`, `Ruff` ya presentes).

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: confirmar entorno y puerta base sin crear fuente ni pruebas.

- [x] T001 Verificar entorno y línea base sin cambios en `pyproject.toml`: `uv sync`, `uv run ruff check src/`, `uv run pytest -q` (**45 passed**), `git diff --check`; confirmar `[tool.uv] package=false`, sin `pip install -e`, sin nueva dependencia, `langchain-google-genai`/`langgraph`/`mcp[cli]` ya presentes, `pytest` `pythonpath=["."]`, sin `skip`/`xfail`.
- [x] T002 [P] Confirmar fronteras Ruff por capa intactas en `src/domain/ruff.toml`, `src/application/ruff.toml`, `src/adapters/inbound/ruff.toml` y raíz `pyproject.toml` (`extend`, `extend-banned-api`, `TID251`/`TID252`, sin `noqa`, sin debilitar `select=["E4","E7","E9","F","TID"]`); `src/domain` sin `langchain`/`langgraph`/`Pydantic`/FastAPI/IO/`os.environ`, `src.application` sin `src.adapters`, inbound sin concretos salientes; **no** importar `RuleBasedTriageClassifier`/`LangGraphTriageAgent` en `src.application`.

**Checkpoint**: línea base verde; no se toca dominio/aplicación/adaptadores todavía.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: núcleo compartido bloqueante para **todas** las user stories. **CRÍTICO**: ninguna fase US puede empezar hasta completar esta fase.

- [x] T003 `src/domain/models.py`: añadir aditivamente `strategy: str = "heuristic"` y `similar_incident_ids: tuple[str, ...] = ()` a `TriageResult`, sin reordenar campos ni tocar `Incident`. Respetar `data-model.md` `TriageResult.strategy`, `data-model.md` `TriageResult.similar_incident_ids`, `data-model.md` `TriageResult.consistency_ratio`, `data-model.md` `TriageResult.severity`, `data-model.md` `TriageResult.recommended_team`, `data-model.md` `TriageResult.component`, `data-model.md` `TriageResult.duplicate_group_key`, `data-model.md` `TriageResult.rationale`, `data-model.md` `TriageResult.incident_id`, `data-model.md` `SeverityLevel`, `data-model.md` `RecommendedTeam`, `data-model.md` `Incident`. No `triage_strategy`; no `None`; no `Pydantic`; `strategy` `str`; valores `heuristic`/`langgraph_agent`/`heuristic_fallback`; `similar` ≤3 real `SimilarIncidentMatch.incident_id` (`data-model.md` `SimilarIncidentMatch.incident_id`) orden descendente; `consistency_ratio=1.0`; `classify_incident_report` intacta (`data-model.md` `classify_incident_report`); `src.domain` puro.
- [x] T004 `src/application/ports.py`: definir `TriageClassifierPort(Protocol)` con `classify(incident_id: str, raw_text: str) -> TriageResult`, sin `async`, sin `title`, sin `raw_text` salida, sin `triage_strategy`, sin `strategy`/`similar_incident_ids` argumento, sin `GEMINI_API_KEY`, sin `IncidentSemanticSearchPort` en el puerto, sin `langchain`/`langgraph`/MCP/Pydantic/SQL/`src.adapters`. Respetar `data-model.md` `TriageClassifierPort.classify`, `data-model.md` `TriageResult`. `typing.Protocol` (opcional `@runtime_checkable`); **no** importar `RuleBasedTriageClassifier`/`LangGraphTriageAgent`. Reutilizar `IncidentSemanticSearchPort` (`data-model.md` `IncidentSemanticSearchPort.search_similar`, `data-model.md` `IncidentSemanticSearchPort.index_incident`) inyectado aparte, sin cambiarlo.
- [x] T005 `src/application/services.py`: `IncidentService.__init__(..., triage_classifier: Optional[TriageClassifierPort] = None)` (mantener `incident_repository`, `semantic_store`, `duplicate_detector`); usar `triage_classifier.classify(...)` en `triage_incident` y `create_incident`; `triage_classifier=None` ⇒ baseline pura `classify_incident_report`, `strategy="heuristic"`, `similar=()`, `consistency_ratio=1.0`; sin importar `src.adapters`. Respetar `data-model.md` `IncidentService.triage_classifier`, `data-model.md` `IncidentService.triage_incident`, `data-model.md` `IncidentService.create_incident`, `data-model.md` `IncidentService`. **Validación ANTES de** `IncidentSemanticSearchPort`/agente/fallback. No duplicar clasificación.
- [x] T006 `src/application/services.py` `triage_incident`: `incident_id` `str` no vacío tras `strip` (`EMPTY_INCIDENT_ID`), `raw_text` `str` no vacío tras `strip` (`EMPTY_RAW_TEXT`), `MAX_RAW_TEXT_LENGTH=10000` tras `strip` (`RAW_TEXT_TOO_LONG`); antes de IA; no `raw_text` echo; no persistencia; no `triage_strategy`. Respetar `data-model.md` `IncidentService.triage_incident`.
- [x] T007 `src/application/services.py` `create_incident`: `title` no vacío tras `strip` (`EMPTY_TITLE`), `raw_text` no vacío tras `strip` (`EMPTY_RAW_TEXT`, ≤10000 `RAW_TEXT_TOO_LONG`), `incident_id` **provisto** no vacío tras `strip` (`EMPTY_INCIDENT_ID`; **no** autogenerar en vacío; `None`/omitido ⇒ autogenerar `INC-xxxxxxxx` `uuid4`), `created_at`/`INVALID_CREATED_AT`/`to_naive_utc`, `status`/`INVALID_STATUS`, `title.strip`, `raw.strip`; **validación antes de** agente; luego clasificar con `triage_classifier`, construir `Incident`, `save_incident`, `find_open_duplicates`/`DuplicateDetectorPort`, `index_incident` best-effort no aborta; `similar_incident_ids` no influye `is_duplicate`/`duplicate_of`/`duplicate_group_key`. Respetar `data-model.md` `IncidentService.create_incident`, `data-model.md` `IncidentCreationResult.is_duplicate`, `data-model.md` `IncidentCreationResult.duplicate_of`, `data-model.md` `DuplicateDetectionResult`, `data-model.md` `Incident`. No `raw_text` output/echo/logs. (US4 lo prueba; dejar base lista.)
- [x] T008 `src/application/services.py` `IncidentCreationResult`: aditivo `strategy: str` + `similar_incident_ids` tupla (`tuple[str,...]`, default `()`, salida JSON `list[str]`, ≤3, no `None`, no `triage_strategy`); conservar `incident_id`,`severity`,`component`,`recommended_team`,`duplicate_group_key`,`rationale`,`is_duplicate`,`duplicate_of`. Respetar `data-model.md` `IncidentCreationResult`, `data-model.md` `IncidentCreationResult.strategy`, `data-model.md` `IncidentCreationResult.similar_incident_ids`, `data-model.md` `IncidentCreationResult.incident_id`, `data-model.md` `IncidentCreationResult.severity`, `data-model.md` `IncidentCreationResult.component`, `data-model.md` `IncidentCreationResult.recommended_team`, `data-model.md` `IncidentCreationResult.duplicate_group_key`, `data-model.md` `IncidentCreationResult.rationale`, `data-model.md` `IncidentCreationResult.is_duplicate`, `data-model.md` `IncidentCreationResult.duplicate_of`. No persistir; `strategy` no provider. **No** añadir `strategy`/`similar` a `Incident` ni a `DuplicateDetectionResult.*`.
- [x] T009 `src/adapters/outbound/langgraph_triage_agent.py`: crear `RuleBasedTriageClassifier` implementando `TriageClassifierPort`; `classify(incident_id, raw_text)->TriageResult`; llama `src.domain.triage_rules.classify_incident_report`; `strategy="heuristic"` baseline o `"heuristic_fallback"` modo fallback; `similar_incident_ids=()`; `consistency_ratio=1.0`; válido `P0/P1/P2/P3`, `TeamName`/`RecommendedTeam`; sin red/LLM/cuota/`GEMINI_API_KEY`/`IncidentSemanticSearchPort`/`IncidentRepositoryPort`/IO/reloj/`os.environ`; sin `raw_text` output/logs; no reescribir `classify_incident_report`; no `triage_strategy`. Respetar `data-model.md` `RuleBasedTriageClassifier`, `data-model.md` `classify_incident_report`, `data-model.md` `TriageResult.strategy`, `data-model.md` `TriageResult.similar_incident_ids`, `data-model.md` `SeverityLevel`, `data-model.md` `RecommendedTeam`. Sólo outbound.
- [x] T010 `src/adapters/outbound/factory.py` `create_incident_service`: `load_dotenv_if_needed`, `DATABASE_URL`, `create_repository`, `_is_postgres`, `_has_gemini_api_key`; **baseline** sin clave ⇒ `triage_classifier=RuleBasedTriageClassifier(strategy="heuristic_fallback")`; conservar `semantic_store`/`duplicate_detector`; **sólo** outbound lee `GEMINI_API_KEY`/`GEMINI_MODEL`/`GEMINI_EMBEDDING_MODEL`; `GEMINI_API_KEY` `strip`, no vacío, no `tu_api_key_de_google_ai_studio`; no `GEMINI_API_KEY` en domain/application/inbound; `RuleBasedTriageClassifier` no clave. (Selección `LangGraphTriageAgent` clave válida ⇒ **US3**; `PgVectorIncidentSemanticStore` sin cambios.) Respetar `data-model.md` `RuleBasedTriageClassifier`, `data-model.md` `IncidentSemanticSearchPort`, `data-model.md` `TriageClassifierPort`. No `raw_text`. `factory` único punto de composición.

**Checkpoint**: fundación lista; `TriageResult.strategy`/`similar_incident_ids`, `TriageClassifierPort`, `IncidentService.triage_classifier`, `IncidentCreationResult`, `RuleBasedTriageClassifier`, factory base pasan; **45/45** sin regresión; `uv run ruff check src/`; puede empezar cualquier US.

---

## Phase 3: User Story 1 - Entender un reporte aunque no use palabras clave (Priority: P1) 🎯 MVP

**Goal**: clasificar reportes parafraseados reales sin exigir `502`/`urgente`/literal, con `strategy="langgraph_agent"` válido y `similar_incident_ids` válido, sin romper triaje directo ni registro.

**Independent Test**: un reporte crítico de pagos parafraseado sin `502` ni `urgente` (`INC-6001`, `Ninguna venta llega a completarse...`) por triaje directo ⇒ `P0`, `payments-gateway`, `Backend-Core`, `strategy="langgraph_agent"`; offline con LLM falso + `IncidentSemanticSearchPort` memoria. Ver `spec.md` escenario 1; `quickstart.md` §4.1.

### Tests for User Story 1 ⚠️

> **Write FIRST; ensure FAIL before implementation.**

- [x] T011 [P] [US1] `tests/test_spec_006_triage_agent.py`: `test_bdd_agentic_paraphrased_triage_without_502_nor_urgente` — Given `INC-6001` raw_text `Ninguna venta llega a completarse: cada compra termina con error en el checkout y los clientes no pueden pagar`, sin `502` ni `urgente`, `IncidentSemanticSearchPort` memoria + **LLM falso determinista** (`.with_structured_output`), When triaje (`POST /api/v1/incidents/triage` / `IncidentService.triage_incident`), Then `severity="P0"`, `component="payments-gateway"`, `recommended_team="Backend-Core"`, `strategy="langgraph_agent"`, `similar_incident_ids` lista JSON válida ≤3 real `[]`, `SeverityLevel`, `RecommendedTeam`, **100% offline**, no `triage_strategy`. 1:1 `spec.md` US1 escenario 1. Cita `data-model.md` `TriageResult.strategy`, `data-model.md` `TriageResult.severity`, `data-model.md` `TriageResult.component`, `data-model.md` `TriageResult.recommended_team`, `data-model.md` `TriageResult.similar_incident_ids`.

### Implementation for User Story 1

- [x] T012 [US1] `src/adapters/outbound/langgraph_triage_agent.py`: `LangGraphTriageAgent` implementando `TriageClassifierPort` (`data-model.md` `LangGraphTriageAgent`, `data-model.md` `TriageClassifierPort.classify`); `StateGraph`; `src.application`/`src.domain` no importan LangGraph. sólo outbound; no inbound; no domain. no `triage_strategy`; no `raw_text` output/echo/logs. (`Pydantic` outbound sólo `.with_structured_output`, no dominio.)
- [x] T013 [US1] `LangGraphTriageAgent` **nodo `retrieve_similar_incidents`** (`data-model.md` `retrieve_similar_incidents`): reutilizar `IncidentSemanticSearchPort.search_similar` (`data-model.md` `IncidentSemanticSearchPort.search_similar`, `data-model.md` `SimilarIncidentMatch`); `query_text` = reporte (+ `title` si aplica); **`only_open=false`, `limit=3`, `min_similarity=0.45`**; `RESOLVED` incluido; **no `only_open=true`/`limit=5`/`0.50`**; `exclude_incident_id` no requerido; **no `DuplicateDetectorPort`**; no `is_duplicate`/`duplicate_of`; `similar_incident_ids` IDs reales `SimilarIncidentMatch.incident_id` (`data-model.md` `SimilarIncidentMatch.incident_id`, `data-model.md` `TriageResult.similar_incident_ids`) ≤3 orden descendente; sin inventar; sin playbook; no persistir; `similar=[]` si `None`/vacío/falla/timeout/datos inválidos **no abortar**; **falla semántica no implica `heuristic_fallback`**; no `raw_text` output/echo/logs. (US2 profundiza; aquí nodo + no bloqueo.)
- [x] T014 [US1] `LangGraphTriageAgent` **nodo `reason_triage`** (`data-model.md` `reason_triage`): `ChatGoogleGenerativeAI.with_structured_output(...)`; `GEMINI_API_KEY`/`GEMINI_MODEL` sólo outbound; **no** confiar `strategy`/`similar_incident_ids` del proveedor; `similar` de recuperación no proveedor; `strategy="langgraph_agent"` seteado; `P0/P1/P2/P3`, `Backend-Core/Platform-SRE/Data-DBA/Security-IAM`, `TeamName`/`RecommendedTeam`, `component`, `duplicate_group_key`, `rationale`, `consistency_ratio`, `SeverityLevel`, `RecommendedTeam`, `TriageResult` válidos (`data-model.md` `reason_triage`, `data-model.md` `SeverityLevel`, `data-model.md` `RecommendedTeam`, `data-model.md` `TriageResult.*`); sin `raw_text`/`title`/`incident_id` output trust; sin `triage_strategy`. `consistency_ratio=1.0`. runnable **inyectable** offline. **no** reimplementar reglas deterministas fuera del dominio; no saltarse puerto/fallback/validación. (US3 `fallback_rule_based`.)
- [x] T015 [US1] `LangGraphTriageAgent` **nodo `fallback_rule_based`** + **aristas condicionales** (`data-model.md` `fallback_rule_based`, `data-model.md` `LangGraphTriageAgent`): `START→retrieve_similar_incidents→reason_triage→END`; condicional tras recuperación (fallo→`reason_triage` con `similar=[]`, **no** `heuristic_fallback` sólo por semántica) y tras razonamiento (`reason_triage→fallback_rule_based` si no `TriageResult` válido / `SeverityLevel`/`TeamName`/`RecommendedTeam` inválido / estructura / proveedor error/timeout / sin clave / `triage_strategy`); `fallback_rule_based→END`. `RuleBasedTriageClassifier` + `classify_incident_report`; `strategy="heuristic_fallback"`, `similar=[]`, `consistency_ratio=1.0`, `raw_text` no echo. (US3 prueba; aquí estructura.)
- [x] T016 [US1] `src/adapters/outbound/factory.py` `create_incident_service` (`data-model.md` `LangGraphTriageAgent`, `data-model.md` `RuleBasedTriageClassifier`): clave válida `_has_gemini_api_key` ⇒ `LangGraphTriageAgent(semantic_store=IncidentSemanticSearchPort..., fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback"))`; inyectar `triage_classifier`; `GEMINI_*` sólo outbound; `PgVectorIncidentSemanticStore` cuando disponible sin exigirlo; sin clave ⇒ **US3** `RuleBasedTriageClassifier`. (US3 completa fallback; aquí key→agente.) No `raw_text`. (Coordina con T010.)

**Checkpoint**: US1 funcional e independiente; `P0/payments-gateway/Backend-Core`, `strategy="langgraph_agent"`, offline; **45/45**; Ruff.

---

## Phase 4: User Story 2 - Usar incidentes pasados como contexto (Priority: P1)

**Goal**: consultar historial parecido antes de clasificar y exponer qué incidentes pasados reales sirvieron de referencia (≤3, orden desc, sin inventar, sin playbook, sin duplicar).

**Independent Test**: 4 incidentes pasados parecidos `INC-PAST-1..4` + nuevo reporte relacionado ⇒ `similar_incident_ids` lista JSON ≤3 = `INC-PAST-1,2,3` orden similitud desc, sin `INC-PAST-4`, sin IDs inventados; retrieval `only_open=false,limit=3,min_similarity=0.45`; no playbook; no crea/modifica; `duplicate_of` separado. Ver `spec.md` escenario 2; `quickstart.md` §4.2.

### Tests for User Story 2 ⚠️

- [x] T017 [P] [US2] `tests/test_spec_006_triage_agent.py`: `test_bdd_historical_similar_incidents_enrichment` — Given 4 históricos `INC-PAST-1/2/3/4`, sin playbook, `IncidentSemanticSearchPort` memoria, When clasificar nuevo reporte relacionado, Then `similar_incident_ids` JSON lista ≤3 = `INC-PAST-1,INC-PAST-2,INC-PAST-3` orden similitud descendente, no `INC-PAST-4`, no inventados, no referencias sin incidente real, `retrieve_similar_incidents` `only_open=false`,`limit=3`,`min_similarity=0.45`, no `only_open=true`, no duplicado inferido, **100% offline**. 1:1 `spec.md` US2 escenario 2. Cita `data-model.md` `TriageResult.similar_incident_ids`, `data-model.md` `SimilarIncidentMatch.incident_id`, `data-model.md` `IncidentSemanticSearchPort.search_similar`, `data-model.md` `retrieve_similar_incidents`, `data-model.md` `SimilarIncidentMatch.similarity_score`.

### Implementation for User Story 2

- [x] T018 [US2] `src/adapters/outbound/langgraph_triage_agent.py` `retrieve_similar_incidents` (`data-model.md` `retrieve_similar_incidents`, `data-model.md` `IncidentSemanticSearchPort.search_similar`): consultar `IncidentSemanticSearchPort` **antes de clasificar**; `query_text` reporte + `title` si disponible; `only_open=false`; `limit=3`; `min_similarity=0.45`; no `exclude_incident_id` requerido; no segundo puerto; `RESOLVED` incluido; no crea/modifica; no playbook; no `DuplicateDetectorPort`; `similar_incident_ids`=`SimilarIncidentMatch.incident_id` (`data-model.md` `SimilarIncidentMatch.incident_id`) real ≤3 orden descendente; sin `title`/`snippet`/`similarity_score`/`status`/`component`/`raw_text` expuesto; `[]` vacío/falla/timeout/datos inválidos/no store; no `None`; no persistir `similar_incident_ids`; no `triage_strategy`. (Cierra T013.) `similar` no decide duplicado. 
- [x] T019 [US2] `src/application/services.py` + outbound: propagar `similar_incident_ids` aditivo en `TriageResult`, `IncidentCreationResult`, `TriageResponse`, `IncidentCreatedResponse`, CLI, MCP (`data-model.md` `TriageResult.similar_incident_ids`, `data-model.md` `TriageResponse.similar_incident_ids`, `data-model.md` `IncidentCreatedResponse.similar_incident_ids`, `data-model.md` `IncidentCreationResult.similar_incident_ids`); tupla→JSON lista; `[]`; ≤3; no `None`; no `triage_strategy`; `consistency_ratio` no se añade donde no estaba; no `raw_text`. `create_incident` recuperación pre-clasificación; `index_incident` posterior separado/best-effort; `similar` no influye `is_duplicate`/`duplicate_of`/`duplicate_group_key`. (Paridad US5.) `RuleBasedTriageClassifier` `similar=()`; `fallback` `similar=[]`.

**Checkpoint**: US1 + US2 funcionan; `similar_incident_ids` real ≤3 desc, `[]`, no inventados; **45/45** + test US2; Ruff.

---

## Phase 5: User Story 3 - Nunca dejar de responder si falla la IA (Priority: P1)

**Goal**: sin IA, sin credencial, fallo/timeout, o salida no conforme ⇒ clasificación determinista válida `strategy="heuristic_fallback"`, nunca sin respuesta; `RuleBasedTriageClassifier` automático común REST/CLI/MCP; semántica no bloqueante.

**Independent Test**: `INC-6003`, `No puedo ingresar a mi cuenta; aparece bloqueada`, sin `GEMINI_API_KEY` **o** proveedor falla/timeout/`SeverityLevel` inválido/`recommended_team` inválido/estructura inválida ⇒ `P2`, `auth-identity`, `Security-IAM`, `auth-identity:account-lockout`, `strategy="heuristic_fallback"`, mismo resultado que `RuleBasedTriageClassifier`/`classify_incident_report`, `similar=[]`, no `INTERNAL_ERROR`. Ver `spec.md` escenario 3; `quickstart.md` §4.3.

### Tests for User Story 3 ⚠️

- [x] T020 [P] [US3] `tests/test_spec_006_triage_agent.py`: `test_bdd_automatic_fallback_on_ai_failure_or_missing_gemini_api_key` — Given `INC-6003`, raw_text `No puedo ingresar a mi cuenta; aparece bloqueada`, sin `GEMINI_API_KEY` **o** servicio IA falla/timeout/severidad inválida/equipo inválido, When triaje, Then responde sin dejar sin respuesta, `severity="P2"`, `component="auth-identity"`, `recommended_team="Security-IAM"`, `duplicate_group_key="auth-identity:account-lockout"`, `strategy="heuristic_fallback"`, `similar_incident_ids=[]`, mismo resultado determinista que respaldo por reglas, no `INTERNAL_ERROR`, no `raw_text`, **100% offline**. 1:1 `spec.md` US3 escenario 3. Cita `data-model.md` `RuleBasedTriageClassifier`, `data-model.md` `fallback_rule_based`, `data-model.md` `TriageResult.strategy`, `data-model.md` `classify_incident_report`, `data-model.md` `SeverityLevel`, `data-model.md` `RecommendedTeam`.

### Implementation for User Story 3

- [x] T021 [US3] `fallback_rule_based` (`data-model.md` `fallback_rule_based`, `data-model.md` `RuleBasedTriageClassifier`): `RuleBasedTriageClassifier.classify` / `classify_incident_report`; `strategy="heuristic_fallback"`, `similar=[]`, `consistency_ratio=1.0`, `TriageResult` válido; no `raw_text` output/echo/logs; no provider error output; no `triage_strategy`; no `INTERNAL_ERROR`. (Cierra T015.) `RuleBasedTriageClassifier` `strategy="heuristic"` baseline vs `"heuristic_fallback"`. `LangGraphTriageAgent` no `heuristic_fallback` salida agéntica; no `langgraph_agent` en fallback.
- [x] T022 [US3] `LangGraphTriageAgent` fallback automático + validación de salida (`data-model.md` `LangGraphTriageAgent`, `data-model.md` `reason_triage`, `data-model.md` `TriageResult`, `data-model.md` `SeverityLevel`, `data-model.md` `RecommendedTeam`, `data-model.md` `TriageResult.strategy`, `data-model.md` `TriageResult.similar_incident_ids`, `data-model.md` `TriageResult.consistency_ratio`): condicional a `fallback_rule_based` ante `GEMINI_API_KEY` faltante/vacío/whitespace/`tu_api_key_de_google_ai_studio`, no proveedor, excepción, timeout, sin respuesta, sin cuota, salida no estructurada/incompleta/no `TriageResult`, `SeverityLevel` fuera `P0/P1/P2/P3`, `TeamName`/`RecommendedTeam` fuera set válido, `recommended_team` inválido, `component`/`duplicate_group_key`/`rationale` inválido, `strategy` desconocida, `similar_incident_ids` no válido, `triage_strategy`, `consistency_ratio` inválido, `None`; **no** `raw_text` echo/logs; no reintento proveedor; `IncidentSemanticSearchPort` falla **no** implica fallback sólo por semántica. no `raw`.
- [x] T023 [US3] `src/adapters/outbound/factory.py` `create_incident_service` completo (`data-model.md` `RuleBasedTriageClassifier`, `data-model.md` `LangGraphTriageAgent`, `data-model.md` `TriageClassifierPort`): sin `GEMINI_API_KEY` ⇒ `RuleBasedTriageClassifier(strategy="heuristic_fallback")`; clave válida `_has_gemini_api_key` (`GEMINI_API_KEY_ENV`, `GEMINI_PLACEHOLDER_KEY`, no `GEMINI_MODEL`/`GEMINI_EMBEDDING_MODEL` como key) ⇒ `LangGraphTriageAgent` + `fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback")`; `semantic_store` `PgVectorIncidentSemanticStore`/`IncidentSemanticSearchPort` inyectado o `None` (sin store ⇒ sin historial, **no** sin respuesta); `PgVectorIncidentSemanticStore` sin cambios; `DuplicateDetectorPort`/`DATABASE_URL` intactos; `RuleBasedTriageClassifier` no clave; sólo outbound `GEMINI_*`. (Cierra T010/T016.) `factory` sole selection; no inbound `GEMINI`.
- [x] T024 [US3] `RuleBasedTriageClassifier` fallback-mode y app `IncidentService` (`src/application/services.py`, `src/adapters/inbound/api/app.py`, `src/adapters/inbound/cli.py`, `src/adapters/inbound/mcp_server.py`) (`data-model.md` `RuleBasedTriageClassifier`, `data-model.md` `TriageResult.strategy`): fallback común **REST/CLI/MCP** vía `IncidentService`+`TriageClassifierPort`, **no por canal**; `triage_classifier=None` pura baseline `strategy="heuristic"`; sin `langchain`/`langgraph` inbound/app; no `GEMINI_API_KEY` app/inbound. No `raw_text`. `strategy` nunca `null`. 

**Checkpoint**: US1–US3; `heuristic_fallback`, `P2/auth-identity/Security-IAM/auth-identity:account-lockout`, `similar=[]`, sin IA sigue respondiendo; **45/45** + US1-3; Ruff.

---

## Phase 6: User Story 5 - Obtener la misma información por todos los canales (Priority: P1)

**Goal**: misma entrada + mismo historial ⇒ mismos campos de triaje + `strategy` + `similar_incident_ids` por triaje directo y registro completo en HTTP/CLI/MCP; sin duplicar lógica; `create_incident` conserva registro/duplicado.

**Independent Test**: `INC-6005`, `Pagos caídos`, `Los clientes no pueden completar ninguna compra`, mismo historial + aislamiento; `POST /api/v1/incidents/triage`, CLI `triage`, MCP `triage_incident`, MCP `create_incident` (+ `POST /triage`, `POST /api/v1/incidents`, CLI `create`) ⇒ `incident_id/severity/component/recommended_team/duplicate_group_key/rationale` equivalentes, mismo `strategy`, `similar_incident_ids` lista JSON equivalente ≤3; `create_incident` conserva `is_duplicate`,`duplicate_of`,persistencia; **MCP `mcp_server.py` directo**; ningún canal duplica. Ver `spec.md` escenario 5; `quickstart.md` §4.5.

### Tests for User Story 5 ⚠️

- [x] T025 [P] [US5] `tests/test_spec_006_triage_agent.py`: `test_bdd_multi_adapter_parity` — Given `INC-6005`,`Pagos caídos`,`Los clientes no pueden completar ninguna compra`, mismo historial + aislamiento, When mismo reporte por `POST /api/v1/incidents/triage`,`POST /triage`,CLI `triage`,MCP `triage_incident`,MCP `create_incident`,(`POST /api/v1/incidents`,CLI `create`), Then `incident_id,severity,component,recommended_team,duplicate_group_key,rationale` equivalentes, mismo `strategy`, `similar_incident_ids` lista JSON equivalente ≤3, `MCP create_incident` conserva `is_duplicate`,`duplicate_of`,campos registro, `strategy`,`similar_incident_ids`,`SeverityLevel`,`RecommendedTeam`, no `triage_strategy`, no `raw_text`, **ningún canal duplica lógica**, `mcp_server.py` directo, `TestClient`,`CliRunner`,`IncidentService`,`factory`, **100% offline**. 1:1 `spec.md` US5 escenario 5. Cita `data-model.md` `TriageResponse`, `data-model.md` `IncidentCreatedResponse`, `data-model.md` `TriageResult`, `data-model.md` `IncidentCreationResult`, `data-model.md` `IncidentService`, `data-model.md` `TriageClassifierPort`, `data-model.md` `TriageResponse.strategy`, `data-model.md` `IncidentCreatedResponse.strategy`, `data-model.md` `TriageResponse.similar_incident_ids`, `data-model.md` `IncidentCreatedResponse.similar_incident_ids`.

### Implementation for User Story 5

- [x] T026 [P] [US5] `src/adapters/inbound/api/schemas.py` (`data-model.md` `TriageResponse`, `data-model.md` `IncidentCreatedResponse`): `TriageResponse` aditivo `strategy: str`, `similar_incident_ids: list[str]`; conservar `incident_id`,`severity`,`component`,`recommended_team`,`duplicate_group_key`,`rationale`; **no** `triage_strategy`,`raw_text`,`title`,`status`,`created_at`,`is_duplicate`,`duplicate_of`,**no `consistency_ratio` añadido**,no `None`; `similar` lista ≤3; `SeverityLevel`,`RecommendedTeam`,`TeamName`. `IncidentCreatedResponse` aditivo `strategy`,`similar_incident_ids`; conservar `is_duplicate`,`duplicate_of`,`recommended_team`,`duplicate_group_key`,... `Pydantic` sólo inbound; `TriageRequest`/`CreateIncidentRequest` `extra=forbid`,`title`,`raw_text`,`incident_id` no vacío si provisto,`created_at`,`status`,`Pydantic 422`, sin `triage_strategy`, sin `raw_text` echo; no `Pydantic` domain. (Cita `data-model.md` `TriageResponse.*`, `data-model.md` `IncidentCreatedResponse.*`, `data-model.md` `TriageRequest`, `data-model.md` `CreateIncidentRequest`.)
- [x] T027 [P] [US5] `src/adapters/inbound/api/app.py` (`data-model.md` `TriageResponse`, `data-model.md` `IncidentCreatedResponse`, `data-model.md` `IncidentService`, `data-model.md` `TriageClassifierPort`): **`POST /api/v1/incidents/triage`** canónico + **`POST /triage`** compat + `POST /api/v1/incidents`; construir `IncidentService` únicamente vía `src.adapters.outbound.factory`: `create_incident_service()` (compone `triage_classifier`; sin concretos salientes; sin `GEMINI_*` inbound); conservar `create_app(incident_repository=...)` inyección de prueba + `create_incident_repository`/`create_incident_service` fallback sólo factory + `triage_classifier` inyectable; **no** `langchain`/`langgraph`. `TriageResult`→`TriageResponse`, `IncidentCreationResult`→`IncidentCreatedResponse`; `strategy`,`similar_incident_ids`,`is_duplicate`,`duplicate_of`; `ValidationError`,`Pydantic 422`,`INVALID_REQUEST`,`RAW_TEXT_TOO_LONG`,`EMPTY_*`,`INVALID_CREATED_AT`,`INVALID_STATUS`,`INTERNAL_ERROR`; no `triage_strategy`; no `raw_text` output/echo/logs; no `raw_text` error; middleware `application/json`. No duplicar clasificación/fallback. (Paridad US4.)
- [x] T028 [US5] `src/adapters/inbound/cli.py` (`data-model.md` `TriageResponse`, `data-model.md` `IncidentCreatedResponse`, `data-model.md` `IncidentCreationResult`, `data-model.md` `TriageResult`): `triage` `--incident-id`,`--raw-text`,`--human`,default JSON,`_result_payload`,`strategy`,`similar_incident_ids`; `create` `--title`,`--raw-text`,`--incident-id`,`--created-at`,`--status`,`_incident_created_payload`,`is_duplicate`,`duplicate_of`,`strategy`,`similar_incident_ids`; `TriageResponse`/`IncidentCreatedResponse` paridad HTTP; `IncidentService` vía `create_incident_service` (no `IncidentService()` bare/no concreto); `ValidationError`,`EMPTY_*`,`RAW_TEXT_TOO_LONG`,`INVALID_CREATED_AT`,`INVALID_STATUS`,`INTERNAL_ERROR`,**exit 1**,`stderr`,no raw echo; no `triage_strategy`; no `raw_text` output/logs; JSON `ensure_ascii=False`. conserva `triage`,`create`. (Cierra **exit 1** CLI vacío H006; `summary` exit2 no se toca.) 
- [x] T029 [US5] `src/adapters/inbound/mcp_server.py` `triage_incident` (`data-model.md` `IncidentService`, `data-model.md` `TriageResult`, `data-model.md` `TriageResponse`, `data-model.md` `TriageClassifierPort`, `data-model.md` `RuleBasedTriageClassifier`, `data-model.md` `LangGraphTriageAgent`, `data-model.md` `IncidentSemanticSearchPort`, `data-model.md` `retrieve_similar_incidents`): `triage_incident(incident_id,raw_text)->dict`; `_result_payload` + `strategy`,`similar_incident_ids`; `IncidentService.triage_incident`; **solo lectura no persiste**; `factory.create_incident_service`; `ValidationError`→`ToolError`,`_emit_error`,`EMPTY_INCIDENT_ID`,`EMPTY_RAW_TEXT`,`RAW_TEXT_TOO_LONG`,`INTERNAL_ERROR`,`is_error=true`,`stderr`,no `INTERNAL_ERROR` para validación,no raw echo; no `triage_strategy`; no `raw_text`. **docstring detallado actualizado** (uso, cuándo no, efectos read-only, `incident_id`/`raw_text` no vacío `strip`/10.000, returns `incident_id`,`severity` P0–P3,`component`,`recommended_team`,`duplicate_group_key`,`rationale`,`strategy` `heuristic`/`langgraph_agent`/`heuristic_fallback`,`similar_incident_ids` lista JSON ≤3 real `[]`, `TriageClassifierPort`,`RuleBasedTriageClassifier`,`LangGraphTriageAgent`,`IncidentSemanticSearchPort`,`retrieve_similar_incidents`,`only_open=false`,`limit=3`,`min_similarity=0.45`,`classify_incident_report`,`GEMINI_API_KEY`,`P0/P1/P2/P3`,`TeamName`/`RecommendedTeam`, `POST /triage`,`POST /api/v1/incidents/triage`,CLI `triage`, no `triage_strategy`, `raw_text` no echo, no secretos, `ToolError`); sin `langchain`/`langgraph` inbound; no `raw_text`. 
- [x] T030 [US5] `src/adapters/inbound/mcp_server.py` `create_incident` (`data-model.md` `IncidentCreationResult`, `data-model.md` `IncidentCreatedResponse`, `data-model.md` `IncidentService`, `data-model.md` `IncidentCreatedResponse.strategy`, `data-model.md` `IncidentCreatedResponse.similar_incident_ids`, `data-model.md` `DuplicateDetectionResult`, `data-model.md` `Incident`, `data-model.md` `IncidentRepositoryPort`, `data-model.md` `DuplicateDetectorPort`, `data-model.md` `IncidentSemanticSearchPort`, `data-model.md` `TriageClassifierPort`, `data-model.md` `RuleBasedTriageClassifier`, `data-model.md` `LangGraphTriageAgent`, `data-model.md` `classify_incident_report`, `data-model.md` `retrieve_similar_incidents`): `create_incident(title,raw_text,incident_id=None,created_at=None)->dict`; `_incident_created_payload` + `strategy`,`similar_incident_ids` + `is_duplicate`,`duplicate_of`,...; `IncidentService.create_incident` (no `classify_incident_report` directo); `factory`; persiste (`save_incident`); `title`,`raw_text`,`incident_id` no vacío tras `strip`,`incident_id` provisto vacío `EMPTY_INCIDENT_ID`,`None`/omitido ⇒ `INC-xxxxxxxx` `uuid4`,`created_at` ISO-8601/`Z`/offset→naive UTC `INVALID_CREATED_AT`, **no `status`**,`INVALID_STATUS` no MCP; `EMPTY_TITLE`,`EMPTY_RAW_TEXT`,`EMPTY_INCIDENT_ID`,`RAW_TEXT_TOO_LONG`,`INVALID_CREATED_AT`,`INTERNAL_ERROR`,`ToolError`,`_emit_error`,`is_error=true`,`stderr`,no raw echo; **`EMPTY_INCIDENT_ID` no `INTERNAL_ERROR`**; no `triage_strategy`; no `raw_text` output/logs; **docstring detallado actualizado** (uso, efectos persiste/modifica, `IncidentService`,`TriageClassifierPort`,`RuleBasedTriageClassifier`,`LangGraphTriageAgent`,`IncidentSemanticSearchPort`,`DuplicateDetectorPort`,`IncidentRepositoryPort`,`save_incident`,`find_open_duplicates`,`duplicate_of`,`is_duplicate`,`index_incident`,`retrieve_similar_incidents`,`only_open=false`,`limit=3`,`min_similarity=0.45`,`GEMINI_API_KEY`,`classify_incident_report`,`P0–P3`,`TeamName`/`RecommendedTeam`,`strategy`,`similar_incident_ids`,`heuristic`/`langgraph_agent`/`heuristic_fallback`, args, returns `incident_id`,`severity`,`component`,`recommended_team`,`duplicate_group_key`,`rationale`,`is_duplicate`,`duplicate_of`,`strategy`,`similar_incident_ids`, errores, no `triage_strategy`, `raw_text` no echo, no secretos, `ToolError`; sin `status`, `POST /api/v1/incidents`, CLI `create`, `mcp.tool`); `raw_text` no persistido en `TriageResult`; `similar` no influye duplicado; **no** cambiar contrato `similar_incident_ids` persistencia. **Corrige docstring actual** (`classify_incident_report`, autogen en vacío) → `TriageClassifierPort`/`RuleBasedTriageClassifier`/`LangGraphTriageAgent`, `EMPTY_INCIDENT_ID`. 
- [x] T031 [US5] `src/adapters/inbound/mcp_server.py`: no `triage_strategy`/`raw_text` echo/`raw_text` logs/secretos; `ToolError`; no importa `langchain`/`langgraph`/concretos salientes/`sqlite3`/`psycopg`/`PgVector`; sólo `factory`; `stderr`; stdout JSON-RPC; no `raw_text`. Conserva `get_active_incidents_summary`,`evaluate_incident_sla`,`check_health`,`search_similar_incidents` sin `strategy`/`similar_incident_ids` añadidos (`data-model.md` `Incident`, `data-model.md` `DuplicateDetectionResult`; FR-044). 

**Checkpoint**: US1–US3 + US5; paridad `POST /api/v1/incidents/triage`,`POST /triage`,CLI `triage`,MCP `triage_incident`,MCP `create_incident`,`POST /api/v1/incidents`,CLI `create`; `strategy`,`similar_incident_ids`; `mcp_server.py` directo; no `triage_strategy`; **45/45** + US1-3+US5; Ruff.

---

## Phase 7: User Story 4 - Rechazar reportes vacíos antes de usar IA (Priority: P2)

**Goal**: `incident_id`/`title`/`raw_text` obligatorio `""`, sólo espacios, `"\t\n"` rechazado **antes de invocar agente ni fallback**, sin clasificación; cada canal error controlado; `raw_text` no repetido; `incident_id` sólo omitible donde canal documenta autogen.

**Independent Test**: `""`,`" "`,`"\t\n"` en `incident_id`/`title`/`raw_text` por API+CLI+MCP ⇒ API `422`, CLI `1`, MCP `ToolError` controlado (`is_error=true`, no `INTERNAL_ERROR`); no clasificación; agente + fallback no invocados; `EMPTY_INCIDENT_ID`/`EMPTY_TITLE`/`EMPTY_RAW_TEXT`; `raw_text` no en error. Ver `spec.md` escenario 4; `quickstart.md` §4.4.

### Tests for User Story 4 ⚠️

- [x] T032 [P] [US4] `tests/test_spec_006_triage_agent.py`: `test_bdd_reject_empty_or_whitespace_inputs` — Given reporte con `incident_id`/`title`/`raw_text` obligatorio `""` o sólo espacios (`" "`,`"\t\n"`), When procesa por API/CLI/MCP, Then API `422`, CLI `1`, MCP `ToolError` controlado no `INTERNAL_ERROR`, sin clasificación, **no se invoca agente ni respaldo**, `EMPTY_INCIDENT_ID`/`EMPTY_TITLE`/`EMPTY_RAW_TEXT`, error no repite `raw_text`, `incident_id` sólo omitido donde canal permite autogen, `RAW_TEXT_TOO_LONG`, **100% offline**. 1:1 `spec.md` US4 escenario 4. Cita `data-model.md` `IncidentService.triage_incident`, `data-model.md` `IncidentService.create_incident`, `data-model.md` `TriageResult`, `data-model.md` `TriageClassifierPort`, `data-model.md` `IncidentService.triage_classifier`, `data-model.md` `IncidentService`.

### Implementation for User Story 4

- [x] T033 [US4] `src/application/services.py`: `triage_incident` `EMPTY_INCIDENT_ID`,`EMPTY_RAW_TEXT`,`RAW_TEXT_TOO_LONG`; `create_incident` `EMPTY_TITLE`,`EMPTY_RAW_TEXT`,`RAW_TEXT_TOO_LONG`,`EMPTY_INCIDENT_ID` (provisto vacío tras `strip`; `None`/omitido autogen sólo documentado); `title.strip`,`raw.strip`,`incident_id.strip`,`MAX_RAW_TEXT_LENGTH=10000`,`INVALID_CREATED_AT`,`INVALID_STATUS`; **`ValidationError` antes de `triage_classifier.classify`/`IncidentSemanticSearchPort`/`retrieve_similar_incidents`/`RuleBasedTriageClassifier`**; no `raw_text` echo; no `triage_strategy`. Respetar `data-model.md` `IncidentService.triage_incident`, `data-model.md` `IncidentService.create_incident`, `data-model.md` `TriageClassifierPort.classify`, `data-model.md` `IncidentSemanticSearchPort`. (Cierra T006/T007.) `MAX_RAW_TEXT_LENGTH` conserva; `RAW_TEXT_TOO_LONG`,`EMPTY_*` conserva. 
- [x] T034 [US4] `src/adapters/inbound/api/app.py` + `schemas.py`: `Pydantic` `422` `INVALID_REQUEST` + `ValidationError`→`422/...`, `EMPTY_INCIDENT_ID`,`EMPTY_RAW_TEXT`,`EMPTY_TITLE`,`RAW_TEXT_TOO_LONG`,`INVALID_CREATED_AT`,`INVALID_STATUS`,`EMPTY_*`, `raw_text` no echo/logs; `extra=forbid`; no `triage_strategy`. (HTTP mapping.) 
- [x] T035 [US4] `src/adapters/inbound/cli.py`: `ValidationError`→`stderr`,`exit 1`,`_emit_error`, no raw echo; `triage` `EMPTY_INCIDENT_ID`,`EMPTY_RAW_TEXT`,`RAW_TEXT_TOO_LONG`; `create` `EMPTY_TITLE`,`EMPTY_RAW_TEXT`,`EMPTY_INCIDENT_ID`,`RAW_TEXT_TOO_LONG`,`INVALID_CREATED_AT`,`INVALID_STATUS`,`INTERNAL_ERROR`. (Cierra T028 **exit1**; no `INTERNAL_ERROR` para validación.) 
- [x] T036 [US4] `src/adapters/inbound/mcp_server.py`: `ValidationError`→`ToolError` controlado (`is_error=true`,`stderr`,**no `INTERNAL_ERROR`**,no raw echo); `EMPTY_INCIDENT_ID`,`EMPTY_RAW_TEXT`,`EMPTY_TITLE`,`RAW_TEXT_TOO_LONG`,`INVALID_CREATED_AT`,`INVALID_STATUS`; no agente/fallback; no `triage_strategy`; `_emit_error`. (Cierra T029/T030.) `incident_id` provisto vacío `EMPTY_INCIDENT_ID`, `None`/omitido autogen sólo donde documentado. 

**Checkpoint**: US1–US5 completos; vacío/sólo-espacios rechazado antes de IA; API `422`,CLI `1`,MCP `ToolError`; no agente/fallback; **45/45** + 5/5; Ruff.

---

## Phase N: Polish & Cross-Cutting Concerns

**Purpose**: mejoras transversales, trazabilidad, regresión, puerta final.

- [x] T037 [P] `AGENTS.md` (no constitución/ADR): sincronizar estado H006 — `TriageResult.strategy`/`similar_incident_ids`, `TriageClassifierPort`, `triage_classifier`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `IncidentSemanticSearchPort` reutilizado, `retrieve_similar_incidents` `only_open=false,limit=3,min_similarity=0.45`, `strategy` `heuristic`/`langgraph_agent`/`heuristic_fallback`, `GEMINI_API_KEY` (+`GEMINI_MODEL`/`GEMINI_EMBEDDING_MODEL`, sólo outbound), `create_incident_service` inyecta classifier, `POST /api/v1/incidents/triage`, `POST /triage`, `POST /api/v1/incidents`, CLI `triage`/`create` (exit1; `strategy`,`similar_incident_ids`), MCP `triage_incident`/`create_incident`, `tests/test_spec_006_triage_agent.py` 5 offline, `45/45+5/5`, no `triage_strategy`, no nueva dependencia, no persistencia, **no** contradecir constitución/ADR-006; `raw_text`. (Regla constitución sync.) No tocar `.specify/memory/constitution.md` ni `docs/adr/`. 
- [x] T038 `tests/test_spec_006_triage_agent.py` revisar **exact key-set**: sólo añadir `strategy`+`similar_incident_ids` en respuestas de triaje (FR-037/041-045/SC-007/SC-008); no `triage_strategy`; no reescribir asserts antiguas; **no** `skip`/`xfail`; `raw_text` no en errores; `RecommendedTeam`,`SeverityLevel`,`consistency_ratio`,`is_duplicate`,`duplicate_of`,`POST /triage`,CLI `triage`,MCP names,SLA,persistencia intactos. 5/5 + 45/45. 
- [x] T039 `quickstart.md` validation run: `uv run ruff check src/`, `uv run pytest -q tests/test_spec_006_triage_agent.py`, `uv run pytest -q`, `uv run python -m src.domain.sla_calculator`, `uv run python -m src.domain.triage_rules`, `git diff --check`; confirmar resultados `5/5`,`45/45+5/5`, sin red/clave real; referencias `contracts/`,`data-model.md`,`research.md`,`spec.md`. 
- [x] T040 `uv run pytest -v` + `uv run ruff check src/` puerta final; `git diff --check`; no `noqa`; no `skip`/`xfail`; no `triage_strategy`; no `raw_text` output/echo/logs; no `langchain`/`langgraph` en `src.domain`/`src.application`; no `GEMINI_*` domain/app/inbound; no `Pydantic` domain/app; no concretos salientes inbound; sin nueva dependencia; SLA sin cambios. 

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: sin dependencias; puede empezar inmediatamente.
- **Foundational (Phase 2)**: depende de Setup; **BLOQUEA todas las user stories**. Sin `TriageResult.*`, `TriageClassifierPort`, `IncidentService.triage_classifier`, `IncidentCreationResult.*`, `RuleBasedTriageClassifier`, factory base no se inicia ninguna US. T005..T010 después T003/T004. T009 después T004. T010 base después T009. 
- **User Stories (Phase 3+)**: todas dependen de Foundational; luego pueden ir **en paralelo** (si hay capacidad) o secuencial por prioridad **P1→P2**. 
- **Polish (Final)**: depende de todas las US deseadas. 

### User Story Dependencies

- **US1 (P1, Phase 3)**: tras Foundational. No depende de US2/3/4/5. MVP. `LangGraphTriageAgent` + `retrieve_similar_incidents` + `reason_triage` + `fallback_rule_based` estructura. 
- **US2 (P1, Phase 4)**: tras Foundational; **integra** US1 (usa `retrieve_similar_incidents`/agente); independientemente testable con `IncidentSemanticSearchPort` memoria. 
- **US3 (P1, Phase 5)**: tras Foundational; **integra** US1; `fallback_rule_based`,`RuleBasedTriageClassifier`,factory; independientemente testable sin clave/proveedor. 
- **US5 (P1, Phase 6)**: tras Foundational; **integra** US1–US3 outputs; paridad; independientemente testable. 
- **US4 (P2, Phase 7)**: tras Foundational; validación antes de agente; **no** requiere US1–3/5 completos para su test aislado; P2. 

### Within Each User Story

- **Tests PRIMERO** y ver FAIL. Modelos (`TriageResult`,`TriageClassifierPort`,`IncidentCreationResult`,`TriageResponse`,`IncidentCreatedResponse`) en Phase 2 / start. Servicios antes de endpoints. Core antes de integración. Story completa antes de siguiente prioridad. 
- **Models → Services → Endpoints → Integration**. 

### Parallel Opportunities

- **Phase 1**: T002 ∥ T001 (sin editar fuente). 
- **Phase 2**: T003,T004 pueden ir ∥ entre sí; T009 ∥ tras T004; resto tras base. T005/T006/T007/T008 tras T003/T004. T010 tras T009. 
- **Dentro de cada US**: test tasks `[P]` ∥; `[P]` tareas distintos archivos sin dependencias. T012..T016 secuencial-ish (grafo); T026,T027 `[P]`. 
- **Entre US**: tras Phase 2, US1∥US3∥US4∥US5 (+US2 tras US1 parcial) si capacidad; secuencial P1→P2 recomendado. 
- Schemas (T026) ∥ agente (T012) pero T027/29/30 tras T026+T005+T010. 

---

## Parallel Example: User Story 1

```text
# Write test first (fails):
Task T011: tests/test_spec_006_triage_agent.py::test_bdd_agentic_paraphrased_triage_without_502_nor_urgente

# Then implement agent graph (sequence inside one file):
Task T012: src/adapters/outbound/langgraph_triage_agent.py LangGraphTriageAgent
Task T013: retrieve_similar_incidents
Task T014: reason_triage
Task T015: fallback_rule_based + conditional edges
Task T016: src/adapters/outbound/factory.py key->agent
```

## Parallel Example: User Story 5

```text
Task T025 (test, first)
Task T026 [P]: src/adapters/inbound/api/schemas.py
Task T027 [P]: src/adapters/inbound/api/app.py   (needs T026+T005+T010)
Task T028      : src/adapters/inbound/cli.py
Task T029 [P]: src/adapters/inbound/mcp_server.py triage_incident + docstring
Task T030 [P]: src/adapters/inbound/mcp_server.py create_incident + docstring
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete **Phase 1** Setup. 
2. Complete **Phase 2** Foundational (**CRITICAL**). 
3. Complete **Phase 3** US1. 
4. **STOP and VALIDATE**: `test_bdd_agentic_paraphrased_triage_without_502_nor_urgente`, `P0/payments-gateway/Backend-Core`,`strategy="langgraph_agent"`, offline, **45/45**, `uv run ruff check src/`. 
5. Demo if ready. 

### Incremental Delivery

1. Setup + Foundational → fundación. 
2. US1 → validar independiente → demo (**MVP**). 
3. US2 → validar → demo. 
4. US3 → validar → demo. 
5. US5 → validar paridad → demo. 
6. US4 → validar rechazo → demo. 
7. Polish. 

### Parallel Team Strategy

1. Equipo: Setup + Foundational juntos. 
2. Tras Foundational: A=US1, B=US3, C=US4, D=US5; US2 con A tras `retrieve_similar_incidents`. 
3. Stories completas e integradas independientemente; contrato aditivo `strategy`+`similar_incident_ids`; no `triage_strategy`. 

---

## Constrained field coverage

`data-model.md` canónico; cita `Entity.field`. No se restaura restricción sin cambio; sólo añade/narra si la tarea lo hace. **No** `triage_strategy`. Constraints ya vigentes no requieren re-state. 

| Campo (`Entity.field`) | Restricción canónica (ref) | Tarea implementadora |
|---|---|---|
| `TriageResult.incident_id` | required, no default; no inventado | T003; T009; T014 |
| `TriageResult.severity` | `SeverityLevel` P0/P1/P2/P3; invalid→fallback | T003; T014; T022; US tests |
| `TriageResult.component` | required non-empty validated; no invented default | T003; T014; T022 |
| `TriageResult.recommended_team` | `RecommendedTeam`/`TeamName` set válido; invalid→fallback; no ampliar | T003; T014; T022 |
| `TriageResult.duplicate_group_key` | required correlation; no rename; no `similar` confusion | T003; T014; T022 |
| `TriageResult.rationale` | required; no raw echo; no secret | T003; T014; T022 |
| `TriageResult.consistency_ratio` | `float=1.0`; no rename; no `strategy`; no persistence | T003; T009; T014; T022; not transport |
| `TriageResult.strategy` | `str="heuristic"`; `heuristic`/`langgraph_agent`/`heuristic_fallback`; no `triage_strategy`; no `None`; provider no controla | T003; T009; T014; T019; T021; T022; T024 |
| `TriageResult.similar_incident_ids` | `tuple[str,...]=()`; JSON list `[]`; ≤3; real `SimilarIncidentMatch.incident_id`; orden desc; no inventado; no `None`; no persist; no duplicate inference; no playbook | T003; T013; T018; T019; T021; no transport `None` |
| `TriageClassifierPort.classify` | `(incident_id,raw_text)->TriageResult`; no async; no extra args; no `triage_strategy` | T004; T005; T009; T012 |
| `IncidentService.triage_classifier` | `Optional[TriageClassifierPort]=None`; no `src.adapters`; no `RuleBased`/`LangGraph` import; `None`→baseline | T005; T024 |
| `IncidentService.triage_incident` | validar `incident_id`,`raw_text` no vacío `strip`,≤10000; antes IA; no persist; `EMPTY_*`/`RAW_TEXT_TOO_LONG`; no raw echo | T005; T006; T033; T034-36 |
| `IncidentService.create_incident` | `EMPTY_TITLE`,`EMPTY_RAW_TEXT`,`RAW_TEXT_TOO_LONG`,`EMPTY_INCIDENT_ID`(provisto vacío); `title`/`raw`.strip; `incident_id`.strip/`None`→`INC-xxxxxxxx`; `created_at`/`INVALID_CREATED_AT`/`to_naive_utc`; `status`/`INVALID_STATUS`; classify `triage_classifier`; `save_incident`; `find_open_duplicates`; `DuplicateDetectorPort`; `index_incident` best-effort; validar antes agente | T007; T033; T034-36; T030 |
| `IncidentService` | `triage_incident`,`create_incident`,`triage_classifier`,`semantic_store`,`duplicate_detector`,`incident_repository`; no framework/IO | T005-8; T024; T027; T029-30 |
| `IncidentCreationResult.incident_id` | str | T008; T019; T030 |
| `IncidentCreationResult.severity` | `SeverityLevel` | T008; T019 |
| `IncidentCreationResult.component` | str | T008 |
| `IncidentCreationResult.recommended_team` | `RecommendedTeam` | T008 |
| `IncidentCreationResult.duplicate_group_key` | str | T008 |
| `IncidentCreationResult.rationale` | str | T008 |
| `IncidentCreationResult.is_duplicate` | bool; no influido por `similar` | T008; T019; T030 |
| `IncidentCreationResult.duplicate_of` | `list[str]`; no `similar`→`duplicate_of` | T008; T019; T030 |
| `IncidentCreationResult.strategy` | `str`; no `triage_strategy` | T008; T019; T030 |
| `IncidentCreationResult.similar_incident_ids` | tupla domain/list JSON ≤3 `[]`; no persist | T008; T019; T030 |
| `RuleBasedTriageClassifier` | `TriageClassifierPort`; `classify`; `classify_incident_report`; `strategy` `heuristic`/`heuristic_fallback`; `similar=()`; `consistency_ratio=1.0`; no key/network/store/IO; no raw | T009; T021; T023-24; outbound |
| `LangGraphTriageAgent` | `TriageClassifierPort`; `StateGraph`; nodes `retrieve_similar_incidents`,`reason_triage`,`fallback_rule_based`; condicional; `with_structured_output`; `GEMINI_*` outbound; `strategy=langgraph_agent`; fallback; `similar` real; no domain/app; no `triage_strategy`; no raw | T012-16; T021-23; outbound |
| `retrieve_similar_incidents` | nodo; `IncidentSemanticSearchPort.search_similar`; `query_text`; `only_open=false`; `limit=3`; `min_similarity=0.45`; no `only_open=true`/`limit=5`/`0.50`; no exclude req; no `DuplicateDetectorPort`; no abort; `similar=[]`; no inventado; no playbook; no persist | T013; T018; T019 |
| `reason_triage` | `with_structured_output`; validar `P0-P3`,`TeamName`/`RecommendedTeam`,`component`,`duplicate_group_key`,`rationale`,`consistency_ratio`,`TriageResult`; no provider `strategy`/`similar`; `similar` retrieval; `strategy=langgraph_agent`; no `triage_strategy`; no raw | T014; T022 |
| `fallback_rule_based` | `RuleBasedTriageClassifier`/`classify_incident_report`; `strategy=heuristic_fallback`; `similar=[]`; `consistency_ratio=1.0`; no raw/provider output; no `triage_strategy`; no `None` | T015; T021; T022-23 |
| `IncidentSemanticSearchPort.search_similar` | `query_text`,`limit=5`,`only_open=true`,`exclude_incident_id=None`,`min_similarity=0.45`; `SimilarIncidentMatch`; orden DESC; no change; H006 `only_open=false,limit=3,min=0.45`; no `raw_text` output | T004; T013; T018; no change PgVector |
| `IncidentSemanticSearchPort.index_incident` | best-effort; `incident_id,title,raw_text,component,status`; no abort `create_incident`; no change; no `similar` persist | T007; no change |
| `SimilarIncidentMatch.incident_id` | id real; sólo `incident_id` expuesto; no inventado | T013; T018; `TriageResult.similar_incident_ids` |
| `SimilarIncidentMatch.title/component/status/similarity_score/snippet` | no expuesto en `similar_incident_ids`; `IncidentStatus` | T018; no leak |
| `Incident.*` | `incident_id`,`title`,`component`,`severity`,`status`,`created_at`,`resolved_at`,`recommended_team`,`duplicate_group_key`; sin `raw_text`,`strategy`,`similar_incident_ids`,`consistency_ratio`,`triage_strategy`,`TeamName`,`Pydantic`; sin cambios | T003 no tocar; T007; no persist |
| `DuplicateDetectionResult.*` | `is_duplicate`,`duplicate_of`,`strategy`,`rationale`,`candidate_ids`; **no** confundir con `TriageResult.strategy`/`similar_incident_ids`; `DuplicateDetectorPort` separado; no `triage_strategy` | T008 no tocar; T019; T030 |
| `SeverityLevel` | `P0/P1/P2/P3`; sin cambio | T003; T014; T022; `SLA` no tocar |
| `RecommendedTeam`/`TeamName` | `Backend-Core`,`Platform-SRE`,`Data-DBA`,`Security-IAM`; `TeamName`=`RecommendedTeam`; sin ampliar; sin renombrar | T003; T014; T022; no `TeamName` |
| `TriageResponse` + `.strategy` + `.similar_incident_ids` | conserva base; aditivo `strategy`,`similar_incident_ids list[str]`; no `triage_strategy`; no `raw_text`; no `consistency_ratio` añadido; no `None`; no `is_duplicate`/`duplicate_of`; `Pydantic` inbound; `POST /api/v1/incidents/triage`,`POST /triage`,CLI `triage`,MCP `triage_incident` | T026; T027; T028; T029; T025 |
| `IncidentCreatedResponse` + `.strategy` + `.similar_incident_ids` | conserva base+`is_duplicate`,`duplicate_of`; aditivo `strategy`,`similar_incident_ids`; no `triage_strategy`; no `raw_text`; no `title`/`status`/`created_at`; no `consistency_ratio` req; `POST /api/v1/incidents`,CLI `create`,MCP `create_incident` | T026; T027; T028; T030; T025 |
| `TriageRequest` / `CreateIncidentRequest` | `extra=forbid`; no `triage_strategy`; `raw_text`,`title`,`incident_id`,`created_at`,`status`; no `raw_text` echo; `Pydantic 422` | T026; T034 |
| `RuleBasedTriageClassifier.fallback` / `LangGraphTriageAgent` no-key | `RuleBasedTriageClassifier(strategy="heuristic_fallback")`; no `LangGraphTriageAgent` sin clave; no key `RuleBased` | T010; T016; T023; `_has_gemini_api_key` |
| `GEMINI_API_KEY`/`GEMINI_MODEL`/`GEMINI_EMBEDDING_MODEL` | sólo outbound; `GEMINI_API_KEY` `strip`,no vacío,no `tu_api_key_de_google_ai_studio`; no `GEMINI_MODEL`/`GEMINI_EMBEDDING_MODEL` como key; no domain/app/inbound; no secretos | T010; T016; T022-23; no leak |
| `MAX_RAW_TEXT_LENGTH` | `10000` tras `strip`; `RAW_TEXT_TOO_LONG` | T006; T007; T033 |
| `EMPTY_INCIDENT_ID`/`EMPTY_RAW_TEXT`/`EMPTY_TITLE` | no vacío `strip`; antes IA; no raw echo; API `422`,CLI `1`,MCP `ToolError`; `EMPTY_INCIDENT_ID` provisto vacío; `incident_id` `None` autogen sólo documentado | T006-7; T033-36 |

**Canonical sources**: `data-model.md`, `contracts/triage-result.md`, `contracts/triage-classifier-port.md`, `contracts/adapter-parity.md`, `spec.md`, `plan.md`, `research.md`, `docs/adr/006-agente-triaje-langgraph-con-fallback.md`, `.specify/memory/constitution.md`, `quickstart.md`. 

---

## Notes

- `[P]` = tareas paralelizables, distintos archivos, sin dependencias. `[Story]` = US1..US5. Setup/Foundational/Polish sin `[Story]`. IDs `TNNN` secuenciales en orden de ejecución. 
- **Tests** incluidas (P.V + `bdd-acceptance` + `FR-039/FR-040/SC-001`, pedido explícito). Test-first; `test_bdd_*` 1:1; `spec.md` scenario + `specs/006-langgraph-triage-agent/spec.md`. **100% offline**; no `skip`/`xfail`. 
- **45/45** sin regresión; sólo ajuste aditivo `strategy`+`similar_incident_ids` (`FR-037`,`FR-045`); no eliminar/renombrar/reordenar/cambiar; no `triage_strategy`. 
- **Hexagonal**: `src.domain` puro; `src.application` `TriageClassifierPort`; outbound `RuleBased`+`LangGraph`; `factory` composición; inbound delgado; `Pydantic` sólo inbound + outbound `.with_structured_output`; `mcp_server.py` no `langchain`/`langgraph`; Ruff `uv run ruff check src/`. 
- **ADR-006** (Opción B + supersession parcial) y constitución; no `SLA`(ADR-002)/duplicados(`DuplicateDetectorPort`)/`IncidentSemanticSearchPort`/`PgVector`/`Incident` cambios; no persistencia `strategy`/`similar`; no nueva dependencia; no `TeamName`; no `triage_strategy`; no `raw_text` echo/logs. 
- **Commit** tras tarea o grupo lógico; **checkpoint** por fase; `quickstart.md` validación. No `raw_text` en tests de error.
