# 🛡️ Vigía — Anticorrupción Estatal

**Sistema de monitoreo ciudadano sobre datos abiertos de contratación pública (SECOP II)**

Vigía descarga, analiza y califica contratos del Estado colombiano usando datos abiertos de [SECOP II (datos.gov.co)](https://www.datos.gov.co), detectando automáticamente **32 señales de alerta** que incluyen fraccionamiento de contratos, valores atípicos, conflictos de interés, empresas de fachada, ventanas de licitación sospechosamente cortas, contratistas sancionados, contratación en Ley de Garantías, y más. Cada alerta cita la norma que la sustenta y se explica en lenguaje sencillo. Cada contrato tiene su **línea de tiempo** y una **ruta para actuar**: a quién pedirle explicaciones, dónde denunciar y cómo demandar, con las cartas ya escritas.

---

## 🌎 Dos formas de usar Vigía

| | En internet | En tu computador |
|---|---|---|
| Para quién | Cualquier persona, desde el celular, sin instalar ni registrarse | Quien investiga a fondo |
| Contratos | Los de los últimos 12 meses en todo el país, ya revisados | Los que tú descargues, de cualquier año |
| Buscar, entender un contrato, ruta para actuar, cartas, vigilar, procesos abiertos | ✓ | ✓ |
| Análisis de cada contrato con IA y lectura de sus documentos, también escaneados | ✓ con tu clave gratis de Gemini | ✓ |
| Revisar muchos seguidos, leer escaneos sin enviarlos a nadie, denuncia con pantallazos | — | ✓ |
| Dónde queda lo tuyo | En tu navegador | En tu computador |

Para instalarla en tu computador sigue con [Abrir Vigía](#-abrir-vigía-windows). Para publicar la de internet, mira [Publicar Vigía en internet](#-publicar-vigía-en-internet-render).

## 🚀 Abrir Vigía (Windows)

1. Instala [Python](https://www.python.org/downloads/) 3.10 o más nuevo y marca «Add python.exe to PATH».
2. Haz doble clic en **`Iniciar Vigia.bat`**, dentro de la carpeta del proyecto.

El programa busca una versión nueva (si la carpeta se descargó con Git), instala las librerías que falten, enciende Vigía y abre el navegador. Deja abierta la ventana negra mientras lo usas; al cerrarla, Vigía se apaga.

3. En la página, presiona **«Actualizar datos»**. La primera vez puede tardar varios minutos.

En macOS o Linux: `python3 iniciar.py`. Opciones: `--sin-actualizar`, `--sin-navegador`, `--puerto 8005`.

> **No dejes la carpeta dentro de OneDrive, Dropbox o Google Drive**: la base de datos cambia todo el tiempo y la sincronización puede dañarla o hacerla lenta. Con Vigía cerrado, mueve la carpeta completa a un lugar como `C:\Vigia`.

## 🧭 Qué hay en la página

| Sección | Para qué sirve |
|---|---|
| **Inicio** | Buscar un municipio, una alcaldía, una empresa, una persona o un contrato; ver lo que más preocupa |
| **Contratos** | La lista completa con sus señales, filtros por lugar y descarga para Excel |
| **Abiertos hoy** | Procesos que **todavía no tienen ganador** y muestran señales. Vigía escribe la observación para enviarla antes de que firmen |
| **Casos y denuncias** | Contratos con señales agrupados por entidad y contratista, con sus cartas, radicados y plazos (también en un calendario `.ics`) |
| **Vigilancia** | Sigue una entidad, un contratista, un municipio, un departamento o una palabra y entérate de cada novedad |
| **Revisar muchos** | Lee los documentos de muchos contratos seguidos y deja listas las denuncias |
| **Estadísticas** | Contratos por mes, por modalidad, quiénes concentran más contratos en alerta y cuánto acierta lo que Vigía aprendió |
| **Estado y respaldo** (al pie) | Qué funciona, qué falta y cómo arreglarlo; copia de seguridad de tu trabajo y cómo recuperarla |

### Al abrir un contrato

- **Qué pasa**: quién paga, quién recibe, cuánto y qué llama la atención, sin términos técnicos.
- **Qué puedo hacer**: la ruta paso a paso (ver abajo).
- **Línea de tiempo**: qué pasó y cuándo, incluidos los cambios de valor y de plazo que Vigía haya visto.
- **Comparar precio**: contratos parecidos y cuánto costaron. Orienta la pregunta; no prueba un sobrecosto.
- **Documentos**: todos los archivos que la entidad publicó, ordenados y con su enlace, y la revisión automática de los que descargues y subas.

Desde ahí también se abre la **ficha** de la entidad o del contratista (cuánto contrata, con quién, quiénes comparten representante legal) y su **informe ciudadano en PDF**.

### La ruta para actuar en cada contrato

1. **Pide explicaciones a la entidad.** La carta sale con las preguntas propias de ese contrato y los documentos que hay que pedir.
2. **Espera la respuesta.** Anota la fecha y el número de radicado y Vigía calcula el plazo en días hábiles de Colombia. Si no responden: **tutela** y **queja disciplinaria**. Si dicen que es reservado: **escrito de insistencia**.
3. **Denuncia ante quien vigila** (Contraloría, Procuraduría, Fiscalía, SIC o personería, según lo encontrado). Puede ser anónima y no exige haber hecho los pasos 1 y 2.
4. **Demanda, si lo anterior no funciona.** Explica qué acción sirve para cada caso, quién puede presentarla, dónde y en cuánto tiempo:
   - **tutela**, cuando no responden la petición;
   - **acción popular**, para proteger el patrimonio público o la moralidad administrativa, con la reclamación previa que exige la ley;
   - **nulidad del contrato**, que solo pueden pedir las partes, la Procuraduría o quien tenga un interés directo: Vigía escribe la solicitud para que la Procuraduría la demande.

Los documentos y plazos son una guía, no asesoría jurídica. La personería, la Defensoría del Pueblo y los consultorios jurídicos de las universidades orientan gratis.

---

## 🌐 Publicar Vigía en internet (Render)

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/CamiloDevCol17/Anticorrupcion_estatal)

1. **Prepara los datos.** En GitHub, pestaña **Actions** → **Datos públicos** → **Run workflow**. Tarda unos 20 minutos. También corre solo cada madrugada y cuando cambia el programa en `main`.
2. **Publica la página.** Presiona el botón de arriba y entra a Render con tu cuenta de GitHub. Te pide un solo dato, `VIGIA_ADMIN_CLAVE`: escribe ahí la clave que quieres para el usuario `admin`. Después presiona **Apply**. `render.yaml` ya trae lo demás.
3. Abre la dirección que te da Render. Si todavía dice que está preparando los datos, espera un minuto: sigue sola.

**Cómo funciona.** Descargar y analizar más de un millón de contratos no cabe en un servidor pequeño. Por eso lo hace GitHub (`backend/publicar.py`, `.github/workflows/datos.yml`) y deja el resultado en la publicación [`datos-publicos`](https://github.com/CamiloDevCol17/Anticorrupcion_estatal/releases/tag/datos-publicos). El servidor descarga esa base, comprueba que llegó completa y revisa cada media hora si hay una nueva. Si una descarga falla, sigue con la anterior.

**Qué contratos se pueden abrir.** Los que tienen alertas importantes, los de 100 millones o más, todos los que no son de prestación de servicios y los demás contratos de esas mismas empresas y personas. Los totales de cada entidad, municipio y departamento sí cuentan todos los contratos revisados.

**Privacidad.**
- Antes de publicar se quitan las cédulas, las direcciones de personas y los datos bancarios, y una revisión final detiene la publicación si queda alguna cédula conocida.
- El servidor no guarda nada de quien consulta. Los radicados, lo que se vigila y los datos para firmar quedan en el navegador, que los envía solo para responder o escribir una carta.
- Para contar cuánta gente hay en línea, el navegador envía un número al azar que cambia cada día y la sección abierta. No se guarda la dirección IP.
- Solo se atienden las consultas de una lista (`PERMITIDAS` en `backend/publico.py`). La base se abre en modo de solo lectura.

- La única conexión a otro sitio con lo que escribe la persona es la de Gemini, y solo si pone su clave: va de su navegador a Google, sin pasar por el servidor.

**Análisis con IA.** En la pantalla principal cada persona pega su propia clave gratis de [Google Gemini](https://aistudio.google.com/apikey). Luego, en la pestaña «Análisis con IA» de un contrato (`frontend/gemini.js`):

1. La IA estudia los datos, las señales, los precios y las fechas del contrato, y dice qué pesa de verdad y qué documentos conviene leer.
2. La persona descarga esos archivos de SECOP II (que no se los entrega a un programa) y los elige todos de una vez. Sirven PDF, Word (`.docx`), Excel (`.xlsx`), fotos y ZIP.
3. El navegador abre los archivos: las páginas con texto van como texto y las escaneadas como imagen, y Gemini las lee. Un expediente largo se manda por partes y al final se junta.
4. Vigía busca cada cita en el documento. Las que no aparecen quedan aparte, con aviso, y las de páginas escaneadas se marcan para mirarlas a ojo.

La clave queda en el navegador (o solo hasta cerrar la pestaña, si se quita la marca de recordar) y los resultados también. En el plan gratis Google puede usar lo que recibe para mejorar sus productos y exige ser mayor de 18 años; la página lo dice antes de pedir la clave.

**Cuánto aguanta y cuánto cuesta.** El plan gratis de Render se duerme tras 15 minutos sin visitas (la siguiente espera cerca de un minuto) e incluye 5 GB de tráfico al mes. Si va a entrar mucha gente, cambia `plan: free` por `plan: 0.5c-512mb` en `render.yaml` (7 dólares al mes): no se duerme.

**Opcional, para el plan gratis.** Al despertar, el servidor muestra los datos del día en que se publicó y a los pocos minutos los cambia por los más nuevos. Para que despierte siempre con los de hoy, copia el *Deploy Hook* de Render (**Settings** del servicio) y guárdalo en GitHub en **Settings → Secrets and variables → Actions** con el nombre `RENDER_DEPLOY_HOOK`.

Para probar la versión pública en tu computador (PowerShell), cuando ya haya datos publicados:

```powershell
cd backend
$env:SECOP_DB_PATH = "../datos/publica.db"
$env:VIGIA_PUBLICO = "1"
python publicar.py --bajar
python -m uvicorn api:app --port 8012
```

## 👥 Ingreso y administración

Buscar, denunciar y vigilar no necesita cuenta. El botón **Entrar**, arriba a la derecha, es para el equipo que administra Vigía.

| Rol | Qué puede hacer |
|---|---|
| **Administrador** | Ver cuántas personas hay en línea y qué sección miran, las visitas de los últimos 30 días, crear y gestionar usuarios, asignar contratos y ver la actividad del equipo |
| **Equipo** | Ver lo que le asignaron, marcar en qué va y escribir lo que encontró |

- **Primer ingreso.** El usuario es `admin`. En internet, la clave es la que pusiste en Render; en tu computador la escoges la primera vez que entras. La clave nunca se escribe en el código, porque este repositorio es público.
- **Crear usuarios.** Vigía genera una clave temporal y un mensaje listo para enviar. La persona debe cambiarla al entrar. También se puede cambiar el rol, dar una clave nueva, desactivar, cerrar sesiones o eliminar.
- **Asignar.** Abre un contrato, una entidad, una empresa o un municipio y toca **Asignar a alguien**, o escribe el número del contrato en **Administración → Asignaciones**.
- **Si olvidas la clave de administrador.** En Render, cambia `VIGIA_ADMIN_CLAVE` por otra. En tu computador, borra el archivo `backend/cuentas.db`: se borran también los demás usuarios.
- **Seguridad.** Las claves se guardan con scrypt. Seis intentos fallidos bloquean esa conexión 15 minutos, y las sesiones terminan tras un día sin uso o una semana. Una clave nueva debe tener al menos 10 caracteres y no ser una palabra con números al final. Si la que pusiste en Render es fácil de adivinar, la página te pide cambiarla al entrar. En «Actividad» queda registrado si alguien está probando claves.

> **La base gratis de Render dura 30 días.** Ahí quedan los usuarios, las asignaciones y el conteo de visitas. Antes de esa fecha pásala a un plan pago en Render o pon en `VIGIA_CUENTAS_URL` la dirección de otra base PostgreSQL. Si se vence, la consulta de contratos sigue funcionando, pero el equipo no puede entrar. Render permite una sola base gratis por cuenta.

## 📂 Estructura del proyecto

```
├── Iniciar Vigia.bat              # ⭐ Doble clic para abrir Vigía en Windows
├── iniciar.py                     # Lo que hace el .bat: actualizar, instalar, encender y abrir el navegador
├── analizar.py                    # Análisis masivo en un comando: descarga/importa → 32 señales → reportes CSV
├── revisar.py                     # Revisión automática de los documentos de uno o muchos contratos
├── main.py                        # Descarga de contratos SECOP II (Socrata API)
├── estadisticas.py                # Consultas rápidas de verificación sobre la base local
├── analyze_irregularities.py      # Análisis exploratorio de patrones de irregularidad
├── backend/
│   ├── api.py                     # API REST (FastAPI) que usa la página
│   ├── db.py                      # Esquema, migraciones y normalización de registros SECOP
│   │   — Datos
│   ├── al_dia.py                  # Contratos que cambiaron después de firmados o que se publicaron tarde
│   ├── ingest_procesos.py         # Procesos de contratación (ofertas, plazos, valor adjudicado)
│   ├── abiertos.py                # Procesos que siguen abiertos: señales y observación ciudadana
│   ├── registros.py               # Copia local de sanciones: SIRI (Procuraduría) y multas publicadas en SECOP
│   ├── enrich_rues.py             # Datos de RUES (Cámara de Comercio)
│   ├── importer.py                # Importación de CSV/JSON propios o exportados de datos.gov.co
│   │   — Análisis
│   ├── irregularity_engine.py     # Motor de detección: 32 señales + puntaje combinado
│   ├── aprendizaje.py             # Modelos que aprenden de los contratos y se examinan solos
│   ├── legal.py                   # Normas, documentos a pedir, autoridad y explicación sencilla de cada señal
│   ├── expediente.py              # Expediente en vivo del contrato: línea de tiempo y señales
│   ├── comparador.py              # ¿Cuánto costaron contratos parecidos?
│   ├── fichas.py                  # Ficha de una entidad, contratista o lugar, e informe ciudadano en PDF
│   ├── reports.py                 # Priorización, rankings y exportación CSV
│   │   — Actuar
│   ├── ruta.py                    # La ruta para actuar en cada contrato, paso a paso
│   ├── casos.py                   # Agrupa alertas en casos y mide qué tan sólida es la evidencia
│   ├── docgen.py                  # Peticiones y solicitudes en Word (.docx) y paquetes .zip
│   ├── escalamiento.py            # Tutela, insistencia, queja, reclamación previa, acción popular y nulidad
│   ├── denuncia.py                # Denuncia anónima en PDF; canales en destinatarios.json
│   ├── seguimiento.py             # Estado de cada caso, radicados, vencimientos y calendario
│   ├── vigilados.py               # Lo que vigilas y sus novedades
│   │   — Documentos
│   ├── secop_docs.py              # Lista de archivos publicados de cada contrato y descarga, si SECOP II la permite
│   ├── ocr.py                     # Lectura de documentos escaneados
│   ├── revision.py                # Lee los documentos (PDF/Word/Excel/ZIP) y busca irregularidades
│   ├── revision_gratis.py         # Análisis con IA gratuita
│   ├── revision_ia.py             # Análisis con IA de Claude y comprobación de cada cita
│   ├── capturas.py                # Pantallazo de cada cita en el documento original
│   ├── lote.py                    # Revisión de muchos contratos seguidos
│   │   — Versión de internet
│   ├── publicar.py                # Lo que hace GitHub cada día: descarga el país, analiza, quita datos personales y publica
│   ├── publico.py                 # Servidor abierto a cualquiera: lista de consultas, límites, memoria y datos nuevos
│   ├── cuentas.py                 # Ingreso, administración, asignaciones y personas en línea
│   │   — Otros
│   ├── mantenimiento.py           # Diagnóstico y copia de respaldo
│   ├── config_local.py            # Claves y ajustes guardados en .env
│   ├── demo_data.py               # Contratos sintéticos con anomalías plantadas (pruebas / demo)
│   ├── requirements.txt           # Dependencias Python
│   └── requirements-publico.txt   # Las pocas que necesita la versión de internet
├── frontend/                      # La página, sin librerías externas ni compilación
│   ├── index.html                 # Estructura y secciones
│   ├── apps.js                    # Conexión, filtros, casos, revisión de documentos y arranque
│   ├── contrato.js                # Lo que se ve al abrir un contrato, incluida la ruta para actuar
│   ├── cuenta.js                  # Ingreso del equipo y señal de que la página sigue abierta
│   ├── admin.js                   # Panel de administración (solo se descarga si entra un administrador)
│   ├── gemini.js                  # Versión de internet: análisis con la clave de Gemini de cada persona
│   ├── pdfjs/                     # PDF.js, de Mozilla (licencia Apache 2.0): abre los PDF en el navegador
│   ├── publico.js                 # Versión de internet: guarda lo tuyo en el navegador y compartir enlaces
│   ├── vistas.js                  # Inicio, lista de contratos, abiertos, vigilancia, fichas, gráficas y estado
│   └── styles.css                 # Estilos
└── tests/                         # Pruebas automáticas (pytest)
```

## ⚡ Análisis automático de muchos contratos

Vigía está pensado para que **no tengas que revisar contratos uno por uno**:

1. **Descarga automática**: al arrancar la API, si la base está vacía descarga los últimos 30 días de SECOP II y los analiza. Luego repite la sincronización **cada 6 horas** (configurable con `VIGIA_AUTO_SYNC_HOURS`; `0` la apaga).
2. **Análisis en lote**: las 32 señales recorren toda la base. Referencia: 14 segundos para 93.000 contratos reales.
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

### Desde la página

- **Actualizar datos** hace todo en un paso y muestra el progreso: contratos nuevos, contratos que **cambiaron** o se publicaron tarde, procesos de licitación, registros de sanciones, procesos abiertos y análisis.
- **Buscar** entiende tildes y mayúsculas («alimentacion escolar» encuentra «Alimentación Escolar»).
- **Más filtros**: nivel de alerta, señal, modalidad y fechas.
- **Descargar para Excel (CSV)** respeta los filtros que tengas puestos.
- **Importar un archivo** CSV/JSON (en «Estado y respaldo»): se analiza automáticamente.

### Valores mal escritos en SECOP II

Algunas entidades publican valores con ceros o decimales de más (por ejemplo, billones en un contrato de millones). Vigía los marca como **«Valor por confirmar»** (R30), no los suma en los totales y no los usa para acusar. La carta a la entidad le pide confirmar el valor y corregirlo.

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

- **En la página**: en cada contrato, pestaña **«Qué puedo hacer»**; o en **«Casos y denuncias»**, donde llenas tus datos una vez (se guardan solo en tu navegador) y descargas cada documento, o todos en un `.zip`.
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

En la página, la sección **«Revisar muchos»** hace todo solo, contrato por contrato (empezando por los de mayor riesgo):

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

3. **IA gratuita**: crea una clave gratis de Google Gemini en [aistudio.google.com/apikey](https://aistudio.google.com/apikey) (no pide tarjeta) y pégala en la página, en **Inicio** o en **«Revisar muchos» → «IA gratuita y lector de escaneos»**. Queda guardada en el archivo `.env` de tu computador (no se sube a GitHub). Para tener respaldo cuando se agote la cuota diaria, agrega también una clave de [Mistral](https://console.mistral.ai/api-keys) (plan «Experiment», gratis). Groq y [Ollama](https://ollama.com) (modelo local, sin internet) también funcionan.

**Modelos de IA.** Vigía no depende de un nombre de modelo fijo: consulta a cada servicio qué modelos ofrece a tu clave y usa el mejor disponible (en Gemini, el «flash» más reciente; en Mistral, «medium»). Si Google retira un modelo, como pasó con `gemini-2.5-flash` en diciembre de 2026, Vigía salta al siguiente sin que tengas que cambiar nada. Si quieres fijar uno, usa `VIGIA_GEMINI_MODELO` (ver variables de entorno).

> Los planes gratuitos cambian sin aviso y algunos usan lo que les envías para entrenar sus modelos: los documentos de SECOP II son públicos, pero no subas datos personales. Las cuotas gratuitas alcanzan para decenas de contratos al día por servicio; con varios servicios conectados Vigía pasa al siguiente cuando uno se agota.

### Denuncia anónima de cada contrato

Al final de cada contrato (en su detalle y en su revisión) aparece **«Denunciar este contrato (anónimo)»**:

- **A quién**: Procuraduría (faltas disciplinarias), Contraloría General o la contraloría territorial (detrimento patrimonial), Fiscalía (si hay hallazgos graves), Personería y Secretaría de Transparencia, con el motivo, correo, web y teléfono de cada una. Las recomendadas se marcan según los hallazgos.
- **PDF anónimo** por autoridad, **redactado en primera persona** para que lo lea un funcionario: cada hecho dice «lo que encontré», la **cita textual** (documento y página) y, cuando el documento es PDF o imagen, un **pantallazo de la página con el texto resaltado**; luego las normas, la solicitud concreta, los documentos a requerir, las preguntas para la entidad y el enlace al proceso en SECOP II. No incluye ningún dato tuyo.
- **Correo ya escrito**: botón que abre tu programa de correo con destinatario, asunto y texto; o copiar el texto.

Las quejas anónimas se tramitan cuando traen hechos concretos y pruebas (Ley 24 de 1992, art. 27; Ley 190 de 1995, art. 38; Ley 906 de 2004, art. 69): por eso el PDF lleva las citas. Envíalas desde un correo creado solo para esto, **lee cada PDF antes de enviarlo** y, si una autoridad no tiene correo en la lista, usa el formulario de su sitio web. Los canales están en `backend/destinatarios.json`, que puedes corregir o ampliar (por ejemplo con la contraloría de tu municipio).

## 🔎 Revisión automática de los documentos del contrato

Leer estudios previos, pliegos, evaluaciones e informes técnicos toma horas. Vigía lo hace por ti: abre cualquier contrato, entra a **Documentos**, abre y descarga los archivos de la lista (la entidad los publicó en SECOP II), súbelos (PDF, Word, Excel o un ZIP con todo) y recibes la lista de irregularidades con **la cita textual, el documento y la página**, la norma relacionada y la pregunta para hacerle a la entidad.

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

> SECOP II comprueba que quien descarga sea una persona en un navegador y rechaza a los programas. Vigía no intenta saltarse esa comprobación: en la pestaña «Documentos» del contrato aparece la lista completa de archivos publicados, con su enlace; los abres, los descargas y los subes. La casilla para traerlos automáticamente sigue ahí por si SECOP II vuelve a permitirlo. Las verificaciones automáticas buscan indicios en el texto: confirma cada cita en el documento original antes de usarla.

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
| `GEMINI_API_KEY` · `MISTRAL_API_KEY` · `GROQ_API_KEY` | Claves de IA gratuita (mejor guardarlas desde la página, que las escribe en `.env`) | — |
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
| `VIGIA_AL_DIA` | `0` no busca contratos que cambiaron o se publicaron tarde | — |
| `VIGIA_ABIERTOS` | `0` no descarga los procesos que siguen abiertos | — |
| `VIGIA_PROCESOS` | `0` no descarga los procesos de licitación de los contratos nuevos al pulsar «Actualizar datos» | — |
| `VIGIA_REGISTROS` | `0` no descarga los registros de sanciones (SIRI y multas) antes de analizar | — |
| `VIGIA_REGISTROS_DIAS` | Días que dura la copia local de los registros de sanciones antes de volver a descargarla | `7` |
| `VIGIA_HOSTS_LOCALES` | Nombres propios, separados por coma, con los que también se puede abrir Vigía en tu red (por ejemplo, `vigia.miempresa.co`). Los demás se rechazan, para que ningún sitio de internet se haga pasar por tu computador | `localhost`, las direcciones IP y los nombres `.local` |
| `VIGIA_CORS_ORIGENES` | Sitios web que pueden consultar esta API, separados por coma. En tu computador, por defecto, ninguno: otra página abierta en el navegador no puede leer tus casos. En un servidor que define `PORT` (Render), por defecto, todos | — |
| `VIGIA_HOSTS_LOCALES` | Direcciones adicionales que se tratan como tu propio computador, separadas por coma | — |
| `VIGIA_PUBLICO` | `1` abre la versión de internet: solo lectura, sin guardar nada de quien la usa | — |
| `VIGIA_ADMIN_CLAVE` | Clave del usuario administrador. Si se cambia, queda la nueva | en tu computador se crea al entrar por primera vez |
| `VIGIA_ADMIN_USUARIO` | Nombre de ese usuario | `admin` |
| `VIGIA_CUENTAS_URL` | Dirección de la base PostgreSQL donde se guardan los usuarios | — |
| `VIGIA_CUENTAS_DB` | Archivo donde se guardan si no hay PostgreSQL | `cuentas.db`, junto a la base de contratos |
| `VIGIA_DATOS_URL` | Dirección del `version.json` con los datos de la versión de internet | la publicación `datos-publicos` de este repositorio |
| `VIGIA_EXPEDIENTE_HORAS` | Horas que se reutiliza el expediente en vivo de un contrato antes de volver a consultarlo | `12` |

### Pruebas

```bash
pip install -r backend/requirements.txt -r requirements-dev.txt
python -m pytest tests -q
```

`tests/test_publico.py` comprueba que en los datos publicados no quede información personal y que nadie pueda ver lo de otra persona ni cambiar la base. `tests/test_cuentas.py` prueba el ingreso y la administración; con `VIGIA_PRUEBA_PG=postgresql://…` los repite en PostgreSQL.

## 🛠️ Instalación y uso desde la consola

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

**Desde el navegador no hace falta nada de esto**: el botón «Actualizar datos» de la página descarga los contratos nuevos y los que cambiaron, sus procesos de licitación (R15, R24 y R28), los registros de sanciones (R21 y R22) y los procesos abiertos, y luego analiza todo, mostrando el progreso de cada paso. Los comandos de abajo son la alternativa desde la consola.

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

> Si ya tenías procesos descargados con una versión anterior, pulsa «Actualizar datos» (o ejecuta `python backend/ingest_procesos.py`): se vuelven a pedir solo los procesos guardados con la versión vieja, que leía mal la fecha de cierre y el número de oferentes (por eso R15 casi no se activaba). La columna nueva `orden_entidad` (nacional/territorial, usada por R23) se completa sola la primera vez que arranca la API: unos segundos, con un mensaje en la consola.

### 5. Levantar la API y la página

Lo más fácil es `Iniciar Vigia.bat` o `python iniciar.py`. A mano:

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

## 🔍 Señales de alerta (32 reglas)

| ID | En palabras sencillas | Gravedad | Qué detecta |
|----|-------|-----------|-------------|
| R1 | Muchos contratos pequeños al mismo contratista en pocos días | Alta | Mismo proveedor y entidad con 4 o más contratos de mínima cuantía/directa en 30 días. |
| R2 | Contrato sin concurso por un valor muy alto | Alta / Media / Baja | Contratación directa por encima del percentil 95 o de $500 millones. |
| R3 | Se firmó en fin de semana | Baja | Contrato firmado sábado o domingo. |
| R4 | Un solo contratista se queda con gran parte | Alta / Media | Proveedor con más de 5 contratos en la entidad o con 40% o más del valor contratado por ella. |
| R5 | Las fechas no cuadran | Crítica / Alta | Inicio de ejecución anterior a la firma, o fin anterior al inicio. |
| R6 | El valor es una cifra redonda | Baja | Contrato de más de $50 millones con valor exacto en millones. |
| R7 | Cuesta mucho más que otros parecidos | Alta / Media | Valor muy por encima de lo normal para su modalidad, tipo de contrato y departamento (z robusto > 3,5). |
| R8 | Lo alargaron demasiado | Alta / Media | Más de 90 días adicionados o adición mayor que el plazo original. |
| R9 | Se paga antes de recibir el trabajo | Baja | El contrato habilita anticipo o pago adelantado. |
| R10 | No queda claro qué se está comprando | Alta / Media | Objeto de menos de 30 caracteres para más de $10 millones, u objeto vago («apoyo a la gestión» sin detalle) para más de $100 millones. |
| R11 | Recibe contratos sin concurso de muchas entidades | Alta / Media | Proveedor con contratos directos en 5 o más entidades distintas. |
| R12 | Mucha plata en muy poco tiempo | Crítica / Alta / Baja | Más de $100 millones en menos de 30 días (o más de $50 millones en menos de 15). |
| R13 | El contratista es de otra región | Baja | La dirección del representante legal nombra expresamente otra región. Es legal; solo suma contexto. |
| R14 | La empresa es recién creada | Alta / Media | Empresa matriculada menos de 12 meses antes del contrato. *(necesita RUES)* |
| R15 | Dieron muy pocos días para presentar ofertas | Crítica / Alta | Tres días o menos entre la primera publicación del proceso y el cierre de ofertas (en mínima cuantía, cierre el mismo día). *(necesita los procesos)* |
| R15 | Solo se presentó un competidor | Media | Un solo oferente en un proceso competitivo (permitido por la ley; indicio de poca competencia). *(necesita los procesos)* |
| R16 | Pagaron más de lo que vale el contrato | Crítica | El valor pagado supera el valor del contrato. |
| R17 | Empresas distintas con el mismo representante | Media | Proveedores distintos con el mismo representante legal contratando con la misma entidad. |
| R18 | Una persona con varios contratos al mismo tiempo | Alta / Media | Persona natural con 3 o más contratos cuyas ejecuciones se traslapan. |
| R19 | Contrato sin concurso en época de elecciones | Media / Baja | Contratación directa (incluido régimen especial e interadministrativos) firmada en los 4 meses previos a la elección presidencial (art. 33 Ley 996 de 2005), sin una excepción legal visible. |
| R20 | Contrataron lo mismo varias veces seguidas | Media | Misma entidad con 3 o más contratos de objeto idéntico en 60 días (fraccionamiento por objeto). |
| R21 | El contratista aparece sancionado por la Procuraduría | Alta / Media | El documento del contratista o de su representante legal aparece en el SIRI de la Procuraduría con destitución o inhabilidad vigente al firmar (Ley 80, art. 8 num. 1 lit. d). *(necesita los registros de sanciones)* |
| R22 | El contratista tiene varias multas | Alta / Media | El contratista tiene 2 o más multas o sanciones publicadas en SECOP en los 3 años previos a la firma (Ley 1474, art. 90: 5 o más inhabilitan). *(necesita los registros de sanciones)* |
| R23 | Convenio entre entidades en época de elecciones | Media | Entidad territorial que celebra un contrato o convenio interadministrativo con recursos en los 4 meses previos a una elección (parágrafo del art. 38 Ley 996 de 2005). |
| R24 | Creció más de lo que permite la ley | Alta | El valor actual supera el adjudicado en más del 50 % calculado en salarios mínimos (parágrafo del art. 40 Ley 80 de 1993). No aplica a interventorías ni concesiones. *(necesita los procesos)* |
| R24 | Creció casi la mitad de su valor | Media | El contrato vale hoy al menos 45 % más de lo adjudicado, sin que se vea superado el tope legal: indicio de mala planeación. *(necesita los procesos)* |
| R25 | Quien lo supervisa también es contratista | Media | Quien figura como supervisor tenía a la firma un contrato de prestación de servicios vigente con la misma entidad (art. 83 Ley 1474 de 2011: la supervisión la ejerce la entidad; el contratista solo puede ser apoyo). |
| R26 | Ya venció y sigue abierto | Media / Baja | Contrato de más de $500 millones que terminó hace más de 6 meses y sigue «en ejecución», sin liquidación registrada (art. 60 Ley 80; art. 11 Ley 1150). |
| R27 | Le pagan al mes mucho más que a otros | Media | Prestación de servicios directa a una persona natural que paga al mes más de 4 veces la mediana de la misma entidad y más de $15 millones, o más del doble de lo que cobran personas con un objeto casi igual en el país. Si el pago es normal para ese trabajo (un médico especialista, por ejemplo), no se marca. *(aprende de los contratos)* |
| R28 | Gana una y otra vez sin competencia | Alta / Media | El mismo proveedor ganó como único oferente 3 o más procesos de la misma entidad en 24 meses, por más de $100 millones en total. *(necesita los procesos)* |
| R29 | Se contrató por urgencia, sin concurso | Media | Contrato directo de más de $100 millones por urgencia manifiesta: la contraloría debe revisar si la urgencia era real (arts. 42 y 43 Ley 80 de 1993). |
| R30 | El valor parece mal escrito en SECOP | Media / Baja | El valor publicado es unas mil veces lo pagado, el presupuesto del proceso o cualquier otro contrato de la entidad: suele ser un error al escribirlo (ceros o decimales de más). No se suma en los totales ni se usa para acusar. |
| R31 | Una obra o una compra firmada como servicios | Alta | Contrato directo con la causal de «servicios profesionales y de apoyo a la gestión» cuyo objeto describe una obra o una compra de bienes (art. 2 num. 4 lit. h Ley 1150 de 2007; art. 2.2.1.2.1.4.9 Decreto 1082 de 2015). *(aprende de los contratos)* |
| R32 | Compró casi lo mismo dos veces en un mes | Alta | Dos o más contratos de mínima cuantía con el mismo proveedor en 30 días y objetos casi iguales, aunque cambien algunas palabras, que juntos superan la mínima cuantía de la entidad (art. 24 num. 8 Ley 80 de 1993). |

La gravedad puede variar según el caso. Los procesos y los registros de sanciones se descargan solos con «Actualizar datos».

Ajustes hechos con contratos reales para no alarmar sin motivo:

- **R13** solo cuenta si la dirección nombra expresamente otra región. Antes marcaba también las direcciones que no dicen la ciudad: 31.000 de 93.000 contratos; ahora, 109. Pesa poco porque contratar con gente de otra región es legal.
- **R1** no cuenta convenios entre entidades públicas ni grupos de contratos que, sumados, tampoco exigían un proceso mayor.
- **R2** pesa menos en convenios entre entidades, crédito público e inmuebles, donde un valor alto es corriente.
- **R12** solo suma contexto cuando es una compra, un seguro o un arriendo; en obra es crítica.
- **R7** usa la mediana en vez del promedio, para que un valor extremo no distorsione la comparación.
- **R5** distingue un desfase leve de un trabajo que empezó más de 30 días antes de firmar.
- **R27** ya no marca a quien cobra lo normal para su trabajo: de 1.192 alertas en el país, 394 eran de pagos corrientes, casi todas de médicos especialistas.
- **R32** no junta compras de cosas distintas, lotes de un mismo proceso ni gastos de dos jornadas electorales.
- **R30** aparta los valores que parecen mal escritos en SECOP II: no se suman ni se usan para acusar.

Revisión legal de las reglas (cada alerta muestra ahora su norma en el detalle del contrato):

- **R1** cita el art. 24 num. 8 de la Ley 80 y aclara que solo hay fraccionamiento si es la misma necesidad partida en varios contratos.
- **R10** ya no marca solo objetos cortos: también detecta objetos vagos en contratos grandes.
- **R14** baja de crítica: una empresa nueva puede acreditar la experiencia de sus socios (Decreto 1082, art. 2.2.1.1.1.5.2).
- **R15** no se aplica a contratación directa ni a régimen especial; en mínima cuantía la ley exige solo un día hábil, y el oferente único está permitido (Decreto 1082, art. 2.2.1.1.2.2.6), por eso queda como indicio.
- **R17** se dirige a la SIC (colusión: Decreto 2153 de 1992, art. 47 num. 9; art. 410A del Código Penal) y no a la Fiscalía de entrada.
- **R19** reconoce todas las excepciones del art. 33 de la Ley 996 (la de «gastos inaplazables» fue declarada inexequible en la Sentencia C-1153 de 2005), incluye régimen especial e interadministrativos (Circular 006 de 2025 de Colombia Compra) y advierte que la urgencia manifiesta no es por sí sola una excepción.

---

## 🧠 Lo que Vigía aprende de los contratos

`backend/aprendizaje.py` tiene tres modelos de aprendizaje automático (scikit-learn). Se entrenan de nuevo en cada análisis con los contratos de la base, sin claves ni servicios de pago, y nada sale del equipo.

En los datos abiertos nadie marca qué contrato es corrupto, así que un modelo que «detecte corrupción» sería un invento. Cada uno aprende algo que sí se puede comprobar:

| Modelo | Qué aprende | Dónde se ve | Examen con datos de todo el país (dic. 2026) |
|---|---|---|---|
| `objetos` | A leer el objeto y decir si es una obra, una compra o un servicio | R31 | 96 de cada 100 veces acierta al decir «obra» o «compra» |
| `honorarios` | Cuánto se le paga al mes a una persona por un trabajo descrito así | R27 | 96 de cada 100 pagos quedan entre la mitad y el doble de lo calculado |
| `un_oferente` | A qué procesos les llegará una sola oferta | «Abiertos hoy» | 91 de cada 100 avisos aciertan; sin el modelo serían 52 |

Cómo se cuida la precisión:

- **Examen con contratos nuevos.** Se aprende con el 70 % más antiguo, el umbral se escoge con el 15 % siguiente y la nota sale del 15 % más reciente, que el modelo no había visto.
- **Si no aprueba, no se usa.** Con menos de 3.000 ejemplos, o por debajo del mínimo exigido, ese día no hay señales de ese modelo y la página lo dice.
- **Con pruebas a la vista.** R27 muestra cuántos contratos parecidos hay y cuánto pagan; ningún contrato se calcula con un modelo que ya lo había visto a él o a su contratista.
- **Con todo lo que las entidades registran, no con los adjuntos.** Usan el objeto completo, el valor, las fechas, la modalidad, la entidad y el lugar, cada modelo los que necesita. No abren los PDF: SECOP II no deja que un programa los descargue.
- **Sin datos de las personas.** No ven el nombre, la cédula ni el género.
- **Se probaron y se descartaron** predecir qué contratos se van a alargar (acertaba 4 de cada 10) y buscar competidores para los contratos firmados porque «no hay más proveedores» (comparaba cosas que no se parecían).

La nota de cada modelo está en «Estadísticas» y en `/api/modelos`. `python backend/aprendizaje.py` los examina con tu base sin cambiar nada. Se apagan con `{"aprendizaje": false}` en el archivo de `VIGIA_RULES_CONFIG`. Sin scikit-learn, las demás señales siguen igual.

---

## 🗓️ Expediente en vivo y línea de tiempo

Al abrir un contrato en la página, Vigía consulta en ese momento los datos abiertos de SECOP II (proceso, garantías, ejecución, modificaciones y suspensiones) y arma su **línea de tiempo**: proceso publicado → cierre de ofertas → adjudicado → firma → garantía → inicio → suspensiones y modificaciones → última entrega registrada → fin previsto → plazo para liquidar, con los días que pasaron entre cada paso. Los pasos futuros se ven con un punto vacío.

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
| GET | `/api/contratos/{id}/documentos` | Archivos que la entidad publicó del contrato, con su enlace (consulta datos.gov.co) |
| GET | `/api/modelos` | Qué aprendió cada modelo, con cuántos contratos y cuánto acierta |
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
| GET | `/api/contratos/{id}/ruta` | Ruta para actuar: a quién pedir explicaciones, dónde denunciar y cómo demandar, según lo ya hecho |
| POST | `/api/contratos/{id}/documento` | Carta en Word de ese contrato (las de `/api/casos/{id}/documento` y `tutela`, `insistencia`, `queja_no_respuesta`, `reclamacion_previa`, `accion_popular`, `solicitud_nulidad`) |
| PUT | `/api/contratos/{id}/seguimiento` | Anota la fecha y el número de radicado del contrato |
| GET | `/api/contratos/{id}/comparar` | Contratos parecidos y cuánto costaron |
| GET | `/api/buscar?q=` | Sugerencias de municipios, entidades, contratistas y contratos |
| GET | `/api/ficha/{tipo}` · `/api/ficha/{tipo}/informe.pdf` | Ficha de una entidad, contratista, municipio o departamento · informe ciudadano en PDF |
| GET | `/api/abiertos` · `/api/abiertos/{id}` | Procesos que siguen abiertos, con sus señales |
| POST | `/api/abiertos/actualizar` · `/api/abiertos/{id}/observacion` | Volver a buscarlos · escribir la observación ciudadana (`?formato=docx` para Word) |
| GET/POST/DELETE | `/api/vigilados` | Lo que vigilas |
| GET | `/api/novedades` · POST `/api/novedades/vistas` | Novedades de lo que vigilas · marcarlas como vistas |
| GET | `/api/seguimiento.ics` | Calendario con los plazos de tus peticiones |
| GET | `/api/diagnostico` | Qué funciona, qué falta y cómo arreglarlo |
| GET | `/api/respaldo.zip` · POST `/api/respaldo/restaurar` | Copia de seguridad de tu trabajo · recuperarla (solo desde el mismo computador) |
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

> Vigía es un prototipo de monitoreo ciudadano sobre datos abiertos de SECOP II, que se publican con algunos días de retraso y pueden traer errores. Las cifras mostradas provienen directamente del dataset público y **no constituyen una acusación** sobre ninguna entidad o proveedor. Las alertas señalan **patrones estadísticos** que ameritan verificación humana.

---

## 📜 Licencia

MIT

