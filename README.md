# 🛡️ Vigía — Anticorrupción Estatal

**Sistema de monitoreo ciudadano sobre datos abiertos de contratación pública (SECOP II)**

Vigía descarga, analiza y califica contratos del Estado colombiano usando datos abiertos de [SECOP II (datos.gov.co)](https://www.datos.gov.co), detectando automáticamente **15 patrones de irregularidad** que incluyen fraccionamiento de contratos, valores atípicos, conflictos de interés, empresas de fachada, ventanas de licitación sospechosamente cortas, y más.

---

## 📂 Estructura del proyecto

```
├── analizar.py                    # ⭐ Análisis masivo en un comando: descarga/importa → 20 reglas → reportes CSV
├── main.py                        # Ingesta incremental de contratos SECOP II (Socrata API)
├── estadisticas.py                # Consultas rápidas de verificación sobre la base local
├── analyze_irregularities.py      # Análisis exploratorio de patrones de irregularidad
├── backend/
│   ├── api.py                     # API REST (FastAPI) — dashboard + motor de alertas
│   ├── db.py                      # Esquema, migraciones y normalización de registros SECOP
│   ├── irregularity_engine.py     # Motor de detección: 20 reglas de riesgo + puntaje combinado
│   ├── importer.py                # Importación masiva de CSV/JSON propios o exportados de datos.gov.co
│   ├── reports.py                 # Priorización, rankings y exportación CSV
│   ├── casos.py                   # Agrupa alertas en casos, mide solidez y arma la ruta de denuncia
│   ├── legal.py                   # Normas, documentos a pedir y autoridad competente por regla
│   ├── docgen.py                  # Genera peticiones y denuncias en Word (.docx) y paquetes .zip
│   ├── demo_data.py               # Contratos sintéticos con anomalías plantadas (pruebas / demo)
│   ├── enrich_rues.py             # Enriquecimiento con datos de RUES (Cámara de Comercio)
│   ├── ingest_procesos.py         # Ingesta de procesos SECOP II (ventanas de licitación)
│   └── requirements.txt          # Dependencias Python
├── frontend/
│   ├── index.html                 # Dashboard — interfaz de expediente digital
│   ├── apps.js                    # Lógica del dashboard (Chart.js + fetch a la API)
│   └── styles.css                 # Estilos (tema gaceta/expediente oficial)
├── tests/                         # Pruebas automáticas (pytest)
└── .gitignore
```

## ⚡ Análisis automático de muchos contratos

Vigía está pensado para que **no tengas que revisar contratos uno por uno**:

1. **Descarga automática**: al arrancar la API, si la base está vacía descarga los últimos 30 días de SECOP II y los analiza. Luego repite la sincronización **cada 6 horas** (configurable con `VIGIA_AUTO_SYNC_HOURS`; `0` la apaga).
2. **Análisis en lote**: las 20 reglas recorren toda la base en streaming. Referencia: ~10 s para 200.000 contratos en un equipo normal.
3. **Puntaje combinado**: cada contrato recibe un puntaje 0–100 (`100·(1 − Π(1 − sᵢ/100))`), así muchas alertas leves no superan a una crítica.
4. **Cola de revisión**: los contratos se ordenan por **prioridad = riesgo × log10(valor)**: primero lo que es riesgoso *y* caro.
5. **Reportes listos para Excel**: CSV con separador `;` y la explicación de cada hallazgo.

### Desde la línea de comandos (sin navegador)

```bash
# Descargar lo nuevo de SECOP II, analizar y generar reportes en reportes/<fecha>/
python analizar.py

# Primera vez: últimos 90 días de un departamento
python analizar.py --dias 90 --departamento "Antioquia"

# Analizar tus propios archivos (CSV exportados de datos.gov.co, separador , o ;, o JSON)
python analizar.py --importar mis_contratos/*.csv --sin-descarga

# Probar sin internet con 50.000 contratos sintéticos
python analizar.py --demo 50000 --sin-descarga --db-path demo.db
```

Archivos generados: `contratos_prioritarios.csv` (riesgo alto/crítico con hallazgos explicados), `todos_con_alertas.csv`, `ranking_proveedores.csv`, `ranking_entidades.csv`, `resumen.txt` y `resumen.json`.

Para que corra solo todos los días sin la API, prográmalo con cron (Linux/macOS) o el Programador de tareas (Windows), por ejemplo:

```bash
0 6 * * * cd /ruta/Anticorrupcion_estatal && python analizar.py >> analisis.log 2>&1
```

### Desde el dashboard

- **Revisar primero**: los 15 contratos con mayor prioridad y sus hallazgos; clic para ver el detalle.
- **Proveedores / Entidades en riesgo**: rankings por contratos de riesgo alto y valor comprometido (clic para filtrar).
- **Filtros** por nivel de riesgo, regla y orden (prioridad, puntaje, valor, fecha).
- **Importar archivo**: sube un CSV/JSON y se analiza automáticamente.
- **Actualizar SECOP**: sincroniza con barra de progreso real.
- **Exportar CSV** en cada sección, respetando los filtros activos.

## 📨 De la alerta a la petición radicada

Vigía no se queda en las alertas: las agrupa en **casos** y te entrega los documentos para radicar.

- **Caso** = todos los contratos con hallazgos entre una entidad y un proveedor. Las empresas que comparten representante legal se agrupan en un solo caso de “red de proveedores”.
- **Solidez de la evidencia**:
  - **fuerte**: un hecho verificable en el dato, como pagos mayores al valor del contrato, fraccionamiento, representante legal compartido o una ejecución imposible;
  - **media**: un patrón estadístico;
  - **débil**: contexto que, si hay hallazgos más sólidos, no se incluye en los documentos.
- **Ruta recomendada** para cada caso:
  1. **Derecho de petición a la entidad**: pide los soportes del contrato (art. 23 de la Constitución, Ley 1755 de 2015, Ley 1712 de 2014). La entidad tiene **10 días hábiles** para responder; la plataforma calcula la fecha con los festivos de Colombia.
  2. **Órgano de control**, según el tipo de hallazgo:
     - **Contraloría** (control fiscal: dinero mal pagado o sobrecostos). Para alcaldías y gobernaciones, la contraloría territorial;
     - **Procuraduría** (faltas disciplinarias: fraccionar, saltarse la modalidad, Ley de Garantías);
     - **Fiscalía**, solo con evidencia fuerte.

     Con evidencia fuerte se puede radicar en paralelo con la petición; en los demás casos, después de la respuesta de la entidad.
  3. Si la entidad no responde a tiempo, procede la **tutela** por violación del derecho de petición. La **personería municipal** orienta gratis.
- **Documentos Word (.docx)** generados por caso:
  - petición a la entidad;
  - solicitud a la Contraloría;
  - queja a la Procuraduría;
  - denuncia a la Fiscalía, cuando aplica.

  Todos incluyen hechos, normas, peticiones concretas y un anexo con los contratos y sus enlaces de SECOP II. Están redactados como **solicitud de verificación, no como acusación**.

### Cómo obtenerlos

- **Dashboard** → sección **«Casos listos para radicar»**: llena tus datos una vez (se guardan solo en tu navegador) y descarga cada documento, o todos en un `.zip`.
- **Línea de comandos**: `python analizar.py` deja en `reportes/<fecha>/casos_para_radicar/` lo siguiente:
  - `00_GUIA_DE_RADICACION.docx`;
  - una carpeta por caso con sus documentos y un `LEEME.txt`;
  - `seguimiento.csv`, para anotar radicados y respuestas.

  Opciones: `--casos 30` cambia cuántos casos se preparan; `--solo-fuertes` prepara solo los de evidencia fuerte.

Para que los documentos salgan con tus datos, crea `peticionario.json` en la carpeta del proyecto. El archivo está en `.gitignore` para que no se suba:

```json
{"nombre": "Tu nombre", "cedula": "123456789", "ciudad": "Medellín", "correo": "tu@correo.com", "direccion": "Calle 1 # 2-3", "telefono": "3000000000"}
```

> **Antes de radicar**, abre un enlace de SECOP II del anexo y confirma en dos minutos que el valor, las fechas y el proveedor coinciden. Las alertas pueden venir de errores de registro. Afirmar delitos sin pruebas puede constituir injuria o calumnia; por eso los documentos piden información y verificación. Esta orientación no reemplaza la asesoría jurídica.

### Calibrar las reglas sin tocar código

Crea un JSON y apunta a él con `VIGIA_RULES_CONFIG=/ruta/reglas.json`:

```json
{
  "rules": {
    "R3_FIRMA_FIN_SEMANA": {"enabled": false},
    "R13_DESAJUSTE_GEOGRAFICO": {"score_factor": 0.5}
  },
  "umbral_directa_alto": 300000000,
  "ley_garantias": [{"desde": "2026-01-31", "hasta": "2026-06-21", "eleccion": "Presidencial 2026"}]
}
```

### Variables de entorno

| Variable | Uso | Defecto |
|---|---|---|
| `SECOP_DB_PATH` | Ruta de la base SQLite | `backend/secop.db` |
| `SECOP_KEY_ID` / `SECOP_KEY_SECRET` | Credenciales Socrata (más cuota) | — |
| `VIGIA_AUTO_SYNC_HOURS` | Frecuencia de sincronización automática | `6` |
| `VIGIA_INITIAL_DAYS` | Días a descargar con base vacía | `30` |
| `VIGIA_RULES_CONFIG` | JSON de calibración de reglas | — |
| `VIGIA_DISABLE_BACKGROUND` | `1` desactiva tareas en segundo plano | — |

### Pruebas

```bash
pip install -r backend/requirements.txt -r requirements-dev.txt
python -m pytest tests -q
```

## 🚀 Instalación y uso

### 1. Requisitos previos

- **Python 3.10+**
- **pip**

### 2. Instalar dependencias

```bash
pip install -r backend/requirements.txt
```

### 3. Ingesta de datos (contratos SECOP II)

```bash
# Primera corrida — trae los últimos 90 días por defecto
python main.py

# Corrida incremental (usa el último cutoff guardado)
python main.py

# Forzar desde una fecha específica
python main.py --since 2026-01-01

# Filtrar por departamento
python main.py --departamento "Antioquia"
```

> **Nota sobre credenciales**: El script funciona sin credenciales, pero con límites de tasa más bajos. Para mayor velocidad, crea un API Key gratuito en [Socrata](https://datos.gov.co) y expórtalo:
> ```bash
> export SECOP_KEY_ID="tu_key_id"
> export SECOP_KEY_SECRET="tu_key_secret"
> ```

### 4. (Opcional) Ingesta de procesos y enriquecimiento RUES

```bash
# Descargar procesos de licitación (habilita regla R15)
python backend/ingest_procesos.py

# Enriquecer proveedores con datos de Cámara de Comercio (habilita regla R14)
python backend/enrich_rues.py
```

### 5. Levantar la API y el dashboard

```bash
cd backend
uvicorn api:app --reload --port 8001
```

Luego abre en el navegador: **http://127.0.0.1:8001**

### 6. Ejecutar escaneo de irregularidades

Una vez con datos cargados, ejecuta el escaneo completo vía API:

```bash
curl -X POST http://127.0.0.1:8001/api/scan/run
```

O accede a la documentación interactiva: **http://127.0.0.1:8001/docs**

---

## 🔍 Reglas de detección de irregularidades (20 reglas)

| ID | Regla | Severidad | Qué detecta |
|----|-------|-----------|-------------|
| R1 | Fraccionamiento | 🔴 Alta | Mismo proveedor + entidad con >3 contratos en 30 días (mínima cuantía / directa) |
| R2 | Valor atípico en directa | 🔴 Alta | Contratación directa con valores > $500M o > percentil 95 |
| R3 | Firma en fin de semana | 🟡 Baja | Contratos firmados sábado o domingo |
| R4 | Concentración proveedor | 🔴 Alta | Proveedor con >10 contratos en la misma entidad |
| R5 | Anomalía de fechas | 🔴 Crítica | Fecha de inicio anterior a la firma |
| R6 | Valor redondo | 🟡 Baja | Contratos >$50M con valor exacto en millones |
| R7 | Outlier estadístico | 🟠 Media | Valor >3 desviaciones estándar para su modalidad/departamento |
| R8 | Adición de tiempo | 🔴 Alta | Contratos con >180 días adicionados |
| R9 | Pago adelantado | 🟠 Media | Contratos con anticipos habilitados |
| R10 | Objeto genérico | 🔴 Alta | Objeto del contrato <30 caracteres con valor >$10M |
| R11 | Carrusel de contratación | 🔴 Alta | Proveedor con contratos en ≥5 entidades diferentes |
| R12 | Ejecución corta + valor alto | 🔴 Crítica | Contratos >$100M con <30 días de ejecución |
| R13 | Desajuste geográfico | 🟠 Media | Contratista domiciliado fuera de la región de la entidad |
| R14 | Empresa nueva | 🔴 Crítica | Empresa creada <6 meses antes de obtener el contrato (requiere RUES) |
| R15 | Ventana de licitación corta / oferente único | 🔴 Crítica | ≤3 días entre publicación y cierre, o un solo oferente en proceso competitivo (requiere Procesos) |
| R16 | Pagos mayores al valor | 🔴 Crítica | El valor pagado supera el valor del contrato |
| R17 | Representante legal compartido | 🔴 Alta | Proveedores distintos con el mismo representante legal en la misma entidad |
| R18 | Contratos simultáneos | 🟠 Media/Alta | Persona natural con 3+ contratos cuyas ejecuciones se traslapan |
| R19 | Ley de Garantías | 🟠 Media | Contratación directa durante la restricción de la Ley 996 de 2005 (verificar excepciones) |
| R20 | Objeto repetido en ráfaga | 🟠 Media | 3+ contratos con objeto idéntico en 60 días en la misma entidad |

Cambios de calibración frente a la versión anterior (menos falsos positivos): R4 también detecta proveedores con ≥40% del valor de la entidad; R5 distingue errores leves de "hechos cumplidos" (>30 días); R7 usa mediana/MAD sobre log10(valor) en lugar de media+3σ; R9 y R13 bajan a severidad baja/media (anticipos y proveedores de Bogotá son comunes); R11 solo cuenta contratación directa.

---

## 🌐 API Endpoints principales

| Método | Ruta | Descripción |
|--------|------|-------------|
| GET | `/api/health` | Estado de la conexión a la BD |
| GET | `/api/stats/summary` | Resumen general (con filtros) |
| GET | `/api/stats/top-entidades` | Top entidades por número de contratos |
| GET | `/api/stats/top-proveedores` | Top proveedores por número de contratos |
| GET | `/api/stats/modalidades` | Distribución por modalidad |
| GET | `/api/stats/timeline` | Serie de tiempo de contratos |
| GET | `/api/contratos` | Listado paginado de contratos |
| GET | `/api/contratos/{id}` | Detalle de un contrato |
| GET | `/api/contratos/{id}/alertas` | Alertas de un contrato específico |
| GET | `/api/stats/irregularidades` | Resumen de alertas detectadas |
| POST | `/api/scan/run` | Ejecutar escaneo completo (`?background=true` para segundo plano) |
| POST | `/api/ingest/run` | Descargar de SECOP II y analizar, en segundo plano |
| POST | `/api/import` | Subir CSV/JSON de contratos y analizarlos |
| GET | `/api/jobs/actual` | Progreso de la sincronización/análisis en curso |
| GET | `/api/riesgo/contratos` | Cola de revisión priorizada (con alertas) |
| GET | `/api/riesgo/proveedores` | Ranking de proveedores por riesgo |
| GET | `/api/riesgo/entidades` | Ranking de entidades por riesgo |
| GET | `/api/reglas` | Catálogo de reglas y alertas por regla |
| GET | `/api/export/contratos.csv` | Exportar contratos con hallazgos (filtros `nivel`, `regla`, `orden`) |
| GET | `/api/export/proveedores.csv` / `entidades.csv` | Exportar rankings |
| GET | `/api/casos` | Casos agrupados con solidez, resumen y autoridades (filtro `solidez_min`) |
| GET | `/api/casos/{id}` | Detalle del caso: hallazgos, normas, contexto y ruta de radicación |
| POST | `/api/casos/{id}/documento` | Word para radicar (`tipo`: `peticion_entidad`, `solicitud_contraloria`, `solicitud_procuraduria`, `solicitud_fiscalia`, `solicitud_transparencia`) |
| POST | `/api/casos/paquete` | ZIP con guía, documentos por caso y seguimiento |
| GET | `/api/departamentos` | Lista de departamentos |
| GET | `/api/municipios` | Lista de municipios (filtrable por depto) |
| GET | `/api/enriquecimiento/status` | Estado de enriquecimiento RUES y procesos |

Todos los endpoints aceptan filtros: `q` (entidad, proveedor, NIT, id u objeto), `departamento`, `municipio`, `modalidad`, `fecha_inicio`, `fecha_fin`. `/api/contratos` además acepta `nivel`, `regla` y `orden`.

---

## 📊 Fuentes de datos

- **SECOP II — Contratos Electrónicos**: Dataset `jbjy-vk9h` en [datos.gov.co](https://www.datos.gov.co/resource/jbjy-vk9h)
- **SECOP II — Procesos de Contratación**: Dataset `p6dx-8zbt` en [datos.gov.co](https://www.datos.gov.co/resource/p6dx-8zbt)
- **RUES**: [Registro Único Empresarial y Social](https://www.rues.org.co) — consulta pública de matrículas mercantiles

---

## ⚖️ Disclaimer

> Vigía es un prototipo de monitoreo ciudadano sobre datos abiertos de SECOP II. Las cifras mostradas provienen directamente del dataset público y **no constituyen una acusación** sobre ninguna entidad o proveedor. Las alertas señalan **patrones estadísticos** que ameritan verificación humana.

---

## 📜 Licencia

MIT

