---
name: qa-test-auditor
description: Audita pruebas y cobertura de IncidentOps con TDD guiado por contratos, detectando pruebas engañosas (Reward Hacking) y exigiendo cobertura real ≥ 80 % sobre src/domain/ y src/application/. Úsala al escribir o revisar tests/, al cerrar un hito y antes de aceptar cualquier métrica de cobertura.
---

# QA Test Auditor — TDD por contrato y auditoría anti-Reward-Hacking

Objetivo: que la suite demuestre comportamiento real del contrato, no que las
métricas suban. Base: `.specify/memory/constitution.md` (principios V y VI),
`docs/spec.md` y las skills `bdd-acceptance` y `hexagonal-architecture`.

## Cuándo activar esta skill

- Escribir, ampliar o revisar pruebas en `tests/`.
- Cerrar un hito con métricas de cobertura o calidad.
- Investigar una suite "verde" que no detecta regresiones.
- Revisar un cambio antes de fusionarlo (`uv run ruff check src/ evals/ tests/`).

## 1. TDD guiado por contratos

1. **Contrato primero**: deriva los casos de la especificación (`specs/*/spec.md`,
   `docs/spec.md`), del puerto (`src/application/ports.py`) o de la firma pública;
   nunca de la implementación.
2. **Lista de casos antes de escribir código**: camino feliz, cada rama de
   decisión, cada código de error documentado y cada límite explícito
   (umbral, longitud, fecha, estado, severidad).
3. **Caso borde = valor exacto**: prueba el valor límite y sus vecinos
   (`N-1`, `N`, `N+1`), no sólo un valor intermedio. Para SLA: instante justo,
   un minuto antes y un minuto después.
4. **Un ciclo, una intención**: la prueba falla por una sola razón; si falla por
   dos, se divide.
5. **Determinismo**: sin red, sin `sleep`, sin reloj real cuando el contrato
   permite fijar el instante; sin depender del orden de ejecución.

## 2. Auditoría obligatoria contra 4 señales de Reward Hacking

Revisa la suite completa y marca cada hallazgo con archivo y línea:

| # | Señal | Qué buscar | Corrección |
| --- | --- | --- | --- |
| a | **Aserciones vacías o triviales** | `assert res is not None`, `assert res`, `assert True`, comparar sólo el tipo o la longitud | Afirmar valores exactos del contrato (severidad, equipo, minutos, código, mensaje) |
| b | **Mocks que reemplazan la lógica bajo prueba** | Doble que devuelve el resultado esperado, que sustituye el dominio o que hace pasar la prueba sin ejecutar la regla | Doblar sólo la frontera (puerto/proveedor); ejecutar la lógica real |
| c | **Ausencia de casos límite/inválidos** | Sólo camino feliz, sin entradas vacías, tipos erróneos, límites ni errores documentados | Añadir tabla de inválidos y valores frontera |
| d | **Prueba que pasa si se invierte una condición** | Cambiar `>` por `>=`, `is_breached`, orden de precedencia o el flag de escalamiento y la prueba sigue verde | Añadir prueba que falle con la condición invertida y con el caso opuesto |

Regla de oro: si al invertir una condición de negocio o al borrar una rama la
prueba sigue pasando, esa prueba no verifica el contrato.

## 3. Cobertura real ≥ 80 %

- Medir sólo la lógica propia:
  `uv run pytest -q --cov=src/domain --cov=src/application --cov-report=term-missing`
- Umbral mínimo: **80 %** combinado sobre `src/domain/` y `src/application/`,
  aplicado con `--cov-fail-under=80` en CI.
- Las líneas `Missing` se cubren con **casos de contrato**, no con pruebas
  artificiales: nada de llamar funciones privadas sólo para tocar una línea,
  duplicar pruebas ni aserciones triviales.
- Las funciones de demostración (`_run_demo`, `_run_triage_audit`) se ejecutan
  como prueba de humo real y con datos temporales; no se "cubren" con `pass`.
- Cobertura alta con pruebas débiles es peor que cobertura media con pruebas
  fuertes: audita primero las señales (a)–(d), después el porcentaje.

## 4. Puertas de verificación

```bash
uv run ruff check src/ evals/ tests/
uv run pytest -q --cov=src/domain --cov=src/application \
  --cov-report=term-missing --cov-fail-under=80
```

Ambas deben pasar. No se acepta `skip`, `xfail`, `pytest.mark.skipif` ni
umbrales de cobertura reducidos para dejar la suite verde.

## Checklist antes de cerrar

- [ ] Cada caso deriva de un contrato o de un límite explícito.
- [ ] Se probaron `N-1`, `N` y `N+1` en cada umbral (SLA, longitudes, límites).
- [ ] Todas las ramas de severidad, componente, equipo y clave de duplicado.
- [ ] Todas las excepciones/códigos documentados (`ValidationError`,
      `IncidentNotFoundError`, `ReferenceTimeBeforeCreationError`, ...).
- [ ] Señal (a): ninguna aserción vacía o trivial.
- [ ] Señal (b): los dobles están sólo en las fronteras.
- [ ] Señal (c): hay casos inválidos y límite, no sólo camino feliz.
- [ ] Señal (d): invertir una condición de negocio rompe al menos una prueba.
- [ ] Cobertura ≥ 80 % sobre `src/domain/` y `src/application/`.
- [ ] Ruff y pytest en verde, 100 % offline.

## Errores comunes

- **Subir cobertura con bucles de asserts triviales**: no demuestra contrato.
- **Mockear el servicio o la regla que se quiere probar**: la prueba se valida a
  sí misma; dobla el puerto, no el caso de uso.
- **Probar sólo el caso feliz**: los códigos de error son parte del contrato.
- **Asumir que un `>` es un `>=`**: los umbrales 75 % y 100 % del SLA son
  exactamente donde aparecen las regresiones.
- **Usar `datetime.now()` sin control**: fija el instante o acota la aserción.
- **Confundir cobertura de líneas con comportamiento**: audita señales primero.
