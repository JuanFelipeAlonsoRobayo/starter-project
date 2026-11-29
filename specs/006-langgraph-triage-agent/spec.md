# Feature Specification: Triaje agéntico con LangGraph y respaldo determinista

**Feature Branch**: `006-langgraph-triage-agent`

**Created**: 2026-11-28

**Status**: Draft

**Input**: User description: "Cuando llegue un reporte de incidente (ya sea para triaje directo o para registro completo), queremos que el sistema entienda el problema real incluso si no usa palabras clave literales, consulte incidentes pasados parecidos como referencia de contexto y nunca deje de responder aunque falle el servicio de IA."

## Clarifications

### Session 2026-11-28

- Q: ¿Cuáles son los valores por defecto de `TriageResult`? → A: Los campos existentes siguen siendo obligatorios excepto los ya opcionales; `consistency_ratio=1.0`, `strategy="heuristic"`, `similar_incident_ids=()` en dominio y `[]` en JSON; `similar_incident_ids` no añade persistencia; no hay defaults que inventen severidad, componente, equipo, clave de correlación, justificación ni IDs.
- Q: ¿El campo de creación se llama `triage_strategy` o `strategy`? → A: `strategy`; no se introduce alias `triage_strategy`, no se renombra `recommended_team`, y `create_incident` devuelve `strategy` con el mismo contrato que los demás canales.
- Q: ¿Qué ocurre ante fallos de `IncidentSemanticSearchPort`? → A: `retrieve_similar_incidents` se consulta antes de clasificar con `only_open=false`, `limit=3`, `min_similarity=0.45`; si está vacío, no hay historial o falla/timeout/devuelve datos inválidos, se continúa sin abortar; `similar_incident_ids=[]`, no se inventan IDs; una falla semántica no implica por sí sola `RuleBasedTriageClassifier`, salvo que impida obtener un `TriageResult` válido; `strategy="langgraph_agent"` si el agente clasifica válidamente sin historial y `strategy="heuristic_fallback"` si se activa respaldo.
- Q: ¿Cómo se conserva compatibilidad con las 45 pruebas existentes? → A: `strategy` y `similar_incident_ids` son campos aditivos con defaults; no se elimina, renombra, reordena ni cambia ningún campo, error, comando, ruta, estado, duplicado, SLA ni persistencia previos; las pruebas sobre contrato antiguo siguen válidas; una prueba con igualdad exacta de conjunto de claves admite únicamente las dos claves nuevas; las respuestas no relacionadas con triaje permanecen sin cambios; el objetivo es `45/45` pruebas existentes sin regresión, más las pruebas H006 offline.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Entender un reporte aunque no use palabras clave (Priority: P1)

Una persona reporta un problema real con lenguaje propio. El sistema no exige frases literales ni términos como `502` o `urgente` para reconocer la gravedad, el componente afectado y el equipo responsable.

**Why this priority**: El valor central del hito es clasificar correctamente reportes parafraseados, no ampliar la lista de palabras clave.

**Independent Test**: Can be fully tested with one paraphrased critical payment report that contains neither `502` nor `urgente`, checking the returned severity, component, responsible team, and strategy.

**Acceptance Scenarios**:

```gherkin
Scenario: Triaje agéntico parafraseado sin "502" ni "urgente"
  Given un reporte con incident_id "INC-6001" y raw_text "Ninguna venta llega a completarse: cada compra termina con error en el checkout y los clientes no pueden pagar"
  And el texto no contiene "502" ni "urgente"
  When se solicita el triaje del reporte
  Then severity es "P0"
  And component es "payments-gateway"
  And recommended_team es "Backend-Core"
  And strategy es "langgraph_agent"
```

---

### User Story 2 - Usar incidentes pasados como contexto (Priority: P1)

El sistema busca historial parecido antes de clasificar y expone qué incidentes pasados reales sirvieron como referencia. El historial informa la decisión, pero no sustituye la validación del resultado ni se usa como playbook.

**Why this priority**: El contexto histórico reduce ambigüedad y permite explicar la clasificación con evidencia trazable.

**Independent Test**: Can be fully tested with four similar past incidents and one new report, checking that at most three real past identifiers are returned.

**Acceptance Scenarios**:

```gherkin
Scenario: Enriquecimiento con incidentes históricos similares
  Given existen cuatro incidentes pasados parecidos con identificadores "INC-PAST-1", "INC-PAST-2", "INC-PAST-3" e "INC-PAST-4"
  And no existe ningún playbook que sustituya la clasificación
  When se clasifica un nuevo reporte relacionado
  Then similar_incident_ids es una lista JSON con como máximo 3 identificadores
  And similar_incident_ids contiene "INC-PAST-1", "INC-PAST-2" y "INC-PAST-3" en orden de similitud descendente
  And no se incluye "INC-PAST-4"
  And no se inventan identificadores ni se añaden referencias sin incidente real
```

---

### User Story 3 - Nunca dejar de responder si falla la IA (Priority: P1)

Si no hay servicio de IA disponible, no hay credencial, hay fallo o timeout, o la salida no cumple el contrato, el sistema responde con clasificación determinista y marca el origen de la respuesta.

**Why this priority**: La disponibilidad del triaje es más importante que la mejora semántica; el usuario necesita una respuesta válida incluso sin conexión o sin cuota.

**Independent Test**: Can be fully tested once with no AI credential and once with an AI failure or invalid output, checking that a complete triage response is still returned.

**Acceptance Scenarios**:

```gherkin
Scenario: Fallback automático ante fallo o ausencia de GEMINI_API_KEY
  Given un reporte con incident_id "INC-6003" y raw_text "No puedo ingresar a mi cuenta; aparece bloqueada"
  And no hay GEMINI_API_KEY o el servicio de IA falla, hace timeout o produce una severidad o equipo inválido
  When se solicita el triaje del reporte
  Then el sistema responde sin dejar la petición sin respuesta
  And severity es "P2"
  And component es "auth-identity"
  And recommended_team es "Security-IAM"
  And duplicate_group_key es "auth-identity:account-lockout"
  And strategy es "heuristic_fallback"
  And se usa el mismo resultado determinista que produce el respaldo por reglas
```

---

### User Story 4 - Rechazar reportes vacíos antes de usar IA (Priority: P2)

Una entrada obligatoria vacía o compuesta solo por espacios no genera clasificación ni consume el servicio de IA. Cada canal devuelve un error controlado.

**Why this priority**: Evita resultados sin información suficiente, consumo innecesario y diferencias de contrato entre interfaces.

**Independent Test**: Can be fully tested with `""`, `" "`, and `"\t\n"` in each required text field across API, CLI, and MCP, checking that the agent is not called.

**Acceptance Scenarios**:

```gherkin
Scenario: Rechazo de entradas vacías o con solo espacios
  Given un reporte cuyo incident_id, title o raw_text obligatorio es "" o solo espacios
  When se procesa el reporte por API, CLI o MCP
  Then la API responde 422 Unprocessable Entity
  And el CLI termina con código de salida 1
  And MCP devuelve un error controlado, no una clasificación ni un fallo no controlado
  And no se emite clasificación
  And no se invoca al agente ni al respaldo para una entrada que no puede validarse
  And el error no repite el raw_text recibido
```

---

### User Story 5 - Obtener la misma información por todos los canales (Priority: P1)

Una misma persona puede pedir triaje directo o registrar un incidente completo y recibir los mismos campos de triaje, incluidos los nuevos campos, por HTTP, CLI o MCP.

**Why this priority**: La lógica de clasificación no debe duplicarse ni cambiar según el canal.

**Independent Test**: Can be fully tested by sending the same valid report with the same reference history through all four channels and comparing triage fields.

**Acceptance Scenarios**:

```gherkin
Scenario: Paridad multi-adaptador
  Given un reporte válido con incident_id "INC-6005", title "Pagos caídos" y raw_text "Los clientes no pueden completar ninguna compra"
  And cada canal tiene el mismo historial de referencia y aislamiento entre pruebas
  When se procesa el mismo reporte por POST /api/v1/incidents/triage, CLI triage, MCP triage_incident y MCP create_incident
  Then los campos de triaje incident_id, severity, component, recommended_team, duplicate_group_key y rationale son equivalentes
  And strategy es el mismo valor en todos los canales
  And similar_incident_ids es una lista JSON equivalente, con como máximo 3 identificadores
  And MCP create_incident conserva además los campos propios de registro del incidente
  And ningún canal duplica la lógica de clasificación
```

---

### Edge Cases

- Un `raw_text`, `title`, `incident_id` o campo obligatorio es `""`, solo espacios, tabulaciones o saltos de línea.
- No hay `GEMINI_API_KEY`, el proveedor de IA no está disponible, no hay conexión, hay timeout o la cuota no permite la llamada.
- La búsqueda de incidentes parecidos no devuelve resultados, no hay historial indexado o la búsqueda falla.
- Hay más de 3 incidentes parecidos; se devuelven como máximo 3 identificadores reales.
- La IA produce un literal fuera de `SeverityLevel` (`P0`, `P1`, `P2`, `P3`) o de `TeamName`, un `recommended_team` inválido, una estructura inválida, `strategy` desconocida o `similar_incident_ids` no válida.
- El reporte se parece a otro incidente pero no es duplicado; el historial es contexto y no sustituye la clasificación ni la detección de duplicados.
- Un incidente pasado no se puede recuperar; no se inventan IDs ni referencias.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: El sistema MUST clasificar un reporte de incidente tanto en triaje directo como en registro completo de incidente.
- **FR-002**: El sistema MUST entender el problema real cuando el reporte no usa palabras clave literales; una coincidencia exacta con `502`, `urgente` u otros términos no es obligatoria.
- **FR-003**: El sistema MUST consultar incidentes pasados parecidos como referencia de contexto antes de clasificar, sin tratar esos incidentes como playbooks.
- **FR-004**: El sistema MUST consultar `IncidentSemanticSearchPort` mediante `retrieve_similar_incidents` antes de clasificar con `only_open=false`, `limit=3` y `min_similarity=0.45`.
- **FR-005**: `retrieve_similar_incidents` MUST usar la información disponible del reporte como contexto de consulta; para registro completo, el título y `raw_text` pueden formar parte del contexto.
- **FR-006**: Si `retrieve_similar_incidents` no devuelve incidentes, no hay historial indexado, falla, hace timeout o devuelve datos inválidos, el sistema MUST continuar clasificando sin abortar la petición; `similar_incident_ids=[]`, no se inventan IDs y una falla semántica no implica por sí sola `strategy="heuristic_fallback"`.
- **FR-007**: La recuperación semántica MUST ser únicamente una herramienta de contexto; no sustituye validación del resultado, no crea ni modifica incidentes, no decide por sí sola si hay duplicado y no requiere ningún playbook.
- **FR-008**: `TriageResult` MUST incluir `strategy: str = "heuristic"`.
- **FR-009**: `strategy` MUST admitir exactamente los valores `"heuristic"`, `"langgraph_agent"` y `"heuristic_fallback"`; `"langgraph_agent"` indica clasificación agéntica válida y `"heuristic_fallback"` indica respaldo determinista.
- **FR-010**: `TriageResult` MUST incluir `similar_incident_ids` con identificadores de incidentes reales usados como referencia.
- **FR-011**: `similar_incident_ids` MUST ser una tupla inmutable en el dominio `TriageResult`, una lista JSON `list[str]` en HTTP/CLI/MCP, tener como máximo 3 IDs, no contener IDs inventados y usar `[]` cuando no haya referencias reales.
- **FR-012**: `similar_incident_ids` MUST declararse también como `list[str]` en los contratos de salida, con serialización estable y valor por defecto vacío.
- **FR-013**: Las respuestas de triaje HTTP, CLI y MCP MUST incluir `strategy` y `similar_incident_ids`, además de los campos existentes `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key` y `rationale`.
- **FR-014**: `severity` MUST ser un literal válido de `SeverityLevel`: `P0`, `P1`, `P2` o `P3`.
- **FR-015**: `recommended_team` MUST ser un equipo válido `TeamName` (nombre existente `RecommendedTeam` en el código actual): `Backend-Core`, `Platform-SRE`, `Data-DBA` o `Security-IAM`.
- **FR-016**: Si el proveedor produce un literal fuera de `SeverityLevel` o `TeamName`, incluido `recommended_team` fuera del conjunto válido, el sistema MUST invocar `RuleBasedTriageClassifier` sobre `classify_incident_report` y devolver `strategy="heuristic_fallback"`.
- **FR-017**: Si falta `GEMINI_API_KEY`, el sistema MUST invocar `RuleBasedTriageClassifier` (`classify_incident_report`) y devolver `strategy="heuristic_fallback"`.
- **FR-018**: Si el proveedor falla, no responde, hace timeout o no puede usarse, el sistema MUST invocar `RuleBasedTriageClassifier` (`classify_incident_report`) y devolver `strategy="heuristic_fallback"`.
- **FR-019**: Si la salida del agente es inválida, incompleta, no estructurada o incompatible con `TriageResult`, el sistema MUST invocar `RuleBasedTriageClassifier` (`classify_incident_report`) y devolver `strategy="heuristic_fallback"`.
- **FR-020**: `RuleBasedTriageClassifier` MUST implementar `TriageClassifierPort`, usar `src/domain/triage_rules.py::classify_incident_report`, no requerir red, LLM, cuota, `GEMINI_API_KEY` ni historial semántico, y producir un resultado determinista completo.
- **FR-021**: `RuleBasedTriageClassifier` MUST permanecer disponible como fallback automático en triaje directo y en registro completo, no solo como opción manual.
- **FR-022**: `TriageClassifierPort` MUST estar definido en la capa de aplicación; `LangGraphTriageAgent` MUST residir en adaptadores salientes y no contaminar `src/domain/` ni `src/application/`.
- **FR-023**: `src/domain/` MUST permanecer 100% puro y determinista; `classify_incident_report` MUST permanecer disponible como fallback y no depender de LLM, LangGraph, MCP, SDKs de IA, IO, red ni variables de entorno.
- **FR-024**: La clasificación agéntica MUST usar `TriageClassifierPort`, MUST NOT reimplementar reglas deterministas fuera del dominio y MUST NOT saltarse validación, fallback ni campos compatibles.
- **FR-025**: El sistema MUST rechazar antes de invocar al agente cualquier `raw_text`, `title` u `incident_id` obligatorio vacío o compuesto solo por espacios.
- **FR-026**: Un `incident_id` o `title` vacío o solo espacios en registro completo MUST producir rechazo; `raw_text` vacío o solo espacios MUST producir rechazo. `incident_id` puede omitirse cuando el canal documentado permite generarlo automáticamente.
- **FR-027**: En API, una entrada vacía/espacios MUST producir `422 Unprocessable Entity`.
- **FR-028**: En CLI, una entrada vacía/espacios MUST terminar con código de salida `1`.
- **FR-029**: En MCP, una entrada vacía/espacios MUST producir un error controlado de validación, sin invocar al agente ni convertirlo en `INTERNAL_ERROR`, clasificación o fallback.
- **FR-030**: Los errores de validación MUST NOT repetir `raw_text` ni otros contenidos sensibles recibidos.
- **FR-031**: El triaje directo MUST estar disponible en `POST /api/v1/incidents/triage`.
- **FR-032**: El triaje directo MUST conservar compatibilidad con `POST /triage` de Semana 2.
- **FR-033**: El CLI MUST conservar el comando `triage`.
- **FR-034**: MCP MUST conservar las herramientas `triage_incident` y `create_incident`.
- **FR-035**: `POST /api/v1/incidents/triage`, `POST /triage`, CLI `triage`, MCP `triage_incident` y MCP `create_incident` MUST producir los mismos campos de triaje para la misma entrada y el mismo historial, sin duplicar reglas por canal.
- **FR-036**: MCP `create_incident` MUST conservar sus campos actuales de registro y duplicado y añadir `strategy` y `similar_incident_ids` sin romper consumidores existentes.
- **FR-037**: La adición de `strategy` y `similar_incident_ids` MUST ser compatible hacia atrás con Semana 2, Práctica Guiada Semana 3 y las **45 pruebas existentes**: no se elimina, renombra, reordena ni cambia ningún campo, error, comando, ruta, estado, duplicado, SLA ni persistencia previa; los valores por defecto permiten consumidores antiguos; `strategy="heuristic"` representa reglas baseline sin activación de respaldo tras IA; no hay alias `triage_strategy`.
- **FR-038**: Los consumidores existentes que ignoren los campos nuevos MUST poder seguir leyendo `incident_id`, `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale` y, cuando corresponda, `consistency_ratio`, `is_duplicate` y `duplicate_of`.
- **FR-039**: Las pruebas de aceptación MUST ejecutarse 100% offline con dobles de prueba para proveedor de IA, agente, historial semántico, persistencia y cualquier colaborador externo; no requieren red, credenciales reales, cuota, servicios reales ni `GEMINI_API_KEY`.
- **FR-040**: Cada escenario BDD obligatorio MUST tener trazabilidad clara y verificación automatizada equivalente sin pérdida de contrato; este documento no crea por sí mismo pruebas ni código.
- **FR-041**: El campo de salida en `TriageResult`, `POST /api/v1/incidents/triage`, `POST /triage`, CLI `triage`, `create_incident`, MCP `triage_incident` y MCP `create_incident` MUST llamarse `strategy`, no `triage_strategy`; no se expone alias con el nombre rechazado.
- **FR-042**: `TriageResult` MUST conservar sus campos actuales; `consistency_ratio=1.0`, `strategy="heuristic"` y `similar_incident_ids=()` son los únicos valores por defecto añadidos; `similar_incident_ids` serializa como `[]`, no se convierte en `None`, no cambia `RecommendedTeam` y no se persiste como nuevo estado de `Incident`.
- **FR-043**: Una falla de `IncidentSemanticSearchPort` MUST degradar a clasificación sin referencias; no puede producir una petición sin respuesta, una excepción no controlada, una referencia inventada ni un `similar_incident_ids` no válido.
- **FR-044**: Las respuestas no relacionadas con triaje, incluida `Incident`, SLA, resumen de incidentes activos y duplicados no expuestos en un `TriageResult`, MUST permanecer sin `triage_strategy`, `strategy` ni `similar_incident_ids` añadidos por este hito.
- **FR-045**: La implementación MUST ejecutar las **45 pruebas existentes** sin regresiones sobre contrato antiguo; una prueba con igualdad exacta de conjunto de claves solo admite añadir `strategy` y `similar_incident_ids` cuando corresponde a una respuesta de triaje; no se reescriben assertions antiguas para ocultar cambios de comportamiento.

### Key Entities

- **Triage result**: resultado de triaje con severidad, componente, equipo responsable, clave de correlación, justificación, estrategia usada e incidentes pasados reales usados como referencia; mantiene campos previos.
- **TriageResult**: entidad de dominio `TriageResult`, enriquecida con `strategy` y `similar_incident_ids`.
- **Similar incident**: incidente histórico parecido; solo se expone su identificador real como referencia, como máximo 3, sin convertirlo en playbook.
- **Incident**: incidente registrado o nuevo reporte; en triaje directo no se persiste; en registro completo puede persistirse.
- **TriageClassifierPort**: contrato de aplicación para obtener un `TriageResult`, permitiendo implementación por reglas o por agente con fallback.
- **IncidentSemanticSearchPort**: contrato de aplicación para recuperar incidentes similares; se reutiliza para `retrieve_similar_incidents`, no se crea otro almacén ni playbook.
- **RuleBasedTriageClassifier**: respaldo determinista sobre `classify_incident_report`.
- **LangGraphTriageAgent**: implementación con IA en adaptador saliente que usa historial similar como contexto y devuelve un resultado válido o cede a `RuleBasedTriageClassifier`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: El 100% de los 5 escenarios BDD obligatorios son verificables y pasan en una suite automatizada 100% offline.
- **SC-002**: El 100% de los reportes parafraseados del escenario obligatorio son clasificados con la severidad, componente y equipo esperados sin requerir `502` ni `urgente`.
- **SC-003**: El 100% de las salidas incluyen `strategy` y `similar_incident_ids`; `similar_incident_ids` nunca contiene más de 3 IDs ni IDs inventados.
- **SC-004**: El 100% de los casos sin `GEMINI_API_KEY`, con fallo de proveedor, timeout, salida inválida, historial vacío o historial no disponible termina en respuesta válida; si aplica fallback, `strategy="heuristic_fallback"`.
- **SC-005**: El 100% de las entradas obligatorias vacías o solo espacios se rechaza antes de invocar IA: API 422, CLI salida 1, MCP error controlado.
- **SC-006**: La misma entrada y el mismo historial producen resultados equivalentes en los canales de triaje directo y registro completo, sin diferencias de contrato entre API, CLI y MCP.
- **SC-007**: El 100% de los consumidores previos conserva los campos anteriores y puede ignorar los campos nuevos sin pérdida de compatibilidad.
- **SC-008**: `45/45` pruebas existentes no presentan regresión; el único ajuste posible en pruebas con igualdad exacta de claves es admitir aditivamente `strategy` y `similar_incident_ids` en respuestas de triaje.

## Assumptions

- Hito 006 se apoya en ADR-006, en la arquitectura hexagonal vigente y en `TriageClassifierPort`; no se crean criterios tácticos ni inventario de tareas aquí.
- `TriageResult` existente permanece el contrato base; se añaden `strategy` y `similar_incident_ids` de forma aditiva y compatible; `consistency_ratio=1.0`, `strategy="heuristic"` y `similar_incident_ids=()` son los únicos defaults nuevos, no `triage_strategy`.
- `RecommendedTeam` es el nombre actual en código del conjunto válido denominado `TeamName` en este requisito; no se amplía el conjunto de equipos.
- `IncidentSemanticSearchPort` y su operación de búsqueda existente son la fuente de historial parecido; `retrieve_similar_incidents` es la operación de recuperación contextual con `only_open=false`, `limit=3`, `min_similarity=0.45`.
- `only_open=false` permite incluir incidentes cerrados como referencia histórica; no implica convertirlos en duplicados abiertos ni en playbooks.
- `strategy="heuristic"` es el valor por defecto cuando no se usa IA ni se activa fallback; `strategy="heuristic_fallback"` se reserva para respaldo automático tras no disponibilidad, error, timeout o salida inválida de IA.
- `similar_incident_ids` es `tuple[str, ...]` en `TriageResult`, `list[str]` en JSON, `()`/`[]` por defecto y no se persiste como nuevo estado de incidente salvo que otra especificación lo pida.
- En triaje directo no se persiste el incidente; en `create_incident`, el registro completo puede persistirse conservando campos previos.
- `create_incident` permite omitir `incident_id` para que se genere cuando el canal lo documenta; un `incident_id` proporcionado pero vacío o solo espacios se rechaza.
- `POST /api/v1/incidents/triage` es el canal canónico solicitado para paridad; `POST /triage` permanece como compatibilidad con Semana 2.
- Los nombres técnicos de contrato (`TriageResult`, `SeverityLevel`, `TeamName`, `RecommendedTeam`, `TriageClassifierPort`, `RuleBasedTriageClassifier`, `LangGraphTriageAgent`, `IncidentSemanticSearchPort`, `retrieve_similar_incidents`, `classify_incident_report`, `GEMINI_API_KEY`, rutas y herramientas) son requisitos explícitos, no detalles adicionales de implementación.
- No quedan preguntas de clarificación; las ambigüedades se resuelven con los valores por defecto anteriores y no se requiere intervención adicional para validar esta especificación.
