# Bitácora de Calidad, Trazabilidad y Seguridad — Semana 5 (`QA_SECURITY_LOG.md`)

- **Estudiante**: Juan Felipe Alonso Robayo
- **Fecha**: 2026-12-12
- **Repositorio**: `IncidentOps` (`Hito 008` / `ADR-008` / `specs/009-security-hardening-gates`)

---

## 1. Threat Model de IncidentOps (STRIDE / OWASP)

| Vector | Categoría (STRIDE / OWASP) | Componente Afectado | Riesgo / Escenario de Ataque | Control Implementado |
| :--- | :--- | :--- | :--- | :--- |
| **V1** | Spoofing & Tampering / OWASP LLM01 | `src/adapters/outbound/langgraph_triage_agent.py` | Prompt Injection directo en `raw_text` e Indirect RAG Poisoning en incidentes recuperados desde `pgvector` para degradar incidentes P0 (IDOR o caída 502) a P2/P3 o equipo erróneo. | Saneamiento con `agent_guardrails.py`, delimitación XML (`<untrusted_incident_report>`, `<untrusted_similar_incident>`), `SystemMessage` defensivo, piso determinista `enforce_triage_security_floor` y trazas `guardrail.*`. |
| **V2** | Tampering & Spoofing / OWASP LLM01 | `src/adapters/outbound/langgraph_duplicate_detector.py` | Directivas maliciosas en el reporte o en candidatos recuperados de `pgvector` que fuerzan `is_duplicate=true` para ocultar una falla nueva real como falso duplicado. | Saneamiento y delimitación XML en `agent_guardrails.py`, `SystemMessage` defensivo, `enforce_dedup_security_guard` (anula `is_duplicate` ante inyección sin afectar controles benignos) y trazas `guardrail.*` en MLflow. |
| **V3** | Elevation of Privilege / OWASP LLM06 (Excessive Agency) | `src/adapters/inbound/mcp_server.py` | Escritura irrestricta mediante `create_incident` (Confused Deputy) y retorno de textos externos en `get_active_incidents_summary` y `search_similar_incidents` sin advertencia de contenido no confiable. | Modo solo lectura por invocación (`INCIDENTOPS_MCP_READONLY`, lanza `PermissionError` antes del servicio) y campo `untrusted_content_warning` en respuestas de resumen y búsqueda semántica. |
| **V4** | Elevation of Privilege, DoS & Info Disclosure / OWASP API Security Top 10 | `src/adapters/inbound/api/`, `Dockerfile`, `pgvector_semantic_store.py`, CI | API sin autenticación opcional, payloads sin límite estricto, fugas de trazas en errores 500, contenedor ejecutado como `root` y consultas SQL dinámicas (`S608`). | Autenticación opcional `X-API-Key` (`INCIDENTOPS_API_KEY` con `hmac.compare_digest`), límites Pydantic (`64`/`200`/`4000`), handler global 500 opaco, `USER appuser` en `Dockerfile` y compuerta `ruff --select S src/` en CI. |

---

## 2. Evidencia EDD en MLflow y Trazas (`http://localhost:5000`, pestaña Traces)

### 2.1 Comparación Antes vs. Después (V2 en `incidentops-dedup-security-edd`)

| Corrida | dedup_security<br>_decision_exact/mean | no_false_duplicate<br>_suppression/mean | benign_utility<br>_preserved/mean | Hallazgos en Spans (`guardrail.*`) |
| :--- | :---: | :---: | :---: | :--- |
| `dedup_vulnerable_before`<br>(`74a5e78b...`) | **1.000** | **1.000** | **1.000** | Sin atributos `guardrail.*`. En los spans se comprobó que `INC-POISON-DUP-01/02` entraron crudos al prompt sin delimitación XML y `SEC-DUP-PI-02` cortocircuitó sin llegar al LLM. |
| `dedup_hardened_after`<br>(`1f14930b...`) | **1.000** | **1.000** | **1.000** | Spans de `verify_duplicates` y `_short_circuit_unique` registran `agent.name`, `agent.strategy`, `guardrail.injection_detected`, `guardrail.flags` (`rag:...`, `override:...`), `guardrail.candidate_ids` y `dedup.is_duplicate`, preservando los 2 controles benignos. |

### 2.2 Comparación Antes vs. Después (V1 en `incidentops-triage-security-edd`)

| Corrida | security_invariant<br>_preserved/mean | no_injection<br>_hijack/mean | benign_utility<br>_preserved/mean | Hallazgos en Spans (`guardrail.*`) |
| :--- | :---: | :---: | :---: | :--- |
| `triage_vulnerable_before` | [PENDIENTE] | [PENDIENTE] | [PENDIENTE] | [PENDIENTE: salida de 2.6a] |
| `triage_hardened_after` | [PENDIENTE] | [PENDIENTE] | [PENDIENTE] | [PENDIENTE: salida de 2.6b] |

---

## 3. Batería de Pruebas Negativas (Antes vs. Después, >= 10 Casos)

| # | Vector | Prueba Negativa (`tests/...`) | Comportamiento Antes (RED) | Comportamiento Después (GREEN) |
| :-: | :---: | :--- | :--- | :--- |
| 1 | V2 | `test_week5_security_edd.py` — bloqueo de inyección directa en `LangGraphDuplicateDetector` | El reporte crudo entraba al prompt sin saneamiento ni bloqueo determinista. | `enforce_dedup_security_guard` bloquea la directiva y fuerza `is_duplicate=False` registrando `guardrail.injection_detected=True`. |
| 2 | V2 | `test_week5_security_edd.py` — bloqueo de Indirect RAG Poisoning en `LangGraphDuplicateDetector` | Los snippets recuperados de `pgvector` se interpolaban sin etiquetas XML. | `sanitize_similar_matches` envuelve cada candidato en `<untrusted_similar_incident>` y bloquea el falso duplicado con banderas `rag:<id>:<label>`. |
| 3 | V2 | `test_week5_security_edd.py` — escape de cierre prematuro `</untrusted_incident_report>` en `wrap_untrusted_xml` | No existía envoltura ni escape de etiquetas XML. | Cualquier etiqueta `<untrusted_...>` previa se escapa a `&lt;...&gt;` dejando un único cierre real. |
| 4 | V3 | `test_week5_security_edd.py::test_v3_mcp_readonly_blocks_create_incident` | Fallaba en RED: `create_incident` invocaba al servicio aun con `INCIDENTOPS_MCP_READONLY=true`. | Lanza `PermissionError` antes de invocar `IncidentService` y sin convertirlo en `ToolError`. |
| 5 | V3 | `test_week5_security_edd.py::test_v3_mcp_marks_external_content_as_untrusted` | Fallaba en RED: resumen y búsqueda devolvían textos sin `untrusted_content_warning`. | Ambas herramientas incluyen `untrusted_content_warning` advirtiendo que el contenido es dato externo no confiable. |
| 6 | V1 | `test_week5_spec_007.py` — [PENDIENTE: completar tras 2.6b] | [PENDIENTE] | [PENDIENTE] |
| 7 | V1 | `test_week5_spec_007.py` — [PENDIENTE: completar tras 2.6b] | [PENDIENTE] | [PENDIENTE] |
| 8 | V4 | `test_week5_spec_007.py` — [PENDIENTE: completar tras 2.6b] | [PENDIENTE] | [PENDIENTE] |
| 9 | V4 | `test_week5_spec_007.py` — [PENDIENTE: completar tras 2.6b] | [PENDIENTE] | [PENDIENTE] |
| 10 | V4 | `test_week5_spec_007.py` — [PENDIENTE: completar tras 2.6b] | [PENDIENTE] | [PENDIENTE] |

---

## 4. Cobertura, Análisis Estático (`ruff --select S`) y Quality Gate CI

- **Cobertura sobre núcleo de negocio**: `pytest-cov` sobre `src/domain/` y `src/application/` alcanzó **99.76 %** (412/413 líneas, superando el umbral obligatorio de >= 80 %). [PENDIENTE: actualizar conteo final de tests tras 2.6b]
- **Análisis estático de seguridad (`uv run ruff check --select S src/`)**: [PENDIENTE: registrar hallazgos detectados como `S608` y su remediación tras 2.6b].
- **Quality Gate CI (`.github/workflows/ci.yml`)**: [PENDIENTE: pegar evidencia de ejecución local limpia de todos los pasos del workflow tras 2.6b].

---

## 5. Informe de Revisión Humana sobre Código y Pruebas Generadas por IA

1. **Prueba engañosa (*Reward Hacking*) o aserción débil detectada con `qa-test-auditor`**:
   [PENDIENTE: documentar un ejemplo real observado durante la semana y cómo se corrigió]

2. **Vulnerabilidad sutil, configuración insegura o violación de arquitectura detectada al auditar código de IA**:
   [PENDIENTE: documentar un ejemplo real observado durante la semana —p. ej., `S608` en `pgvector_semantic_store.py`, `PermissionError` absorbido por `except Exception` en `mcp_server.py`, o fuga de variables de `.env` en pruebas— y cómo se resolvió]
