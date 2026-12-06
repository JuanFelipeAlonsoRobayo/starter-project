<!--
Sync Impact Report
==================
Versión anterior: 2.0.0 → 2.1.0
Tipo de bump: MINOR (nuevo principio y expansión material de las puertas de
  calidad). La aprobación estructural procede de ADR-007.
Principios modificados:
  - VI. Evaluación Aislada de Agentes (ADR-007): principio nuevo; residencia
    obligatoria en `evals/`, prohibición de `mlflow` vía Ruff `TID251` en las
    capas hexagonales, evaluación contra contenedores `profiles: ["eval"]`,
    scorers deterministas más LLM-as-a-Judge con `GEMINI_JUDGE_MODEL`, pruebas
    unitarias 100% offline y auditoría periódica contra juicio humano.
  - I–V: sin cambios de texto normativo.
Secciones modificadas:
  - Restricciones Adicionales: fila de frontera para `evals/` y prohibición de
    `mlflow` en `src/domain/`, `src/application/` y `src/adapters/inbound/`;
    se cita ADR-007.
  - Flujo de Desarrollo y Puertas de Calidad: puerta de evaluación aislada.
  - Governance: revisión de cumplimiento contra seis principios y vigencia en
    cada hito del roadmap.
Secciones añadidas: Principio VI.
Secciones eliminadas: ninguna.
Pendientes de seguimiento: ninguno.
-->

# Constitución de IncidentOps

Principios normativos que rigen la evolución del sistema. `AGENTS.md` registra el
estado operativo y los comandos disponibles; esta constitución fija las decisiones
que deben guiar los cambios. Ante un conflicto, prevalece esta constitución y se
actualiza `AGENTS.md`.

## Core Principles

### I. Núcleo Determinista y Respaldo Garantizado

- `src/domain/` es la única fuente de verdad para reglas deterministas de
  triaje y enrutamiento, severidades P0–P3, política de SLA, escalamiento,
  equipos válidos, estados y clave de duplicados. Sus módulos canónicos son
  `models.py`, `triage_rules.py` y `sla_calculator.py`.
- `src/domain/` permanece 100% puro y determinista: la misma entrada y el mismo
  instante de referencia producen siempre el mismo resultado, con independencia
  del reloj del host, la configuración regional, las variables de entorno, la red
  o la base de datos. El instante de referencia se recibe como argumento
  explícito.
- `src/domain/` NO DEBE importar frameworks ni IO: quedan prohibidos FastAPI,
  Pydantic, Typer, `sqlite3`, `uvicorn`, clientes HTTP, `os.environ`, acceso a
  archivos, red o reloj. También quedan prohibidos SDKs de LLM, `langchain`,
  `langchain-google-genai`, `langgraph`, MCP y cualquier SDK de clasificador con
  IA. Ninguna dependencia del dominio apunta hacia aplicación o adaptadores.
- `src/domain/triage_rules.py::classify_incident_report` DEBE preservarse como
  función pura y determinista de triaje, sin IO ni dependencias externas, y
  permanecer como motor baseline y respaldo automático sobre el que opera
  `RuleBasedTriageClassifier`. La clasificación con IA no sustituye ni contamina
  este respaldo.
- Los adaptadores entrantes solo traducen entradas, presentan salidas y
  orquestan casos de uso; NO DEBEN duplicar lógica entre canales. Los
  clasificadores con IA definidos en ADR-006 no pueden saltarse el dominio, el
  puerto `TriageClassifierPort`, el respaldo determinista ni el SLA.
- La política de SLA vigente (ADR-002) es P0/P1 24/7; P2/P3 de lunes a viernes
  08:00–18:00; el escalamiento se activa al 75 % del tiempo límite y solo sobre
  incidentes no resueltos.
- Toda modificación de la política de SLA o de las reglas de triaje DEBE
  actualizar, en el mismo cambio, sus criterios BDD y sus casos de verificación
  asertados.

**Rationale**: un núcleo puro y un respaldo determinista común permiten que
web, terminal y MCP compartan una política verificable sin infraestructura,
mientras ADR-006 permite clasificación semántica sin contaminar el dominio ni
sacrificar disponibilidad.

### II. Arquitectura Hexagonal Estricta (ADR-003)

- Las dependencias apuntan hacia el centro: `adapters/inbound` → `application` →
  `domain`. El dominio no conoce a nadie; los adaptadores salientes implementan
  puertos definidos por la aplicación.
- `src/application/` contiene `services.py` con los casos de uso compartidos
  (`IncidentService`) y `ports.py` con los puertos secundarios expresados como
  `typing.Protocol`. NO DEBE contener FastAPI, Pydantic, Typer ni SQL.
- `src/adapters/inbound/` aloja los adaptadores primarios: HTTP con FastAPI
  (`api/`) y CLI con Typer (`cli.py`). Un futuro adaptador MCP se incorpora en
  este mismo directorio, reutilizando los casos de uso, sin duplicar lógica ni
  tocar el núcleo.
- `src/adapters/outbound/` aloja los adaptadores secundarios intercambiables. La
  implementación concreta se selecciona en el punto de composición a partir de
  `DATABASE_URL`; el dominio y la aplicación NO DEBEN leer variables de entorno
  ni conocer el motor de persistencia.
- Todo clasificador con IA reside exclusivamente en `src/adapters/outbound/`,
  implementa `TriageClassifierPort` (definido en `src/application/ports.py`) y
  depende hacia `src/application/` y `src/domain/`, nunca al revés. Ningún
  clasificador con IA reside en `src/domain/`, `src/application/` ni en
  `src/adapters/inbound/`. `LangGraphTriageAgent`, si se adopta según ADR-006,
  es un adaptador saliente.
- Los adaptadores no reimplementan reglas deterministas del dominio ni filtran
  detalles de transporte o persistencia hacia el centro. El mapeo entre el
  modelo de dominio y su representación persistida vive en el adaptador
  saliente. La clasificación con IA no autoriza a saltarse `TriageClassifierPort`,
  reemplazar `classify_incident_report`, contaminar el dominio, alterar el SLA ni
  suprimir el respaldo determinista.
- El respaldo determinista es automático y común a REST, CLI y MCP mediante
  `IncidentService` y `TriageClassifierPort`; no se implementa por canal.
- La deuda de rendimiento de `src/incident_repository.py` (escaneo completo y
  N+1) es una preocupación del adaptador saliente y se aborda únicamente en su
  fase propia, según ADR-003.

**Rationale**: la inversión de dependencias es el límite permanente que permite
cambiar interfaces y motores de datos (H001–H004) sin reescribir las reglas.

### III. Gobernanza del Stack Tecnológico

- Python >= 3.10 gestionado con `uv`: `uv sync` para el entorno y `uv run` para
  toda ejecución. El repositorio NO es un paquete instalable
  (`[tool.uv] package = false`); NO DEBE añadirse `pip install -e .` ni metadatos
  de empaquetado.
- HTTP se implementa con FastAPI y validación con Pydantic v2; CLI con Typer.
  Ambos son adaptadores delgados sobre los casos de uso. Sustituir o añadir otro
  framework web, de validación o de CLI requiere un ADR previo.
- La persistencia usa SQLite3 de la biblioteca estándar, sin ORMs pesados,
  conforme a ADR-001. Cualquier otro motor u ORM —incluido el motor relacional
  dedicado de H004— exige un ADR específico antes de escribir código.
- Una nueva dependencia de ejecución DEBE justificarse en el cambio; si cruza una
  frontera hexagonal o reemplaza una decisión gobernada, requiere ADR.

**Rationale**: un stack pequeño y explícito mantiene el núcleo portable y evita
que una elección de herramienta se convierta en una regla de negocio implícita.

### IV. Verificación Estática de Fronteras

- `uv run ruff check src/` DEBE pasar sin errores. Es la puerta estática que hace
  verificable el Principio II, no una recomendación de estilo.
- La configuración de Ruff DEBE codificar al menos estas fronteras: `src/domain/`
  no importa `src/application/`, `src/adapters/`, frameworks ni módulos de IO; y
  `src/application/` no importa `src/adapters/`. Una violación DEBE fallar el
  chequeo.
- Las reglas de frontera viven en configuración versionada del repositorio. Una
  supresión local (`noqa`) DEBE justificarse con un comentario que explique por qué
  la excepción no rompe la frontera.
- Debilitar o desactivar una regla de frontera constituye un cambio de
  gobernanza y requiere enmienda de esta constitución.

**Rationale**: una frontera que solo está documentada se erosiona; expresada como
regla ejecutable, cualquier desvío se detecta antes de la revisión.

### V. Pruebas BDD Obligatorias

- Los criterios de aceptación se escriben en BDD (`Given / When / Then`) y se
  automatizan con `pytest`. `uv run pytest -v` DEBE pasar completo.
- NO DEBE usarse `skip`, `xfail` ni relajación de aserciones para dejar la suite
  en verde; una prueba que ya no aplica se elimina o se reescribe de forma
  explícita en el mismo cambio.
- Todo cambio de comportamiento DEBE incluir o actualizar sus pruebas en el mismo
  cambio, con trazabilidad al escenario de la spec correspondiente.
- Las pruebas NO DEBEN depender de red ni de servicios externos: el dominio se
  prueba de forma pura y los adaptadores en proceso. La paridad HTTP/CLI es
  obligatoria para los casos acordados.
- Todo clasificador con IA DEBE tener pruebas automatizadas 100% offline mediante
  dobles de prueba. Se DEBE sustituir por dobles al proveedor LLM, al runtime
  LangGraph, a `IncidentSemanticSearchPort`, a `IncidentRepositoryPort` y a
  cualquier colaborador externo; no se requieren red, credenciales, cuota LLM,
  servicios reales ni persistencia externa. Se DEBE probar `TriageClassifierPort`,
  `LangGraphTriageAgent`, `RuleBasedTriageClassifier`, la validación de salida y
  el respaldo determinista automático, incluida la operación sin conexión o sin
  cuota LLM.
- Toda modificación de `TriageClassifierPort`, `LangGraphTriageAgent`,
  `RuleBasedTriageClassifier` o `classify_incident_report` DEBE conservar las
  pruebas de dominio offline, las pruebas de adaptador con dobles y las pruebas
  de paridad entre canales aplicables.

**Rationale**: las pruebas BDD son el contrato observable del sistema y la única
evidencia aceptada de que un cambio preserva el comportamiento determinista;
el aislamiento offline evita que la evidencia dependa de proveedores externos.

### VI. Evaluación Aislada de Agentes (ADR-007)

- Todo código de evaluación —datasets, scorers, runners, configuración de
  experimentos y reportes— reside exclusivamente en `evals/`, fuera de
  `src/domain/`, `src/application/` y `src/adapters/`. `evals/` consume los
  contratos públicos y los adaptadores del producto; NO DEBE reimplementar
  reglas de negocio, importar módulos internos para sustituirlos ni modificar
  el comportamiento del triaje.
- La plataforma de evaluación es un consumidor externo, nunca una dependencia
  del producto: `src/domain/`, `src/application/` y `src/adapters/inbound/`
  NO DEBEN importar `mlflow` ni librerías equivalentes de evaluación u
  observabilidad de LLM. La prohibición DEBE estar codificada como regla
  `TID251` de Ruff en las tres capas y una violación DEBE fallar
  `uv run ruff check src/`. Añadir, retirar o debilitar esa regla constituye
  un cambio de gobernanza y requiere ADR y enmienda de esta constitución.
- Las evaluaciones se ejecutan contra contenedores dedicados declarados bajo
  `profiles: ["eval"]` (`db-eval` y `mlflow`), con volumen y credenciales
  propios. NO DEBEN alterar la base de datos operativa `db`, compartir su
  volumen o su URL, ni formar parte del arranque por defecto del runtime.
- Toda evaluación de agentes DEBE combinar scorers deterministas sobre los
  contratos estructurados de triaje con `LLM-as-a-Judge` parametrizado mediante
  `GEMINI_JUDGE_MODEL`. Los veredictos del juez NO sustituyen las métricas
  exactas ni el respaldo determinista; el modelo del juez se configura sólo en
  el plano de evaluación y nunca en `src/domain/` ni `src/application/`.
- La lógica de evaluación DEBE tener pruebas unitarias 100% offline en
  `tests/`, con dobles de prueba para el proveedor LLM y para cualquier
  servicio externo; no se admiten red, credenciales, cuota ni contenedores
  reales en esas pruebas. La ejecución contra la plataforma de evaluación es
  una verificación separada y reproducible, no parte de la suite de aceptación
  por defecto.
- Las métricas, el juez y los datasets DEBEN auditarse periódicamente contra
  juicio humano; la periodicidad, la muestra revisada y sus resultados DEBEN
  quedar registrados en los artefactos de evaluación. Un cambio de dataset,
  scorer o modelo del juez DEBE conservar la comparabilidad con la línea base
  determinista o declarar explícitamente la ruptura.

**Rationale**: separar la evaluación del núcleo permite medir la calidad del
agente sin introducir dependencias ni IO en el producto, y hace que la evidencia
sobre su superioridad sea reproducible y verificable en lugar de anecdótica.

## Restricciones Adicionales

- Fronteras de importación permitidas por capa:

  | Capa | Puede importar | No puede importar |
  | --- | --- | --- |
  | `src/domain/` | biblioteca estándar pura (`datetime`, `typing`, etc.) | `src/application/`, `src/adapters/`, frameworks, IO, SDKs de LLM, `langchain`, `langchain-google-genai`, `langgraph`, MCP, `mlflow` |
  | `src/application/` | `src/domain/`, biblioteca estándar | `src/adapters/`, frameworks, SQL, `mlflow` |
  | `src/adapters/inbound/` | `src/application/`, `src/domain/`, su framework | reglas de negocio propias, `mlflow` o herramientas de evaluación |
  | `src/adapters/outbound/` | `src/application/` (puertos), `src/domain/`, su motor | reimplementar reglas deterministas del dominio; contaminar `src/domain/` o `src/application/` |
  | `evals/` | contratos públicos del producto, `mlflow`, datasets y scorers propios | modificar `src/`, reimplementar reglas de negocio, tocar la base operativa `db` o convertirse en dependencia del producto |

- Esta constitución describe el estado objetivo. Cuando el repositorio aún no lo
  alcance, la brecha se registra como deuda explícita; no constituye una
  excepción permanente ni autoriza atajos.
- Las decisiones citadas por esta constitución (ADR-001, ADR-002, ADR-003,
  ADR-006, ADR-007) DEBEN estar publicadas en `docs/adr/`. Mientras un ADR
  citado no exista, su contenido normativo es el de esta constitución. ADR-006
  reemplaza parcialmente la exclusividad del triaje por reglas literales;
  conserva el dominio puro, el respaldo determinista y la arquitectura
  hexagonal. ADR-007 sitúa la evaluación en `evals/` y en contenedores
  `profiles: ["eval"]`, sin acoplar el núcleo ni alterar la base operativa.
- No hay CI configurado: la verificación es manual mediante los comandos
  documentados. La ausencia de CI no relaja ninguna puerta de calidad.
- `AGENTS.md` es el registro operativo (comandos, estado, trampas conocidas) y
  DEBE actualizarse cuando cambien los comandos o el estado del repositorio; no
  puede contradecir esta constitución.

## Flujo de Desarrollo y Puertas de Calidad

1. Especificar el comportamiento en BDD antes de implementar; si el cambio altera
   arquitectura, stack o persistencia, emitir o actualizar el ADR primero.
2. Implementar respetando la dirección de dependencias sin duplicar reglas
   deterministas fuera de `src/domain/`; los clasificadores con IA viven sólo en
   `src/adapters/outbound/`, implementan `TriageClassifierPort` y conservan el
   respaldo determinista.
3. Verificar antes de cerrar el cambio, como mínimo:
   - `uv run ruff check src/`
   - `uv run pytest -v`
   - `uv run python -m src.domain.sla_calculator` y
     `uv run python -m src.domain.triage_rules` cuando se toquen `models.py`,
     `sla_calculator.py` o `triage_rules.py`.
   - La suite de evaluación, cuando el cambio afecte a clasificadores, scorers
     o datasets, se ejecuta sólo contra los contenedores `profiles: ["eval"]`,
     nunca contra la base operativa `db`.
4. Revisar el cambio contra esta constitución: fronteras intactas, dominio puro,
   reglas deterministas sólo en el dominio, clasificadores con IA sólo salientes,
   fallback garantizado, pruebas offline con dobles, evaluación confinada a
   `evals/` con scorers deterministas y juez parametrizado, contenedores de
   evaluación aislados de `db`, auditoría humana registrada, dependencias
   justificadas, ADR cuando corresponda, pruebas trazables y `AGENTS.md`
   sincronizado.
5. Los artefactos normativos (constitución, ADRs y specs) se redactan en español,
   igual que el resto de la documentación del repositorio.

Una excepción a cualquier puerta SOLO es válida mediante ADR y enmienda de esta
constitución, con alcance y fecha de expiración documentados.

## Governance

- Esta constitución prevalece sobre cualquier otra práctica o documento del
  repositorio. Ante conflicto, se ajusta el documento subordinado; `AGENTS.md` se
  actualiza para reflejar la decisión.
- **Procedimiento de enmienda**: toda enmienda DEBE (1) motivar el cambio y su
  impacto en principios y puertas, (2) incluir el ADR correspondiente si altera
  arquitectura, stack o persistencia, (3) actualizar en el mismo cambio las
  pruebas y documentos afectados, (4) incrementar la versión según la política
  semántica y (5) registrar la fecha de enmienda. El Sync Impact Report es
  material temporal de revisión y se elimina antes de confirmar el cambio.
- **Versionado semántico**: MAJOR por eliminación o redefinición incompatible de
  principios o reglas de gobernanza; MINOR por nuevo principio, sección o
  expansión material de una guía existente; PATCH por aclaraciones, correcciones
  de redacción o refinamientos no semánticos.
- **Revisión de cumplimiento**: cada cambio se revisa contra los seis
  principios. Un cambio que no cumpla las puertas de calidad no se integra. Al
  cierre de cada hito del roadmap vigente se revisa la vigencia de esta
  constitución y se enmienda si el estado objetivo ya se alcanzó o cambió.
- Toda infracción detectada se corrige en el cambio que la introdujo; si no es
  posible, se registra como deuda con su ADR y su fecha de resolución.

**Version**: 2.1.0 | **Ratified**: 2026-11-22 | **Last Amended**: 2026-12-06
