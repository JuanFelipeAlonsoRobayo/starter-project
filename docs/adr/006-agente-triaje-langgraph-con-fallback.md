# ADR-006: Triaje agéntico con LangGraph y respaldo determinista
- **Estado**: Propuesto
- **Fecha**: 2026-11-28
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: ADR-003 (parcialmente: reemplaza la restricción de **motor de triaje exclusivamente determinista por reglas**, conservando el dominio puro y la arquitectura hexagonal); reemplaza parcialmente también `docs/constitution.md` §1 (sólo el motor de triaje; la determinación del SLA permanece intacta)
---
## 1. Contexto y Problema

La decisión estructural es situar la clasificación de triaje detrás de un puerto intercambiable, sin acoplar el núcleo a un proveedor de LLM, mientras se conserva una salida determinista siempre disponible en los canales REST, CLI y MCP.

El motor actual de `src/domain/triage_rules.py`, `classify_incident_report`, produce `severity`, `component`, `recommended_team` y `duplicate_group_key` con reglas literales y deterministas. Esa baseline tiene valor por su pureza, reproducibilidad y operación sin infraestructura externa, pero su cobertura depende de coincidencias de texto. No captura toda la semántica de reportes parafraseados ni del contexto histórico: un incidente como INC-3102 puede requerir inferir equivalencia aunque no repita las palabras clave esperadas; palabras aisladas pueden no reflejar impacto real —por ejemplo, una mención incidental de `"hoy"` no debe sustituir el análisis de severidad—; y una brecha de seguridad como IDOR puede quedar fuera de las condiciones literales, produciendo falsos negativos críticos cuando el relato no contiene exactamente `company_id`, `otra organización` + `facturas` u otras formulaciones reconocidas.

Se busca mejorar clasificación semántica usando incidentes similares como referencia, pero sin sacrificar disponibilidad: el servicio debe seguir clasificando cuando no hay conexión, no hay cuota LLM, el proveedor falla, la recuperación semántica no está disponible o la salida agéntica no es válida. El respaldo determinista debe aplicarse automáticamente bajo la misma abstracción, no implementarse por separado en cada adaptador entrante. Una salida no estructurada o un incidente histórico por sí solo no puede sustituir la validación del resultado del dominio.

Esta decisión no cambia las reglas de SLA de ADR-002, no introduce dependencias hacia dentro del dominio y no sustituye el puerto de detección de duplicados; reemplaza parcialmente la exclusividad del triaje por reglas literales en `docs/constitution.md` y ADR-003, no la arquitectura hexagonal.
---
## 2. Opciones Consideradas
1. **Opción A — Reemplazar `triage_rules.py` dentro de `src/domain/` acoplando `langchain-google-genai` directamente al dominio**:
- *Ventajas*: menos indirección inicial; la lógica agéntica podría acceder directamente a las reglas y tipos del dominio; permite aprovechar herramientas y estructuras nativas del proveedor sin una capa adicional; una única implementación podría servir a todos los canales.
- *Desventajas*: introduce IO, credenciales, latencia, cuota y vendor lock-in en el núcleo puro; contradice la inversión de dependencias de ADR-003; dificulta pruebas offline y recuperación ante caídas del proveedor; no deja una baseline local nítida salvo añadir otra capa de todos modos; hace difícil sustituir LangGraph o `langchain-google-genai` sin reescribir triaje.
2. **Opción B — Introducir `TriageClassifierPort`, conservar triaje por reglas como respaldo y añadir `LangGraphTriageAgent` saliente reutilizando búsqueda semántica**:
- *Ventajas*: `src/application/` define `TriageClassifierPort` en `src/application/ports.py`; `RuleBasedTriageClassifier` conserva `src/domain/triage_rules.py` como motor determinista baseline y respaldo sin red ni LLM; `LangGraphTriageAgent`, implementado en `src/adapters/outbound/`, puede usar incidentes similares vía `IncidentSemanticSearchPort` sin duplicar su almacén; proveedor, grafo, credenciales y framework quedan fuera de `src/domain/`; REST, CLI y MCP comparten el mismo caso de uso y el mismo respaldo automático; el clasificador es sustituible y verificable.
- *Desventajas*: añade un puerto, adaptadores y un grafo que mantener; dos motores pueden producir resultados distintos y exige definir validación, observabilidad, límites de latencia y criterios de preferencia; el agente agrega costo y dependencia operativa del proveedor LLM; la calidad también depende de la cobertura y calidad del historial recuperado por `IncidentSemanticSearchPort`; el respaldo garantiza disponibilidad, no la superioridad semántica.
---
## 3. Decisión Arquitectónica

Se adopta la **Opción B**. Se introduce `TriageClassifierPort` en `src/application/ports.py`, consumido por la aplicación sin exponer detalles de LangGraph, `langchain-google-genai`, proveedores LLM ni persistencia. `RuleBasedTriageClassifier` implementa ese puerto de forma determinista sobre `src/domain/triage_rules.py`, conservando el motor actual como baseline. `LangGraphTriageAgent`, en `src/adapters/outbound/`, implementa el mismo puerto como agente estructurado que recupera incidentes históricos similares reutilizando `IncidentSemanticSearchPort` y los usa como referencia para `severity`, `component`, `recommended_team` y `duplicate_group_key`, sin que `src/domain/` conozca el agente ni el proveedor.

La selección y composición ocurren en la aplicación o en el límite externo; `src/domain/` sólo contiene modelo y políticas puras. `RuleBasedTriageClassifier` permanece como respaldo automático si el agente no está disponible, no puede consultar incidentes similares, no hay conexión, no hay cuota LLM, hay error/timeout del proveedor o la salida no puede validarse. Todos los adaptadores entrantes —REST, CLI y MCP— llegan al mismo `IncidentService` y al mismo `TriageClassifierPort`, por lo que el respaldo no se duplica por canal. Esta decisión parcialmente reemplaza la restricción de **motor de triaje exclusivamente determinista por reglas** de `docs/constitution.md` §1 y de ADR-003: el triaje deja de ser exclusivamente reglas literales, pero el motor determinista queda como baseline y fallback; no se reemplaza la pureza del dominio, la arquitectura hexagonal ni la determinación del SLA.

```mermaid
flowchart LR
    subgraph IN["Adaptadores entrantes"]
        REST["REST"]
        CLI["CLI"]
        MCP["MCP"]
    end

    subgraph APP["Aplicación"]
        SERVICE["IncidentService"]
        TRIAGE_PORT["TriageClassifierPort"]
        SEMANTIC_PORT["IncidentSemanticSearchPort"]
    end

    subgraph DOMAIN["Dominio puro"]
        RULES["src/domain/triage_rules.py"]
        MODEL["Modelo de triaje"]
    end

    subgraph OUT["Adaptadores salientes"]
        AGENT["LangGraphTriageAgent"]
        RULE_CLASSIFIER["RuleBasedTriageClassifier"]
        SEMANTIC_STORE["Adaptador semántico"]
    end

    REST --> SERVICE
    CLI --> SERVICE
    MCP --> SERVICE
    SERVICE --> TRIAGE_PORT
    SERVICE --> MODEL
    TRIAGE_PORT -.->|implementa| AGENT
    TRIAGE_PORT -.->|implementa| RULE_CLASSIFIER
    AGENT --> SEMANTIC_PORT
    AGENT --> RULE_CLASSIFIER
    RULE_CLASSIFIER --> RULES
    RULES --> MODEL
    SEMANTIC_PORT -.->|implementa| SEMANTIC_STORE
```

Las flechas muestran sólo dirección de dependencia y fronteras estructurales: adaptadores entrantes hacia aplicación; aplicación hacia dominio; adaptadores salientes hacia puertos de aplicación; respaldo sobre reglas puras; recuperación semántica inyectada; dominio sin dependencias hacia afuera.
---
## 4. Consecuencias y Trade-offs
- **Positivas**: mayor capacidad de interpretar lenguaje natural, parafraseo y contexto histórico; reutilización de `IncidentSemanticSearchPort`; disponibilidad offline y sin cuota LLM mediante `RuleBasedTriageClassifier`; comportamiento reproducible del respaldo; núcleo puro; proveedor LLM y grafo sustituibles; una sola política de triaje para REST, CLI y MCP; preservación de la arquitectura hexagonal y del SLA determinista.
- **Negativas / Trade-offs**: mayor complejidad operativa y de mantenimiento; necesidad de evaluar salidas del agente y consistencia entre agente y baseline; latencia, costo y dependencia de disponibilidad del proveedor LLM; riesgo de degradación por historial semántico incompleto o pobre; resultados no necesariamente idénticos entre modo agéntico y modo fallback; observabilidad adicional para auditar qué motor produjo cada clasificación; respaldo automático garantiza salida disponible, no que la clasificación agéntica sea siempre correcta.
