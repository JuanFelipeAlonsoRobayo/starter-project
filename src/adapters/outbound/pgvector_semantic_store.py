"""Adaptador saliente: búsqueda semántica con pgvector + embeddings Gemini.

Implementa `IncidentSemanticSearchPort` (definido en `src.application.ports`).
Capa externa: toda la infraestructura (`psycopg`, `pgvector`, `langchain_google_genai`,
`os.environ`) vive aquí; nada contamina `src/domain/` ni `src/application/`.

Esquema propio (no toca `incidents`/`sla_policies`):
`incident_embeddings` con `embedding vector(768)` e índice HNSW coseno.
SQL parametrizado (`%s`); sin reglas de negocio propias.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from typing import Protocol, cast

import psycopg
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

from src.adapters.outbound.factory import load_dotenv_if_needed
from src.application.ports import IncidentSemanticSearchPort
from src.domain.models import IncidentStatus, SimilarIncidentMatch

EMBEDDING_DIM = 768
SNIPPET_MAX_LEN = 200

# Estados "abiertos" para `only_open=True` (mismos valores de `IncidentStatus`).
OPEN_STATUS_SQL = "status IN ('OPEN', 'IN_PROGRESS', 'ESCALATION_REQUIRED')"

# Proveedor/función de embeddings inyectable (por defecto `GoogleGenerativeAIEmbeddings`).
EmbeddingFn = Callable[[Sequence[str]], Sequence[Sequence[float]]]

_SCHEMA_STATEMENTS = (
    "CREATE EXTENSION IF NOT EXISTS vector;",
    """
    CREATE TABLE IF NOT EXISTS incident_embeddings (
        incident_id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        raw_text TEXT NOT NULL,
        component TEXT NOT NULL,
        status TEXT NOT NULL,
        embedding vector(768) NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_incident_embeddings_hnsw
    ON incident_embeddings USING hnsw (embedding vector_cosine_ops)
    """,
)

_INSERT_SQL = """
    INSERT INTO incident_embeddings (incident_id, title, raw_text, component, status, embedding)
    VALUES (%s, %s, %s, %s, %s, %s::vector)
    ON CONFLICT (incident_id) DO UPDATE SET
        title = EXCLUDED.title,
        raw_text = EXCLUDED.raw_text,
        component = EXCLUDED.component,
        status = EXCLUDED.status,
        embedding = EXCLUDED.embedding
"""

_SEARCH_SQL_TEMPLATE = """
    SELECT incident_id, title, raw_text, component, status, similarity_score
    FROM (
        SELECT incident_id, title, raw_text, component, status,
               1 - (embedding <=> %s::vector) AS similarity_score
        FROM incident_embeddings
        {where_clause}
    ) AS scored
    WHERE similarity_score >= %s
    ORDER BY similarity_score DESC
    LIMIT %s
"""


class EmbeddingProvider(Protocol):
    """Proveedor de embeddings compatible con `GoogleGenerativeAIEmbeddings`."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class PgVectorIncidentSemanticStore(IncidentSemanticSearchPort):
    """Adaptador `IncidentSemanticSearchPort` sobre PostgreSQL + pgvector."""

    def __init__(self, dsn: str, embeddings: EmbeddingProvider | EmbeddingFn | None = None) -> None:
        self._embeddings: EmbeddingProvider | EmbeddingFn = (
            embeddings if embeddings is not None else _default_embeddings()
        )
        self._conn = psycopg.connect(dsn, row_factory=dict_row)
        self._init_schema()

    def _init_schema(self) -> None:
        conn = self._conn
        # `CREATE EXTENSION` se confirma ANTES de registrar el tipo `vector`.
        conn.execute(_SCHEMA_STATEMENTS[0])
        conn.commit()
        register_vector(conn)
        for statement in _SCHEMA_STATEMENTS[1:]:
            conn.execute(statement)
        conn.commit()

    def index_incident(
        self, incident_id: str, title: str, raw_text: str, component: str, status: IncidentStatus
    ) -> None:
        """Calcula el vector de 768 dims de `f"{title}\n{raw_text}"` y hace upsert en `incident_embeddings`."""
        text = f"{title}\n{raw_text}"
        vector = Vector(self._embed_documents([text])[0])
        self._conn.execute(
            _INSERT_SQL,
            (incident_id, title, raw_text, component, status, vector),
        )
        self._conn.commit()

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: str | None = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        """Similitud coseno `1 - (embedding <=> %s::vector)`, filtrada, `DESC`, limitada a `limit`."""
        query_vector = Vector(self._embed_query(query_text))
        conditions: list[str] = []
        params: list[object] = [query_vector]
        if only_open:
            conditions.append(OPEN_STATUS_SQL)
        if exclude_incident_id is not None:
            conditions.append("incident_id != %s")
            params.append(exclude_incident_id)
        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.append(min_similarity)
        params.append(limit)
        sql = _SEARCH_SQL_TEMPLATE.format(where_clause=where_clause)
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_match(row) for row in rows]

    def close(self) -> None:
        """Cierra la conexión subyacente."""
        self._conn.close()

    def _embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        provider = self._embeddings
        if _is_embedding_provider(provider):
            raw_vectors = provider.embed_documents(list(texts))
        else:
            raw_vectors = provider(list(texts))
        return [_as_vector(vector) for vector in raw_vectors]

    def _embed_query(self, text: str) -> list[float]:
        provider = self._embeddings
        if _is_embedding_provider(provider):
            return _as_vector(provider.embed_query(text))
        return self._embed_documents([text])[0]

    @staticmethod
    def _row_to_match(row: dict) -> SimilarIncidentMatch:
        return SimilarIncidentMatch(
            incident_id=row["incident_id"],
            title=row["title"],
            component=row["component"],
            status=cast(IncidentStatus, row["status"]),
            similarity_score=float(row["similarity_score"]),
            snippet=_snippet(row["raw_text"]),
        )


def _is_embedding_provider(provider: EmbeddingProvider | EmbeddingFn) -> bool:
    """Distingue proveedor con `embed_documents`/`embed_query` de una función inyectada."""
    return hasattr(provider, "embed_documents")


def _default_embeddings() -> EmbeddingProvider:
    """Embeddings por defecto: `GoogleGenerativeAIEmbeddings` (Gemini, 768 dims)."""
    load_dotenv_if_needed()
    return GoogleGenerativeAIEmbeddings(
        model=os.environ.get("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001"),
        google_api_key=os.environ.get("GEMINI_API_KEY"),
        output_dimensionality=EMBEDDING_DIM,
    )


def _as_vector(vector: Sequence[float]) -> list[float]:
    values = [float(component) for component in vector]
    if len(values) != EMBEDDING_DIM:
        raise ValueError(f"Se esperaban {EMBEDDING_DIM} dimensiones de embedding; llegaron {len(values)}")
    return values


def _snippet(raw_text: str, max_len: int = SNIPPET_MAX_LEN) -> str:
    """Fragmento compacto de `raw_text` (colapsa espacios, trunca con `…`)."""
    collapsed = " ".join(raw_text.split())
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 1].rstrip() + "…"
