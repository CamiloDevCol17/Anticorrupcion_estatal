# 🛡️ Vigía — Anticorrupción Estatal

**Sistema de monitoreo ciudadano sobre datos abiertos de contratación pública (SECOP II)**

Vigía descarga, analiza y califica contratos del Estado colombiano usando datos abiertos de [SECOP II (datos.gov.co)](https://www.datos.gov.co), detectando automáticamente **23 patrones de irregularidad** que incluyen fraccionamiento de contratos, valores atípicos, conflictos de interés, empresas de fachada, ventanas de licitación sospechosamente cortas, contratistas sancionados, contratación en Ley de Garantías, y más. Cada alerta cita la norma que la sustenta, y cada contrato tiene una **línea de tiempo** construida en vivo con su expediente de SECOP II.

---

## 📂 Estructura del proyecto

```
├── analizar.py                    # ⭐ Análisis masivo en un comando: descarga/importa → 23 reglas → reportes CSV
├── revisar.py                     # ⭐ Revisión automática de los documentos de uno o muchos contratos
├── main.py                        # Ingesta incremental de contratos SECOP II (Socrata API)
├── estadisticas.py                # Consultas rápidas de verificación sobre la base local
├── analyze_irregularities.py      # Análisis exploratorio de patrones de irregularidad
├── backend/
│   ├── api.py                     # API REST (FastAPI) — dashboard + motor de alertas
│   ├── db.py                      # Esquema, migraciones y normalización de registros SECOP
│   ├── irregularity_engine.py     # Motor de detección: 23 reglas de riesgo + puntaje combinado
│   ├── importer.py                # Importación masiva de CSV/JSON propios o exportados de datos.gov.co
│   ├── reports.py                 # Priorización, rankings y exportación CSV
│   ├── casos.py                   # Agrupa alertas en casos, mide solidez y arma la ruta de denuncia
│   ├── legal.py                   # Normas, documentos a pedir y autoridad competente por regla y por señal
│   ├── expediente.py              # Expediente en vivo del contrato: línea de tiempo y señales (garantías, ejecución, supervisor…)
│   ├── registros.py               # Copia local de sanciones: SIRI (Procuraduría) y multas publicadas en SECOP
│   ├── docgen.py                  # Genera peticiones y denuncias en Word (.docx) y paquetes .zip
│   ├── revision.py                # Lee los documentos del contrato (PDF/Word/Excel/ZIP) y busca irregularidades
│   ├── revision_ia.py             # Análisis profundo opcional de los documentos con IA (Claude)
│   ├── secop_docs.py              # Intento de descarga automática de documentos desde SECOP II
│   ├── seguimiento.py             # Estado de cada caso, radicados, vencimientos e historial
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
2. **Análisis en lote**: las 23 reglas recorren toda la base en streaming. Referencia: ~10 s para 200.000 contratos en un equipo normal.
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

El dashboard está ordenado en pestañas que siguen el trabajo: **① Contratos en riesgo → ② Revisar en lote → ③ Casos y denuncias**, más **Todos los contratos** y **Estadísticas** (rankings y gráficas). Cada pestaña muestra un contador (contratos de riesgo alto, avance del lote, casos activos) y queda en la dirección (`#lote`, `#casos`…), así que al recargar vuelves a la misma.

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


## 🚨 Revisar cientos de contratos sin descargarlos uno por uno

En el dashboard, el recuadro **«Revisión en lote»** hace todo solo, contrato por contrato (empezando por los de mayor riesgo):

1. trae los documentos de SECOP II,
2. los lee, **incluidos los escaneados** (OCR local y gratuito),
3. corre las verificaciones automáticas,
4. hace el **análisis profundo con IA gratuita** (Gemini, Mistral…) y comprueba cada cita contra los documentos,
5. deja lista la **denuncia anónima** de cada contrato con hallazgos.

Al terminar, **«Descargar denuncias (ZIP)»** te da un PDF por autoridad y contrato, un `indice.csv` con a quién enviar cada uno (correo y asunto) y una guía para enviarlos sin revelar tu identidad. Si la cuota gratuita de IA se agota, el lote sigue con las verificaciones automáticas y la IA se repite después desde cada revisión.

Desde la terminal:

```bash
# Los 50 contratos de mayor riesgo de Antioquia que aún no tienen revisión, con IA gratis y denuncias en PDF
python revisar.py --lote 50 --departamento Antioquia --ia --denuncias
# Toda la base, incluidos los de riesgo medio
python revisar.py --lote 200 --nivel critico,alto,medio --ia --denuncias --salida denuncias
```

### Configuración en Windows (una sola vez)

```powershell
# 1. Librerías de Python (OCR, PDF de denuncias)
python -m pip install -r backend/requirements.txt
# 2. Lector de escaneos (Tesseract). El idioma español se descarga solo la primera vez
winget install --id UB-Mannheim.TesseractOCR
```

3. **IA gratuita**: crea una clave gratis de Google Gemini en [aistudio.google.com/apikey](https://aistudio.google.com/apikey) (no pide tarjeta) y pégala en el dashboard, en la pestaña **«Revisar en lote» → «IA gratuita y lector de escaneos»**. Queda guardada en el archivo `.env` de tu computador (no se sube a GitHub). Para tener respaldo cuando se agote la cuota diaria, agrega también una clave de [Mistral](https://console.mistral.ai/api-keys) (plan «Experiment», gratis). Groq y [Ollama](https://ollama.com) (modelo local, sin internet) también funcionan.

**Modelos de IA.** Vigía no depende de un nombre de modelo fijo: consulta a cada servicio qué modelos ofrece a tu clave y usa el mejor disponible (en Gemini, el «flash» más reciente; en Mistral, «medium»). Si Google retira un modelo, como pasó con `gemini-2.5-flash` en diciembre de 2026, Vigía salta al siguiente sin que tengas que cambiar nada. Si quieres fijar uno, usa `VIGIA_GEMINI_MODELO` (ver variables de entorno).

> Los planes gratuitos cambian sin aviso y algunos usan lo que les envías para entrenar sus modelos: los documentos de SECOP II son públicos, pero no subas datos personales. Las cuotas gratuitas alcanzan para decenas de contratos al día por servicio; con varios servicios conectados Vigía pasa al siguiente cuando uno se agota.

### Denuncia anónima de cada contrato

Al final de cada contrato (en su detalle y en su revisión) aparece **«Denunciar este contrato (anónimo)»**:

- **A quién**: Procuraduría (faltas disciplinarias), Contraloría General o la contraloría territorial (detrimento patrimonial), Fiscalía (si hay hallazgos graves), Personería y Secretaría de Transparencia, con el motivo, correo, web y teléfono de cada una. Las recomendadas se marcan según los hallazgos.
- **PDF anónimo** por autoridad, **redactado en primera persona** para que lo lea un funcionario: cada hecho dice «lo que encontré», la **cita textual** (documento y página) y, cuando el documento es PDF o imagen, un **pantallazo de la página con el texto resaltado**; luego las normas, la solicitud concreta, los documentos a requerir, las preguntas para la entidad y el enlace al proceso en SECOP II. No incluye ningún dato tuyo.
- **Correo ya escrito**: botón que abre tu programa de correo con destinatario, asunto y texto; o copiar el texto.

Las quejas anónimas se tramitan cuando traen hechos concretos y pruebas (Ley 24 de 1992, art. 27; Ley 190 de 1995, art. 38; Ley 906 de 2004, art. 69): por eso el PDF lleva las citas. Envíalas desde un correo creado solo para esto, **lee cada PDF antes de enviarlo** y, si una autoridad no tiene correo en la lista, usa el formulario de su sitio web. Los canales están en `backend/destinatarios.json`, que puedes corregir o ampliar (por ejemplo con la contraloría de tu municipio).

## 🔎 Revisión automática de los documentos del contrato

Leer estudios previos, pliegos, evaluaciones e informes técnicos toma horas. Vigía lo hace por ti: en cualquier contrato (cola de revisión, tabla o caso) pulsa **«Revisión automática de documentos»**, sube los archivos que descargaste de SECOP II (PDF, Word, Excel o un ZIP con todo) o marca **«traerlos de SECOP II automáticamente»**, y recibes la lista de irregularidades con **la cita textual, el documento y la página**, la norma relacionada y la pregunta para hacerle a la entidad.

Verificaciones automáticas (sin costo, sin internet):

| Hallazgo | Qué revisa |
|---|---|
| Contrato por encima del presupuesto oficial o del CDP | Montos de estudios previos, pliego y CDP contra el valor del contrato |
| Valor del contrato distinto al registrado | Valor escrito en el contrato vs. SECOP II |
| Adiciones > 50 %, modificaciones sucesivas | Otrosíes, adiciones y prórrogas (art. 40 Ley 80) |
| Anticipo > 50 %, garantía de cumplimiento < 10 % | Cláusulas del pliego y del contrato |
| Planeación posterior a la firma | Estudios previos, CDP o análisis del sector fechados después del contrato |
| Acta de inicio antes de la firma, garantía tardía, informes antes del inicio | Coherencia de fechas |
| Marcas sin «o equivalente» | Especificaciones técnicas que pueden dirigir el proceso |
| Requisitos posiblemente restrictivos | Experiencia, indicadores financieros o domicilio desproporcionados |
| Oferente único, varias ofertas rechazadas | Informe de evaluación (¿eran requisitos subsanables?) |
| Informes de supervisión copiados, «a satisfacción» sin soportes | Similitud entre informes y ausencia de evidencias |
| Contratista que no coincide | NIT registrado vs. el que aparece en el contrato |
| Documentos faltantes | Lo que debería existir según la modalidad (estudios previos, CDP, evaluación, informes…) |

**Documentos escaneados.** Si un PDF no tiene texto (escaneo o foto), Vigía lo lee con OCR en tu computador (Tesseract, gratis y sin internet) y lo marca «leído con OCR». Ese texto alimenta las verificaciones, la IA y la comprobación de citas. Sin Tesseract instalado, la pantalla indica cómo instalarlo.

**Análisis profundo con IA (opcional).** La IA lee el expediente completo, contrasta los documentos entre sí, confirma o descarta las pistas automáticas y redacta los hallazgos con citas y preguntas. Hay tres formas:

0. **Gratis y automático con Gemini, Mistral, Groq u Ollama** (recomendado): ver «Configuración en Windows» arriba. Es la opción por defecto cuando hay una clave conectada. Si el expediente es muy grande para el modelo, se recortan primero los anexos más largos y se avisa.

1. **Gratis con tu plan de Claude (Pro, Max…), en claude.ai.** Después de la revisión automática, en el recuadro «Gratis con tu plan de Claude»:
   1. **Descargar expediente para Claude**: un archivo `.md` con las instrucciones, los datos del contrato, las pistas y el texto de todos los documentos página por página (más los escaneados, que se descargan aparte).
   2. Abre [claude.ai](https://claude.ai/new), adjunta esos archivos y escribe *«Analiza este expediente siguiendo las instrucciones del archivo»*.
   3. Copia la respuesta completa, pégala en Vigía y pulsa **Guardar análisis**.

   No necesita clave de API ni tiene costo adicional (consume el uso normal de tu plan). Un expediente de más de ~150 mil tokens puede no caber en una conversación: la pantalla lo advierte, y conviene revisar solo los documentos clave.

2. **Automático con la API de Anthropic (de pago, aparte de los planes de claude.ai).** Corre en segundo plano y el resultado queda guardado. En la terminal donde levantas el servidor:

   ```powershell
   ant auth login                         # inicia sesión en la consola de Claude (platform.claude.com), o bien:
   $env:ANTHROPIC_API_KEY="tu-clave"      # (setx ANTHROPIC_API_KEY "tu-clave" para dejarla fija)
   ```

   Costo orientativo con el modelo por defecto (`claude-opus-5-5`, US$4 por millón de tokens leídos y US$20 por millón escritos): un expediente de ~150 páginas cuesta del orden de **US$0,40–1**. La pantalla muestra el estimado antes y el costo real después. Puedes cambiar el modelo con `VIGIA_IA_MODELO` y el tope por revisión con `VIGIA_IA_MAX_TOKENS`.

**Pantallazos de cada cita.** Vigía guarda una copia de los PDF e imágenes originales de cada revisión (en `~/.vigia/originales`, identificados por su huella SHA-256) y con ella recorta la parte de la página donde aparece cada cita, con el texto resaltado. En la pantalla, el enlace **«📷 Ver en el documento»** junto a cada cita muestra ese recorte; en el PDF de la denuncia va debajo de la cita. Funciona también con escaneos (ubica el texto con OCR). Los documentos de Word y Excel no tienen pantallazo, y las revisiones hechas antes de esta función tampoco: repítelas para obtenerlos. Puedes borrar esa carpeta cuando quieras para liberar espacio (solo se pierden los pantallazos), o desactivar la copia con `VIGIA_GUARDAR_ORIGINALES=0`.

**Vigía comprueba cada cita de la IA** (por las dos vías) contra el texto de los documentos: marca ✓ las que encuentra (y corrige la página), ⚠ las que no aparecen textualmente, y avisa cuáles vienen de escaneos y hay que comprobar a ojo. **Las citas no encontradas no pasan a las peticiones**, y un hallazgo sin ninguna cita comprobable tampoco.

**Los hallazgos entran solos en tus documentos**: la petición a la entidad y las solicitudes a los órganos de control incluyen lo encontrado en la revisión documental (con sus citas) y las preguntas y documentos faltantes. También puedes descargar el **informe de revisión en Word** para anexarlo.

**En lote, desde la terminal:**

```bash
python revisar.py CO1.PCCNTR.123456 descargas/*.pdf        # un contrato
python revisar.py --carpeta expedientes                     # una subcarpeta por contrato (nombre = ID)
python revisar.py CO1.PCCNTR.123456 --secop --ia            # traer de SECOP II y analizar con IA (gratis si está conectada)
python revisar.py --lote 50 --ia --denuncias                # los 50 de mayor riesgo, de punta a punta
python revisar.py --carpeta expedientes --paquete           # dejar cada expediente listo para claude.ai (gratis con tu plan)
```

> La descarga automática desde SECOP II es **experimental**: SECOP puede pedir captcha o cambiar su página. Si falla, la pantalla lo dice y basta con subir los archivos descargados a mano. Las verificaciones automáticas buscan indicios en el texto: confirma cada cita en el documento original antes de usarla.

## 🗂️ Seguimiento de casos

Cada caso tiene un **estado** que tú controlas: *sin revisar → en revisión → petición radicada → respuesta recibida → radicado ante órgano de control → cerrado*, o **descartado** si es un falso positivo (desaparece de la lista principal y puedes verlo en el filtro «Descartados»).

- Al registrar la **fecha y el número de radicado**, Vigía calcula cuándo vence la respuesta en días hábiles con los festivos de Colombia (10 días ante la entidad para documentos; 15 ante otras autoridades) y te avisa de los **plazos vencidos** para que presentes tutela o escales el caso.
- Notas e **historial** de cada cambio.
- Barra **«Mi seguimiento»** con contadores clicables (en curso, radicados, vencidos, descartados) y exportación a CSV.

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
| `ANTHROPIC_API_KEY` | Activa el análisis automático con la API de Anthropic, de pago (o usa `ant auth login`). No hace falta para analizar en claude.ai con tu plan | — |
| `VIGIA_IA_MODELO` | Modelo de IA para la revisión documental | `claude-opus-5-5` |
| `VIGIA_IA_ESFUERZO` | Profundidad del análisis (`low`…`max`) | `high` |
| `VIGIA_IA_MAX_TOKENS` | Tope de tokens de entrada por revisión | `400000` |
| `VIGIA_DOCS_DATASET` | Dataset de datos.gov.co con enlaces a documentos de SECOP II | `dmgg-8hin` |
| `GEMINI_API_KEY` · `MISTRAL_API_KEY` · `GROQ_API_KEY` | Claves de IA gratuita (mejor guardarlas desde el dashboard, que las escribe en `.env`) | — |
| `VIGIA_IA_GRATIS_ORDEN` | Orden de los servicios gratuitos | `gemini,mistral,groq,ollama` |
| `VIGIA_GEMINI_MODELO` · `VIGIA_MISTRAL_MODELO` · `VIGIA_GROQ_MODELO` · `VIGIA_OLLAMA_MODELO` | Fijar los modelos (separados por coma para tener respaldo). Sin esta variable se elige solo el mejor disponible para tu clave | automático · automático · automático · el primero instalado |
| `VIGIA_GEMINI_MAX_TOKENS` | Tope de tokens de entrada por revisión con Gemini gratis (se reduce solo si el plan gratuito pide menos) | `200000` |
| `VIGIA_GUARDAR_ORIGINALES` | `0` no guarda copia de los PDF e imágenes originales (sin pantallazos) | `1` |
| `VIGIA_ORIGINALES_DIR` | Carpeta de los originales para los pantallazos | `~/.vigia/originales` |
| `VIGIA_IA_GRATIS` | `0` desactiva la IA gratuita | — |
| `VIGIA_OCR` | `0` desactiva el OCR | — |
| `VIGIA_TESSERACT` | Ruta de `tesseract.exe` si no está en el lugar habitual | — |
| `VIGIA_OCR_MAX_PAGINAS` · `VIGIA_OCR_DPI` | Páginas máximas por documento a leer con OCR · resolución | `150` · `200` |
| `VIGIA_LOTE_PAUSA` | Segundos entre contratos del lote (para no saturar SECOP II) | `3` |
| `VIGIA_PROCESOS` | `0` no descarga los procesos de licitación de los contratos nuevos al pulsar «Actualizar SECOP» | — |
| `VIGIA_REGISTROS` | `0` no descarga los registros de sanciones (SIRI y multas) antes de analizar | — |
| `VIGIA_REGISTROS_DIAS` | Días que dura la copia local de los registros de sanciones antes de volver a descargarla | `7` |
| `VIGIA_EXPEDIENTE_HORAS` | Horas que se reutiliza el expediente en vivo de un contrato antes de volver a consultarlo | `12` |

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

**Desde el navegador no hace falta nada de esto**: el botón «Actualizar SECOP» del dashboard descarga los contratos nuevos, sus procesos de licitación (R15) y los registros de sanciones (R21 y R22), y luego analiza todo, mostrando el progreso de cada paso. Con 210.000 contratos tarda menos de un minuto. Los comandos de abajo son la alternativa desde la consola.

```bash
# Descargar los procesos de licitación de tus contratos (habilita regla R15).
# Solo pide los que faltan y solo los que tienen convocatoria pública (la directa y el régimen especial,
# más del 90 % de los contratos, no tienen ventana de ofertas): 20.000 contratos en unos 10 segundos.
# Si se interrumpe (Ctrl+C), se vuelve a ejecutar y sigue. --hilos N cambia las consultas simultáneas (4).
# Al terminar vuelve a analizar los contratos solo (no hace falta el servidor; --sin-analizar lo omite).
python backend/ingest_procesos.py
# --refrescar vuelve a pedir también los que ya tienes; --todo baja el dataset completo (más de 9 millones de filas, horas)

# Enriquecer proveedores con datos de Cámara de Comercio (habilita regla R14)
python backend/enrich_rues.py

# Descargar los registros de sanciones (habilita R21 y R22; también se hace solo antes de cada análisis)
python backend/registros.py            # --forzar para descargar aunque la copia sea reciente
```

> Si ya tenías procesos descargados con una versión anterior, pulsa «Actualizar SECOP» (o ejecuta `python backend/ingest_procesos.py`): se vuelven a pedir solo los procesos guardados con la versión vieja, que leía mal la fecha de cierre y el número de oferentes (por eso R15 casi no se activaba). La columna nueva `orden_entidad` (nacional/territorial, usada por R23) se completa sola la primera vez que arranca la API: unos segundos, con un mensaje en la consola.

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

## 🔍 Reglas de detección de irregularidades (23 reglas)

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
| R10 | Objeto genérico o vago | 🔴 Alta / 🟠 Media | Objeto <30 caracteres con valor >$10M (alta), u objeto vago tipo «apoyo a la gestión» sin detalle técnico para más de $100M (media) |
| R11 | Carrusel de contratación | 🔴 Alta | Proveedor con contratos en ≥5 entidades diferentes |
| R12 | Ejecución corta + valor alto | 🔴 Crítica | Contratos >$100M con <30 días de ejecución |
| R13 | Desajuste geográfico | 🟠 Media | Contratista domiciliado fuera de la región de la entidad |
| R14 | Empresa nueva | 🔴 Alta / 🟠 Media | Empresa matriculada <6 meses (alta) o 6–12 meses (media) antes del contrato; la ley permite acreditar la experiencia de los socios (requiere RUES) |
| R15 | Ventana de licitación corta / oferente único | 🔴 Crítica / 🟠 Media | Cierre el mismo día de la publicación o ≤3 días en procesos que no son de mínima cuantía (en mínima basta 1 día hábil); un solo oferente es indicio, no ilegal (requiere Procesos) |
| R16 | Pagos mayores al valor | 🔴 Crítica | El valor pagado supera el valor del contrato |
| R17 | Representante legal compartido | 🟠 Media | Proveedores distintos con el mismo representante legal en la misma entidad: posible colusión si compitieron en el mismo proceso (SIC) |
| R18 | Contratos simultáneos | 🟠 Media/Alta | Persona natural con 3+ contratos cuyas ejecuciones se traslapan |
| R19 | Ley de Garantías | 🟠 Media | Contratación directa (incluidos régimen especial e interadministrativos) en los 4 meses previos a la elección presidencial; excluye las excepciones del art. 33 y a las entidades sanitarias |
| R20 | Objeto repetido en ráfaga | 🟠 Media | 3+ contratos con objeto idéntico en 60 días en la misma entidad |
| R21 | Contratista con sanción disciplinaria | 🔴 Alta / 🟠 Media | El documento del contratista o de su representante legal aparece en el SIRI con destitución (inhabilita 5 años) o inhabilidad vigente al firmar (requiere registros) |
| R22 | Multas reiteradas | 🔴 Alta / 🟠 Media | 2 o más multas o sanciones publicadas en SECOP en los 3 años previos a la firma; 5 o más inhabilitan (art. 90 Ley 1474) (requiere registros) |
| R23 | Convenio interadministrativo en periodo electoral | 🟠 Media | Entidad territorial que firma un contrato o convenio interadministrativo con recursos en los 4 meses previos a cualquier elección (parágrafo art. 38 Ley 996) |

Cambios de calibración frente a la versión anterior (menos falsos positivos): R4 también detecta proveedores con ≥40% del valor de la entidad; R5 distingue errores leves de "hechos cumplidos" (>30 días); R7 usa mediana/MAD sobre log10(valor) en lugar de media+3σ; R9 y R13 bajan a severidad baja/media (anticipos y proveedores de Bogotá son comunes); R11 solo cuenta contratación directa.

Revisión legal de las reglas (cada alerta muestra ahora su norma en el detalle del contrato):

- **R1** cita el art. 24 num. 8 de la Ley 80 y aclara que solo hay fraccionamiento si es la misma necesidad partida en varios contratos.
- **R10** ya no marca solo objetos cortos: también detecta objetos vagos en contratos grandes.
- **R14** baja de crítica: una empresa nueva puede acreditar la experiencia de sus socios (Decreto 1082, art. 2.2.1.1.1.5.2).
- **R15** no se aplica a contratación directa ni a régimen especial; en mínima cuantía la ley exige solo un día hábil, y el oferente único está permitido (Decreto 1082, art. 2.2.1.1.2.2.6), por eso queda como indicio.
- **R17** se dirige a la SIC (colusión: Decreto 2153 de 1992, art. 47 num. 9; art. 410A del Código Penal) y no a la Fiscalía de entrada.
- **R19** reconoce todas las excepciones del art. 33 de la Ley 996 (la de «gastos inaplazables» fue declarada inexequible en la Sentencia C-1153 de 2005), incluye régimen especial e interadministrativos (Circular 006 de 2025 de Colombia Compra) y advierte que la urgencia manifiesta no es por sí sola una excepción.

---

## 🧭 Expediente en vivo y línea de tiempo

Al abrir un contrato en el dashboard, Vigía consulta en ese momento los datos abiertos de SECOP II (proceso, garantías, ejecución, modificaciones y suspensiones) y arma su **línea de tiempo**: proceso publicado → cierre de ofertas → adjudicado → firma → garantía → inicio → suspensiones y modificaciones → última entrega registrada → fin previsto → plazo para liquidar, con los días que pasaron entre cada paso. Los pasos futuros se ven con un punto vacío.

Debajo aparecen las señales del expediente, cada una con su norma y la pregunta que conviene hacerle a la entidad:

| Señal | Cuándo aparece | Norma |
|---|---|---|
| Sin supervisor | SECOP muestra el supervisor como «No definido» | Ley 1474 de 2011, arts. 83 y 84 |
| Sin garantía registrada | Más de 15 días desde la firma sin garantía. Media en procesos competitivos; baja en directa o mínima cuantía de $200M o más (allí no es obligatoria, pero debe justificarse); no aplica a empréstitos ni interadministrativos | Ley 1150 de 2007, art. 7; Decreto 1082, art. 2.2.1.2.1.4.5 |
| Sin fecha de inicio | Más de 30 días después de la firma sin inicio registrado | Ley 80 de 1993, art. 41; Ley 1712 de 2014, arts. 9 lit. e) y 10 |
| Entregas con retraso | Al menos 2 entregas y 30 % o más llegaron tarde o ya vencieron sin registro | Ley 80 de 1993, art. 4 num. 1; Ley 1474 de 2011, art. 84 |
| Poca difusión | El proceso tuvo menos de 10 visualizaciones | Ley 80 de 1993, art. 24; Decreto 1082, art. 2.2.1.1.1.7.1 |
| Ventana corta / oferente único | Solo si la regla R15 no lo detectó ya con los datos locales | Decreto 1082, arts. 2.2.1.2.1.5.2 num. 3 y 2.2.1.1.2.2.6 |
| Dependencia de un proveedor (informativa) | 80 % o más de lo que el proveedor ha recibido viene de esta entidad | — |

El expediente también muestra los antecedentes del contratista en los registros de sanciones. Se guarda en la base (12 horas por defecto) y, si SECOP no responde, se muestra la última copia con un aviso. Las señales del expediente entran en la denuncia del contrato.

## 🧾 Registros de sanciones (SIRI y multas)

Antes de cada análisis Vigía descarga (una vez por semana) dos registros públicos y los guarda en la base local, sin nombres, solo con el número de documento:

- **SIRI de la Procuraduría** (`iaeu-rcn6`): sanciones disciplinarias, con la fecha en que termina la inhabilidad. La destitución inhabilita para contratar 5 años desde la ejecutoria (Ley 80, art. 8 num. 1 lit. d).
- **Multas y sanciones publicadas en SECOP** (`4n4q-k399`).

Con ellos funcionan R21 y R22. Una coincidencia de documento no prueba que sea la misma persona ni que la sanción siga en firme: hay que confirmarlo en el certificado de antecedentes de la Procuraduría y en el RUP.

```bash
cd backend
python registros.py            # descarga si la copia tiene más de 7 días
python registros.py --forzar   # descarga siempre
```

Si descarga algo, al terminar vuelve a analizar los contratos (no hace falta el servidor; `--sin-analizar` lo omite).

## ⚖️ Base legal verificada

Las normas que citan las alertas, las señales y las denuncias se revisaron contra el texto vigente (Régimen Legal de Bogotá, Función Pública, Corte Constitucional y Colombia Compra Eficiente). Lo principal:

- **Ley 80 de 1993**: art. 8 (inhabilidades: lit. d destitución, lit. g y h parentesco entre proponentes), art. 24 num. 8 (no eludir procedimientos), art. 26 (responsabilidad), art. 32 num. 3 (prestación de servicios), art. 40 par. (anticipos y adiciones de hasta el 50 %).
- **Ley 1150 de 2007**: art. 2 (modalidades), art. 5 num. 1 (requisitos adecuados y proporcionales), art. 7 (garantías y sus excepciones), art. 17 (multas con debido proceso).
- **Ley 1474 de 2011**: arts. 83 y 84 (supervisión), art. 90 (inhabilidad por incumplimiento reiterado, modificado por la Ley 1955 de 2019 y la Ley 2195 de 2022), art. 91 (anticipos).
- **Ley 996 de 2005**: art. 33 (contratación directa en los 4 meses previos a la elección presidencial y sus excepciones, con la Sentencia C-1153 de 2005) y parágrafo del art. 38 (convenios interadministrativos de entidades territoriales en los 4 meses previos a cualquier elección); Circular Externa 006 de 2025 de Colombia Compra.
- **Decreto 1082 de 2015**: oferente único válido (2.2.1.1.2.2.6), experiencia de los socios en empresas nuevas (2.2.1.1.1.5.2), limitación territorial a Mipymes válida (2.2.1.2.4.2.3), garantías en directa (2.2.1.2.1.4.5).
- **Colusión**: Decreto 2153 de 1992, art. 47 num. 9; Ley 1340 de 2009 (SIC); art. 410A del Código Penal.
- **Código Penal**: arts. 408 (inhabilidades), 409 (interés indebido), 410 (contrato sin requisitos legales), 410A (acuerdos restrictivos de la competencia).
- **Denuncia anónima**: Ley 962 de 2005, art. 81. **Publicación de contratos**: Ley 1712 de 2014, arts. 9 lit. e) y 10.

Varias alertas bajaron de severidad o quedaron como indicio porque la ley permite la conducta (oferente único, empresa nueva con socios con experiencia, limitación territorial a Mipymes, garantías en contratación directa). Las alertas no son acusaciones: señalan qué pedir y a quién.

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
| GET | `/api/contratos/{id}/alertas` | Alertas de un contrato específico (con la norma de cada una) |
| GET | `/api/contratos/{id}/expediente` | Expediente en vivo: línea de tiempo, señales, garantías, entregas y antecedentes (`?refrescar=true` ignora la copia guardada; 502 si SECOP no responde y no hay copia) |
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
| GET | `/api/casos` | Casos agrupados con solidez, resumen, autoridades y seguimiento (filtros `solidez_min`, `estado`: `activos`, `nuevo`, `en_curso`, `vencidos`, `descartado`, `todos`…) |
| GET | `/api/casos/{id}` | Detalle del caso: hallazgos, normas, contexto y ruta de radicación |
| POST | `/api/casos/{id}/documento` | Word para radicar (`tipo`: `peticion_entidad`, `solicitud_contraloria`, `solicitud_procuraduria`, `solicitud_fiscalia`, `solicitud_transparencia`, `solicitud_sic`) |
| POST | `/api/casos/paquete` | ZIP con guía, documentos por caso y seguimiento |
| PUT | `/api/casos/{id}/seguimiento` | Estado, notas, número y fecha de radicado (calcula el vencimiento) |
| GET | `/api/seguimiento` · `/api/seguimiento.csv` | Conteo por estado, plazos vencidos o por vencer · exportación |
| POST | `/api/contratos/{id}/revision` | Revisión de documentos: sube `archivos` (multipart); `?secop=true` intenta traerlos de SECOP II; `?ia=true` añade el análisis con IA (`motor`: `auto`, `gratis`, `claude`) |
| GET | `/api/revisiones/{id}` · `/api/contratos/{id}/revisiones` | Resultado de una revisión · historial del contrato |
| POST | `/api/revisiones/{id}/ia` | Lanza o repite el análisis con IA sobre los documentos guardados |
| GET | `/api/revisiones/{id}/informe.docx` | Informe de la revisión en Word |
| GET | `/api/revisiones/{id}/paquete.md` · `/api/revisiones/{id}/archivos/{n}` | Expediente para analizar en claude.ai · documento escaneado original |
| GET | `/api/revisiones/{id}/captura?documento=&cita=&pagina=` | Pantallazo (JPEG) de la página donde aparece la cita, con el texto resaltado; 404 si el documento es Word/Excel o la cita no aparece |
| POST | `/api/revisiones/{id}/ia-manual` | Guarda la respuesta pegada desde claude.ai (valida el JSON y comprueba las citas) |
| GET | `/api/ia/estado` | Qué IA está disponible (gratuita y de pago) y si el OCR está listo |
| POST | `/api/ia/clave` | Guarda la clave de un servicio de IA gratuito en `.env` (solo desde el mismo computador) |
| GET | `/api/contratos/{id}/denuncia` | A quién denunciar el contrato, con correo, asunto, texto y preguntas |
| GET | `/api/contratos/{id}/denuncia.pdf?para=` | PDF anónimo para una autoridad (`procuraduria`, `contraloria`, `contraloria_local`, `fiscalia`, `personeria`, `transparencia`) |
| POST | `/api/lote` | Revisión en lote de los contratos de mayor riesgo (filtros, `limit`, `nivel`, `solo_nuevos`, `ia`, `motor`, `ids`) |
| GET | `/api/lote` · POST `/api/lote/detener` | Progreso del lote · detenerlo |
| GET | `/api/lote/denuncias.zip` | Denuncias anónimas en PDF del último lote (o de `ids`), con índice |
| GET | `/api/departamentos` | Lista de departamentos |
| GET | `/api/municipios` | Lista de municipios (filtrable por depto) |
| GET | `/api/enriquecimiento/status` | Estado de enriquecimiento RUES y procesos |
| GET | `/api/registros` | Estado de los registros de sanciones (filas, fecha de actualización, fuentes) |
| POST | `/api/registros/actualizar` | Descarga los registros de sanciones y vuelve a analizar, en segundo plano |

Todos los endpoints aceptan filtros: `q` (entidad, proveedor, NIT, id u objeto), `departamento`, `municipio`, `modalidad`, `fecha_inicio`, `fecha_fin`. `/api/contratos` además acepta `nivel`, `regla` y `orden`.

---

## 📊 Fuentes de datos

- **SECOP II — Contratos Electrónicos**: Dataset `jbjy-vk9h` en [datos.gov.co](https://www.datos.gov.co/resource/jbjy-vk9h)
- **SECOP II — Procesos de Contratación**: Dataset `p6dx-8zbt` en [datos.gov.co](https://www.datos.gov.co/resource/p6dx-8zbt)
- **SECOP II — datos de ejecución**, usados por el expediente en vivo:
  - Garantías: [`gjp9-cutm`](https://www.datos.gov.co/resource/gjp9-cutm)
  - Ejecución (entregas y avances): [`mfmm-jqmq`](https://www.datos.gov.co/resource/mfmm-jqmq)
  - Modificaciones: [`u8cx-r425`](https://www.datos.gov.co/resource/u8cx-r425)
  - Suspensiones: [`u99c-7mfm`](https://www.datos.gov.co/resource/u99c-7mfm)
- **SIRI — Sanciones disciplinarias de la Procuraduría**: [`iaeu-rcn6`](https://www.datos.gov.co/resource/iaeu-rcn6)
- **Multas y sanciones publicadas en SECOP**: [`4n4q-k399`](https://www.datos.gov.co/resource/4n4q-k399)
- **RUES**: [Registro Único Empresarial y Social](https://www.rues.org.co) — consulta pública de matrículas mercantiles

---

## ⚖️ Disclaimer

> Vigía es un prototipo de monitoreo ciudadano sobre datos abiertos de SECOP II. Las cifras mostradas provienen directamente del dataset público y **no constituyen una acusación** sobre ninguna entidad o proveedor. Las alertas señalan **patrones estadísticos** que ameritan verificación humana.

---

## 📜 Licencia

MIT

