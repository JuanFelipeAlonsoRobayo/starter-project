# ADR-008: Estrategia de seguridad y guardrails en adaptadores

- **Estado**: Aceptado
- **Fecha**: 2026-12-12
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: *(No aplica)*
---
## 1. Contexto y Problema

La decisión estructural es **dónde viven los controles de seguridad y los guardrails** de IncidentOps, no qué patrones, firmas, umbrales o escenarios concretos se implementan. El sistema ya expone tres adaptadores primarios —HTTP, CLI y MCP—, dos agentes LangGraph —triaje y detección de duplicados—, un store semántico que reinyecta contenido persistido en el contexto del modelo, un proveedor LLM externo, una composición que concentra secretos y un runtime en contenedores. Cada una de esas piezas amplía la superficie de confianza y ninguna puede tratarse como una extensión del dominio puro.

Los vectores que motivan la decisión son cuatro:

- **V1 — Guardrails de agentes**: el reporte del usuario y el historial recuperado son contenido no confiable. La inyección directa puede intentar imponer severidad, duplicados o revelar instrucciones; la inyección indirecta puede llegar a través de títulos y fragmentos de incidentes ya persistidos. La salida del modelo también es no confiable: puede proponer campos fuera de contrato, valores no permitidos o identificadores que nunca fueron recuperados.
- **V2 — Mínimo privilegio MCP**: las herramientas MCP son una frontera de acción. Un cliente local no debe obtener capacidades de escritura, persistencia o diagnóstico que no necesite, y toda entrada debe validarse y traducirse a errores sin eco del contenido original.
- **V3 — Seguridad HTTP y contenedor**: los esquemas deben rechazar campos extra y tamaños abusivos, los errores no deben filtrar secretos ni detalles internos y el proceso debe ejecutarse con el menor privilegio posible.
- **V4 — Compuertas estáticas de calidad**: las reglas de dependencia y las prohibiciones de importación deben poder verificarse antes de ejecutar el sistema, de modo que una regresión de seguridad o de arquitectura no llegue al runtime.

Restricciones vigentes: ADR-003 exige que las dependencias apunten hacia el dominio y que `src/domain/` permanezca puro; ADR-006 sitúa a los agentes y al respaldo determinista en adaptadores secundarios y en la aplicación, nunca en el núcleo; ADR-007 ya gobierna la plataforma de evaluación y observabilidad con MLflow; el sistema debe poder operar y probarse de forma local y offline; no se debe introducir un servicio obligatorio adicional para cada llamada al modelo; y ningún proveedor puede ampliar su autoridad sobre campos, decisiones o efectos secundarios del sistema.

Esta decisión no define el catálogo de patrones de inyección, los límites exactos de entrada, los escenarios BDD ni la configuración operativa del pipeline de CI/CD. Tampoco decide sobre MLflow: su despliegue, sus trazas y sus políticas quedan fuera de este ADR y siguen sujetos a ADR-007.
---
## 2. Opciones Consideradas

1. **Opción A — Guardrails deterministas en adaptadores secundarios y controles de frontera en adaptadores primarios, con el dominio intacto**:
- *Ventajas*: respeta la dirección de dependencias de ADR-003 y la separación agente/respaldo de ADR-006; cada capa posee la seguridad que entiende —admisión y mínimo privilegio en los adaptadores primarios, tratamiento del prompt, del contexto recuperado y de la salida del modelo en los secundarios—; los guardrails se ejecutan offline, sin otra red ni otro proveedor, y son verificables con pruebas deterministas; no añade latencia de un salto adicional ni coste de cuota; permite endurecer los patrones y las allowlists sin tocar `src/domain/`; el respaldo determinista sigue disponible cuando una entrada o una salida se rechaza.
- *Desventajas*: la detección basada en reglas y delimitadores puede producir falsos positivos y falsos negativos; exige mantener patrones, etiquetas y pruebas adversariales; la responsabilidad se reparte entre capas y requiere disciplina para no duplicar controles ni dejar huecos; no ofrece moderación semántica de contenido novedoso; una compuerta estática sólo detecta las regresiones que se hayan modelado como regla.

2. **Opción B — Proxy o modelo guardia externo delante de cada llamada LLM**:
- *Ventajas*: un modelo especializado en moderación puede reconocer formulaciones parafraseadas o ataques novedosos que una regla literal no cubre; centraliza la política de contenido en un único punto; permite etiquetar el riesgo con categorías semánticas y auditar las decisiones del guardia; es independiente del proveedor generativo principal y podría reutilizarse entre agentes.
- *Desventajas*: añade un salto de red y un servicio con latencia, disponibilidad, cuota y coste a cada clasificación; el contenido no confiable debe salir hacia otro modelo, con implicaciones de privacidad y de superficie de datos; el guardia también es un modelo y puede ser engañado o quedar desalineado; no valida por sí mismo el contrato de salida, la procedencia de los identificadores, los permisos MCP ni las decisiones persistentes; obliga a definir si falla abierto o cerrado, y cualquiera de las dos opciones degrada disponibilidad o experiencia; exige operar y versionar otro componente fuera del núcleo.

3. **Opción C — Acoplar validaciones de prompts y saneamiento directamente dentro de `src/domain/`**:
- *Ventajas*: garantiza que ninguna ruta pueda saltarse la validación si toda entrada atraviesa el dominio; concentra las reglas en un único lugar con pruebas unitarias puras; reduce la tentación de duplicar controles en cada adaptador; permite reutilizar los tipos del dominio para expresar el resultado saneado.
- *Desventajas*: introduce en el núcleo conceptos de prompt, transporte, contenido recuperado y salida de proveedor que no son reglas de negocio; contradice ADR-003 y la constitución; obliga al dominio a evolucionar al ritmo de las amenazas y de los proveedores; mezcla políticas de seguridad con clasificación y SLA, dificultando su sustitución y su auditoría; el dominio dejaría de ser un modelo puro y verificable sin conocer la frontera; cualquier cambio de patrón o de formato obligaría a modificar la capa que debería permanecer estable.
---
## 3. Decisión Arquitectónica

Se adopta la **Opción A**. El factor decisivo es que la seguridad debe reforzar la frontera sin disolverla: los adaptadores primarios son los únicos que conocen el canal y pueden aplicar admisión y mínimo privilegio; los secundarios son los únicos que conocen el prompt, el historial recuperado, el proveedor y la salida del modelo; la aplicación conserva la orquestación, la validación previa y el respaldo; y `src/domain/` permanece ajeno a todos ellos. La Opción B se descarta como base porque convierte cada llamada en una dependencia operativa adicional y no resuelve por sí sola el contrato de salida, la procedencia de identificadores ni los permisos de las herramientas. La Opción C se descarta porque rompe la pureza del dominio y convierte una política de frontera en una regla de negocio.

La estrategia queda asignada así:

- **Adaptadores primarios (HTTP, CLI y MCP)**: aplican controles de admisión y mínimo privilegio. Los esquemas rechazan campos extra y entradas fuera de rango; los errores se traducen sin eco de `raw_text`, secretos ni detalles internos; MCP opera con denegación por defecto y un modo de sólo lectura explícito, sin habilitar escritura ni diagnóstico que el caso de uso no requiera; HTTP y el contenedor aplican configuración explícita, límites de entrada y mínimo privilegio del proceso. Ningún adaptador primario reimplementa reglas de negocio, SLA o clasificación.
- **Aplicación**: valida antes de invocar al agente, conserva la orquestación del respaldo determinista y protege los campos de control del sistema. No implementa detección de prompts, saneamiento ni acceso a proveedores; tampoco importa la implementación concreta de los guardrails.
- **Adaptadores secundarios**: `src/adapters/outbound/agent_guardrails.py` concentra los guardrails deterministas y offline de los agentes: detecta y neutraliza directivas de inyección directa, delimita y sanea el contenido no confiable, envuelve y marca los candidatos recuperados del store semántico, verifica que los identificadores propuestos existan entre los recuperados y aplica el contrato estricto a la salida del modelo. Es un detalle interno de los adaptadores secundarios, no un puerto nuevo de la aplicación. Los secretos, el proveedor y la configuración de red permanecen exclusivamente en esta capa.
- **Dominio**: conserva únicamente el modelo, las reglas de triaje y la política de SLA. No contiene patrones de prompt, etiquetas de saneamiento, expresiones regulares de seguridad, acceso a red ni conocimiento del proveedor. La pureza del dominio es una condición de la decisión, no una consecuencia accidental.
- **Compuertas estáticas**: las fronteras anteriores se expresan como restricciones verificables —reglas de importación por capa, prohibición de dependencias prohibidas y pruebas de contrato o adversariales— que puedan ejecutarse antes del runtime. El proveedor, los umbrales y la secuencia operativa del pipeline pertenecen a la configuración de CI/CD y a la especificación del hito, no a esta decisión.

Ante una detección, una ambigüedad o una salida inválida, el adaptador secundario neutraliza el contenido, descarta los identificadores no recuperados y permite que el respaldo determinista produzca una clasificación segura; el modelo no puede ampliar su autoridad, fijar campos de control del sistema ni provocar efectos secundarios persistentes. La estrategia es de defensa en profundidad, pero con una responsabilidad claramente asignada por capa.

```mermaid
flowchart TB
    subgraph UNTRUSTED["Frontera no confiable"]
        U["Usuario / cliente"]
        H["Historial persistido recuperado como contexto"]
        P["Proveedor LLM"]
    end

    subgraph IN["Adaptadores primarios: admisión y mínimo privilegio"]
        HTTP["HTTP / REST"]
        CLI["CLI"]
        MCP["MCP"]
    end

    subgraph APP["Aplicación: casos de uso y puertos"]
        SVC["IncidentService"]
        PORTS["Puertos"]
    end

    subgraph DOM["Dominio 100 % puro"]
        CORE["Modelo, triaje y política SLA"]
    end

    subgraph OUT["Adaptadores secundarios: guardrails y mediación"]
        GRD["agent_guardrails.py"]
        AG["Agentes LangGraph"]
        SEM["Store semántico"]
        FAC["Composición y secretos"]
    end

    subgraph GATES["Compuertas estáticas: verificación de fronteras"]
        ST["Reglas de importación y pruebas de contrato"]
    end

    U --> HTTP
    U --> CLI
    U --> MCP
    HTTP --> SVC
    CLI --> SVC
    MCP --> SVC
    SVC --> PORTS
    SVC --> CORE
    PORTS -.->|implementan| AG
    PORTS -.->|implementan| SEM
    H --> SEM
    SEM --> AG
    AG --> GRD
    GRD -->|media entrada y salida| P
    ST -.->|verifica| IN
    ST -.->|verifica| APP
    ST -.->|verifica| DOM
    ST -.->|verifica| OUT
```

Las flechas continuas indican dirección de dependencia o flujo de datos entre fronteras; las punteadas indican implementación de un puerto o verificación estática. El dominio no tiene flechas salientes: no conoce canales, agentes, proveedores, guardrails ni compuertas. La frontera no confiable incluye tanto la entrada del usuario como el historial recuperado y la respuesta del proveedor.
---
## 4. Consecuencias y Trade-offs
- **Positivas**: la pureza de `src/domain/` queda protegida y verificable; los guardrails son deterministas, offline y comprobables con pruebas adversariales; no se añade un salto de red, una cuota ni un proveedor obligatorio a cada clasificación; cada capa posee el control que puede entender y mantener; los tres canales comparten la misma estrategia sin duplicar la clasificación; MCP y HTTP aplican mínimo privilegio y denegación por defecto; los secretos y la configuración permanecen en los adaptadores secundarios; las reglas de frontera pueden bloquear regresiones antes del runtime.
- **Negativas / Trade-offs**: los patrones y delimitadores propios pueden generar falsos positivos, falsos negativos y deuda de mantenimiento; la defensa distribuida exige disciplina para no duplicar controles ni dejar huecos entre capas; no hay moderación semántica de ataques novedosos, por lo que el riesgo residual de inyección indirecta no desaparece; el respaldo determinista puede reducir la calidad semántica cuando se rechaza una entrada; las compuertas estáticas sólo detectan las regresiones que se hayan modelado; esta decisión no sustituye TLS, autenticación, gestión de secretos, endurecimiento del sistema operativo ni auditoría de dependencias, que siguen siendo controles operativos complementarios; si en el futuro se requiere moderación semántica, deberá evaluarse como complemento en el adaptador secundario mediante un ADR nuevo, sin mover la frontera ni contaminar el dominio.
