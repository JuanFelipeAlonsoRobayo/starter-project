# Contract — Dataset dorado `triage_golden.json`

**Feature**: `specs/008-triage-agent-evals/spec.md` (FR-002–FR-008, FR-023)
**Artifact**: `evals/datasets/triage_golden.json`
**Date**: 2026-12-06

## Forma del archivo

Arreglo JSON de exactamente **10** objetos, en orden `TRIAGE-01` … `TRIAGE-10`. Sin claves adicionales en ningún nivel.

```json
[
  {
    "case_id": "TRIAGE-01",
    "inputs": {
      "incident_id": "INC-1001",
      "raw_text": "<texto real del incidente>"
    },
    "expectations": {
      "severity": "P0",
      "recommended_team": "Backend-Core",
      "expected_agent_strategy": "langgraph_agent",
      "notes": "<referencia humana; ningún scorer la evalúa>"
    }
  }
]
```

## Claves y literales

| Ruta | Tipo | Obligatorio | Valores admitidos |
|---|---|---|---|
| `case_id` | `string` | Sí | `TRIAGE-01` … `TRIAGE-10`, único |
| `inputs` | `object` | Sí | exactamente `incident_id`, `raw_text` |
| `inputs.incident_id` | `string` | Sí | no vacío |
| `inputs.raw_text` | `string` | Sí | no vacío |
| `expectations` | `object` | Sí | exactamente las cuatro claves siguientes |
| `expectations.severity` | `string` | Sí | `P0`, `P1`, `P2`, `P3` |
| `expectations.recommended_team` | `string` | Sí | `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM` |
| `expectations.expected_agent_strategy` | `string` | Sí | `langgraph_agent` en los 10 casos |
| `expectations.notes` | `string` | Sí | texto libre, nunca evaluado |

`title`, `component`, `duplicate_group_key`, `status` y `created_at` **no** se admiten en `inputs`: `TriageClassifierPort.classify(incident_id, raw_text)` no los recibe.

## Verdad de referencia

| Caso | `incident_id` | Severidad | Equipo | Origen |
|---|---|---|---|---|
| `TRIAGE-01` | `INC-1001` | `P0` | `Backend-Core` | `data/sample_incidents.json` |
| `TRIAGE-02` | `INC-1002` | `P2` | `Security-IAM` | `data/sample_incidents.json` |
| `TRIAGE-03` | `INC-1003` | `P2` | `Backend-Core` | `data/sample_incidents.json` |
| `TRIAGE-04` | `INC-1004` | `P3` | `Backend-Core` | `data/sample_incidents.json` |
| `TRIAGE-05` | `INC-1005` | `P1` | `Data-DBA` | `data/sample_incidents.json` |
| `TRIAGE-06` | `INC-1007` | `P0` | `Security-IAM` | `data/sample_incidents.json` |
| `TRIAGE-07` | `INC-1010` | `P3` | `Platform-SRE` | `data/sample_incidents.json` |
| `TRIAGE-08` | `INC-e1950a68` | `P0` | `Backend-Core` | Caso 2 de Semana 3 |
| `TRIAGE-09` | `INC-LIVE-5` | `P0` | `Backend-Core` | Caso 5 de Semana 3 |
| `TRIAGE-10` | `INC-1100` | `P1` | `Platform-SRE` | Caso de borde nuevo (Ingress) |

## Validación de carga (`load_triage_dataset`)

El cargador vive en `evals/run_triage_eval.py` y sigue el patrón de `load_dedup_dataset`:

1. El archivo existe, es UTF-8 y contiene un arreglo JSON.
2. `len(cases) == 10`; si no, `EvalConfigurationError`.
3. Cada elemento es objeto con exactamente `case_id`, `inputs`, `expectations` (sin extras).
4. `inputs` y `expectations` son objetos con exactamente las claves de la tabla anterior.
5. `case_id` coincide con `TRIAGE-01`…`TRIAGE-10`, sin duplicados ni faltantes.
6. `severity`, `recommended_team` y `expected_agent_strategy` pertenecen a sus literales.
7. `incident_id` y `raw_text` no están vacíos (tras `strip`).
8. Cobertura: las cuatro severidades y los cuatro equipos están presentes.
9. La función devuelve `[{"inputs": {...}, "expectations": {...}}, ...]`: **sin** `case_id` ni `notes` en `inputs`, y sin metadatos de caso en la fila.

Cualquier violación produce un mensaje que identifica el caso (`case_id` o índice) y el motivo, y detiene la ejecución antes de invocar MLflow o `db-eval`.

## Invariantes

- El dataset es datos de evaluación; no se copia a `src/`, no se siembra en `db` y no se persiste en la base de la aplicación.
- `notes` documenta la intención del caso y nunca llega a un scorer ni al juez.
- Los textos de `TRIAGE-01`…`TRIAGE-07` son los reales de `data/sample_incidents.json`; no se reescriben ni se resumen.
