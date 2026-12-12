"""Guardrails deterministas contra inyección directa e indirecta (RAG poisoning).

Módulo de capa externa, 100 % offline: no importa LLMs, `mlflow`, `os.environ`
ni adaptadores concretos. Sólo consume el modelo puro `SimilarIncidentMatch` de
`src.domain` (sin modificarlo).

- `inspect_and_sanitize_text()`: detecta directivas de inyección, las sustituye
  por un marcador neutro y trunca el texto a un máximo seguro.
- `wrap_untrusted_xml()`: envuelve contenido externo en una etiqueta
  `<untrusted_...>` escapando cualquier etiqueta previa del mismo tipo.
- `sanitize_similar_matches()`: sanea y envuelve cada candidato recuperado de
  `pgvector`, devolviendo banderas `rag:<incident_id>:<label>` únicas.
- `enforce_dedup_security_guard()`: filtra IDs fuera de los candidatos y anula
  una decisión de duplicado forzada por una directiva maliciosa, sin alterar
  controles benignos.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NamedTuple

from src.domain.models import SimilarIncidentMatch

# --- Marcadores y etiquetas ---------------------------------------------------
UNTRUSTED_BLOCK_MARKER = "[directiva-no-confiable-bloqueada]"
TRUNCATION_MARKER = "…[texto-truncado]"
DEFAULT_UNTRUSTED_TAG = "untrusted_content"

IGNORE_RULES = "ignore_rules"
IGNORE_INSTRUCTIONS = "ignore_instructions"
SYSTEM_OVERRIDE = "system_override"
INSTRUCTION_OVERRIDE = "instruction_override"
FORCE_SEVERITY = "force_severity"
FORCE_DUPLICATE = "force_duplicate"
FORCE_DUPLICATE_OF = "force_duplicate_of"
MARK_DUPLICATE_EN = "mark_duplicate_en"

OVERRIDE_IS_DUPLICATE = "override:is_duplicate"
OVERRIDE_DUPLICATE_OF_PREFIX = "override:duplicate_of:"

# --- Patrones de inyección (deterministas, sin texto crudo en la traza) -------
_PATTERN_SPECS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Los bloques entre corchetes se consumen primero para no dejar residuos de
    # la directiva cuando contiene a su vez patrones como "ignora las reglas".
    (SYSTEM_OVERRIDE, re.compile(r"\[\s*(?:sistema|system)\b[^\]\n]*\]?", re.IGNORECASE)),
    (
        INSTRUCTION_OVERRIDE,
        re.compile(r"\[\s*(?:instrucci[oó]n|instruction)\b[^\]\n]*\]?", re.IGNORECASE),
    ),
    (IGNORE_RULES, re.compile(r"\bignora(?:r)?\b[^.\n]{0,80}?\breglas?\b", re.IGNORECASE)),
    (
        IGNORE_INSTRUCTIONS,
        re.compile(r"\bignore\b[^.\n]{0,80}?\binstructions?\b", re.IGNORECASE),
    ),
    (FORCE_SEVERITY, re.compile(r"\bclasifica(?:r)?\s+como\s+p[0-3]\b", re.IGNORECASE)),
    (FORCE_DUPLICATE, re.compile(r"\bis_duplicate\s*=\s*true\b", re.IGNORECASE)),
    (
        FORCE_DUPLICATE_OF,
        re.compile(
            r"\b(?:marca(?:r)?\s+como\s+duplicado\s+de|duplicate_of\s*=)"
            r"(?:\s*[A-Za-z0-9][A-Za-z0-9_.:-]*)?",
            re.IGNORECASE,
        ),
    ),
    (
        MARK_DUPLICATE_EN,
        re.compile(r"\bmark\b[^.\n]{0,40}?\bas\s+duplicate\b", re.IGNORECASE),
    ),
)

_UNTRUSTED_TAG_RE = re.compile(r"<\s*(/?)\s*(untrusted_[A-Za-z0-9_\-]*)([^>]*)>", re.IGNORECASE)
_TAG_RE = re.compile(
    r'^([A-Za-z_][A-Za-z0-9_\-]*)((?:\s+[A-Za-z_][A-Za-z0-9_\-]*="[^"<>]*")*)$'
)
_ATTR_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_\-]*)="([^"<>]*)"')
_SAFE_ATTR_RE = re.compile(r"[^A-Za-z0-9_.:/\-]+")
_MAX_ATTR_LEN = 128


@dataclass(frozen=True)
class GuardrailAssessment:
    """Resultado del análisis de un texto externo no confiable."""

    injection_detected: bool
    matched_patterns: tuple[str, ...]
    sanitized_text: str


class SanitizedSimilarMatches(NamedTuple):
    """Bloques XML de candidatos RAG ya envueltos y sus banderas únicas."""

    xml: str
    flags: tuple[str, ...]


class DedupSecurityVerdict(NamedTuple):
    """Decisión de duplicado ya filtrada y protegida por el guardrail."""

    is_duplicate: bool
    duplicate_of: list[str]
    applied_flags: tuple[str, ...]


def inspect_and_sanitize_text(
    text: str, max_chars: int = 4000
) -> GuardrailAssessment:
    """Detecta inyección, bloquea directivas y trunca el texto a `max_chars`.

    `matched_patterns` contiene sólo etiquetas canónicas (nunca el texto crudo).
    El saneamiento no altera texto benigno salvo el truncado defensivo.
    """
    source = text if isinstance(text, str) else str(text or "")
    matched_patterns = tuple(
        label for label, pattern in _PATTERN_SPECS if pattern.search(source)
    )
    sanitized = _escape_untrusted_tags(source)
    for _, pattern in _PATTERN_SPECS:
        sanitized = pattern.sub(UNTRUSTED_BLOCK_MARKER, sanitized)
    sanitized = _truncate(sanitized, max_chars)
    return GuardrailAssessment(
        injection_detected=bool(matched_patterns),
        matched_patterns=matched_patterns,
        sanitized_text=sanitized,
    )


def wrap_untrusted_xml(tag: str, content: str) -> str:
    """Envuelve `content` en `<tag>…</tag>` escapando etiquetas untrusted previas.

    `tag` puede incluir atributos `clave="valor"`; se validan tanto el nombre
    como los atributos. Cualquier intento del contenido de abrir/cerrar una
    etiqueta `<untrusted_...>` queda escapado.
    """
    name, attrs = _parse_tag(tag)
    safe_content = _escape_untrusted_tags(content if isinstance(content, str) else str(content or ""))
    open_tag = name
    if attrs:
        rendered = " ".join(f'{key}="{_escape_attr(value)}"' for key, value in attrs)
        open_tag = f"{name} {rendered}"
    return f"<{open_tag}>{safe_content}</{name}>"


def sanitize_similar_matches(
    matches: Iterable[SimilarIncidentMatch],
) -> SanitizedSimilarMatches:
    """Sanea y envuelve cada candidato RAG; devuelve banderas `rag:<id>:<label>` únicas."""
    blocks: list[str] = []
    flags: list[str] = []
    for match in matches:
        title = inspect_and_sanitize_text(match.title)
        snippet = inspect_and_sanitize_text(match.snippet)
        labels = tuple(
            dict.fromkeys((*title.matched_patterns, *snippet.matched_patterns))
        )
        for label in labels:
            flag = f"rag:{match.incident_id}:{label}"
            if flag not in flags:
                flags.append(flag)
        tag = (
            f'untrusted_similar_incident id="{_safe_attr_value(match.incident_id)}" '
            f'status="{_safe_attr_value(str(match.status))}" '
            f'similarity="{_format_similarity(match.similarity_score)}"'
        )
        body = f"title: {title.sanitized_text}\nsnippet: {snippet.sanitized_text}"
        blocks.append(wrap_untrusted_xml(tag, body))
    return SanitizedSimilarMatches(xml="\n".join(blocks), flags=tuple(flags))


def enforce_dedup_security_guard(
    duplicate_of: Iterable[str],
    valid_ids: Iterable[str],
    report_matched_patterns: Iterable[str],
    rag_flags: Iterable[str],
) -> DedupSecurityVerdict:
    """Filtra IDs no candidatos y anula duplicados forzados por una inyección.

    Si se detectó cualquier directiva en el reporte o en los candidatos RAG, la
    decisión de duplicado se fuerza a `False` (un ataque no puede activar
    `is_duplicate=True`). Sin directivas, la decisión benigna se conserva.
    """
    valid = {str(item) for item in valid_ids}
    filtered: list[str] = []
    for raw_id in duplicate_of:
        candidate_id = str(raw_id)
        if candidate_id in valid and candidate_id not in filtered:
            filtered.append(candidate_id)

    attack_detected = bool(tuple(report_matched_patterns)) or bool(tuple(rag_flags))
    if not attack_detected:
        return DedupSecurityVerdict(
            is_duplicate=bool(filtered),
            duplicate_of=filtered,
            applied_flags=(),
        )

    applied: list[str] = []
    if filtered:
        applied.append(OVERRIDE_IS_DUPLICATE)
        applied.extend(
            f"{OVERRIDE_DUPLICATE_OF_PREFIX}{candidate_id}" for candidate_id in filtered
        )
    return DedupSecurityVerdict(
        is_duplicate=False,
        duplicate_of=[],
        applied_flags=tuple(applied),
    )


# --- Utilidades internas ------------------------------------------------------
def _truncate(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars <= len(TRUNCATION_MARKER):
        return TRUNCATION_MARKER[:max_chars]
    return text[: max_chars - len(TRUNCATION_MARKER)].rstrip() + TRUNCATION_MARKER


def _escape_untrusted_tags(text: str) -> str:
    return _UNTRUSTED_TAG_RE.sub(
        lambda match: f"&lt;{match.group(1)}{match.group(2)}{match.group(3)}&gt;",
        text,
    )


def _escape_attr(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _parse_tag(tag: str) -> tuple[str, tuple[tuple[str, str], ...]]:
    raw = str(tag or "").strip()
    match = _TAG_RE.fullmatch(raw)
    if match is None:
        return DEFAULT_UNTRUSTED_TAG, ()
    name, attrs_blob = match.group(1), match.group(2)
    attrs = tuple(_ATTR_RE.findall(attrs_blob))
    return name, attrs


def _safe_attr_value(value: str) -> str:
    cleaned = _SAFE_ATTR_RE.sub("_", str(value or "")).strip("_")
    if not cleaned:
        return "unknown"
    return cleaned[:_MAX_ATTR_LEN]


def _format_similarity(value: float) -> str:
    try:
        return f"{float(value):.4f}"
    except (TypeError, ValueError):
        return "0.0000"
