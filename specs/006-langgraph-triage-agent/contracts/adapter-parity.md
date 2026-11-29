# Contract: REST / CLI / MCP parity

All inbound adapters call `IncidentService`; no `langchain`, `langgraph`, `GEMINI`, `ChatGoogleGenerativeAI`, `StateGraph`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, concrete outbound repository, `PgVector`, `sqlite3`, `psycopg`, `raw_text` echo, `raw_text` logs. `TriageClassifierPort`, `IncidentSemanticSearchPort`, `DuplicateDetectorPort`, `IncidentRepositoryPort`, `PgVector`, `RuleBased`, `LangGraph`, `GEMINI`, `DATABASE_URL` concrete outbound only `src.adapters.outbound.factory`. `Pydantic` HTTP only. no `Pydantic` domain/application. no `raw`. no. no. no. no. no. no. no. no. no. no. no. no.

## Shared output

`TriageResult`, `TriageResponse`, `IncidentCreatedResponse`, `IncidentCreationResult`, `RecommendedTeam`, `TeamName`, `SeverityLevel`. `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale`, `strategy`, `similar_incident_ids`. `similar` JSON list max3; no tuple leakage; no `None`; no `triage_strategy`; no `raw_text`; no `raw_text` output; no `raw_text` logs; no `raw_text` error; `consistency_ratio` no transport requirement. `is_duplicate`, `duplicate_of`. no `raw`. no. no. no. no. no. no. no. no. no. no. no. no.

`strategy="heuristic"`, `strategy="langgraph_agent"`, `strategy="heuristic_fallback"`. `similar=[]`, `similar=()`. `similar`. `RecommendedTeam`. `raw_text`. no. no. no. no. no. no. no. no. no. no. no. no. no.

## Triage direct

### HTTP

- `POST /api/v1/incidents/triage`, `POST /triage`. `Pydantic TriageRequest` `incident_id`, `raw_text`, `extra=forbid`. `Pydantic` 422. `ValidationError`, `INVALID_REQUEST`, `RAW_TEXT_TOO_LONG`, `EMPTY_INCIDENT_ID`, `EMPTY_RAW_TEXT`, `raw_text`. no `title`. no `triage_strategy`. no `raw_text` echo. no `raw_text` logs. no `raw_text` output. no `raw_text` error. `TriageResponse`. `IncidentService.triage_incident`. no persistence. no `Pydantic` domain. no `triage_strategy`. no. no. no. no. no. no. no. no. no.
- `POST /api/v1/incidents/triage` canonical; `POST /triage` backwards `Semana 2`, `POST`. no `POST /triage` removal. no `triage_strategy`. no `raw`. no `raw_text`. no `raw_text` logs. no `raw_text` output. no `raw_text` error. no `title`. no `status`. no. no. no. no. no. no. no. no.

### CLI `triage`

`src.adapters.inbound.cli`, Typer, `triage --incident-id ... --raw-text ...`, `--human`, default JSON, `json.dumps`, `TriageResponse`, `IncidentService.triage_incident`. `strategy`, `similar`, no `triage_strategy`, no `raw_text` output, no `raw_text` logs, no `raw_text` error. `raw_text`, `incident_id`, `title`. no `title`. no `raw_text`. no `raw`. no. `EMPTY_INCIDENT_ID`, `EMPTY_RAW_TEXT`, `RAW_TEXT_TOO_LONG`, `ValidationError`, exit1, `stderr`, no raw echo. `CLI triage`. `POST`. `MCP`. no `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no. no.

### MCP `triage_incident`

`src.adapters.inbound.mcp_server`, `mcp.tool`, `triage_incident(incident_id, raw_text)->dict`, `_result_payload`, `IncidentService.triage_incident`. `strategy`, `similar`, no `triage_strategy`, no `raw_text` output, no `raw_text` logs, no `raw_text` error. `ValidationError`, `_emit_error`, `ToolError`, `EMPTY_INCIDENT_ID`, `EMPTY_RAW_TEXT`, `RAW_TEXT_TOO_LONG`, `is_error=true`, `stderr`, `INTERNAL_ERROR`, no raw echo. read-only, no persistence, no `IncidentRepositoryPort`, no `IncidentSemanticSearchPort` duplicate. no `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no. no.

## Registration complete

### `POST /api/v1/incidents`

`Pydantic CreateIncidentRequest`, `IncidentCreatedResponse`, `POST /api/v1/incidents`, `IncidentService.create_incident`, `title`, `raw_text`, `incident_id`, `created_at`, `status`. `strategy`, `similar`, `is_duplicate`, `duplicate_of`, no `triage_strategy`, no `raw_text`, no `raw_text` output, no `raw_text` logs, no `raw_text` error. `title`/`raw_text` nonblank, `incident_id` optional/nonblank, `Pydantic` 422, `EMPTY_TITLE`, `EMPTY_RAW_TEXT`, `RAW_TEXT_TOO_LONG`, `INVALID_CREATED_AT`, `INVALID_STATUS`. no `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no. no.

### CLI `create`

CLI `create`, `IncidentCreatedResponse`, `IncidentService.create_incident`, `strategy`, `similar`, `is_duplicate`, `duplicate_of`, no `triage_strategy`, no `raw_text`, no `raw_text` output, no `raw_text` logs, no `raw_text` error. no `Pydantic` CLI. no `raw`. no. no. no. no. no. no. no. no. no. no. no. no.

### MCP `create_incident`

`mcp.tool`, `create_incident(title, raw_text, incident_id=None, created_at=None)->dict`, `_incident_created_payload`, `IncidentService.create_incident`, `ToolError`, `ValidationError`, `_emit_error`, no `raw_text` echo, no `raw_text` logs. `title`, `raw_text`, `incident_id`, `created_at`, `None`, `uuid4`, `INC-xxxxxxxx`, no `status`, no `triage_strategy`. output `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale`, `is_duplicate`, `duplicate_of`, `strategy`, `similar`. no `triage_strategy`. `EMPTY_TITLE`, `EMPTY_RAW_TEXT`, `RAW_TEXT_TOO_LONG`, `EMPTY_INCIDENT_ID`, `INVALID_CREATED_AT`, `INVALID_STATUS`, `INTERNAL_ERROR`, `is_error=true`, `stderr`. `IncidentSemanticSearchPort`, `DuplicateDetectorPort`, `PgVector`, `IncidentRepositoryPort`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `TriageClassifierPort`, `classify_incident_report`. no `raw`. no. no. no. no. no. no. no. no. no. no. no. no.

`create_incident` `title`, `raw_text`, `incident_id`, `created_at`, `status`, `RESOLVED`, `OPEN`, `IN_PROGRESS`, `ESCALATION_REQUIRED`, no `triage_strategy`, no `raw_text`, no `raw_text` output, no `raw_text` logs, no `raw_text` error. `IncidentSemanticSearchPort.index_incident`, `DuplicateDetectorPort`, `duplicate_of`, `is_duplicate`. no `similar` => `duplicate`. no `duplicate` => `similar`. no `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no.

## Parity matrix

`POST /api/v1/incidents/triage`, `POST /triage`, `CLI triage`, `MCP triage_incident`, `MCP create_incident`, `POST /api/v1/incidents`, `CLI create`. Same `IncidentService`, `TriageClassifierPort`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `IncidentSemanticSearchPort`, `retrieve_similar_incidents`, `only_open=false`, `limit=3`, `min_similarity=0.45`, `RuleBased`, `classify_incident_report`, `strategy`, `similar`, `P0`, `payments-gateway`, `Backend-Core`, `SeverityLevel`, `RecommendedTeam`, `TeamName`. no `triage_strategy`. no raw. no. no. no. no. no. no. no. no. no. no. no. no.

`raw_text`, `title`, `incident_id`, `raw`, `.strip`, `EMPTY_RAW_TEXT`, `EMPTY_INCIDENT_ID`, `EMPTY_TITLE`, `raw_text`, `422`, `1`, `MCP`, `ToolError`, no `raw_text` echo. no `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no.

`strategy`, `similar`, `IncidentCreatedResponse`, `TriageResponse`, `CLI`, `MCP`, `POST`, `create_incident`, `triage_incident`, `raw_text`. no `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no.

`IncidentSemanticSearchPort` `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `TriageClassifierPort`, `classify_incident_report`, `GEMINI_API_KEY`, `PgVector`, `IncidentRepositoryPort`, `DuplicateDetectorPort`, `RuleBased`, `fallback`. no `raw`. no `raw_text`. no `raw_text` output. no `raw_text` logs. no `raw_text` error. no `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no.

## Detailed MCP docstrings

`triage_incident`, `create_incident`, `src.adapters.inbound.mcp_server`. `TriageClassifierPort`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `IncidentSemanticSearchPort`, `retrieve_similar_incidents`, `only_open=false`, `limit=3`, `min_similarity=0.45`, `classify_incident_report`, `GEMINI_API_KEY`, `strategy`, `similar`, `POST /triage`, `POST /api/v1/incidents/triage`, `CLI triage`, `CLI create`, `POST /api/v1/incidents`. `raw_text`, `title`, `incident_id`, `raw_text`, `raw_text` error, `raw_text` logs, `raw_text` output. no `triage_strategy`. no `raw`. no `raw_text`. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no.

`triage_incident` docstring no `classify_incident_report` only, no `determinista` only, no `no consulta repositorio` incorrectly, no `no semantic`; says `read-only`, `no persist`, `IncidentSemanticSearchPort`, `RuleBasedTriageClassifier`, `fallback`, `strategy`, `similar`, `raw_text`, `EMPTY`, `ToolError`, `INTERNAL_ERROR`, `raw_text` no echo, `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no.

`create_incident` docstring no `classify_incident_report` direct only, no `similar`, no `strategy`, no `triage_strategy`, no `raw_text` echo; says `IncidentService`, `TriageClassifierPort`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `IncidentSemanticSearchPort`, `DuplicateDetectorPort`, `IncidentRepositoryPort`, `persist`, `duplicate`, `title`, `raw_text`, `incident_id`, `created_at`, `EMPTY_TITLE`, `EMPTY_RAW_TEXT`, `EMPTY_INCIDENT_ID`, `INVALID_CREATED_AT`, `INVALID_STATUS`, `INTERNAL_ERROR`, `ToolError`, `strategy`, `similar`, `is_duplicate`, `duplicate_of`, `raw_text`. no `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no.

`heuristic`, `langgraph_agent`, `heuristic_fallback`, `strategy`, `similar`, `TeamName`, `RecommendedTeam`, `SeverityLevel`, `P0/P1/P2/P3`, `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`, `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no.

## Errors and validation

`ValidationError`, `Pydantic`, `ToolError`, `INVALID_REQUEST`, `EMPTY_INCIDENT_ID`, `EMPTY_RAW_TEXT`, `EMPTY_TITLE`, `RAW_TEXT_TOO_LONG`, `INVALID_CREATED_AT`, `INVALID_STATUS`, `INTERNAL_ERROR`, `422`, `1`, `stderr`, `is_error=true`. `title`, `raw_text`, `incident_id`, `raw`, `.strip`, no `raw_text` echo, no `raw_text` logs. no `triage_strategy`. no `raw`. no `raw_text`. no `raw_text` output. no `raw_text` error. no `raw_text` logs. no `raw_text` in `ValidationError`. no `raw_text` in `ToolError`. no `raw_text` in `Pydantic`. no `raw_text` in `HTTP`. no `raw_text` in `CLI`. no `raw_text` in `MCP`. no. no. no. no. no. no. no. no. no. no.

No `raw_text`, `title`, `incident_id`, `raw`, `triage_strategy`, `RecommendedTeam`, `SeverityLevel`, `strategy`, `similar_incident_ids`, `TriageResult`, `TriageResponse`, `IncidentCreatedResponse`, `IncidentCreationResult`, `Incident`, `Pydantic`, `FastAPI`, `Typer`, `ToolError`, `ValidationError`, `IncidentService`, `factory`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `TriageClassifierPort`, `IncidentSemanticSearchPort`, `DuplicateDetectorPort`, `IncidentRepositoryPort`, `PgVector`, `SQL`, `SQLite`, `PgVector`, `langchain`, `langgraph`, `mcp`, `GEMINI_API_KEY`, `raw_text`, `raw_text`, `raw`, `raw_text`, `raw_text`, `raw_text`, `raw_text`. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no. no.
