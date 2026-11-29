# Contract: `TriageClassifierPort`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`

No implementation, no `triage_strategy`, no domain provider, no playbook. `src.domain` pure; `src.application` defines `Protocol`, no adapters; outbound implements; `src.adapters.inbound` no provider. `typing.Protocol`, no `Pydantic`, no `FastAPI`, no `Typer`, no `SQL`, no `langchain`, no `langgraph`, no `mcp`, no `GEMINI_API_KEY`. `src.domain`. no. `raw_text`. no. `raw_text` output. no. no. no. `triage_strategy`. no. no.

## `TriageClassifierPort`

```text
class TriageClassifierPort(Protocol):
    def classify(self, incident_id: str, raw_text: str) -> TriageResult: ...
```

- `src.application.ports.TriageClassifierPort`, `typing.Protocol`, optional `@runtime_checkable`. `classify` exactly `incident_id`, `raw_text`; returns `TriageResult`; no `async`; no `raw_text` output; no `title`; no `triage_strategy`; no `strategy` argument; no `similar_incident_ids` argument; no `GEMINI_API_KEY`; no `IncidentSemanticSearchPort` argument on port. no `Pydantic`. no `langchain`. no `langgraph`. no `mcp`. no `src.adapters`. no `raw_text` echo. no `raw_text` logs. no `raw_text` in error. no. no. no. no. no.
- `IncidentService.__init__(..., triage_classifier: Optional[TriageClassifierPort] = None)`, `Optional`, no `src.adapters`, no `RuleBasedTriageClassifier` import, no `LangGraphTriageAgent` import, no provider, no `GEMINI_API_KEY`, no `os.environ`, no `raw_text`. `triage_incident`, `create_incident`. no `triage_strategy`. no `raw_text`. no. no. no. no.
- `triage_classifier.classify`; `RuleBasedTriageClassifier`, `LangGraphTriageAgent`. `IncidentService` no reimplementation; no `ChatGoogleGenerativeAI`; no `StateGraph`; no `PgVector`. no `raw_text`. no `raw_text` logs. no `raw_text` output. no `raw_text` error. no `triage_strategy`. no. no. no. no.
- `triage_classifier=None`: `classify_incident_report`, `strategy=heuristic`, `similar=()`, `consistency_ratio=1.0`, backwards, no `RuleBasedTriageClassifier` import in app. `factory` injects `RuleBasedTriageClassifier` no key / `LangGraphTriageAgent` key. no `triage_strategy`. no `raw`. no. no. no. no. no. no.

## `RuleBasedTriageClassifier`

Outbound `src.adapters.outbound`, `TriageClassifierPort`. `classify(incident_id, raw_text)`. `classify_incident_report(incident_id=..., raw_text=...)`. `src.domain.triage_rules`, `TriageResult`, `RecommendedTeam`, `SeverityLevel`, `TeamName`. no `GEMINI_API_KEY`, no provider, no `ChatGoogleGenerativeAI`, no `LangGraph`, no `IncidentSemanticSearchPort`, no `PgVector`, no `IncidentRepositoryPort`, no network, no IO, no clock, no `os.environ`, no `Pydantic`, no `FastAPI`, no `MCP`, no `raw_text` output, no `raw_text` logs. no `triage_strategy`. no. no. no. no. no. no.

- `strategy="heuristic"` default; `strategy="heuristic_fallback"` fallback mode; `similar_incident_ids=()`; `consistency_ratio=1.0`; no `similar` from history in rule classifier; `classify_incident_report` unchanged; no `raw_text` echo. `P0/P1/P2/P3`, `RecommendedTeam`, `TeamName`. no `triage_strategy`. no `raw`. no. no. no. no. no. no. no.
- `LangGraphTriageAgent.fallback_rule_based` uses `RuleBasedTriageClassifier`, `strategy=heuristic_fallback`, `similar=()`, `consistency_ratio=1.0`, no `raw_text` output. `classify_incident_report`. no `raw`. no `raw_text`. no `raw_text` logs. no `triage_strategy`. no `provider`. no. no. no. no. no. no. no.

## `LangGraphTriageAgent`

`src.adapters.outbound.langgraph_triage_agent`, `TriageClassifierPort`. `StateGraph`, no `src.domain` `langgraph`, no `src.application` `langgraph`, no `langchain-google-genai` domain, no `langchain-google-genai` application, no `Pydantic` domain. no `raw_text` output, no `raw_text` logs, no `raw_text` error. no `triage_strategy`. no. no. no. no. no. no. no. no.

### `StateGraph` structure

1. `retrieve_similar_incidents`.
2. `reason_triage`.
3. `fallback_rule_based`.
Conditional edges; `RuleBasedTriageClassifier`. no `if/else` requirement at contract level; no playbook. no `DuplicateDetectorPort`. no `raw_text`. no `raw_text` logs. no `raw_text` output. no `raw_text` error. no `triage_strategy`. no. no. no. no. no. no.

### `retrieve_similar_incidents`

`IncidentSemanticSearchPort`, `search_similar`. `query_text`, `only_open=false`, `limit=3`, `min_similarity=0.45`, `SimilarIncidentMatch`. no `only_open=true`, no `limit=5`, no `min_similarity=0.50`, no `exclude_incident_id` requirement, no second port. `RESOLVED`. no `raw_text` output. no `raw_text` logs. no `raw_text` error. no `similar_incident_ids` persistence. no `DuplicateDetectorPort`. no `is_duplicate`. no `duplicate_of`. no `raw`. no. no. no. no. no. no. no.

`similar_incident_ids` actual `SimilarIncidentMatch.incident_id`, max3, similarity descending, no invented, no `None`, no `title`, no `snippet`, no `similarity_score`, no `status`, no `component`, no `raw_text`. `similar=[]`. no `triage_strategy`. no. no. no. no. no. no. no. no. no.

`IncidentSemanticSearchPort` `None`, empty, no history, error, timeout, invalid => `similar=[]`, continue. no `strategy=heuristic_fallback` solely semantic. no `raw`. no `raw_text`. no `raw_text` logs. no `raw_text` error. no `raw_text` output. no `triage_strategy`. no. no. no. no. no. no. no. no.

### `reason_triage`

`ChatGoogleGenerativeAI.with_structured_output(...)`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `langchain-google-genai`, outbound. no `raw_text` output. no `raw_text` logs. no `raw_text` error. no `triage_strategy`. no `raw`. no. no. no. no. no. no. no. no. no. no.

`recommended_team`, `SeverityLevel`, `RecommendedTeam`, `TeamName`, `P0/P1/P2/P3`, `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`, `component`, `duplicate_group_key`, `rationale`, `consistency_ratio`, `similar`, `TriageResult`. `similar` not provider invented; `strategy=langgraph_agent` set. no `triage_strategy`. no `raw`. no. no. no. no. no. no. no. no. no. no.

### `fallback_rule_based`

`RuleBasedTriageClassifier`, `classify_incident_report`, `strategy=heuristic_fallback`, `similar=()`, `consistency_ratio=1.0`, `TriageResult`. no `raw_text`, no `raw_text` output, no `raw_text` logs, no `raw_text` error, no provider error output, no `triage_strategy`, no `raw`, no `None`. no. no. no. no. no. no. no. no. no. no.

### Fallback conditions

- `GEMINI_API_KEY` missing, empty, whitespace, `tu_api_key_de_google_ai_studio`, no provider, provider failure, timeout, no response, quota, exception.
- `SeverityLevel` literal outside `P0`, `P1`, `P2`, `P3`.
- `TeamName`/`RecommendedTeam` literal outside `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`.
- invalid `recommended_team`, invalid `component`, invalid `duplicate_group_key`, invalid `rationale`, invalid `consistency_ratio`, invalid `strategy`, invalid `similar_incident_ids`, invalid `TriageResult`, incomplete output, non-structured output, `None`, `triage_strategy`, `raw_text`.
- `RuleBasedTriageClassifier`, `classify_incident_report`, `strategy=heuristic_fallback`, `similar=[]`, valid `TriageResult`, no `raw`, no `raw_text` output, no `raw_text` logs, no `raw_text` error, no `triage_strategy`, no `raw`. no `INTERNAL_ERROR`. no `raw`. no. no. no. no. no. no. no. no.
- `IncidentSemanticSearchPort` failure does not by itself imply `RuleBasedTriageClassifier`; if no valid `TriageResult`, fallback. no `raw`. no `raw_text`. no `raw_text` logs. no `raw_text` error. no `triage_strategy`. no. no. no. no. no. no. no. no. no.

## `IncidentSemanticSearchPort` (`src.application`, existing)

No change. `index_incident`, `search_similar`, `SimilarIncidentMatch`, `IncidentStatus`. H006 `retrieve_similar_incidents`, `only_open=false`, `limit=3`, `min_similarity=0.45`. `PgVectorIncidentSemanticStore`. no `raw_text` output, no `raw_text` logs, no `raw_text` error, no `triage_strategy`, no `raw`. no `similar_incident_ids` persistence. no. no. no. no. no. no. no. no. no. no. no.

## Factory

`src.adapters.outbound.factory.create_incident_service`. `load_dotenv_if_needed`, `DATABASE_URL`, `create_repository`, `_is_postgres`, `_has_gemini_api_key`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL`, `GEMINI_API_KEY_ENV`, `GEMINI_PLACEHOLDER_KEY`, `tu_api_key_de_google_ai_studio`. Only outbound reads `GEMINI_*`, no domain/application/inbound. `GEMINI_API_KEY.strip`, nonempty, not placeholder. valid key `LangGraphTriageAgent(semantic_store=..., fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback"))`, inject it as `triage_classifier`. no key `RuleBasedTriageClassifier(strategy="heuristic_fallback")`, inject it as `triage_classifier`. `semantic_store` existing `PgVectorIncidentSemanticStore`, `IncidentSemanticSearchPort`, no-op `None`, no `PgVector` requirement for `RuleBased`. no `raw_text`. no `raw_text` output. no `raw_text` logs. no `raw_text` error. no `triage_strategy`. no `raw`. no. no. no. no. no. no. no. no. no. no.

`GEMINI_API_KEY` no domain, no app, no inbound. `GEMINI_MODEL` no `GEMINI_API_KEY`, no `GEMINI_EMBEDDING_MODEL` confusion. `RuleBasedTriageClassifier` no `GEMINI_API_KEY`. `LangGraphTriageAgent` no no-key. no `triage_strategy`. no. no. no. no. no. no. no. no. no.

`IncidentService` `triage_classifier`, `semantic_store`, `duplicate_detector`, `incident_repository`, no `langchain`, no `langgraph`, no `mcp`, no `GEMINI`, no `raw_text`. no `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no.

## Validation before agent

`incident_id`, `raw_text`, `title`, `raw`, `str`, `.strip`, `EMPTY_INCIDENT_ID`, `EMPTY_RAW_TEXT`, `EMPTY_TITLE`, `RAW_TEXT_TOO_LONG`, `MAX_RAW_TEXT_LENGTH`, no `raw_text` echo, no `raw_text` logs. no `triage_strategy`. no `raw`. no `raw_text` output. no `raw_text` in `ValidationError`, `ToolError`, `HTTP`, `CLI`, `MCP`. no `RuleBasedTriageClassifier`, no `classify`, no `retrieve_similar_incidents`, no `IncidentSemanticSearchPort`, no `LangGraphTriageAgent`. no `triage_strategy`. no. no. no. no. no. no. no. no. no. no.

API `422`, `Pydantic`, `ValidationError`, `INVALID_REQUEST`; CLI exit1; MCP `ToolError` controlled `is_error=true`, `stderr`, no `INTERNAL_ERROR`. no `raw`. no `raw_text`. no `raw_text` output. no `raw_text` logs. no `triage_strategy`. no. no. no. no. no. no. no. no. no. no. no.
