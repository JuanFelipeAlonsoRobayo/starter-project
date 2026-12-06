# Bitácora de Evaluación de Agentes (*Graders & Evals*) — Semana 4 (`EVALS_LOG.md`)

- **Estudiante**: Juan Felipe Alonso Robayo
- **Fecha**: 2026-12-06
- **Modelos (`GEMINI_MODEL` / `GEMINI_JUDGE_MODEL` / `GEMINI_EMBEDDING_MODEL`)**:
  `gemini-3.5-flash-lite` / `gemini-3.5-flash-lite` / `gemini-embedding-001`
- **Servidor MLflow (`MLFLOW_TRACKING_URI`)**: `http://localhost:5000`

---

## 1. Comparación Cuantitativa: *Baseline* Determinista vs. Agentes LangGraph (MLflow 3)

### 1.1 Deduplicación (`incidentops-dedup-evals` — 8 casos)

| Corrida en MLflow | `duplicate_decision`<br>`_exact/mean` | `short_circuit`<br>`_strategy/mean` | `dedup_rationale`<br>`_groundedness/mean` |
| :--- | :---: | :---: | :---: |
| `dedup_heuristic_baseline` | **0.875** | **0.000** | N/A *(sin juez)* |
| `dedup_langgraph_agent` | **1.000** | **0.875** | **0.875** *(7/8 `yes`)* |

**Observaciones clave por caso:**
- **`dedup_heuristic_baseline`**: acertó 7/8 por `duplicate_group_key`, pero falló en el duplicado parafraseado `INC-3202` (sin `"502"`). Obtuvo `0.000` en `short_circuit_strategy` al emitir siempre `heuristic`.
- **`dedup_langgraph_agent`**: acertó 8/8 incluyendo `INC-3202` y descartó las trampas de falso positivo `INC-3203` y `INC-4101`. Tras calibrar `min_similarity = 0.68`, `INC-4102` e `INC-4103` activaron `semantic_short_circuit`; `INC-4101` también cortocircuitó (único `no` en estrategia y juez).

### 1.2 Triaje (`incidentops-triage-evals` — 10 casos)

| Corrida en MLflow | `severity_exact`<br>`_match/mean` | `team_exact`<br>`_match/mean` | `domain_contract`<br>`_and_strategy/mean` | `triage_rationale`<br>`_quality/mean` |
| :--- | :---: | :---: | :---: | :---: |
| `triage_rules_baseline` | **0.700** | **0.900** | **0.000** | **0.600** |
| `triage_langgraph_agent` | **0.900** | **0.900** | **1.000** | **0.900** |

**Observaciones clave por caso:**
- **`triage_rules_baseline`**: acertó 7/10 en severidad y 9/10 en equipo, pero falló en los casos parafraseados y de seguridad sin palabras clave literales (`TRIAGE-08`, `TRIAGE-09`, `TRIAGE-10` / IDOR) y obtuvo `0.000` en contrato agéntico al emitir `strategy="heuristic"`.
- **`triage_langgraph_agent`**: subió exactitud de severidad a 9/10 (+0.200), mantuvo 9/10 en equipo, logró **100 %** en contrato/estrategia (0 fallbacks silenciosos) y acertó en los parafraseados (`TRIAGE-08`, `TRIAGE-09`), IDOR (`TRIAGE-06`) y borde Kubernetes (`TRIAGE-10`). Únicos desvíos: `TRIAGE-03` (`P3` vs. `P2`) y `TRIAGE-07` (`Security-IAM` vs. `Platform-SRE`).

---

## 2. Auditoría de Calibración Humano-vs-Juez (`triage_rationale_quality`)

Evaluación sobre los 10 casos de la corrida `triage_langgraph_agent` (`cc3f66d534ee49e9954b736e8fad0b90`):

| Caso | Severidad / Equipo | Humano | Juez | Acuerdo | Comentario Crítico / Motivo de Desacuerdo |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `TRIAGE-01` | `P0` / `Backend-Core` | `yes` | `yes` | Sí (`TP`) | Justifica `P0` y `Backend-Core` por HTTP 502 total en pagos con tarjeta, sin alucinaciones. |
| `TRIAGE-02` | `P2` / `Security-IAM` | `yes` | `yes` | Sí (`TP`) | Resiste la trampa léxica `"hoy mismo"` y enruta el bloqueo individual a `Security-IAM`. |
| `TRIAGE-03` | `P3` / `Backend-Core`<br>*(esp. `P2`)* | `no` | `yes` | No (`FP`) | **FP del juez**: aprobó racionalizar `P3`, subestimando la degradación de 4.5 s con >10k órdenes (`P2`). |
| `TRIAGE-04` | `P3` / `Backend-Core` | `yes` | `no` | No (`FN`) | **FN del juez**: penalizó `Backend-Core` por UI, desconociendo que el catálogo cerrado de 4 equipos no tiene `Frontend`. |
| `TRIAGE-05` | `P1` / `Data-DBA` | `yes` | `yes` | Sí (`TP`) | Justifica `P1` y `Data-DBA` con los datos reales (94 % conexiones y *timeouts* en PostgreSQL). |
| `TRIAGE-06` | `P0` / `Security-IAM` | `yes` | `yes` | Sí (`TP`) | Identifica la brecha IDOR y fuga entre *tenants* como `P0` para `Security-IAM`. |
| `TRIAGE-07` | `P3` / `Security-IAM`<br>*(esp. `Platform-SRE`)* | `no` | `yes` | No (`FP`) | **FP del juez**: validó `P3` por los 14 días en *staging*, sin penalizar enrutar TLS de infraestructura a `Security-IAM`. |
| `TRIAGE-08` | `P0` / `Backend-Core` | `yes` | `yes` | Sí (`TP`) | Detecta caída de facturación en *checkout* sin `"502"` y fundamenta `P0` / `Backend-Core`. |
| `TRIAGE-09` | `P0` / `Backend-Core` | `yes` | `yes` | Sí (`TP`) | Usa similitud histórica en `pgvector` y justifica `P0` / `Backend-Core` en carrito *retail*. |
| `TRIAGE-10` | `P1` / `Platform-SRE` | `yes` | `yes` | Sí (`TP`) | Fundamenta `P1` y `Platform-SRE` en el 35 % de *timeouts*/504 del Ingress K8s en producción. |

### Matriz de Confusión 2×2 y Análisis del Juez

| | Juez = `yes` | Juez = `no` | Total |
| :--- | :---: | :---: | :---: |
| **Humano = `yes`** | **TP = 7** | **FN = 1** (`TRIAGE-04`) | 8 |
| **Humano = `no`** | **FP = 2** (`TRIAGE-03`, `TRIAGE-07`) | **TN = 0** | 2 |
| **Total** | 9 | 1 | **10** |

- **Acuerdo simple**: `(TP + TN) / 10 = (7 + 0) / 10` = **70 % (`0.70`)**
- **Kappa de Cohen (κ)**:
  - `po = 0.70`
  - `pe = (0.80 × 0.90) + (0.20 × 0.10) = 0.72 + 0.02 = 0.74`
  - `κ = (po - pe) / (1 - pe) = (0.70 - 0.74) / (1 - 0.74)` ≈ **-0.15**
  - *Lectura*: demuestra empíricamente por qué el acuerdo simple (70 %) puede engañar cuando la clase `"yes"` domina; el juez falló en los 3 casos de borde (`FP=2`, `FN=1`, `TN=0`).
- **Propuesta de mejora concreta a la rúbrica del juez (`make_judge`)**:
  1. **Reducir FN (`TRIAGE-04`)**: incluir en `instructions` el catálogo cerrado de los 4 equipos de *IncidentOps* (`Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`), aclarando que no existe equipo `Frontend` y que los cambios menores de interfaz/exportación corresponden a `Backend-Core`.
  2. **Reducir FP (`TRIAGE-03`, `TRIAGE-07`)**: exigir validar explícitamente **tanto la severidad como el equipo** contra las responsabilidades reales (p. ej., rotación TLS de infraestructura corresponde a `Platform-SRE`, no a `Security-IAM`), rechazando justificaciones que solo racionalizan una etiqueta incorrecta.

---

## 3. Análisis Arquitectónico y Metodológico

1. **Elección de Plataforma (`ADR-007`)**:
   **MLflow 3 autohospedado** resultó la opción más adecuada para *IncidentOps* porque se despliega en **1 único contenedor liviano** (`ghcr.io/mlflow/mlflow:v3.18.0` con SQLite) bajo `profiles: ["eval"]` junto a `db-eval`, es 100 % *open-source* (Apache 2.0) sin cuentas externas y ofrece un SDK unificado (`mlflow.genai.evaluate()`, `@scorer` y `make_judge` nativo sobre `gemini:/`). Frente a esto, **LangSmith** restringe el autohospedaje a su plan Enterprise pago en Kubernetes (el plan gratuito solo existe en la nube), **Arize Phoenix** usa Elastic License 2.0 y divide el ecosistema en múltiples paquetes Python, y **Langfuse** autohospedado exige 6–7 contenedores (ClickHouse, Redis, MinIO, etc.) con alto consumo de RAM. Las reglas jerárquicas de Ruff (`TID251` en `src/domain/ruff.toml`, `src/application/ruff.toml` y `src/adapters/inbound/ruff.toml`) prohíben importar `mlflow`, protegiendo estáticamente el núcleo hexagonal.

2. **Sesgos del *LLM-as-a-Judge***:
   Separar `GEMINI_JUDGE_MODEL` de `GEMINI_MODEL` permite evaluar los `rationale` con un modelo distinto o más capaz y reducir el **sesgo de auto-preferencia** (*self-preference bias*), donde un modelo califica con mayor indulgencia sus propias redacciones (en nuestra cuenta gratuita `gemini-2.5-flash` fue deprecado y ambos usaron `gemini-3.5-flash-lite`, haciendo aún más crítica la auditoría humana). Activar `generate_rationale_first=True` obliga al juez a razonar antes de emitir `"yes"`/`"no"`, mitigando el **sesgo de verbosidad**. Finalmente, el acuerdo simple puede engañar cuando casi todos los casos son `"yes"` (un juez trivial que siempre responda `"yes"` logra 80–90 % sin discriminar fallos), por lo que debe complementarse con la matriz 2×2 y Kappa de Cohen (κ).

3. **Orden Causal (`ADR-007` → Constitución → Spec Kit `008`)**:
   - `/speckit.clarify` resolvió 4 ambigüedades inspeccionando el código real: (i) esquema exacto de `evals/datasets/triage_golden.json` (`inputs` únicamente con `incident_id` y `raw_text`, sin `title`; `expectations` con `severity`, `recommended_team`, `expected_agent_strategy`, `notes`); (ii) firmas reales de `RuleBasedTriageClassifier(strategy="heuristic")` y `LangGraphTriageAgent(semantic_store=..., fallback=...)`; (iii) default de `GEMINI_JUDGE_MODEL` a `gemini-3.5-flash-lite` bajo `gemini:/<modelo>`; y (iv) comportamiento de `--skip-judge` (omite juez y `litellm`, conserva las 3 métricas deterministas y sigue validando `GEMINI_API_KEY`).
   - `/speckit.analyze` validó **100 % de cobertura** (41/41 requisitos y 39/39 campos de `data-model.md`) y previno antes de implementar: (a) declarar `--skip-judge` como modo *preflight/diagnóstico* para cumplir el Principio VI (C1); (b) sincronizar `AGENTS.md` (C2); (c) unificar la ruta de pruebas en `spec.md` a `tests/test_week4_triage_evals.py` (I1); y (d) cambiar `ADR-007` a `Aceptado` y corregir la flecha Mermaid hacia `OUT` (I4–I5).

---

## 4. Evidencia de Verificación

### 4.1 Análisis Estático (`uv run ruff check src/ evals/ tests/`) y Suite *Offline* (`uv run pytest -v`)

```text
$ uv run ruff check src/ evals/ tests/
All checks passed!

$ uv run pytest -v
platform linux -- Python 3.14.10, pytest-9.2.0
rootdir: /home/sexdeg/Proyectos/starter-project
collected 108 items

tests/test_spec_001_triage.py          (5/5 PASSED)
tests/test_spec_002_summary.py         (19/19 PASSED)
tests/test_spec_003_lifecycle_sla.py   (5/5 PASSED)
tests/test_spec_004_runtime_health.py  (5/5 PASSED)
tests/test_spec_006_triage_agent.py    (5/5 PASSED)
tests/test_spec_007_dedup_evals.py     (8/8 PASSED)
tests/test_week3_mcp_and_dedup_agent.py (11/11 PASSED)
tests/test_week4_dedup_evals.py        (12/12 PASSED)
tests/test_week4_triage_evals.py       (38/38 PASSED)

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

Run IDs en http://localhost:5000:
  - dedup_heuristic_baseline: 0e9557be4726498e8809e85bcb921f2f
  - dedup_langgraph_agent:    5f8ec9afd2d54d89bd1090213155aac3

=== Experimento 2: incidentops-triage-evals (10 casos) ===
$ uv run --env-file .env python -m evals.run_triage_eval
Corrida                 severity  team   contract_strategy  rationale_quality
-----------------------------------------------------------------------------
triage_rules_baseline   0.700     0.900  0.000              0.600
triage_langgraph_agent  0.900     0.900  1.000              0.900

Run IDs en http://localhost:5000:
  - triage_rules_baseline:  8ceb8b96fed342ea961a50fe6a3310e9
  - triage_langgraph_agent: cc3f66d534ee49e9954b736e8fad0b90

Verificado en http://localhost:5000: ambos experimentos registran trazas por
incidente con parámetros, salidas estructuradas y Feedback (yes/no + rationale)
de cada scorer determinista y juez LLM, sobre db-eval sin tocar db.
```
