# Bitácora de Evaluación de Agentes (Graders & Evals) — Semana 4 (`EVALS_LOG.md`)

- **Estudiante**: Juan Felipe Alonso Robayo
- **Fecha**: 2026-12-06
- **Modelos (`GEMINI_MODEL` / `GEMINI_JUDGE_MODEL` / `GEMINI_EMBEDDING_MODEL`)**:
  `gemini-3.5-flash-lite` / `gemini-3.5-flash-lite` / `gemini-embedding-001`
- **Servidor MLflow (`MLFLOW_TRACKING_URI`)**: `http://localhost:5000`

---

## 1. Comparación Cuantitativa: Baseline Determinista vs. Agentes LangGraph (MLflow 3)

### 1.1 Deduplicación (`incidentops-dedup-evals` — 8 casos)

| Corrida en MLflow | duplicate_decision<br>_exact/mean | short_circuit<br>_strategy/mean | dedup_rationale<br>_groundedness/mean |
| :--- | :---: | :---: | :---: |
| `dedup_heuristic_baseline` | **0.875** | **0.000** | N/A (sin juez) |
| `dedup_langgraph_agent` | **1.000** | **0.875** | **0.875** (7/8 yes) |

**Observaciones por caso:**
- En `dedup_heuristic_baseline` se acertaron 7 de los 8 casos por coincidencia exacta de `duplicate_group_key`, pero no se detectó el duplicado parafraseado INC-3202 (que describe la caída de pagos en checkout sin incluir el código 502). En estrategia obtuvo 0.000 porque siempre responde con `heuristic`.
- En `dedup_langgraph_agent` se acertaron los 8 casos, incluido INC-3202, y se descartaron las dos trampas de falso positivo (INC-3203 sobre OOM en Redis y INC-4101 sobre disco lleno en `pg_dump`). Después de subir `min_similarity` de 0.50 a 0.68, los incidentes únicos INC-4102 e INC-4103 entraron por `semantic_short_circuit` sin invocar al LLM; sin embargo, con ese mismo umbral INC-4101 también quedó por debajo del corte y cortocircuitó, siendo el único caso calificado con `no` en estrategia y en el juez.

### 1.2 Triaje (`incidentops-triage-evals` — 10 casos)

| Corrida en MLflow | severity_exact<br>_match/mean | team_exact<br>_match/mean | domain_contract<br>_and_strategy/mean | triage_rationale<br>_quality/mean |
| :--- | :---: | :---: | :---: | :---: |
| `triage_rules_baseline` | **0.700** | **0.900** | **0.000** | **0.600** |
| `triage_langgraph_agent` | **0.900** | **0.900** | **1.000** | **0.900** |

**Observaciones por caso:**
- El clasificador por reglas (`triage_rules_baseline`) acertó 7 de 10 severidades y 9 de 10 equipos, pero degradó a P3 los reportes redactados sin palabras clave literales (TRIAGE-08, TRIAGE-09 y el caso nuevo TRIAGE-10 de Kubernetes). En contrato agéntico registró 0.000 al devolver `strategy="heuristic"`.
- El agente (`triage_langgraph_agent`) elevó el acierto en severidad a 9 de 10, mantuvo 9 de 10 en equipo y cumplió el 100 % del contrato sin caer en `heuristic_fallback`. Clasificó bien los casos parafraseados (TRIAGE-08 y TRIAGE-09), la fuga IDOR (TRIAGE-06) y la falla parcial de Ingress (TRIAGE-10). Los dos únicos errores frente a las etiquetas esperadas ocurrieron en TRIAGE-03 (asignó P3 en lugar de P2) y en TRIAGE-07 (asignó Security-IAM en lugar de Platform-SRE).

---

## 2. Auditoría de Calibración Humano-vs-Juez (`triage_rationale_quality`)

Revisión manual realizada sobre las 10 trazas de `triage_langgraph_agent` (corrida `cc3f66d534ee49e9954b736e8fad0b90`):

| Caso | Severidad / Equipo | Humano | Juez | Acuerdo | Comentario Crítico / Motivo de Desacuerdo |
| :--- | :--- | :---: | :---: | :---: | :--- |
| TRIAGE-01 | P0 / Backend-Core | yes | yes | Sí (TP) | Explica P0 y Backend-Core a partir del error HTTP 502 generalizado en pagos con tarjeta, sin agregar datos externos. |
| TRIAGE-02 | P2 / Security-IAM | yes | yes | Sí (TP) | Ignora la urgencia subjetiva ("hoy mismo") y trata el caso como bloqueo individual de cuenta para Security-IAM. |
| TRIAGE-03 | P3 / Backend-Core<br>(esp. P2) | no | yes | No (FP) | **FP del juez**: dio por buena la justificación de P3 aunque una latencia de 4.5 s con más de 10k órdenes corresponde a degradación P2. |
| TRIAGE-04 | P3 / Backend-Core | yes | no | No (FN) | **FN del juez**: rechazó Backend-Core por tratarse de un botón en pantalla, sin considerar que el dominio solo define 4 equipos y no existe Frontend. |
| TRIAGE-05 | P1 / Data-DBA | yes | yes | Sí (TP) | Sustenta P1 y Data-DBA con las cifras del reporte (94 % del pool de conexiones y timeouts en PostgreSQL). |
| TRIAGE-06 | P0 / Security-IAM | yes | yes | Sí (TP) | Reconoce la exposición de facturas entre empresas por `company_id` (IDOR) como incidente P0 de Security-IAM. |
| TRIAGE-07 | P3 / Security-IAM<br>(esp. Platform-SRE) | no | yes | No (FP) | **FP del juez**: evaluó solo que P3 coincidía con el vencimiento a 14 días en staging y pasó por alto el desvío del certificado TLS hacia Security-IAM. |
| TRIAGE-08 | P0 / Backend-Core | yes | yes | Sí (TP) | Relaciona el bloqueo de compras en checkout con caída de facturación P0 para Backend-Core aunque el texto no mencione 502. |
| TRIAGE-09 | P0 / Backend-Core | yes | yes | Sí (TP) | Toma como contexto el historial recuperado en `pgvector` y mantiene P0 / Backend-Core para el fallo en carrito retail. |
| TRIAGE-10 | P1 / Platform-SRE | yes | yes | Sí (TP) | Asocia el 35 % de respuestas con timeout en el Ingress de producción con degradación P1 de infraestructura (Platform-SRE). |

### Matriz de Confusión 2×2 y Análisis del Juez

| | Juez = yes | Juez = no | Total |
| :--- | :---: | :---: | :---: |
| **Humano = yes** | **TP = 7** | **FN = 1** (TRIAGE-04) | 8 |
| **Humano = no** | **FP = 2** (TRIAGE-03, TRIAGE-07) | **TN = 0** | 2 |
| **Total** | 9 | 1 | **10** |

- **Acuerdo simple**: (TP + TN) / 10 = (7 + 0) / 10 = **70 % (0.70)**
- **Kappa de Cohen (κ)**:
  - Acuerdo observado: po = 0.70
  - Acuerdo esperado por azar: pe = (0.80 × 0.90) + (0.20 × 0.10) = 0.72 + 0.02 = 0.74
  - κ = (po - pe) / (1 - pe) = (0.70 - 0.74) / (1 - 0.74) ≈ **-0.15**
  - *Interpretación*: aunque un 70 % de coincidencia simple aparenta un desempeño aceptable, el valor negativo de κ muestra que esa cifra proviene del predominio de casos positivos. En los tres casos con matices de dominio (TRIAGE-03, TRIAGE-04 y TRIAGE-07), el veredicto del juez no coincidió con la revisión humana (FP = 2, FN = 1, TN = 0).
- **Ajustes propuestos para la rúbrica de `make_judge`**:
  1. **Evitar falsos negativos como TRIAGE-04**: declarar en las instrucciones del juez la lista cerrada de cuatro equipos del sistema (`Backend-Core`, `Platform-SRE`, `Data-DBA` y `Security-IAM`), indicando que no existe un equipo de interfaz y que los ajustes menores de aplicación o exportación recaen en `Backend-Core`.
  2. **Evitar falsos positivos como TRIAGE-03 y TRIAGE-07**: pedir que el juez verifique por separado la coherencia de la severidad y la del equipo frente a su alcance operativo (por ejemplo, certificados TLS e infraestructura pertenecen a `Platform-SRE` y no a `Security-IAM`), rechazando textos que solo argumentan a favor de una etiqueta mal asignada.

---

## 3. Análisis Arquitectónico y Metodológico

1. **Elección de Plataforma (`ADR-007`)**:
   Se eligió **MLflow 3 autohospedado** porque resuelve el registro de corridas, trazas y evaluadores en un solo contenedor (`ghcr.io/mlflow/mlflow:v3.18.0` sobre SQLite) bajo `profiles: ["eval"]` junto a `db-eval`, con licencia Apache 2.0 y soporte directo de `@scorer` y `make_judge` con `gemini:/`. Las alternativas revisadas presentaban fricciones concretas para el proyecto: **LangSmith** limita el plan gratuito a la nube y exige licencia Enterprise sobre Kubernetes para autohospedaje; **Arize Phoenix** opera bajo Elastic License 2.0 y reparte la integración en varios paquetes adicionales; y **Langfuse** requiere levantar entre seis y siete servicios (incluidos ClickHouse, Redis y MinIO), elevando el consumo de memoria local. Para mantener aislado el código productivo, se añadió `mlflow` a las reglas `TID251` de Ruff en `src/domain/ruff.toml`, `src/application/ruff.toml` y `src/adapters/inbound/ruff.toml`, impidiendo cualquier importación desde el núcleo o los adaptadores de entrada.

2. **Sesgos del LLM-as-a-Judge**:
   Definir `GEMINI_JUDGE_MODEL` por separado de `GEMINI_MODEL` busca reducir el sesgo de auto-preferencia, ya que un modelo suele evaluar con menor rigor estructuras similares a las que él mismo redacta. En las pruebas ejecutadas, la cuenta gratuita de Google AI Studio ya no permitía invocar `gemini-2.5-flash`, por lo que tanto el agente como el juez corrieron sobre `gemini-3.5-flash-lite`; esa limitación práctica explica parte de la indulgencia observada en TRIAGE-03 y TRIAGE-07 y refuerza la necesidad de contraste humano. Por otro lado, `generate_rationale_first=True` obliga al juez a escribir su análisis antes de fijar `yes` o `no`, disminuyendo el sesgo de verbosidad frente a respuestas extensas pero superficiales. Por último, cuando la mayoría de salidas son aceptables, el porcentaje de acuerdo simple resulta poco informativo —un evaluador constante que siempre responda `yes` alcanzaría 80 % o 90 %—, razón por la que se revisó la matriz 2×2 junto con Kappa de Cohen.

3. **Orden Causal (`ADR-007` → Constitución → Spec Kit `008`)**:
   - En `/speckit.clarify` se cerraron cuatro puntos contra el código existente antes de planificar: las llaves exactas de `evals/datasets/triage_golden.json` (`incident_id` y `raw_text` en `inputs`, sin `title`), los parámetros reales de `RuleBasedTriageClassifier(strategy="heuristic")` y `LangGraphTriageAgent(semantic_store=..., fallback=...)`, el modelo por defecto `gemini-3.5-flash-lite` cuando `GEMINI_JUDGE_MODEL` no se define, y el alcance de `--skip-judge` para omitir `litellm` conservando las tres métricas deterministas.
   - En `/speckit.analyze` se comprobó la trazabilidad de los 41 requisitos y los 39 campos del modelo de datos hacia las 25 tareas, y se corrigieron cuatro desajustes previos a la implementación: acotar `--skip-judge` como verificación preliminar para no entrar en conflicto con el Principio VI de la constitución, agregar la actualización de `AGENTS.md`, alinear en `spec.md` la ruta `tests/test_week4_triage_evals.py`, y pasar `ADR-007` a estado `Aceptado` ajustando la relación del diagrama Mermaid hacia los adaptadores de salida (`OUT`).

---

## 4. Evidencia de Verificación

### 4.1 Análisis Estático (`uv run ruff check src/ evals/ tests/`) y Suite Offline (`uv run pytest -v`)

```text
$ uv run ruff check src/ evals/ tests/
All checks passed!

$ uv run pytest -v
platform linux -- Python 3.14.10, pytest-9.2.0
rootdir: /home/sexdeg/Proyectos/starter-project
collected 108 items

tests/test_spec_001_triage.py           (5/5 PASSED)
tests/test_spec_002_summary.py          (19/19 PASSED)
tests/test_spec_003_lifecycle_sla.py    (5/5 PASSED)
tests/test_spec_004_runtime_health.py   (5/5 PASSED)
tests/test_spec_006_triage_agent.py     (5/5 PASSED)
tests/test_spec_007_dedup_evals.py      (8/8 PASSED)
tests/test_week3_mcp_and_dedup_agent.py (11/11 PASSED)
tests/test_week4_dedup_evals.py         (12/12 PASSED)
tests/test_week4_triage_evals.py        (38/38 PASSED)

============================= 108 passed in 8.65s ==============================
```

### 4.2 Salidas de Consola de las Corridas en MLflow (`run_dedup_eval` y `run_triage_eval`)

```text
=== Experimento 1: incidentops-dedup-evals (8 casos) ===
$ uv run --env-file .env python -m evals.run_dedup_eval
Corrida                   duplicate_decision_exact  short_circuit_strategy
--------------------------------------------------------------------------
dedup_heuristic_baseline  0.875                     0.000
dedup_langgraph_agent     1.000                     0.875

Run IDs registrados en http://localhost:5000:
  - dedup_heuristic_baseline: 0e9557be4726498e8809e85bcb921f2f
  - dedup_langgraph_agent:    5f8ec9afd2d54d89bd1090213155aac3

=== Experimento 2: incidentops-triage-evals (10 casos) ===
$ uv run --env-file .env python -m evals.run_triage_eval
Corrida                 severity  team   contract_strategy  rationale_quality
-----------------------------------------------------------------------------
triage_rules_baseline   0.700     0.900  0.000              0.600
triage_langgraph_agent  0.900     0.900  1.000              0.900

Run IDs registrados en http://localhost:5000:
  - triage_rules_baseline:  8ceb8b96fed342ea961a50fe6a3310e9
  - triage_langgraph_agent: cc3f66d534ee49e9954b736e8fad0b90

Comprobación en http://localhost:5000: ambos experimentos almacenan las trazas
por caso con entradas, salidas estructuradas y objetos Feedback (valor y
justificación) tanto de los scorers deterministas como del juez LLM, operando
sobre db-eval (:5433) sin modificar la base operativa db (:5432).
```
