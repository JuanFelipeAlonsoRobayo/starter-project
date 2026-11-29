# Spec 005 — Búsqueda semántica vectorial con pgvector + Gemini

## Contexto

Hito que añade búsqueda semántica de incidentes y detección de duplicados
estructurada **sin contaminar** `src/domain/` ni `src/application/`
(Arquitectura Hexagonal, ADR-003; reglas `ruff.toml` por capa).

## Capas

- `src/domain/`: **solo stdlib**; `@dataclass(frozen=True)`; cero IO; cero
  `os.environ`; sin `psycopg`, `pgvector`, `langchain_*`, `fastapi`, `pydantic`;
  sin importar `src.application` ni `src.adapters`.
- `src/application/`: puertos `typing.Protocol` + `@runtime_checkable`; solo
  stdlib + `src.domain`; sin SQL/drivers/adaptadores/frameworks.
- `src/adapters/outbound/`: toda la infraestructura (`psycopg`, `pgvector`,
  `langchain_google_genai`, `os.environ`, SQL); implementa los puertos; sin
  reglas de negocio propias; imports absolutos; SQL parametrizado `%s`.
- La composición se hace en `src.adapters.outbound.factory`; adaptadores
  inbound nunca importan el adaptador concreto ni `pgvector`/`langchain_*`.

## 1. Modelos puros de dominio (`src/domain/models.py`)

```python
@dataclass(frozen=True)
class SimilarIncidentMatch:
    incident_id: str
    title: str
    component: str
    status: IncidentStatus            # "OPEN" | "IN_PROGRESS" | "ESCALATION_REQUIRED" | "RESOLVED"
    similarity_score: float           # similitud coseno 1 - (embedding <=> q), orden DESC
    snippet: str                      # fragmento compacto derivado de raw_text


@dataclass(frozen=True)
class DuplicateDetectionResult:
    is_duplicate: bool
    duplicate_of: list[str]           # IDs de incidentes considerados duplicados; subconjunto de candidate_ids
    strategy: str                     # mecanismo, p. ej. "pgvector-cosine" | "duplicate-group-key"
    rationale: str                    # justificación legible
    candidate_ids: list[str]          # candidatos evaluados
```

Campos exactos, sin defaults, `frozen=True`, sin librerías externas.
`IncidentStatus` reutiliza el `Literal` existente.

## 2. Puertos (`src/application/ports.py`)

```python
@runtime_checkable
class IncidentSemanticSearchPort(Protocol):
    def index_incident(
        self, incident_id: str, title: str, raw_text: str, component: str, status: IncidentStatus
    ) -> None: ...

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: str | None = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]: ...


@runtime_checkable
class DuplicateDetectorPort(Protocol):
    def detect_open_duplicates(
        self, incident_id: str, title: str, raw_text: str, duplicate_group_key: str
    ) -> DuplicateDetectionResult: ...
```

## 3. Adaptador (`src/adapters/outbound/pgvector_semantic_store.py`)

`PgVectorIncidentSemanticStore(IncidentSemanticSearchPort)`.

### Constructor

```python
def __init__(self, dsn: str, embeddings: EmbeddingProvider | EmbeddingFn | None = None) -> None
```

- `dsn`: cadena de conexión `psycopg` (PostgreSQL + extensión `vector`).
- `embeddings` opcional: proveedor con `embed_documents`/`embed_query`
  **o** función `Callable[[Sequence[str]], Sequence[Sequence[float]]]`
  (inyectable en tests, sin red ni `GEMINI_API_KEY`).
- Si no se inyecta, por defecto:

```python
GoogleGenerativeAIEmbeddings(
    model=os.environ.get("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001"),
    google_api_key=os.environ.get("GEMINI_API_KEY"),
    output_dimensionality=768,
)
```

- `os.environ` sólo se lee en `src/adapters/`, nunca en `src/domain/` ni `src/application/`.
  `GEMINI_API_KEY`/`GEMINI_MODEL`/`GEMINI_EMBEDDING_MODEL` llegan por `docker-compose.yml`.
  (`GEMINI_MODEL` no afecta al embedding; el modelo de embeddings es `GEMINI_EMBEDDING_MODEL`.)

### Inicialización de esquema (orden estricto)

1. `conn.execute("CREATE EXTENSION IF NOT EXISTS vector;")`
2. `conn.commit()` **antes** de
3. `register_vector(conn)` (`pgvector.psycopg`; registra el tipo `vector`; requiere la extensión ya confirmada)
4. ```sql
   CREATE TABLE IF NOT EXISTS incident_embeddings (
       incident_id TEXT PRIMARY KEY,
       title TEXT NOT NULL,
       raw_text TEXT NOT NULL,
       component TEXT NOT NULL,
       status TEXT NOT NULL,
       embedding vector(768) NOT NULL
   );
   ```
5. ```sql
   CREATE INDEX IF NOT EXISTS idx_incident_embeddings_hnsw
   ON incident_embeddings USING hnsw (embedding vector_cosine_ops);
   ```
6. `conn.commit()`

Esquema independiente de `incidents`/`sla_policies`; `IF NOT EXISTS` idempotente.
Conexión `autocommit=False` con `commit()` explícito; `row_factory=dict_row`.

### `index_incident(incident_id, title, raw_text, component, status) -> None`

- Vector de **768** dimensiones sobre `f"{title}\n{raw_text}"`.
- `pgvector.Vector(...)`; cast `%s::vector`.
- ```sql
  INSERT INTO incident_embeddings (incident_id, title, raw_text, component, status, embedding)
  VALUES (%s, %s, %s, %s, %s, %s::vector)
  ON CONFLICT (incident_id) DO UPDATE SET
      title = EXCLUDED.title, raw_text = EXCLUDED.raw_text, component = EXCLUDED.component,
      status = EXCLUDED.status, embedding = EXCLUDED.embedding;
  ```
- `status` persiste `IncidentStatus` como texto; `commit()`.

### `search_similar(query_text, limit=5, only_open=True, exclude_incident_id=None, min_similarity=0.45)`

- Embedding de `query_text`; `1 - (embedding <=> %s::vector) AS similarity_score`.
- `only_open=True` → `status IN ('OPEN', 'IN_PROGRESS', 'ESCALATION_REQUIRED')`.
- `exclude_incident_id is not None` → `AND incident_id != %s`.
- `similarity_score >= min_similarity`; `ORDER BY similarity_score DESC`; `LIMIT %s`.
- (`WHERE` sobre el alias en subconsulta, ya que PostgreSQL no permite alias en `WHERE`.)
- Cada fila → `SimilarIncidentMatch`; `status` como `IncidentStatus`;
  `similarity_score` float; `snippet` derivado de `raw_text` (sin columna nueva).
- `only_open=True` incluye `ESCALATION_REQUIRED` (distinto del resumen activo OPEN/IN_PROGRESS),
  conforme a este hito; `RESOLVED` nunca aparece con `only_open=True`.
- `close()` cierra la conexión.

## `DuplicateDetectorPort`

Contrato puro definido; `PgVectorIncidentSemanticStore` satisface
`IncidentSemanticSearchPort`. Un adaptador `SemanticDuplicateDetector`
**compondría** `IncidentSemanticSearchPort` + `duplicate_group_key` para
satisfacer `DuplicateDetectorPort` devolviendo `DuplicateDetectionResult`
sin tocar dominio/aplicación; no se implementa en este hito salvo petición.

## Runtime de pgvector

- Imagen `pgvector/pgvector:pg16`; `CREATE EXTENSION IF NOT EXISTS vector;`.
- `pgvector>=0.5.1`, `psycopg[binary]>=3.3.9`, `langchain-google-genai>=4.4.3`.
- Embeddings Gemini `output_dimensionality=768`; columna `vector(768)`; índice HNSW `vector_cosine_ops`.

## Escenarios (BDD — Given / When / Then)

```gherkin
Scenario: El adaptador cumple el puerto de búsqueda semántica
  Given un PgVectorIncidentSemanticStore conectado con embeddings inyectados
  When se verifica el contrato con isinstance contra IncidentSemanticSearchPort
  Then el resultado es verdadero

Scenario: Crear esquema confirma la extensión antes de registrar el tipo vector
  Given una base pgvector/pgvector:pg16 sin la extensión "vector"
  When se inicializa PgVectorIncidentSemanticStore
  Then se ejecuta CREATE EXTENSION IF NOT EXISTS vector con commit antes de register_vector
  And existe incident_embeddings con embedding vector(768) e índice HNSW vector_cosine_ops

Scenario: Indexar un incidente hace upsert con embedding de 768 dimensiones
  Given un incidente con título y raw_text
  When se llama index_incident con su incident_id, component y status
  Then se inserta o actualiza en incident_embeddings ON CONFLICT (incident_id) DO UPDATE
  And el embedding se calcula sobre "title\nraw_text" con 768 dimensiones

Scenario: Buscar similares ordena por similitud coseno y aplica filtros
  Given incidentes indexados en distintos estados
  When se llama search_similar con query_text, limit, only_open, exclude_incident_id y min_similarity
  Then el score es 1 - (embedding <=> q::vector)
  And con only_open=true solo aparecen OPEN, IN_PROGRESS y ESCALATION_REQUIRED
  And se excluye exclude_incident_id si se indica
  And se filtra similarity_score >= min_similarity, ordena DESC y limita a limit
  And cada fila se mapea a SimilarIncidentMatch
```

## Verificación

```bash
uv run ruff check src/   # All checks passed!
uv run pytest -q         # suite completa en verde
```

Las pruebas de integración con base real requieren `pgvector/pgvector:pg16`
(`docker compose up -d --wait`); las unitarias inyectan embeddings falsos
sin `GEMINI_API_KEY` ni red.
