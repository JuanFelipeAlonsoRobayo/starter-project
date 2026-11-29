# Implementation Plan: Triaje agéntico con LangGraph y respaldo determinista

**Branch**: `006-langgraph-triage-agent` | **Date**: 2026-11-28 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/006-langgraph-triage-agent/spec.md`

**Note**: This plan stops after Phase 1 design. `tasks.md` is not created; no application source or test file is created by this plan. The detailed implementation intent is represented here for later `/speckit.tasks` and implementation, not executed.

## Summary

**Primary requirement**: Hito 006 classifies both direct triage and complete incident registration using a semantic agent that understands paraphrased reports, retrieves up to 3 real similar historical incidents as context, and always returns a valid result without requiring AI availability.

**Technical approach**: Keep `src/domain/` pure and deterministic; add `TriageClassifierPort.classify(incident_id, raw_text) -> TriageResult`; extend `TriageResult` additively with `strategy` and `similar_incident_ids`; inject `triage_classifier` into `IncidentService`; implement `RuleBasedTriageClassifier` and `LangGraphTriageAgent` only in `src/adapters/outbound/`; reuse `IncidentSemanticSearchPort`; preserve `classify_incident_report`; guarantee automatic `RuleBasedTriageClassifier` fallback on `heuristic_fallback`; keep semantic retrieval non-blocking; expose identical additive output through HTTP, CLI, MCP, and `create_incident`; preserve all existing contracts and the 45 existing tests.

The reserved field name is **`strategy`**, never `triage_strategy`. Domain `strategy` type is `str`, default `"heuristic"`, allowed values `"heuristic"`, `"langgraph_agent"`, `"heuristic_fallback"`. Domain `similar_incident_ids` is `tuple[str, ...]`, default `()`, maximum 3 real IDs, serialized as JSON `list[str]`, never `None`; `consistency_ratio=1.0` remains.

## Technical Context

**Language/Version**: Python >= 3.10, `uv`, non-installable package (`[tool.uv] package = false`).

**Primary Dependencies**: FastAPI; Pydantic v2; Typer; `mcp[cli]`; `langchain-google-genai`; `langgraph`; `pgvector`; `psycopg[binary]`; SQLite3 standard library; `pytest`; `httpx`; Ruff. No new runtime or development dependency is required. ADR-006 already approves `langchain-google-genai`, LangGraph, `TriageClassifierPort`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, and `IncidentSemanticSearchPort` reuse.

**Storage**: existing SQLite/PostgreSQL repositories; optional `IncidentSemanticSearchPort`, currently `PgVectorIncidentSemanticStore` on PostgreSQL; no `strategy`, `similar_incident_ids`, `triage_strategy`, or `consistency_ratio` persistence added; no new table, migration, index, or duplicate detection change; `RuleBasedTriageClassifier` requires no storage, network, LLM, key, or semantic store.

**Testing**: `pytest`; `uv run pytest -v`; `uv run ruff check src/`; `uv run python -m src.domain.sla_calculator`; `uv run python -m src.domain.triage_rules`. H006 tests are 100% offline with in-memory `IncidentSemanticSearchPort`, fake deterministic LLM/runnable, in-memory repositories/test doubles, FastAPI `TestClient`, Typer `CliRunner`, direct `mcp_server.py`, no real network, no real `GEMINI_API_KEY`, no real LangGraph provider, no external service. The 5 mandatory BDD scenarios map 1:1 to `tests/test_spec_006_triage_agent.py` in the implementation phase; no test file is created here. Existing 45 tests run unchanged except additive key-set expectations permitted by spec FR-045.

**Target Platform**: Linux service; HTTP/FastAPI, CLI/Typer, MCP; Python application with REST, CLI, and MCP inbound adapters; no UI.

**Performance Goals**: no new latency/throughput target; retrieval is bounded `limit=3`, `min_similarity=0.45`, no playbook scan, no extra persistence; `raw_text` remains max 10.000 after `strip()`; no additional request schema change.

**Constraints**: `src/domain/` 100% pure deterministic standard library; no FastAPI, Pydantic, Typer, MCP, LLM SDK, LangChain, LangGraph, HTTP, IO, `os.environ`, DB, network, or clock; no `src.application`/`src.adapters` imports from domain. `src/application/` only stdlib + `src.domain`, no adapters/frameworks/SQL/LLM. `src.adapters.inbound/` thin; no concrete outbound/repository; only `src.adapters.outbound.factory`. `src.adapters.outbound/` implements ports; only outbound reads `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL`, and DB configuration; `src.domain/triage_rules.py::classify_incident_report` remains pure. `RecommendedTeam` currently represents `TeamName`; `SeverityLevel` unchanged. `Pydantic` schemas only inbound HTTP and LangGraph structured-output schemas outbound. No exceptions for fallback; no `skip`/`xfail`; no domain rewrite; no `triage_strategy`; no `TeamName` expansion; no `SLA` changes; no `docs/adr` rewrite; no constitution change in this phase.

**Scale/Scope**: existing IncidentOps scale; 5-field additive triage enrichment; max 3 similar IDs; direct triage remains non-persisting; `create_incident` retains persistence and duplicate behavior; `POST /api/v1/incidents/triage`, backward-compatible `POST /triage`, `POST /api/v1/incidents`, CLI `triage`, CLI `create`, MCP `triage_incident`, MCP `create_incident`; no other contracts change. No `[NEEDS CLARIFICATION]` remains.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

### Pre-Phase 0

| Constitution gate | Plan check | Result |
|---|---|---|
| ADR first for architecture/stack change | `docs/adr/006-agente-triaje-langgraph-con-fallback.md` exists and approves Option B; no ADR rewrite; no new dependency | PASS |
| Principle I — pure deterministic domain + guaranteed fallback | `TriageResult` only receives data; `classify_incident_report` unchanged; `RuleBasedTriageClassifier` wraps domain; no `langchain`/`langgraph`/MCP/LLM in `src/domain`; `strategy`/`similar_incident_ids` do not alter `Incident` or SLA | PASS |
| Partial ADR-006 supersession | triage can be agentic but baseline/fallback remains `RuleBasedTriageClassifier` + `classify_incident_report`; `strategy="heuristic"` vs `"heuristic_fallback"` explicit; SLA remains deterministic ADR-002 | PASS |
| Principle II — hexagonal | `TriageClassifierPort` in `src/application`; `RuleBasedTriageClassifier` and `LangGraphTriageAgent` outbound; `IncidentService` uses only port + pure `classify_incident_report`; inbound has no agent/provider imports; outbound does not import inbound; `IncidentSemanticSearchPort` injected | PASS |
| Composition | `create_incident_service()` in `src.adapters.outbound.factory` selects `LangGraphTriageAgent` when `GEMINI_API_KEY` valid or `RuleBasedTriageClassifier` when missing; `GEMINI_*` not read in domain/application/inbound | PASS |
| Output parity | `strategy`, `similar_incident_ids` additive on triage `TriageResult`, `TriageResponse`, `IncidentCreatedResponse`, CLI JSON, MCP; `create_incident` retains existing fields; `POST /api/v1/incidents/triage` added; `POST /triage` retained; `POST /api/v1/incidents` preserved; no `triage_strategy` | PASS |
| Validation | required nonblank checks before semantic retrieval/agent; API 422; CLI exit 1; MCP controlled validation error; no raw text in errors; no fallback for invalid input | PASS |
| Semantic failure | `retrieve_similar_incidents` `only_open=false`, `limit=3`, `min_similarity=0.45`; empty/failure/timeout/invalid data => continue with `similar=[]`, no abort; no invented IDs; no playbook; no duplicate inference; semantic failure alone not necessarily `heuristic_fallback` | PASS |
| Deterministic fallback | missing `GEMINI_API_KEY`, provider error/timeout, invalid `SeverityLevel`, invalid `TeamName`/`RecommendedTeam`, invalid structure/output => `RuleBasedTriageClassifier.classify(classify_incident_report)` => `strategy="heuristic_fallback"`; no AI-only response | PASS |
| Principle IV — Ruff boundaries | no prohibited imports; `typing.Protocol`; absolute imports; no `TID251`/`TID252`; no weakening Ruff; no `noqa`; `src/application` cannot import `RuleBasedTriageClassifier`; `factory` does composition | PASS |
| Principle V — BDD + offline tests + no regression | 5 H006 scenarios `Given/When/Then`, `test_bdd_*`, one per scenario; 100% offline doubles; `POST /triage` + CLI + MCP parity + `create_incident`; no `skip`/`xfail`; no old assertion weakening; target `45 + 5`, `45/45` existing no regression plus H006 green | PASS |
| Backwards compatibility | `strategy` default, `similar_incident_ids` default, `consistency_ratio=1.0`, no removals/renames/reorders, old output fields/errors retained, `RecommendedTeam`, `is_duplicate`, `duplicate_of`, `POST /triage`, CLI `triage`, MCP names retained; no persistence format change; no `triage_strategy` | PASS |
| Spec / clarification / ADR consistency | H006 spec FR-001–FR-045, SC-001–SC-008; resolved defaults; `strategy`; `similar_incident_ids` tuple domain/list JSON max3; semantic fallback; `IncidentSemanticSearchPort`; 45 tests; `RuleBasedTriageClassifier`; no contradictory field name | PASS |

**Pre-Phase 0 result**: `PASS`; no unjustified violations; no research unknowns.

### Post-Phase 1 Re-check

| Gate | Post-design result |
|---|---|
| Domain purity | `data-model.md` keeps only stdlib types in `TriageResult`; no provider schema, `Pydantic`, IO, env, network, adapter; no `TeamName` rename; no SLA/persistence changes | PASS |
| Application boundary | `TriageClassifierPort` defined in `src/application/ports.py`; `IncidentService` depends only on `src.domain` + `typing`; `triage_classifier: Optional[...]`; no outbound import; no provider type; no `RuleBasedTriageClassifier` import from application; fallback pure `classify_incident_report` remains; `IncidentCreationResult` additive | PASS |
| Outbound boundary | `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `StateGraph`, `ChatGoogleGenerativeAI`, `IncidentSemanticSearchPort`, `PgVector`, `os.environ`, `GEMINI_*` confined outbound; no `langchain`/`langgraph` in domain; no provider network in app; no business rule duplication; no playbooks; no inbound imports | PASS |
| Inbound boundary | `TriageResponse`, `IncidentCreatedResponse`, Pydantic, `ValidationError`, `ToolError`, `CLI` exit mapping, `mcp_server.py`, `factory` only; no domain changes; no provider logic; no `triage_strategy`; no parity duplication; no `raw_text` error echo | PASS |
| Output contract | `contracts/triage-result.md`, `contracts/triage-classifier-port.md`, `contracts/adapter-parity.md`: `strategy`, `similar_incident_ids`, `TriageResult`, `TriageResponse`, `IncidentCreatedResponse`, `IncidentCreationResult`, `RecommendedTeam`, `SeverityLevel`, `consistency_ratio`, `is_duplicate`, `duplicate_of`, `POST`, `CLI`, `MCP`, `create_incident`, `triage_incident`; defaults and fallback explicit | PASS |
| Offline testability | no hidden live provider; fake LLM + `IncidentSemanticSearchPort` double + in-memory repository; no network/key requirement; deterministic `RuleBasedTriageClassifier`; `mcp_server.py` direct; factory testable; no global env mutation; no production data | PASS |
| Quality gates | planned `uv run ruff check src/`, `uv run pytest -v`, SLA + triage demos, `uv run pytest -q tests/test_spec_006_triage_agent.py`, `uv run pytest -q`, `git diff --check`; no test created in this phase; no gate disabled | PASS |

**Post-Phase 1 result**: `PASS`; no unjustified violations; no `[NEEDS CLARIFICATION]`.

## Complexity Tracking

No constitution violation is introduced. No extra layer, store, playbook, duplicate detector, `TeamName`, `triage_strategy`, persistence field, network requirement in tests, or new dependency is needed. The only additional port is explicitly approved by ADR-006 and resolves outbound LLM coupling. The outbound `RuleBasedTriageClassifier` adapter wraps pure domain rules; `src/application` does not import outbound. `LangGraphTriageAgent` internally composes `RuleBasedTriageClassifier`; no cyclic dependency is created. The simplest alternative—keeping direct `classify_incident_report` only—was rejected because it cannot satisfy semantic classification while preserving portability, testability, and guaranteed fallback. `POST /api/v1/incidents/triage` is additive and `POST /triage` remains; no duplicate business logic. `IncidentCreatedResponse` additive changes are reflected in backwards compatibility, not new architecture.

## Project Structure

### Documentation (this feature)

```text
specs/006-langgraph-triage-agent/
├── plan.md              # This file (/speckit.plan output)
├── research.md          # Phase 0 output
├── data-model.md        # Phase 1 output
├── quickstart.md        # Phase 1 validation guide
├── checklists/
│   └── requirements.md  # Existing spec quality checklist, unchanged by this command
├── contracts/           # Phase 1 output
│   ├── triage-result.md
│   ├── triage-classifier-port.md
│   └── adapter-parity.md
└── tasks.md             # Phase 2 output; NOT created by /speckit.plan
```

The original `checklists/requirements.md` remains a quality checklist for `spec.md`, not a duplicate test suite.

### Source Code (repository root)

```text
src/
├── domain/
│   ├── models.py                         # TriageResult additive fields only; RecommendedTeam unchanged
│   ├── triage_rules.py                   # classify_incident_report pure baseline/fallback, unchanged behavior
│   └── sla_calculator.py                 # unchanged
├── application/
│   ├── ports.py                          # TriageClassifierPort + existing IncidentSemanticSearchPort
│   └── services.py                       # triage_classifier injection; triage_incident + create_incident shared
└── adapters/
    ├── inbound/
    │   ├── api/
    │   │   ├── app.py                    # /triage + /api/v1/incidents/triage + /api/v1/incidents output
    │   │   └── schemas.py                # TriageResponse + IncidentCreatedResponse additive
    │   ├── cli.py                        # triage + create, JSON/human mapping, exit 1
    │   └── mcp_server.py                 # triage_incident + create_incident output + detailed docstrings
    └── outbound/
        ├── langgraph_triage_agent.py      # RuleBasedTriageClassifier + LangGraphTriageAgent + nodes
        ├── factory.py                     # triage classifier + semantic store composition; GEMINI only here
        ├── pgvector_semantic_store.py     # existing IncidentSemanticSearchPort implementation
        ├── langgraph_duplicate_detector.py# existing DuplicateDetectorPort; independent
        └── ...                            # existing repositories unchanged

tests/
└── test_spec_006_triage_agent.py          # planned 5 offline BDD tests; not created in this phase

docs/adr/006-agente-triaje-langgraph-con-fallback.md
.specify/memory/constitution.md
```

**Structure Decision**: retain the existing hexagonal layout in `src/domain`, `src/application`, `src/adapters/inbound`, `src/adapters/outbound`. Put both `RuleBasedTriageClassifier` and `LangGraphTriageAgent` in `src/adapters/outbound/langgraph_triage_agent.py`; define `TriageClassifierPort` in `src/application/ports.py`; `factory.py` is sole composition point; `IncidentService` receives `triage_classifier`. No source tree is generated by this plan.

## Phase 0: Outline & Research

### Unknowns

No `[NEEDS CLARIFICATION]`. Technical Context has no unresolved clarification. No research agent dispatch is needed because the following local sources are sufficient; no external API contract beyond existing `langchain-google-genai`/LangGraph usage needs invention. No playbook research is performed.

1. Active `.specify/memory/constitution.md`, especially Principles I, II, III, IV, V, Principle V offline rules, and FR-045/no-regression policy.
2. `docs/adr/006-agente-triaje-langgraph-con-fallback.md`, Option B, `TriageClassifierPort`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `IncidentSemanticSearchPort`, deterministic fallback, partial supersession, no domain contamination.
3. `specs/006-langgraph-triage-agent/spec.md`, H006 FR-001–FR-045, SC-001–SC-008, clarifications, 5 BDD scenarios, compatibility, `strategy`, `similar_incident_ids`, `IncidentSemanticSearchPort`, exact `retrieve_similar_incidents`, validation, `create_incident`.
4. Current `src/domain/models.py` `TriageResult`, `RecommendedTeam`, `SeverityLevel`, `consistency_ratio=1.0`.
5. Current `src/domain/triage_rules.py::classify_incident_report`, `src/application/ports.py`, `src/application/services.py`, `src/adapters/outbound/factory.py`, inbound REST/CLI/MCP, `PgVectorIncidentSemanticStore`, `LangGraphDuplicateDetector`, `pyproject.toml`, Ruff layering, `tests/`.
6. `hexagonal-architecture` and `bdd-acceptance` skills: dependency direction, no provider in domain, no outbound import in application, output parity, offline test doubles, exact scenario/test correspondence.

### Research Findings

See [research.md](research.md) for `Decision` / `Rationale` / `Alternatives considered`. Core decisions are no new `TeamName`, no `triage_strategy`, no domain LLM SDK, no async `TriageClassifierPort`, no persistence enrichment, no second semantic port, no playbook, no unconditional semantic fallback, no provider-controlled `strategy`, no `raw_text` error echo, no new `POST /api/v1/incidents` requirement, no separate fallback per inbound adapter, no `LangGraphDuplicateDetector` reuse as triage classifier, no real LLM in offline tests, no ADR/constitution modifications in this command.

**Output**: `research.md` with no unresolved clarification.

## Phase 1: Design & Contracts

**Prerequisites:** `research.md` complete; Constitution Check pre-gate passed.

1. **Entities** → [data-model.md](data-model.md): `TriageResult`, `TriageClassifierPort`, `IncidentSemanticSearchPort`, `SimilarIncidentMatch`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `IncidentService`, `IncidentCreationResult`, `TriageResponse`, `IncidentCreatedResponse`, `Incident`; `RecommendedTeam`, `SeverityLevel`, `SimilarIncidentMatch`, `IncidentSemanticSearchPort`, `consistency_ratio`, `is_duplicate`, `duplicate_of`, `strategy`, `similar_incident_ids`; no new persistent entity; no `triage_strategy`.
2. **Interface contracts** → `contracts/`:
   - [triage-result.md](contracts/triage-result.md): additive `TriageResult`, `TriageResponse`, `IncidentCreatedResponse`, `IncidentCreationResult`, JSON serialization, defaults, `SeverityLevel`, `TeamName`/`RecommendedTeam`, `similar_incident_ids`, `strategy`, `consistency_ratio`, `duplicate`, no `triage_strategy`, no non-triage fields.
   - [triage-classifier-port.md](contracts/triage-classifier-port.md): `TriageClassifierPort.classify`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `StateGraph`, `retrieve_similar_incidents`, `reason_triage`, `fallback_rule_based`, `IncidentSemanticSearchPort`, `ChatGoogleGenerativeAI.with_structured_output`, `GEMINI_API_KEY`, `RuleBasedTriageClassifier`, fallback conditions, validation, `RuleBased`, no playbooks, no provider in domain, no `triage_strategy`.
   - [adapter-parity.md](contracts/adapter-parity.md): `POST /api/v1/incidents/triage`, `POST /triage`, `POST /api/v1/incidents`, CLI `triage`, CLI `create`, `mcp_server.triage_incident`, `mcp_server.create_incident`, `IncidentService`, `factory`, output/errors, `strategy`, `similar_incident_ids`, `IncidentCreatedResponse`, `TriageResponse`, `raw_text`, `title`, `incident_id`, `422`, `1`, `ToolError`, no `triage_strategy`.
3. **Quickstart validation guide** → [quickstart.md](quickstart.md): offline 5-scenario verification + regression commands; references contracts/data model; no full implementation, no complete test suite, no source generation; no real key/network; `RuleBasedTriageClassifier`, `IncidentSemanticSearchPort`, `LangGraphTriageAgent`, `POST`, `CLI`, `MCP`, `create_incident`, `45/45`.

**Output**: `data-model.md`, `contracts/`, `quickstart.md`; Constitution Check post-design passed.

## Later Phases (not executed)

- **Phase 2 `/speckit.tasks`**: break this design into ordered tasks; no `tasks.md` created now.
- **Implementation**: apply additive domain change, `TriageClassifierPort`, `IncidentService` injection, outbound `RuleBasedTriageClassifier` + `LangGraphTriageAgent`, `factory`, `POST /api/v1/incidents/triage`, output schemas + `IncidentCreatedResponse`, CLI, detailed MCP docstrings, `tests/test_spec_006_triage_agent.py`, additive existing key-set expectations, run quality gates. Not executed by `/speckit.plan`.
- **Validation**: use [quickstart.md](quickstart.md), [contracts](contracts/), [data-model.md](data-model.md), [research.md](research.md), and original `checklists/requirements.md`; no live `GEMINI_API_KEY`, no network, no external services. `RuleBasedTriageClassifier`, no `triage_strategy`, `strategy`, `similar_incident_ids`, `TriageResult`, `POST /triage`, `POST /api/v1/incidents/triage`, `CLI triage`, `MCP triage_incident`, `create_incident`, `IncidentCreatedResponse`, `heuristic`, `langgraph_agent`, `heuristic_fallback`, `similar_incident_ids`, `retrieve_similar_incidents`.
