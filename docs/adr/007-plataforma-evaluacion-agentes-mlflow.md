# ADR-007: Plataforma autohospedada de evaluación de agentes con MLflow
- **Estado**: Aceptado
- **Fecha**: 2026-12-06
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: *(No aplica)*
---
## 1. Contexto y Problema

La decisión estructural es dónde y cómo se ejecuta la evaluación sistemática de los clasificadores de triaje, sin convertir una herramienta de medición en una dependencia del producto.

El sistema ya dispone de dos familias de clasificadores: la baseline determinista heredada y el agente LangGraph, y de un respaldo automático que garantiza disponibilidad pero no superioridad semántica (ADR-006). Sin una plataforma común, cada comparación entre ambos motores queda como un ejercicio ad hoc, con métricas, datasets y artefactos dispersos que no permiten afirmar si el agente mejora o degrada la clasificación. La evaluación requiere exactitud sobre campos estructurados y una valoración de la calidad de la justificación que no se reduce a coincidencia literal.

Restricciones vigentes: la evaluación debe ejecutarse de forma local y reproducible, coherente con el runtime de `docker-compose.yml` (ADR-004); no puede acoplar `src/domain/` ni `src/application/` a librerías de evaluación, proveedores LLM ni frameworks de observabilidad; no puede alterar ni compartir la base operativa `db`; y no puede depender de licencias pagas ni de cuentas externas. La arquitectura hexagonal (ADR-003) exige que cualquier consumidor de resultados viva en el borde del sistema y que el núcleo permanezca puro y verificable sin infraestructura.

Esta decisión no define qué métricas ni qué escenarios concretos se consideran aceptables —eso pertenece a la especificación del hito— ni convierte la plataforma de evaluación en parte del camino de ejecución del triaje.
---
## 2. Opciones Consideradas

1. **Opción A — MLflow 3 autohospedado (`ghcr.io/mlflow/mlflow:v3.18.0`, perfil `eval`)**:
- *Ventajas*: un único contenedor liviano con backend SQLite, declarado bajo `profiles: ["eval"]` junto a `db-eval`, por lo que no participa del arranque operativo; licencia Apache 2.0 sin cuentas ni coste; `mlflow.genai.evaluate()`, `@scorer` y `make_judge` cubren métricas exactas y LLM-as-a-Judge sobre `gemini:/` reutilizando el proveedor ya integrado; UI y artefactos locales auditables; el aislamiento se expresa con la misma orquestación existente.
- *Desventajas*: añade un contenedor y un volumen de evaluación que mantener; el backend SQLite es suficiente para un equipo pequeño pero no para concurrencia intensa; las APIs de `mlflow.genai` son recientes y pueden evolucionar entre versiones; exige fijar la imagen para preservar reproducibilidad.

2. **Opción B — LangSmith con `openevals`/`agentevals`**:
- *Ventajas*: estándar del ecosistema LangChain, con integración directa con el agente LangGraph ya presente; `openevals` y `agentevals` ofrecen evaluadores listos para trayectorias y salidas estructuradas; buena ergonomía para iterar sobre prompts y grafos.
- *Desventajas*: el plan gratuito opera sólo en la nube, lo que contradice la exigencia de evaluación local; el autohospedaje está restringido a la edición Enterprise de pago sobre Kubernetes, añadiendo licencia e infraestructura desproporcionadas; depender del servicio externo introduce cuentas, red y retención de datos fuera del entorno.

3. **Opción C — Arize Phoenix**:
- *Ventajas*: un único contenedor basado en OpenTelemetry, con trazabilidad nativa de aplicaciones LLM; buena visualización de spans y evaluación sobre trazas; despliegue local sencillo y compatible con el runtime de contenedores.
- *Desventajas*: licencia Elastic License 2.0, con restricciones de uso que no son equivalentes a una licencia permisiva; el ecosistema está dividido en varios paquetes Python, lo que multiplica versiones y superficie de mantenimiento; su foco en observabilidad de trazas obliga a adaptar la evaluación de clasificación estructurada a un modelo pensado para telemetría.

4. **Opción D — Langfuse autohospedado**:
- *Ventajas*: núcleo con licencia MIT y autohospedaje real; interfaz madura para trazas, prompts y evaluaciones; comunidad activa y buena documentación.
- *Desventajas*: el despliegue completo requiere entre seis y siete contenedores, incluidos ClickHouse, Redis y MinIO, con alto consumo de RAM; la complejidad operativa y el coste de recursos son desproporcionados para una suite de evaluación de un solo equipo; convierte la medición en una plataforma de observabilidad que hay que operar y actualizar.

---
## 3. Decisión Arquitectónica

Se adopta la **Opción A**. El factor decisivo es que la evaluación debe ser local, reproducible y desechable sin dejar de ser auditable: MLflow 3 autohospedado ofrece métricas exactas, scorers personalizados y LLM-as-a-Judge en un único contenedor con licencia permisiva, reutilizando el proveedor Gemini ya empleado por el agente y sin introducir cuentas externas. LangSmith queda descartado porque su autohospedaje es de pago, Phoenix por su licencia y su ecosistema fragmentado, y Langfuse por el coste operativo de su pila completa.

La frontera estructural es la siguiente: la suite de evaluación vive en `evals/`, fuera de las capas hexagonales, y consume el sistema a través de sus adaptadores y contratos públicos, nunca importando lógica de `src/domain/` o `src/application/` para sustituirla. Los contenedores de evaluación se declaran bajo `profiles: ["eval"]`, de modo que `db-eval` y `mlflow` sólo existen cuando se solicita explícitamente la suite y jamás comparten la base operativa `db` ni su volumen. La plataforma de evaluación es un consumidor externo del producto, no una dependencia del producto.

```mermaid
flowchart LR
    subgraph EVAL["Plano de evaluación — profiles: eval"]
        SUITE["evals/ suite y scorers"]
        MLFLOW["mlflow (SQLite + artefactos)"]
        DBEVAL["db-eval (PostgreSQL de evaluación)"]
    end

    subgraph HEX["Plano hexagonal — src/"]
        IN["adapters/inbound"]
        APP["application: casos de uso y puertos"]
        DOM["domain: modelo, triaje y SLA"]
        OUT["adapters/outbound"]
    end

    subgraph OPS["Plano operativo — perfiles por defecto"]
        API["api"]
        DB["db (base operativa)"]
    end

    SUITE -->|consume clasificadores y contratos públicos| OUT
    SUITE -->|registra runs y artefactos| MLFLOW
    DBEVAL -.->|aislada de| DB
    IN --> APP
    APP --> DOM
    OUT -.->|implementa puertos| APP
    API --> APP
    API --> DB
```

Las flechas continuas indican dirección de dependencia o consumo explícito; la línea punteada entre `db-eval` y `db` indica separación de almacenamiento, no comunicación. La suite no atraviesa las capas hacia el dominio ni la aplicación conoce a MLflow, a los scorers o a `evals/`.
---
## 4. Consecuencias y Trade-offs
- **Positivas**: comparación reproducible y auditable entre baseline determinista y agente LangGraph con métricas exactas y juicio de calidad en una sola plataforma; aislamiento real respecto del runtime operativo gracias a los perfiles de Compose; núcleo y aplicación libres de dependencias de evaluación; licencia permisiva sin cuentas ni costes; reutilización del proveedor Gemini para LLM-as-a-Judge; resultados y artefactos conservados localmente.
- **Negativas / Trade-offs**: se asume un contenedor y un volumen adicionales bajo demanda, con la disciplina de fijar la imagen; SQLite limita la concurrencia y el historial a largo plazo; las APIs de `mlflow.genai` son jóvenes y pueden requerir ajustes al actualizar; el juez LLM introduce variabilidad y coste de cuota, por lo que sus veredictos no sustituyen las métricas exactas; la evaluación sigue siendo un artefacto de gobernanza que hay que mantener actualizado junto con los datasets.
