# Roadmap — IncidentOps (Borrador)

Hitos de evolución del producto y su operación, ordenados por valor entregado.

| Hito | Objetivo | Resultado observable |
| --- | --- | --- |
| **H001 — Triaje multi-interfaz** | Clasificar y enrutar reportes de forma determinista, sin persistencia. | Clasificación inmediata disponible desde web y terminal. |
| **H002 — Resumen de incidentes activos** | Consultar el estado operativo actual de los incidentes. | Incidentes activos, incumplimientos de SLA y filtrado por componente visibles desde web y terminal. |
| **H003 — Ciclo de vida, duplicados y SLA** | Registrar incidentes entrantes de forma persistente y auditar su cumplimiento. | Historial consultable, alerta de equivalentes abiertos y SLA auditable en cualquier instante de referencia. |
| **H004 — Persistencia dedicada y runtime en contenedores** | Hacer reproducible la ejecución del servicio y su entorno de datos. | Arranque en contenedores con base de datos relacional dedicada y verificación real de conectividad operativa. |
| **Hito 006 — Triaje Agéntico con Respaldo Determinista** | Sustituir las reglas literales de severidad, componente, equipo y clave de correlación por un agente inteligente que usa incidentes similares como referencia, preservando el motor determinista como respaldo automático. | Triaje agéntico con historial similar y fallback determinista automático disponible en REST, CLI y MCP. |
| **Hito 007 — Evaluación Sistemática de Agentes (Graders & Evals)** | Disponer de una suite reproducible que compare cuantitativamente los clasificadores deterministas heredados frente a los agentes LangGraph en métricas exactas y calidad de justificación (LLM-as-a-Judge). | Evaluación autohospedada en contenedores con resultados comparables y auditables entre baseline determinista y agente. |
| **Hito 008 — Endurecimiento de Seguridad en Adaptadores y Quality Gates** | Defender los vectores V1–V4 (guardrails de agentes, mínimo privilegio MCP, seguridad HTTP/contenedor y compuertas estáticas CI) desde los adaptadores, sin contaminar el núcleo. | Agentes y fronteras con guardrails deterministas y denegación por defecto, `src/domain/` 100 % puro y compuertas estáticas que bloquean regresiones de seguridad. |

## Secuencia propuesta

H001 → H002 → H003 → H004: primero la decisión inmediata, luego la visibilidad, después el ciclo de vida y, por último, la reproducibilidad operativa.

> Borrador sujeto a priorización; fechas y alcance detallado pendientes de acordar.
