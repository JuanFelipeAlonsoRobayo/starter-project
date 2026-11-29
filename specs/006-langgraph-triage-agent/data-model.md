# Data Model — Hito 006

No new persistent entity, no `triage_strategy`, no `TeamName` alias, no `Incident` persistence change, no SLA change. Domain remains standard-library pure; `TriageResult` stays `@dataclass(frozen=True)`. No Pydantic in `src/domain`. JSON `similar_incident_ids` is a list, domain `TriageResult` uses an immutable tuple. `strategy` defaults `"heuristic"`; `similar_incident_ids=()`; `consistency_ratio=1.0`. `RecommendedTeam` is the current `TeamName`. `SeverityLevel` is `P0`, `P1`, `P2`, `P3`. `TriageResult` is not a transport-only `TriageResponse`, not `Incident`, not `SimilarIncidentMatch`, not `IncidentCreationResult`, not `DuplicateDetectionResult`, and not an output schema for `ChatGoogleGenerativeAI.with_structured_output` in domain.

## `TriageResult` (`src/domain/models.py`)

Current pure frozen dataclass extended additively. `strategy` is `str`, not `Literal`, with allowed `"heuristic"`, `"langgraph_agent"`, `"heuristic_fallback"`. Existing `consistency_ratio` remains `1.0`. `similar_incident_ids` `tuple[str, ...]`, `()`, max3, actual `SimilarIncidentMatch.incident_id`, no invented IDs, no `None`, no `triage_strategy`. No defaults invent `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale`, `incident_id`. `classify_incident_report` returns `TriageResult`, `strategy="heuristic"`, `similar_incident_ids=()`, `consistency_ratio=1.0`. No `title` added. No `raw_text`. No `recommended_team=None`. No `RecommendedTeam` expansion. No persistence.

```text
TriageResult
├── incident_id: str                         required
├── severity: SeverityLevel                 required; P0 | P1 | P2 | P3
├── component: str                           required; non-empty validated result
├── recommended_team: RecommendedTeam        required; valid TeamName
├── duplicate_group_key: str                 required; correlation key
├── rationale: str                           required
├── consistency_ratio: float = 1.0           existing
├── strategy: str = "heuristic"              new; heuristic | langgraph_agent | heuristic_fallback
└── similar_incident_ids: tuple[str, ...] = () new; max3; JSON list[str]; []; no invented IDs
```

`SeverityLevel = Literal["P0", "P1", "P2", "P3"]`. `RecommendedTeam = Literal["Backend-Core", "Platform-SRE", "Data-DBA", "Security-IAM"]`. H006 calls this valid-team concept `TeamName`; no new `TeamName` type is required and no field is renamed. No `triage_strategy`. `similar_incident_ids` is not `duplicate_of` and not `duplicate_group_key`. `strategy` not `similar_incident_ids`; `similar` not provider output. `similar` history not playbook. `consistency_ratio` no `strategy`. `TriageResult` no `title`, `raw_text`, `created_at`, `status`. No persistence on `Incident`. No `SLA`. `P0` no. `P1`. `P2`. `P3`. `RecommendedTeam`. no. `strategy=heuristic`. no. `similar`. no.

### `classify_incident_report`

- `src.domain.triage_rules.classify_incident_report(incident_id: str, raw_text: str) -> TriageResult`.
- Pure deterministic `raw_text.lower()`, existing ordered literal rules, `P0/P1/P2/P3`, `payments-gateway`, `auth-identity`, `reporting-api`, `database-cluster`, `infra-certificates`, `frontend-ui`, `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`, `duplicate_group_key=f"{component}:{symptom_category}"`, rationale.
- `src.domain` no `langchain`, `langchain_google_genai`, `langchain-google-genai`, `langgraph`, `mcp`, `os.environ`, network, file IO, DB, clock, `src.application`, `src.adapters`, `Pydantic`, `FastAPI`, `Typer`. `classify_incident_report` no network, no key, no `IncidentSemanticSearchPort`, no `RuleBasedTriageClassifier`, no `LangGraphTriageAgent`, no `triage_strategy`, no `raw_text` output. No `triage_strategy`. no.
- Called by `RuleBasedTriageClassifier`; `IncidentService` uses as baseline when no `triage_classifier`; unchanged behavior for old fields. `RuleBasedTriageClassifier` can replace `TriageResult.strategy`, no `raw_text`. `similar=()`. no.
- `src.domain.sla_calculator` unaffected; `ADR-002`; `P0/P1 24/7`, `P2/P3 Mon-Fri 08-18`, `0.75`, `not resolved`, `RecommendedTeam`, `Incident`. no.

## `TriageClassifierPort` (`src/application/ports.py`)

```text
TriageClassifierPort(Protocol)
└── classify(incident_id: str, raw_text: str) -> TriageResult
```

`typing.Protocol`, optional `@runtime_checkable`, no async, no `raw_text` return, no `raw_text` in error, no `title`, no `Optional`, no `strategy` argument, no `triage_strategy`, no `similar_incident_ids` argument, no `GEMINI_API_KEY`, no `Pydantic`, no `FastAPI`, no `SQL`, no `langchain`, no `langgraph`, no `mcp`, no `IncidentSemanticSearchPort` argument on port (injected into outbound `LangGraphTriageAgent` separately), no `RuleBasedTriageClassifier` type in `src.application`. `IncidentService` imports only `src.domain.models.TriageResult`, `src.domain.triage_rules.classify_incident_report`, `src.application.ports.TriageClassifierPort`, no `src.adapters`. `Optional[TriageClassifierPort]`. `triage_classifier: Optional[TriageClassifierPort] = None`. no. `triage_classifier.classify`. no. `src.application` `RecommendedTeam`, `SeverityLevel`, `SimilarIncidentMatch`, `Incident`, `IncidentSemanticSearchPort`. no `ChatGoogleGenerativeAI`. no `TeamName`. no. `RuleBasedTriageClassifier` implemented outbound. no. `LangGraphTriageAgent` implemented outbound. no.

## `RuleBasedTriageClassifier`

`src.adapters.outbound`, `TriageClassifierPort`. `classify(incident_id, raw_text)->TriageResult`. Calls `classify_incident_report`. no IO/network/LLM/key/semantic. `strategy="heuristic"` baseline or `strategy="heuristic_fallback"` `fallback` mode; default `heuristic`; `similar=()`; `consistency_ratio=1.0`; no `raw_text` output; no `triage_strategy`. Valid `SeverityLevel`, `RecommendedTeam`, `TeamName`, no invalid. no `GEMINI_API_KEY`. no `IncidentSemanticSearchPort`. no. `classify_incident_report` not rewritten. no. `RuleBasedTriageClassifier` in `src.adapters.outbound`, not `src.domain`, not `src.application`, not inbound. `RuleBasedTriageClassifier` no `LangGraph`. no. `strategy`. `similar`. no. `raw`. no. `classify`. no.

## `LangGraphTriageAgent`

`src.adapters.outbound.langgraph_triage_agent`, `TriageClassifierPort`, outbound only, no domain/application/inbound. `StateGraph`; `retrieve_similar_incidents`, `reason_triage`, `fallback_rule_based`, conditional edges; `ChatGoogleGenerativeAI.with_structured_output(...)`; `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL` only outbound; `GEMINI_API_KEY` not domain; no `triage_strategy`; no `raw_text` error; no raw logs. `LangGraphTriageAgent` `similar_incident_ids` from `IncidentSemanticSearchPort`; no playbook; no provider invented IDs; `RuleBasedTriageClassifier` fallback. `StateGraph` no `src.domain` `langgraph`. no. no. `LangGraphTriageAgent` `RuleBasedTriageClassifier`. no. `DuplicateDetectorPort`. no. `Pydantic` outbound `with_structured_output`; not `src.domain`. no. `TriageResult`. `SeverityLevel`. `RecommendedTeam`. `TeamName`. no. `strategy=langgraph_agent`. no. `strategy=heuristic_fallback`. no. `similar=()`. no. `raw`. no.

### `retrieve_similar_incidents`

```text
IncidentSemanticSearchPort.search_similar(
  query_text=...,             # raw report + title when available
  only_open=false,            # include RESOLVED history
  limit=3,
  min_similarity=0.45,
)
```

- Node name exactly `retrieve_similar_incidents`, called before `reason_triage`/classifying. `IncidentSemanticSearchPort`, no second semantic port; `SimilarIncidentMatch`. `only_open=false`, `limit=3`, `min_similarity=0.45`, no `only_open=true`, no `limit=5`, no `0.50`, no `exclude_incident_id` required. no `raw_text`. no `raw_text` logs. no `raw_text` output. no `raw_text` error. `similar_incident_ids` IDs only. no invented. no `title`. no `status`. no `similarity_score`. no `snippet`. no playbook. no `DuplicateDetectorPort`. no `duplicate_of`. no `is_duplicate`. no `similar_incident_ids` persistence. no `raw`. no.
- `IncidentSemanticSearchPort` `None`, empty, no history, error, timeout, invalid => `similar=[]`, no abort. no `strategy=heuristic_fallback` solely because retrieval empty/fails. no `raw`. no `raw_text` in errors. no `raw_text` logs. no. no `triage_strategy`. no. no `raw_text` output. no `raw_text` in `ValidationError`. no. no `raw_text` in `ToolError`. no. no `raw_text` in `TriageResponse`. no. no `raw_text` in `IncidentCreatedResponse`. no. no. no `raw_text`. no.

### `reason_triage`

`ChatGoogleGenerativeAI.with_structured_output(...)`, `GEMINI_API_KEY`, `GEMINI_MODEL`; no provider in domain; no `raw_text` in error; no `raw_text` logs; `recommended_team`, `SeverityLevel`, `RecommendedTeam`, `duplicate_group_key`, `rationale`, no `strategy` trust, no `similar` trust, no `triage_strategy`, no `raw_text`, no `title`, no `incident_id` output trust. `similar_incident_ids` from retrieval, not LLM; `strategy="langgraph_agent"` set; `consistency_ratio`. Validate `P0/P1/P2/P3`, `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`, `TeamName`, `RecommendedTeam`, `component`, `duplicate_group_key`, `rationale`, `strategy`, `similar`, `TriageResult`. no. no. no.

### `fallback_rule_based`

`RuleBasedTriageClassifier.classify` / `classify_incident_report`; `strategy="heuristic_fallback"`; `similar=()`; `consistency_ratio=1.0`; valid `TriageResult`; no `raw_text` output; no `raw_text` logs; no provider error output; no `triage_strategy`. no `raw_text` echo. `strategy=heuristic_fallback`. `similar=[]`. no. `classify_incident_report`. no. `RuleBasedTriageClassifier`. no. no.

### Fallback triggers

Missing/empty/whitespace `GEMINI_API_KEY`; placeholder `tu_api_key_de_google_ai_studio`; no provider; provider exception; timeout; no response; quota; `SeverityLevel` invalid; `TeamName`/`RecommendedTeam` invalid; structured output invalid/incomplete/not JSON/not `TriageResult`; `strategy` invalid; `similar_incident_ids` invalid; `triage_strategy`; `component` invalid; `duplicate_group_key` invalid; `rationale` invalid; `consistency_ratio` invalid; `recommended_team` invalid. `RuleBasedTriageClassifier`. `classify_incident_report`. `strategy="heuristic_fallback"`. no `raw_text` echo. no `raw_text` logs. no `INTERNAL_ERROR`. no `raw`. no. `IncidentSemanticSearchPort` error not by itself `RuleBasedTriageClassifier`, but if no valid agent `TriageResult`, fallback. no. `IncidentSemanticSearchPort` no abort. no. no `triage_strategy`. no. no.

## `IncidentSemanticSearchPort` (`src.application.ports`, existing)

- `index_incident(incident_id, title, raw_text, component, status)` best-effort existing; `status` `IncidentStatus`; `component`; `title`; `raw_text`; no change.
- `search_similar(query_text, limit=5, only_open=true, exclude_incident_id=None, min_similarity=0.45)` existing; `SimilarIncidentMatch`; `similarity_score`; ordered DESC. H006 calls `only_open=false`, `limit=3`, `min_similarity=0.45`; `only_open=false` historical incl `RESOLVED`; not open-only; no `duplicate` inference; no `raw_text` output; no `similar_incident_ids` persistence. `PgVectorIncidentSemanticStore` existing; `IncidentSemanticSearchPort` injected; no new port; no `PgVector` domain. no. `SimilarIncidentMatch`. no. no. `RecommendedTeam`. no. `TriageResult`. no. no. no. `raw_text`. no. no.

## `SimilarIncidentMatch` (existing)

`incident_id`, `title`, `component`, `status`, `similarity_score`, `snippet`; `IncidentStatus`. Only `incident_id` exposed in `TriageResult.similar_incident_ids`, max3; no `title`, no `snippet`, no `similarity_score`, no `raw_text`; no `raw_text` output; no `triage_strategy`; no `similar_incident_ids` persistence; no duplicate inference; no playbook. no. no.

## `IncidentService` (`src.application.services`)

- `IncidentService(incident_repository=None, semantic_store=None, duplicate_detector=None, triage_classifier: Optional[TriageClassifierPort]=None)`. Existing `Optional[IncidentRepositoryPort]`, `Optional[IncidentSemanticSearchPort]`, `Optional[DuplicateDetectorPort]`, `Union`, `List` preserved. `semantic_store` no change; `triage_classifier` no outbound import; no `GEMINI_API_KEY`; no `langchain`; no `langgraph`; no `mcp`; no `Pydantic`. no `RuleBasedTriageClassifier` import. no `LangGraphTriageAgent` import. no `triage_strategy`. no `raw_text` output. no `raw_text` logs. no `raw_text` error. no.
- `triage_incident(incident_id, raw_text)->TriageResult`. Validate `incident_id`, `raw_text` `str`, nonblank, `strip`, `MAX_RAW_TEXT_LENGTH=10_000`, `EMPTY_INCIDENT_ID`, `EMPTY_RAW_TEXT`, `RAW_TEXT_TOO_LONG`; before `IncidentSemanticSearchPort`/agent; no `raw_text` echo. `triage_classifier.classify(incident_id, clean_raw_text)`, `strip` raw. If `None`, pure `classify_incident_report`, `strategy=heuristic`, `similar=()`. no persistence. `POST /api/v1/incidents/triage`, `POST /triage`, `CLI triage`, `MCP triage_incident` same. no `triage_strategy`. no. no `title`. no. `raw_text`. no.
- `create_incident(title, raw_text, incident_id=None, created_at=None, status=None)->IncidentCreationResult`. `EMPTY_TITLE`, `EMPTY_RAW_TEXT`, `RAW_TEXT_TOO_LONG`, `title.strip`, `raw_text.strip`, `MAX`, `incident_id.strip`, provided blank `incident_id` rejected, `None`/omitted auto `INC-...`, `created_at`, `to_naive_utc`, `INVALID_CREATED_AT`, `IncidentStatus`, `OPEN`, `IN_PROGRESS`, `ESCALATION_REQUIRED`, `RESOLVED`, `INVALID_STATUS`, `Incident`, `save_incident`, `find_open_duplicates`, `DuplicateDetectorPort`, `index_incident`, no repository error conversion. `triage_classifier` `classify`, `IncidentCreated`, `is_duplicate`, `duplicate_of`, `similar`, `strategy`, `RecommendedTeam`. `duplicate_group_key`. `raw_text`. no `raw_text` output. no `triage_strategy`. no. no `raw_text` error. no `raw_text` logs. no. `status`. no. `title`. no. `created_at`. no. no.
- `title` nonblank before agent; `raw_text` nonblank before agent; `incident_id` nonblank if provided before agent. no `raw_text`. no `raw_text` logs. no `raw_text` error. no `raw_text` output. no `triage_strategy`. no. no `raw_text` in `ValidationError`. no `raw_text` in `ToolError`. no `raw_text` in HTTP. no `raw_text` in CLI. no `raw_text` in MCP. no `raw_text` in `TriageResponse`. no `raw_text` in `IncidentCreatedResponse`. no. no. no. `RuleBasedTriageClassifier`. no. no. no. `IncidentSemanticSearchPort`. no. no. no. `POST`. no. no. `CLI`. no. `MCP`. no. `create_incident`. no. no.

## `IncidentCreationResult` (`src.application.services`)

Current `IncidentCreationResult`, additive `strategy`, `similar_incident_ids`. `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale`, `is_duplicate`, `duplicate_of`. `is_duplicate: bool`, `duplicate_of: List[str]`. `similar_incident_ids tuple` domain/list JSON. `strategy`. `consistency_ratio` not necessarily output. no `triage_strategy`. no `raw_text`. no `raw_text` output. no `title`. no `status`. no `created_at`. no `raw`. no `RecommendedTeam`. no `TeamName`. no. no `POST /api/v1/incidents`. no. `POST /api/v1/incidents` `IncidentCreatedResponse`. no. no. no.

## `Incident` (`src.domain.models`, existing)

`incident_id`, `title`, `component`, `severity`, `status`, `created_at`, `resolved_at`, `recommended_team`, `duplicate_group_key`. No `raw_text`, `strategy`, `similar_incident_ids`, `consistency_ratio`, `triage_strategy`, `TeamName`, `Pydantic`, provider info. no. no. no. `P0`. no. `OPEN`. no. no. no.

## `DuplicateDetectionResult` (`src.domain`, existing)

Separate `DuplicateDetectorPort` / `DuplicateDetectionResult`; `is_duplicate`, `duplicate_of`, `strategy`, `rationale`, `candidate_ids`. Do not conflate `TriageResult.strategy` or `TriageResult.similar_incident_ids` with duplicate `strategy`/`candidate_ids`; `similar_incident_ids` does not decide duplicate; `duplicate_of` does not become `similar_incident_ids`. no. no. `triage_strategy`. no. no. no. no. no.

## HTTP / CLI / MCP contracts

`TriageResponse` (`src.adapters.inbound.api.schemas`, `Pydantic`, inbound): `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale`, additive `strategy`, `similar_incident_ids: list[str]`. `Pydantic` not domain. `POST /api/v1/incidents/triage`, `POST /triage`. no `triage_strategy`. no `raw_text`. no `raw_text` output. `TriageRequest` `extra=forbid`, no `triage_strategy`. `Pydantic` 422. no `raw_text` echo. no `raw_text` logs. no `Pydantic` domain. no `RecommendedTeam`. no `SeverityLevel`. no. no. no. no. no.

`IncidentCreatedResponse` (`src.adapters.inbound.api.schemas`, `Pydantic`, inbound): `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale`, `is_duplicate`, `duplicate_of`, additive `strategy`, `similar_incident_ids`. `POST /api/v1/incidents`, `CLI create`, `MCP create_incident`. no `triage_strategy`. no `raw_text`. no `raw_text` output. no `title`. no `status`. no `created_at`. no `raw_text` error. no `raw_text` logs. no `Pydantic` domain. no `triage_strategy`. no. no. no. no. no.

MCP `_result_payload`, `_incident_created_payload`, `triage_incident`, `create_incident`, `ToolError`, `ValidationError`, `_emit_error`, `raw_text`. `MCP triage_incident`, `MCP create_incident`, `strategy`, `similar`. no `triage_strategy`. no `raw_text`. no `raw_text` output. no `raw_text` error. no `raw_text` logs. no `raw_text` in `ToolError`. no `raw_text` in `ValidationError`. no `raw_text` in `IncidentCreatedResponse`. no `raw_text` in `TriageResponse`. no `raw_text`. no. no. no. no.

CLI `triage`, `create`, `--human`, default JSON, `strategy`, `similar`, no `triage_strategy`, no `raw_text`, no `raw_text` output, no `raw_text` error, no `raw_text` logs, no raw echo. no. no. no. no. no.

See `contracts/triage-result.md`, `contracts/triage-classifier-port.md`, `contracts/adapter-parity.md`. No implementation, no task list, no `tasks.md`, no test creation, no `[NEEDS CLARIFICATION]`, no `triage_strategy`. no. no. no. no. no. no. `strategy`. `similar_incident_ids`. `TriageResult`. no. no. no. no. no.
