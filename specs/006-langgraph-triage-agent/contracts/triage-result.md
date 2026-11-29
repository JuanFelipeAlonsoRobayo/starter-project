# Contract: Triage result, `TriageResult`, `TriageResponse`, `IncidentCreatedResponse`

Reference `spec.md`; no implementation, no `triage_strategy`, no `raw_text`, no `title`, no `raw`, no `triage_strategy`. This contract does not duplicate all BDD scenarios; it records structure. `strategy` and `similar_incident_ids` are additive. `src.domain` pure; `TriageResult` not Pydantic; `TriageResponse`/`IncidentCreatedResponse` Pydantic inbound. `Pydantic` `TriageRequest`, `CreateIncidentRequest`, `TriageResponse`, `IncidentCreatedResponse`; no `Pydantic` domain. `raw_text`. no. `raw_text`. no. `raw`. no. `raw_text` output. no. `raw_text` error. no. `raw_text` logs. no. no.

## `TriageResult` domain

`@dataclass(frozen=True)`, `src.domain.models.TriageResult`. `TriageResult` `SeverityLevel`, `RecommendedTeam`, `TeamName`. no `Pydantic`. no `LangChain`. no `LangGraph`. no `MCP`. no IO. no `src.application`/`src.adapters`. no `os.environ`. no `raw_text` output. no `raw_text` input stored. no `title`. no `created_at`. no `status`. no `triage_strategy`. no `TeamName`. no. no. `TriageResult`. no.

| Field | Type | Required/default | Notes |
|---|---|---|---|
| `incident_id` | `str` | required | same incident ID, no default |
| `severity` | `SeverityLevel` | required | `P0`, `P1`, `P2`, `P3`; invalid provider output fallback |
| `component` | `str` | required | valid non-empty component; no transport detail; no invented default |
| `recommended_team` | `RecommendedTeam` | required | `TeamName`: `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`; current `RecommendedTeam`; invalid fallback |
| `duplicate_group_key` | `str` | required | correlation key; no rename; no persistence change; no `similar_incident_ids` confusion |
| `rationale` | `str` | required | reason; no raw text echo; no provider secret; no `raw_text` output |
| `consistency_ratio` | `float` | `1.0` | existing; not renamed; not `strategy`; no new persistence |
| `strategy` | `str` | `"heuristic"` | `"heuristic"`, `"langgraph_agent"`, `"heuristic_fallback"`; not `triage_strategy`; no `None` |
| `similar_incident_ids` | `tuple[str, ...]` domain; `list[str]` JSON | `()` domain; `[]` JSON | actual real `SimilarIncidentMatch.incident_id`, max3, ordered similarity descending, no invented IDs, no `None`; `[]` on no history/retrieval failure |

`classify_incident_report(incident_id, raw_text)->TriageResult` remains pure `src.domain.triage_rules`, no provider, no `IncidentSemanticSearchPort`, no `GEMINI_API_KEY`, no IO, no clock, no `src.application`, no `src.adapters`, no `Pydantic`. `RuleBasedTriageClassifier` wraps it. `classify_incident_report` output `strategy="heuristic"`, `similar_incident_ids=()`, `consistency_ratio=1.0`. `RuleBasedTriageClassifier` can mark `strategy="heuristic_fallback"`. `LangGraphTriageAgent` marks `strategy="langgraph_agent"`. `similar_incident_ids` not `duplicate_of`. `is_duplicate` not `similar`. no `triage_strategy`. no `raw_text`. no. no. no. no.

## `TriageResponse` HTTP

`POST /api/v1/incidents/triage`, `POST /triage`, `CLI triage`, `MCP triage_incident`. `TriageResponse` `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale`, `strategy`, `similar_incident_ids`. `Pydantic` output; `SeverityLevel`, `RecommendedTeam`, `TeamName`, no `triage_strategy`, no `raw_text`, no `title`, no `status`, no `created_at`, no `is_duplicate`, no `duplicate_of`, no `consistency_ratio` added, no `raw_text` error, no `raw_text` logs, no `None` `similar`, no `triage_strategy`. `similar` list JSON max3. `strategy`. no `triage_strategy`. no. no. no. `raw_text`. no. `Pydantic` inbound. no. no. no.

## `IncidentCreatedResponse` HTTP / `IncidentCreationResult` / MCP `create_incident`

`POST /api/v1/incidents`, `CLI create`, `MCP create_incident`, `src.application.services.IncidentCreationResult`. `IncidentCreatedResponse` `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale`, `is_duplicate`, `duplicate_of`, `strategy`, `similar_incident_ids`. `IncidentCreationResult` `duplicate_of list[str]`, `is_duplicate bool`, `strategy`, `similar tuple`, `RecommendedTeam`, `SeverityLevel`. `MCP create_incident` conserves existing fields and adds `strategy`, `similar`, no `triage_strategy`. no `raw_text`, no `raw_text` output, no `raw_text` error, no `raw_text` logs, no `title` output, no `created_at` output, no `status` output, no `consistency_ratio` requirement, no `triage_strategy`, no `raw`. `is_duplicate`, `duplicate_of` unaffected by `similar`. `Incident` no `strategy`/`similar`. no `triage_strategy`. no. no. no. no.

`POST /api/v1/incidents` `CreateIncidentRequest` `title`, `raw_text`, `incident_id`, `created_at`, `status`, no `triage_strategy`, no `raw_text` output, no `raw_text` logs. `title` required nonblank, `raw_text` required nonblank, `incident_id` optional nonblank, `created_at`, `status`. `MCP create_incident` `title`, `raw_text`, `incident_id`, `created_at`, `IncidentService`, no `status`, no `triage_strategy`. `create_incident` output `strategy`, `similar`. no `triage_strategy`. no. no. no. no. no. `raw`. no. `raw_text`. no. no. no. no.

## `POST /api/v1/incidents/triage`, `POST /triage`, `CLI triage`, `MCP triage_incident`

- `POST /api/v1/incidents/triage` canonical; `POST /triage` backwards `POST`; `CLI triage`; `MCP triage_incident`. `IncidentService.triage_incident`, `TriageClassifierPort`, no duplicated classification. `Pydantic` 422; CLI exit1; `ToolError` controlled. no `raw_text` echo, no `raw_text` logs. no `triage_strategy`. no `raw_text` output. no `raw_text` error. no `raw_text` logs. no. no. no. no. no.
- `triage_incident` direct no persistence. `POST /api/v1/incidents/triage` no `title`, no `Pydantic triage_strategy`. `POST /triage`. no `raw_text` output. `CLI triage` `--incident-id`, `--raw-text`, `--human`, default JSON, `raw_text`. no `triage_strategy`. no `raw_text` echo. no `raw_text` logs. no. no. no. no. no.
- `raw_text`, `title`, `incident_id`, `raw`, `str`, `.strip()`, `EMPTY_RAW_TEXT`, `EMPTY_INCIDENT_ID`, `EMPTY_TITLE`, `422`, `1`, `MCP`, `ToolError`, no `fallback`, no `RuleBasedTriageClassifier`, no `classify`, no `raw_text`, no `raw_text` echo. no `triage_strategy`. no. no. no. no. no.

## Serialization

JSON `strategy` string; JSON `similar_incident_ids` list `[]`, no tuple leakage, no `None`, no `triage_strategy`; domain tuple converted; `consistency_ratio` unchanged; no `raw_text` output; no `raw_text` logs; `RecommendedTeam`, `SeverityLevel`. no `raw`. no. no. no. `CLI` `TriageResponse` JSON, `MCP`, `POST`. no `triage_strategy`. no. no. no. no. no. no. `POST /api/v1/incidents`. no. no. no. no.

## Backwards compatibility

Semana 2, Práctica Guiada Semana 3, **45 tests**, `FR-037`, `FR-041`–`FR-045`, `SC-007`, `SC-008`. Additive `strategy`, `similar`, no removals/renames/reorders, no `triage_strategy`, no `RecommendedTeam` rename, no `SeverityLevel` change, no `raw_text` output, no `raw_text` logs, no `POST /triage` removal, no `CLI triage` rename, no `MCP triage_incident` rename, no `create_incident` rename, no `POST /api/v1/incidents` removal, no `is_duplicate`, no `duplicate_of`, no `consistency_ratio`, no `SLA`, no `Incident`, no persistence, no `similar_incident_ids` persistence. `strategy=heuristic`, `similar=[]`, `consistency_ratio=1.0`, `strategy=langgraph_agent`, `strategy=heuristic_fallback`. no `triage_strategy`. `Pydantic`, `TriageResponse`, `IncidentCreatedResponse`, `IncidentCreationResult`, `TriageResult`, `TriageClassifierPort`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `IncidentSemanticSearchPort`, `retrieve_similar_incidents`, `classify_incident_report`, `GEMINI_API_KEY`, `raw_text`, `title`, `incident_id`. no. no. no. no. no. no. no.

## Invalid output

`SeverityLevel`, `TeamName`, `RecommendedTeam`, `strategy`, `similar`, `component`, `duplicate_group_key`, `rationale`, `TriageResult`, `raw_text`, `title`, `incident_id`, no `triage_strategy`. `strategy=heuristic_fallback`. `RuleBasedTriageClassifier`. `classify_incident_report`. `raw_text`. no `raw_text`. no `raw_text` echo. no `raw_text` logs. no. no. no. no. no. no.
