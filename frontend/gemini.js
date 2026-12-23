// =====================================================================
// VIGÍA — análisis con IA en la versión de internet. Cada persona pone su
// propia clave gratis de Google Gemini. La clave se queda en su navegador y
// solo se envía a Google: el servidor de Vigía nunca la recibe.
//
//  1. Con los datos abiertos del contrato, la IA dice qué pesa de verdad y
//     qué documentos conviene leer.
//  2. La persona descarga esos archivos de SECOP II (que no se los entrega a
//     un programa) y los elige. Las páginas con texto van como texto y las
//     escaneadas como imagen, para que Gemini las lea (OCR).
//  3. Cada cita se busca en el documento antes de mostrarla como comprobada.
// =====================================================================

const IA = (() => {
  const API = "https://generativelanguage.googleapis.com/v1beta";
  const CLAVE = "VIGIA_GEMINI";
  const GUARDADOS = "VIGIA_ANALISIS";
  const OBTENER = "https://aistudio.google.com/apikey";
  const MAX_GUARDADOS = 20;
  // Tamaño de cada envío: el plan gratis limita lo que se puede mandar por minuto.
  const TOKENS_ENVIO = 120000;
  const BYTES_ENVIO = 12 * 1024 * 1024;
  const MAX_ENVIOS = 10;
  const TOKENS_IMAGEN = 1200;
  const LETRAS_POR_TOKEN = 3.2;
  const ESPERA_MAX = 90; // segundos que vale la pena esperar un límite por minuto
  const ANCHO_PAGINA = 1400;
  const MAX_ARCHIVO = 80 * 1024 * 1024;

  const trabajos = new Map(); // id del contrato → { progreso, error, cancelar }
  let modelos = null; // los que ofrece Google a esta clave, del mejor al peor para leer documentos
  let instrucciones = null;
  let lectorPdf = null;
  let errorClave = "";
  let enInicio = "";

  class Falla extends Error {
    constructor(tipo, mensaje, espera = 0) {
      super(mensaje);
      this.tipo = tipo;
      this.espera = espera;
    }
  }

  // -- la clave --------------------------------------------------------------

  const cajas = () => [window.sessionStorage, window.localStorage];

  function clave() {
    for (const caja of cajas()) {
      try {
        const v = caja.getItem(CLAVE);
        if (v) return v;
      } catch (e) {
        /* el navegador no deja guardar */
      }
    }
    return "";
  }

  function guardarClave(valor, recordar) {
    olvidarClave();
    try {
      (recordar ? window.localStorage : window.sessionStorage).setItem(CLAVE, valor);
    } catch (e) {
      throw new Error("Tu navegador no deja guardar datos en esta página (¿ventana privada?).");
    }
  }

  function olvidarClave() {
    modelos = null;
    cajas().forEach((caja) => {
      try {
        caja.removeItem(CLAVE);
      } catch (e) {
        /* nada que borrar */
      }
    });
  }

  // -- Google Gemini -----------------------------------------------------------

  function leerError(estado, texto) {
    let m = texto.slice(0, 300);
    let detalles = [];
    try {
      const e = JSON.parse(texto).error || {};
      m = e.message || m;
      detalles = e.details || [];
    } catch (e) {
      /* no vino en JSON */
    }
    const bajo = texto.toLowerCase();
    if (/api_key_invalid|api key not valid|api key expired|unauthenticated/.test(bajo) || estado === 401) return new Falla("clave", "Google dice que la clave no es válida. Cópiala completa y vuelve a pegarla.");
    if (/location is not supported/.test(bajo)) return new Falla("fatal", "Google no ofrece Gemini en el lugar desde donde te conectas.");
    if (estado === 403) return new Falla("clave", "Google no le da permiso a esta clave. Crea una nueva en aistudio.google.com/apikey.");
    if (estado === 404 || (estado === 400 && /model.*(not found|not supported|deprecat)/.test(bajo))) return new Falla("modelo", "Ese modelo no está disponible para tu clave.");
    if (estado === 429) {
      const r = detalles.find((d) => d.retryDelay);
      const espera = r ? parseFloat(r.retryDelay) || 0 : Number((bajo.match(/retry in ([\d.]+)s/) || [])[1] || 0);
      if (/limit: 0\b/.test(bajo) || /per ?day|requestsperday/.test(bajo) || espera > ESPERA_MAX) return new Falla("cuota", "Se acabó la cuota gratis de hoy para tu clave. Vuelve a intentarlo mañana.");
      return new Falla("limite", "Gemini pide esperar un momento.", Math.max(espera, 15));
    }
    if (estado === 413 || (estado === 400 && /token count|too large|payload size|exceeds the maximum/.test(bajo))) return new Falla("fatal", "Los documentos son demasiado grandes para un solo análisis. Elige menos archivos.");
    if (estado === 400 && /schema/.test(bajo)) return new Falla("esquema", m);
    if (estado >= 500) return new Falla("servicio", "Gemini está saturado en este momento. Inténtalo en unos minutos.", 8);
    return new Falla("fatal", `Gemini no aceptó el pedido: ${m}`);
  }

  async function pedir(ruta, opciones, llave) {
    let r;
    try {
      r = await fetch(`${API}/${ruta}`, { ...opciones, headers: { "x-goog-api-key": llave, ...(opciones.body ? { "Content-Type": "application/json" } : {}) } });
    } catch (e) {
      if (e.name === "AbortError") throw e;
      throw new Falla("conexion", "No hay conexión con Google. Revisa tu internet e intenta otra vez.");
    }
    if (!r.ok) throw leerError(r.status, await r.text());
    return r;
  }

  const NO_LEE = /image|tts|audio|live|embed|vision|aqa|imagen|veo|lyria|robotic|computer|native|learnlm|gemma|guard|transcri|search|nano|tiny/i;

  // Igual que en revision_gratis.py: primero el «flash» más nuevo; el «pro» gratis tiene muy poca cuota.
  function ordenar(lista) {
    const nota = (id) => {
      const v = /gemini-(\d+(?:\.\d+)?)/.exec(id);
      return [/preview|exp/.test(id) ? 1 : 0, /pro/.test(id) && !/flash/.test(id) ? 2 : /lite/.test(id) ? 1 : 0, v ? -Number(v[1]) : 1, id.length];
    };
    return lista
      .filter((id) => /gemini/.test(id) && /flash|pro/.test(id) && !NO_LEE.test(id))
      .map((id) => ({ id, n: nota(id) }))
      .sort((a, b) => a.n.map((x, i) => x - b.n[i]).find((d) => d) || 0)
      .map((x) => x.id);
  }

  async function traerModelos(llave) {
    const r = await (await pedir("models?pageSize=1000", {}, llave)).json();
    const ids = ordenar((r.models || []).filter((m) => (m.supportedGenerationMethods || []).includes("generateContent")).map((m) => m.name.replace(/^models\//, "")));
    if (!ids.length) throw new Falla("fatal", "Tu clave funciona, pero Google no le ofrece ningún modelo que lea documentos.");
    return ids.slice(0, 8);
  }

  async function conectar(valor, recordar) {
    const llave = valor.trim();
    if (!/^[\x21-\x7e]{20,300}$/.test(llave)) throw new Error("Eso no parece una clave completa. Cópiala con el botón de copiar de Google AI Studio.");
    const lista = await traerModelos(llave);
    guardarClave(llave, recordar);
    modelos = lista;
    errorClave = "";
  }

  // La respuesta llega por pedazos: así la conexión no se cae mientras la IA lee.
  async function recibir(respuesta) {
    const lector = respuesta.body.getReader();
    const letras = new TextDecoder();
    let pendiente = "";
    let texto = "";
    let fin = "";
    for (;;) {
      const { done, value } = await lector.read();
      pendiente += done ? "\n" : letras.decode(value, { stream: true });
      const lineas = pendiente.split(/\r?\n/);
      pendiente = lineas.pop();
      for (const l of lineas) {
        if (!l.startsWith("data:")) continue;
        const d = JSON.parse(l.slice(5));
        if (d.error) throw leerError(d.error.code || 500, JSON.stringify(d));
        const c = (d.candidates || [])[0] || {};
        texto += ((c.content || {}).parts || []).filter((p) => p.text && !p.thought).map((p) => p.text).join("");
        fin = c.finishReason || (d.promptFeedback || {}).blockReason || fin;
      }
      if (done) break;
    }
    if (fin && fin !== "STOP") {
      throw new Falla("fatal", fin === "MAX_TOKENS" ? "La respuesta quedó incompleta por su tamaño. Elige menos archivos." : "Gemini no quiso analizar este contenido. Prueba con otros archivos.");
    }
    try {
      return JSON.parse(texto.slice(texto.indexOf("{"), texto.lastIndexOf("}") + 1));
    } catch (e) {
      throw new Falla("servicio", "La respuesta de Gemini llegó incompleta. Inténtalo otra vez.", 3);
    }
  }

  async function preguntar(plantilla, partes, { progreso, senal }) {
    const llave = clave();
    if (!llave) throw new Falla("clave", "Falta tu clave de Gemini.");
    if (!modelos) modelos = await traerModelos(llave);
    let ultima = null;
    for (const modelo of [...modelos]) {
      let conEsquema = true;
      for (let intento = 0; intento < 4; intento++) {
        const cuerpo = {
          systemInstruction: { parts: [{ text: plantilla.sistema + (conEsquema ? "" : `\n\nResponde solo con un JSON que siga este esquema:\n${JSON.stringify(plantilla.esquema)}`) }] },
          contents: [{ role: "user", parts: partes }],
          generationConfig: { responseMimeType: "application/json", ...(conEsquema ? { responseSchema: plantilla.esquema } : {}) },
        };
        try {
          const r = await pedir(`models/${encodeURIComponent(modelo)}:streamGenerateContent?alt=sse`, { method: "POST", body: JSON.stringify(cuerpo), signal: senal }, llave);
          const datos = await recibir(r);
          modelos = [modelo, ...modelos.filter((m) => m !== modelo)]; // el que funcionó, primero la próxima vez
          return { datos, modelo };
        } catch (e) {
          if (e.name === "AbortError") throw e;
          ultima = e instanceof Falla ? e : new Falla("conexion", "Se cortó la conexión con Google mientras leía. Deja la pantalla encendida e intenta otra vez.");
          if (ultima.tipo === "esquema" && conEsquema) conEsquema = false;
          else if ((ultima.tipo === "limite" || ultima.tipo === "servicio") && intento < 3) await esperar(ultima.espera * (ultima.tipo === "servicio" ? intento + 1 : 1), progreso, senal);
          else break;
        }
      }
      if (["clave", "conexion", "fatal"].includes(ultima.tipo)) throw ultima;
    }
    throw ultima;
  }

  async function esperar(segundos, progreso, senal) {
    for (let s = Math.ceil(segundos) + 1; s > 0; s--) {
      if (senal.aborted) throw new DOMException("", "AbortError");
      progreso(`Tu plan gratis pide una pausa. Sigo solo en ${s} s…`);
      await new Promise((r) => setTimeout(r, 1000));
    }
    progreso("Continúo con la lectura…");
  }

  // -- leer los archivos en el navegador ----------------------------------------

  async function pdfjs() {
    if (!lectorPdf) {
      const v = window.VIGIA_JS_VERSION;
      const base = new URL("pdfjs/", document.baseURI).href;
      lectorPdf = import(`${base}pdf.min.mjs?v=${v}`).then((m) => {
        m.GlobalWorkerOptions.workerSrc = `${base}pdf.worker.min.mjs?v=${v}`;
        return { abrir: (data) => m.getDocument({ data, useWasm: false, wasmUrl: base, isEvalSupported: false, verbosity: 0 }), OPS: m.OPS };
      });
      lectorPdf.catch(() => (lectorPdf = null));
    }
    return lectorPdf;
  }

  const lienzo = (ancho, alto) => Object.assign(document.createElement("canvas"), { width: Math.max(1, Math.round(ancho)), height: Math.max(1, Math.round(alto)) });
  const aJpeg = (c) => new Promise((ok, mal) => c.toBlob((b) => (b ? ok(b) : mal(new Error("sin imagen"))), "image/jpeg", 0.72));

  function enBlanco(c) {
    const chico = lienzo(40, 40);
    const x = chico.getContext("2d", { willReadFrequently: true });
    x.drawImage(c, 0, 0, 40, 40);
    const p = x.getImageData(0, 0, 40, 40).data;
    let min = 255;
    let max = 0;
    for (let i = 0; i < p.length; i += 4) (min = Math.min(min, p[i])), (max = Math.max(max, p[i]));
    return max - min < 6;
  }

  async function leerPdf(nombre, bytes, avance, senal) {
    const { abrir, OPS } = await pdfjs();
    const tarea = abrir(bytes);
    const pdf = await tarea.promise;
    const paginas = [];
    try {
      for (let n = 1; n <= pdf.numPages; n++) {
        if (senal.aborted) throw new DOMException("", "AbortError");
        if (n % 5 === 1) avance(`Abriendo ${nombre}: página ${n} de ${pdf.numPages}…`);
        const pag = await pdf.getPage(n);
        const t = (await pag.getTextContent()).items.map((i) => (i.str || "") + (i.hasEOL ? "\n" : "")).join("").trim();
        const hoja = { texto: t };
        if (t.length < 400) {
          // Poco texto: si hay una imagen es un escaneo (a veces con un sello digital encima) y la lee la IA.
          const ops = (await pag.getOperatorList()).fnArray;
          const conImagen = ops.some((o) => o === OPS.paintImageXObject || o === OPS.paintInlineImageXObject || o === OPS.paintImageMaskXObject);
          if (conImagen || !t) {
            const v1 = pag.getViewport({ scale: 1 });
            const v = pag.getViewport({ scale: Math.min(ANCHO_PAGINA / v1.width, 2200 / v1.height) });
            const c = lienzo(v.width, v.height);
            await pag.render({ canvas: c, viewport: v, background: "#fff" }).promise;
            if (!enBlanco(c)) hoja.imagen = await aJpeg(c);
            c.width = c.height = 1; // libera la memoria del celular
          }
        }
        pag.cleanup();
        paginas.push(hoja);
      }
    } finally {
      tarea.destroy();
    }
    return { nombre, paginas };
  }

  async function leerImagen(nombre, blob) {
    const b = await createImageBitmap(blob);
    const e = Math.min(1, 2000 / Math.max(b.width, b.height));
    const c = lienzo(b.width * e, b.height * e);
    c.getContext("2d").drawImage(b, 0, 0, c.width, c.height);
    b.close();
    return { nombre, paginas: [{ texto: "", imagen: await aJpeg(c) }] };
  }

  // Un ZIP, un Word y un Excel son lo mismo por dentro: una carpeta comprimida.
  async function abrirZip(bytes) {
    const v = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let fin = bytes.length - 22;
    while (fin >= 0 && v.getUint32(fin, true) !== 0x06054b50) fin--;
    if (fin < 0) throw new Error("el archivo está dañado");
    const archivos = [];
    let p = v.getUint32(fin + 16, true);
    for (let i = 0; i < Math.min(v.getUint16(fin + 10, true), 3000) && v.getUint32(p, true) === 0x02014b50; i++) {
      const [metodo, chico, grande, largo] = [v.getUint16(p + 10, true), v.getUint32(p + 20, true), v.getUint32(p + 24, true), v.getUint16(p + 28, true)];
      const donde = v.getUint32(p + 42, true);
      const nombre = new TextDecoder(v.getUint16(p + 8, true) & 0x800 ? "utf-8" : "windows-1252").decode(bytes.subarray(p + 46, p + 46 + largo));
      p += 46 + largo + v.getUint16(p + 30, true) + v.getUint16(p + 32, true);
      if (nombre.endsWith("/") || grande > MAX_ARCHIVO || donde + 30 > bytes.length) continue;
      archivos.push({
        nombre,
        leer: async () => {
          const ini = donde + 30 + v.getUint16(donde + 26, true) + v.getUint16(donde + 28, true);
          const dato = bytes.subarray(ini, ini + chico);
          if (metodo === 0) return dato;
          if (metodo !== 8) throw new Error("usa una compresión que el navegador no conoce");
          const salida = new Uint8Array(grande);
          const lector = new Blob([dato]).stream().pipeThrough(new DecompressionStream("deflate-raw")).getReader();
          for (let hasta = 0; ; ) {
            const { done, value } = await lector.read();
            if (done) return salida;
            if (hasta + value.length > grande) throw new Error("el archivo está dañado");
            salida.set(value, hasta);
            hasta += value.length;
          }
        },
      });
    }
    return archivos;
  }

  const xml = (bytes) => new DOMParser().parseFromString(new TextDecoder().decode(bytes), "application/xml");
  const hijos = (nodo, nombre) => [...nodo.getElementsByTagNameNS("*", nombre)];

  async function leerWord(nombre, bytes) {
    const doc = (await abrirZip(bytes)).find((a) => a.nombre === "word/document.xml");
    if (!doc) throw new Error("no es un documento de Word que se pueda leer");
    const texto = hijos(xml(await doc.leer()), "p").map((p) => hijos(p, "t").map((t) => t.textContent).join("")).filter(Boolean).join("\n");
    return { nombre, paginas: [{ texto }] };
  }

  async function leerExcel(nombre, bytes) {
    const partes = await abrirZip(bytes);
    const comunes = partes.find((a) => a.nombre === "xl/sharedStrings.xml");
    const textos = comunes ? hijos(xml(await comunes.leer()), "si").map((s) => hijos(s, "t").map((t) => t.textContent).join("")) : [];
    const hojas = [];
    for (const h of partes.filter((a) => /^xl\/worksheets\/[^/]+\.xml$/.test(a.nombre)).slice(0, 15)) {
      const filas = hijos(xml(await h.leer()), "row").map((f) => hijos(f, "c").map((c) => {
        const dato = (hijos(c, "v")[0] || hijos(c, "t")[0] || {}).textContent || "";
        return c.getAttribute("t") === "s" ? textos[Number(dato)] || "" : dato;
      }).join(" | "));
      hojas.push({ texto: filas.filter((f) => f.replace(/[ |]/g, "")).join("\n") });
    }
    return { nombre, paginas: hojas };
  }

  async function leerArchivos(archivos, avance, senal) {
    const docs = [];
    const fallas = [];
    const uno = async (nombre, bytes, nivel) => {
      const ext = (nombre.split(".").pop() || "").toLowerCase();
      const es = (...n) => n.every((x, i) => bytes[i] === x);
      if (es(0x25, 0x50, 0x44, 0x46) || ext === "pdf") return docs.push(await leerPdf(nombre, bytes, avance, senal));
      if (["jpg", "jpeg", "png", "webp"].includes(ext)) return docs.push(await leerImagen(nombre, new Blob([bytes])));
      if (ext === "docx") return docs.push(await leerWord(nombre, bytes));
      if (["xlsx", "xlsm"].includes(ext)) return docs.push(await leerExcel(nombre, bytes));
      if (["txt", "csv"].includes(ext)) return docs.push({ nombre, paginas: [{ texto: new TextDecoder().decode(bytes) }] });
      if (ext === "zip" && nivel === 0) {
        for (const a of (await abrirZip(bytes)).slice(0, 80)) await intentar(a.nombre.split("/").pop(), a.leer, nivel + 1);
        return null;
      }
      throw new Error(["doc", "xls", "rar", "7z"].includes(ext) ? `el formato .${ext} no se puede leer aquí; guárdalo como PDF` : "ese tipo de archivo no se puede leer");
    };
    const intentar = async (nombre, leer, nivel) => {
      if (/^(\.|~\$|Thumbs\.db)/.test(nombre)) return;
      try {
        avance(`Abriendo ${nombre}…`);
        await uno(nombre, await leer(), nivel);
      } catch (e) {
        if (e.name === "AbortError") throw e;
        fallas.push(`${nombre}: ${e.name === "PasswordException" ? "está protegido con contraseña" : /^(el|no|ese|usa)\b/.test(e.message) ? e.message : "no se pudo abrir"}`);
      }
    };
    for (const f of archivos) {
      if (f.size > MAX_ARCHIVO) fallas.push(`${f.name}: pesa más de 80 MB`);
      else await intentar(f.name, async () => new Uint8Array(await f.arrayBuffer()), 0);
    }
    return { docs: docs.filter((d) => d.paginas.some((p) => p.texto || p.imagen)), fallas };
  }

  // -- armar los envíos y comprobar las citas --------------------------------------

  function repartir(docs) {
    const envios = [];
    const fuera = new Set();
    let e = null;
    docs.forEach((d) => {
      let ultimo = null;
      d.paginas.forEach((p, i) => {
        if (!p.texto && !p.imagen) return;
        const tokens = Math.ceil(p.texto.length / LETRAS_POR_TOKEN) + 12 + (p.imagen ? TOKENS_IMAGEN : 0);
        const bytes = p.texto.length + (p.imagen ? p.imagen.size : 0);
        if (!e || (e.tokens && (e.tokens + tokens > TOKENS_ENVIO || e.bytes + bytes > BYTES_ENVIO))) {
          if (envios.length >= MAX_ENVIOS) return fuera.add(d.nombre);
          envios.push((e = { tokens: 0, bytes: 0, piezas: [] }));
          ultimo = null;
        }
        if (ultimo !== e) e.piezas.push({ texto: `\n<documento nombre="${d.nombre.replace(/["<>]/g, " ")}">` });
        ultimo = e;
        e.piezas.push({ texto: `${d.paginas.length > 1 ? `\n[Página ${i + 1}]` : ""}${p.imagen ? "\n(página escaneada, va como imagen)" : ""}\n${p.texto}` });
        if (p.imagen) e.piezas.push({ imagen: p.imagen });
        e.tokens += tokens;
        e.bytes += bytes;
      });
    });
    return { envios, fuera: [...fuera] };
  }

  const base64 = (blob) =>
    new Promise((ok, mal) => {
      const l = new FileReader();
      l.onload = () => ok(l.result.slice(l.result.indexOf(",") + 1));
      l.onerror = () => mal(l.error);
      l.readAsDataURL(blob);
    });

  async function aPartes(encabezado, piezas) {
    const partes = [{ text: encabezado }];
    for (const p of piezas) {
      if (p.imagen) partes.push({ inlineData: { mimeType: "image/jpeg", data: await base64(p.imagen) } });
      else if (partes[partes.length - 1].text !== undefined) partes[partes.length - 1].text += p.texto;
      else partes.push({ text: p.texto });
    }
    return partes;
  }

  const llano = (s) => String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^0-9a-z]+/g, " ").trim();
  const pegado = (s) => llano(s).replace(/ /g, ""); // los PDF a veces parten palabras: se compara sin espacios

  // La forma de la respuesta la garantiza Google casi siempre; si falta algo, que no se dañe la pantalla.
  function completar(r) {
    const lista = (x) => (Array.isArray(x) ? x : []);
    const hallazgos = lista(r.hallazgos).filter((h) => h && h.titulo);
    const orden = { alta: 0, media: 1, baja: 2 };
    hallazgos.forEach((h) => {
      h.severidad = h.severidad in orden ? h.severidad : "media";
      h.evidencia = lista(h.evidencia).filter((e) => e && e.cita);
    });
    hallazgos.sort((a, b) => orden[a.severidad] - orden[b.severidad]);
    const textos = (x) => lista(x).filter((t) => typeof t === "string" && t);
    return { ...r, hallazgos, documentos_faltantes: textos(r.documentos_faltantes), preguntas_peticion: textos(r.preguntas_peticion) };
  }

  // true: la cita está en el documento (corrige la página). false: no está. null: viene de un escaneo y hay que mirarla.
  function comprobar(resultado, docs) {
    const lista = docs.map((d) => ({ nombre: d.nombre, clave: llano(d.nombre), paginas: d.paginas.map((p) => pegado(p.texto)), escaneada: d.paginas.map((p) => Boolean(p.imagen)) }));
    resultado.hallazgos.forEach((h) => {
      h.evidencia.forEach((e) => {
        const trozos = String(e.cita).split(/\.{3}|…|\[[\s.]*\]/).map(pegado).filter((t) => t.length >= 8);
        const n = llano(e.documento);
        const suyos = lista.filter((d) => n && (d.clave === n || d.clave.includes(n) || n.includes(d.clave)));
        e.verificada = false;
        if (!trozos.length) return void (e.verificada = null);
        for (const d of [...suyos, ...lista.filter((x) => !suyos.includes(x))]) {
          const todo = d.paginas.join("");
          if (!trozos.every((t) => todo.includes(t))) continue;
          const pag = d.paginas.findIndex((t) => t.includes(trozos[0]));
          e.documento = d.nombre;
          if (pag >= 0 && d.paginas.length > 1) e.pagina = String(pag + 1);
          return void (e.verificada = true);
        }
        const pag = parseInt(e.pagina, 10);
        const donde = suyos.length ? suyos : lista;
        // Solo se deja «por mirar» si la página que cita era un escaneo; si tenía texto y la cita no está, no sirve.
        if (donde.some((d) => (pag && pag <= d.escaneada.length ? d.escaneada[pag - 1] : d.escaneada.some(Boolean)))) e.verificada = null;
      });
    });
    return resultado;
  }

  // Un número con forma de cédula o un correo no se guarda ni se muestra, aunque la IA lo copie.
  const sinDatosPersonales = (s) =>
    String(s || "")
      .replace(/[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g, "[correo oculto]")
      .replace(/\b(c\.?\s?c\.?|c[eé]dula(?:\s+de\s+ciudadan[ií]a)?)(\s*(?:n[°ºo.]*|número|:)?\s*)\d[\d.\s]{5,13}\d/gi, "$1$2[número oculto]");

  function limpiar(x) {
    if (typeof x === "string") return sinDatosPersonales(x);
    if (Array.isArray(x)) return x.map(limpiar);
    if (x && typeof x === "object") return Object.fromEntries(Object.entries(x).map(([k, v]) => [k, limpiar(v)]));
    return x;
  }

  // -- los dos análisis ---------------------------------------------------------

  const CAMPOS = ["id_contrato", "nombre_entidad", "proveedor_adjudicado", "valor_del_contrato", "valor_pagado", "fecha_de_firma", "fecha_inicio", "fecha_fin", "modalidad_de_contratacion",
    "justificacion_modalidad", "tipo_de_contrato", "estado_contrato", "objeto_del_contrato", "proceso_de_compra", "departamento", "municipio"];

  async function reunir(id) {
    const ruta = `/api/contratos/${encodeURIComponent(id)}`;
    const [ficha, expediente, comparar, documentos] = await Promise.allSettled([apiGet(`${ruta}/alertas`), apiGet(`${ruta}/expediente`), apiGet(`${ruta}/comparar`), apiGet(`${ruta}/documentos`)]);
    if (ficha.status !== "fulfilled") throw new Falla("fatal", ficha.reason.message);
    const val = (x) => (x.status === "fulfilled" ? x.value : {});
    const { contrato, alertas } = ficha.value;
    const x = val(expediente);
    const c = val(comparar);
    return {
      contrato: Object.fromEntries(CAMPOS.filter((k) => contrato[k] != null && contrato[k] !== "").map((k) => [k, contrato[k]])),
      senales: (alertas || []).map((a) => ({ codigo: a.rule_id, titulo: a.titulo || a.rule_name || a.rule_id, detalle: a.description })),
      linea_de_tiempo: (x.linea_tiempo || []).slice(0, 40),
      senales_en_vivo: (x.senales || []).map((s) => ({ titulo: s.titulo, detalle: s.detalle })),
      precio: c.similares && c.similares.length ? { contratos_parecidos: c.similares.length, mediana: c.mediana, veces_la_mediana: c.veces_mediana, base: c.base_comparacion } : null,
      archivos: val(documentos).documentos || [],
    };
  }

  const pedirInstrucciones = () => (instrucciones = instrucciones || apiGet("/api/ia/instrucciones").catch((e) => ((instrucciones = null), Promise.reject(e))));

  async function analizarDatos(id, ctx) {
    ctx.progreso("Reuniendo los datos del contrato…");
    const [plantilla, d] = await Promise.all([pedirInstrucciones(), reunir(id)]);
    const { archivos, ...datos } = d;
    const lista = archivos.slice(0, 200).map((a, i) => `${i + 1}. ${a.nombre}${a.fecha ? ` (${a.fecha})` : ""}`).join("\n");
    ctx.progreso("La IA está estudiando el contrato…");
    const r = await preguntar(plantilla.datos, [{ text: `Datos abiertos del contrato:\n${JSON.stringify(datos, null, 1)}\n\nArchivos que publicó la entidad:\n${lista || "(ninguno)"}` }], ctx);
    const claves = (r.datos.documentos_clave || []).map((k) => ({ archivo: archivos[k.numero - 1], buscar: k.que_buscar })).filter((k) => k.archivo).slice(0, 5);
    const { documentos_clave: _, ...resto } = r.datos;
    return { datos: { ...limpiar(resto), documentos: claves.map((k) => ({ nombre: k.archivo.nombre, url: k.archivo.url, buscar: limpiar(k.buscar) })), modelo: r.modelo, fecha: new Date().toISOString() } };
  }

  async function analizarDocumentos(id, archivos, ctx) {
    const [plantilla, d, leidos] = await Promise.all([pedirInstrucciones(), reunir(id), leerArchivos(archivos, ctx.progreso, ctx.senal)]);
    if (!leidos.docs.length) throw new Falla("fatal", `No pude leer los archivos que elegiste. ${leidos.fallas.join(". ")}`);
    const { envios, fuera } = repartir(leidos.docs);
    const ficha = `Datos del contrato según SECOP II:\n${JSON.stringify(d.contrato, null, 1)}\n\nPistas del revisor automático (verifícalas):\n${JSON.stringify(d.senales, null, 1)}\n`;
    const parciales = [];
    let modelo = "";
    for (const [i, e] of envios.entries()) {
      const cual = envios.length > 1 ? ` (parte ${i + 1} de ${envios.length})` : "";
      ctx.progreso(`La IA está leyendo los documentos${cual}…`);
      const nota = envios.length > 1 ? `\nEl expediente es largo: esta es la parte ${i + 1} de ${envios.length}. No digas que falta un documento solo porque no está en esta parte.` : "";
      const r = await preguntar(plantilla.documentos, await aPartes(`${ficha}${nota}\nSiguen los documentos.`, e.piezas.concat({ texto: "\n\nRevisa todo y entrega tu análisis." })), ctx);
      parciales.push(r.datos);
      modelo = r.modelo;
    }
    let final = parciales[0];
    if (parciales.length > 1) {
      ctx.progreso("Juntando lo que encontró en todas las partes…");
      final = (await preguntar(plantilla.documentos, [{ text: `${ficha}\nYa leíste el expediente por partes. Estos son los resultados de cada parte. Únelos en un solo análisis: quita lo repetido, contrasta lo que dicen los ` +
        `documentos entre sí y conserva las citas letra por letra, con su documento y su página. No agregues citas nuevas.\n${JSON.stringify(parciales)}` }], ctx)).datos;
    }
    final = comprobar(completar(final), leidos.docs);
    const paginas = leidos.docs.reduce((n, x) => n + x.paginas.filter((p) => p.texto || p.imagen).length, 0);
    const escaneadas = leidos.docs.reduce((n, x) => n + x.paginas.filter((p) => p.imagen).length, 0);
    return { lectura: { ...limpiar(final), modelo, fecha: new Date().toISOString(), archivos: leidos.docs.map((x) => x.nombre), paginas, escaneadas, fallas: leidos.fallas, fuera } };
  }

  // -- resultados guardados en este navegador ---------------------------------------

  function guardados() {
    try {
      return JSON.parse(localStorage.getItem(GUARDADOS)) || {};
    } catch (e) {
      return {};
    }
  }

  function guardar(id, nuevo) {
    const todos = guardados();
    todos[id] = { ...todos[id], ...nuevo, visto: Date.now() };
    const orden = Object.keys(todos).sort((a, b) => todos[b].visto - todos[a].visto);
    for (let n = MAX_GUARDADOS; n > 0; n = Math.floor(n / 2)) {
      try {
        return localStorage.setItem(GUARDADOS, JSON.stringify(Object.fromEntries(orden.slice(0, n).map((k) => [k, todos[k]]))));
      } catch (e) {
        /* sin espacio: se guardan menos */
      }
    }
    return null;
  }

  // Si el navegador no deja guardar, el resultado se ve mientras la página esté abierta.
  const enMemoria = {};
  const resultado = (id) => enMemoria[id] || guardados()[id] || {};

  async function correr(id, tarea) {
    if ([...trabajos.values()].some((t) => t.progreso)) return avisar("Espera a que termine el análisis que está en curso.");
    const control = new AbortController();
    const t = { progreso: "Empezando…", cancelar: () => control.abort() };
    trabajos.set(id, t);
    pintar(id);
    let pantalla = null;
    try {
      pantalla = await navigator.wakeLock.request("screen"); // si la pantalla se apaga, el celular corta la conexión
    } catch (e) {
      /* no disponible */
    }
    try {
      const r = await tarea({ senal: control.signal, progreso: (texto) => ((t.progreso = texto), avance(id, texto)) });
      enMemoria[id] = { ...resultado(id), ...r };
      guardar(id, r);
      trabajos.delete(id);
      if (!document.querySelector(`[data-ia-contrato="${CSS.escape(id)}"]`)) avisar("La IA terminó de revisar el contrato. Ábrelo para ver el resultado.");
    } catch (e) {
      if (e.tipo === "clave") {
        olvidarClave();
        errorClave = e.message;
      }
      trabajos.set(id, { error: e.name === "AbortError" ? "" : e.message || "Algo falló. Inténtalo otra vez." });
    }
    if (pantalla) pantalla.release().catch(() => {});
    pintar(id);
    pintarInicio();
    return null;
  }

  // -- lo que se ve --------------------------------------------------------------

  function formulario() {
    return `<form class="clave-ia" data-ia-clave>
        <label class="campo campo--ancho"><span>Tu clave de Gemini</span>
          <input type="password" autocomplete="off" autocapitalize="none" spellcheck="false" placeholder="Pega aquí tu clave" required /></label>
        <button type="submit" class="btn btn--primary">Conectar</button>
        <label class="clave-ia__recordar"><input type="checkbox" checked /> Recordarla en este dispositivo</label>
      </form>
      <p class="clave-ia__msg" role="status">${escapeHtml(errorClave)}</p>
      <details class="plegable"><summary>No tengo clave: ¿cómo la saco gratis?</summary>
        <ol>
          <li>Abre <a class="link" href="${OBTENER}" target="_blank" rel="noopener">aistudio.google.com/apikey ↗</a> y entra con tu cuenta de Google.</li>
          <li>Acepta las condiciones y toca <strong>Crear clave de API</strong> («Create API key»). No pide tarjeta.</li>
          <li>Cópiala, vuelve aquí y pégala.</li>
        </ol>
      </details>
      <p class="nota">La clave se queda en este navegador y solo se envía a Google: Vigía no la recibe. Es como una contraseña: no la compartas, y en un equipo ajeno quita la marca de recordar. Google ofrece Gemini a mayores de 18 años y, en el plan gratis, puede usar lo que le envías para mejorar sus productos.</p>`;
  }

  function pintarInicio() {
    const caja = document.getElementById("ia-inicio");
    const publico = Publico.activo();
    const local = state.iaEstado && state.iaEstado.gratis;
    if (!caja || (!publico && !local)) return null;
    // El inicio se vuelve a cargar varias veces: si nada cambió no se toca, para no borrar la clave que alguien está pegando.
    const poner = (html) => {
      if (html !== enInicio) caja.innerHTML = enInicio = html;
      return null;
    };
    caja.hidden = false;
    const lista = publico ? Boolean(clave()) : local.disponible;
    if (lista) {
      return poner(`<div class="ia-lista"><p><strong>✓ La IA está conectada.</strong> Abre cualquier contrato y toca «${publico ? "Análisis con IA" : "Documentos"}» para que lo revise a fondo.</p>
        ${publico ? `<button type="button" class="btn btn--small" data-ia-quitar>Quitar mi clave</button>` : ""}</div>`);
    }
    return poner(`<h2>Que la IA revise los contratos por ti</h2>
      <p>Pon tu clave gratis de Google Gemini. La IA estudia cada contrato, lee sus documentos, <strong>también los escaneados</strong>, y te muestra lo que no cuadra, con la cita y la página.</p>
      ${publico ? formulario() : provHtml(local.proveedores.find((p) => p.id === "gemini"), state.iaEstado)}`);
  }

  const nivelHtml = (n, r) => `<p><span class="nivel nivel--${escapeHtml(n)}">${escapeHtml(NIVEL_LABEL[n] || n || "")}</span> <span class="nota">Gemini (${escapeHtml(r.modelo)}), ${fmtDate(r.fecha.slice(0, 10))}</span></p>`;
  const listaHtml = (t, l) => ((l || []).length ? `<h4>${t}</h4><ul>${l.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul>` : "");

  function datosHtml(r) {
    return `<section class="ia-parte">${nivelHtml(r.nivel_preocupacion, r)}
      <p>${escapeHtml(r.resumen)}</p>
      <div class="motivos">${(r.puntos || []).map((p) => `<article class="motivo"><h4>${escapeHtml(p.titulo)}</h4><p>${escapeHtml(p.explicacion)}</p></article>`).join("")}</div>
      ${listaHtml("Preguntas para la entidad", r.preguntas)}
      ${(r.preguntas || []).length ? `<button type="button" class="btn btn--small" data-ia-copiar="preguntas">Copiar las preguntas</button>` : ""}
    </section>`;
  }

  function lecturaHtml(r) {
    const sinSoporte = (h) => h.evidencia.length > 0 && h.evidencia.every((e) => e.verificada === false);
    const firmes = r.hallazgos.filter((h) => h.evidencia.length && !sinSoporte(h));
    const flojos = r.hallazgos.filter((h) => !firmes.includes(h));
    const citas = r.hallazgos.flatMap((h) => h.evidencia);
    const bien = citas.filter((e) => e.verificada === true).length;
    const mirar = citas.filter((e) => e.verificada === null).length;
    return `<section class="ia-parte"><h3>Lo que encontró en los documentos</h3>${nivelHtml(r.nivel_preocupacion, r)}
      <p>${escapeHtml(r.resumen)}</p>
      <p class="nota">Leyó ${fmtNum(r.paginas)} ${r.paginas === 1 ? "página" : "páginas"}${r.escaneadas ? `, ${fmtNum(r.escaneadas)} ${r.escaneadas === 1 ? "escaneada" : "escaneadas"}` : ""}, de: ${escapeHtml(r.archivos.join(", "))}.
        ${citas.length ? `Vigía buscó cada cita en el documento: ${fmtNum(bien)} de ${fmtNum(citas.length)} ${bien === 1 ? "está" : "están"} tal cual${mirar ? ` y ${fmtNum(mirar)} ${mirar === 1 ? "viene" : "vienen"} de páginas escaneadas, que debes mirar tú` : ""}.` : ""}</p>
      ${r.fallas.length || r.fuera.length ? `<p class="cita__warn">No se leyó: ${escapeHtml([...r.fallas, ...r.fuera.map((n) => `${n} (quedó incompleto: es demasiado largo)`)].join("; "))}.</p>` : ""}
      ${firmes.length ? firmes.map((h) => hallazgoHtml(h)).join("") : `<p><strong>No encontró irregularidades con soporte en estos documentos.</strong> Eso no garantiza que todo esté bien: solo leyó los archivos que elegiste.</p>`}
      ${flojos.length ? `<details class="plegable"><summary>Sin cita comprobada: no las uses sin confirmarlas (${fmtNum(flojos.length)})</summary>${flojos.map((h) => hallazgoHtml(h)).join("")}</details>` : ""}
      ${listaHtml("Documentos que conviene pedir", r.documentos_faltantes)}
      ${listaHtml("Preguntas para la entidad", r.preguntas_peticion)}
      <button type="button" class="btn btn--small" data-ia-copiar="lectura">Copiar el análisis</button>
    </section>`;
  }

  function archivosHtml(r) {
    const claves = (r.datos && r.datos.documentos) || [];
    return `<section class="ia-parte"><h3>${r.lectura ? "Leer otros documentos" : "Que lea los documentos a fondo"}</h3>
      <p>SECOP II solo le entrega los archivos a una persona, así que este paso lo haces tú:</p>
      <ol>
        <li>${claves.length ? "Descarga estos, que son los que más ayudan a aclarar el contrato:" : `Descarga los que quieras de la pestaña <button type="button" class="link-btn" data-abrir-tab="documentos">Documentos</button>.`}
          ${claves.length ? `<ul class="archivos__lista">${claves.map((d) => `<li><a class="link" href="${urlSegura(d.url)}" target="_blank" rel="noopener">${escapeHtml(d.nombre)}</a><br><span class="nota">${escapeHtml(d.buscar)}</span></li>`).join("")}</ul>
          <p class="nota">Todos los archivos están en la pestaña <button type="button" class="link-btn" data-abrir-tab="documentos">Documentos</button>.</p>` : ""}</li>
        <li>Elígelos aquí, todos de una vez. La IA los lee enteros, también los escaneados.
          <label class="btn btn--primary ia-elegir">Elegir los archivos<input type="file" multiple data-ia-archivos /></label></li>
      </ol>
      <p class="nota">Los archivos van de tu dispositivo a Google, no a Vigía. Sirven PDF, Word, Excel, fotos y ZIP.</p></section>`;
  }

  function panelHtml(id) {
    if (!clave()) return `<h3>Que la IA revise este contrato</h3><p>Pon tu clave gratis de Google Gemini una sola vez. Sirve para todos los contratos.</p>${formulario()}`;
    const t = trabajos.get(id) || {};
    if (t.progreso) {
      return `<div class="ia-box" role="status"><p><span class="spinner"></span> <span data-ia-progreso>${escapeHtml(t.progreso)}</span></p>
        <p class="nota">Puede tardar unos minutos. Deja esta página abierta y la pantalla encendida.</p>
        <button type="button" class="btn btn--small" data-ia-cancelar>Cancelar</button></div>`;
    }
    const r = resultado(id);
    const error = t.error ? `<p class="cita__warn" role="alert">${escapeHtml(t.error)}</p>` : "";
    if (!r.datos && !r.lectura) {
      return `<h3>Que la IA revise este contrato</h3>${error}
        <p>Primero estudia los datos, las señales, los precios y las fechas, y te dice qué documentos vale la pena leer. Después los lee a fondo.</p>
        <button type="button" class="btn btn--primary" data-ia-datos>Analizar este contrato</button>`;
    }
    return `${error}${r.lectura ? lecturaHtml(r.lectura) : ""}${r.datos ? (r.lectura ? `<details class="plegable"><summary>Lo que vio en los datos del contrato</summary>${datosHtml(r.datos)}</details>` : datosHtml(r.datos)) : ""}
      ${archivosHtml(r)}
      <p class="nota">Lo escribió una inteligencia artificial y puede equivocarse. Son indicios, no acusaciones: confirma cada cita en el documento antes de usarla. <button type="button" class="link-btn" data-ia-datos>Analizar otra vez</button></p>`;
  }

  const cajaDe = (id) => document.querySelector(`#modal-body [data-ia-contrato="${CSS.escape(id)}"]`);

  function pintar(id) {
    const caja = cajaDe(id);
    if (caja) caja.innerHTML = panelHtml(id);
  }

  function avance(id, texto) {
    const caja = cajaDe(id);
    const s = caja && caja.querySelector("[data-ia-progreso]");
    if (s) s.textContent = texto;
  }

  function abrirPanel(panel, id) {
    panel.innerHTML = `<div class="ia-panel" data-ia-contrato="${escapeHtml(id)}"></div>`;
    pintar(id);
  }

  function comoTexto(id, que) {
    const r = resultado(id);
    if (que === "preguntas") return r.datos.preguntas.map((p, i) => `${i + 1}. ${p}`).join("\n");
    const l = r.lectura;
    const hechos = l.hallazgos.filter((h) => h.evidencia.some((e) => e.verificada !== false)).map((h, i) => {
      const citas = h.evidencia.filter((e) => e.verificada !== false).map((e) => `   «${e.cita}» (${e.documento}${e.pagina && e.pagina !== "s/p" ? `, página ${e.pagina}` : ""}${e.verificada === null ? "; por confirmar en el escaneo" : ""})`);
      return [`${i + 1}. ${h.titulo}`, `   ${h.descripcion}`, ...citas, h.pregunta ? `   Pregunta: ${h.pregunta}` : ""].filter(Boolean).join("\n");
    });
    const preguntas = (l.preguntas_peticion || []).length ? `\n\nPreguntas para la entidad:\n${l.preguntas_peticion.map((p) => `- ${p}`).join("\n")}` : "";
    return `Contrato ${id}\n\n${l.resumen}\n\n${hechos.join("\n\n")}${preguntas}\n\nAnálisis hecho con inteligencia artificial en Vigía (${location.origin}). Son indicios por verificar.`;
  }

  document.addEventListener("submit", async (e) => {
    const f = e.target.closest("[data-ia-clave]");
    if (!f) return;
    e.preventDefault();
    const [campo, recordar] = f.querySelectorAll("input");
    const boton = f.querySelector("button");
    const msg = f.parentElement.querySelector(".clave-ia__msg");
    boton.disabled = true;
    msg.textContent = "Probando la clave con Google…";
    try {
      await conectar(campo.value, recordar.checked);
      campo.value = "";
      avisar("Listo: la IA quedó conectada.");
      pintarInicio();
      document.querySelectorAll("#modal-body [data-ia-contrato]").forEach((c) => pintar(c.dataset.iaContrato));
    } catch (err) {
      msg.textContent = err.message;
      boton.disabled = false;
    }
  });

  document.addEventListener("click", async (e) => {
    if (e.target.closest("[data-ia-quitar]")) {
      olvidarClave();
      pintarInicio();
      return avisar("Quité tu clave de este navegador. Si crees que alguien la vio, bórrala también en Google AI Studio.");
    }
    const caja = e.target.closest("[data-ia-contrato]");
    if (!caja) return null;
    const id = caja.dataset.iaContrato;
    if (e.target.closest("[data-ia-datos]")) return correr(id, (ctx) => analizarDatos(id, ctx));
    if (e.target.closest("[data-ia-cancelar]")) return (trabajos.get(id) || { cancelar() {} }).cancelar();
    const copiar = e.target.closest("[data-ia-copiar]");
    if (copiar) {
      try {
        await navigator.clipboard.writeText(comoTexto(id, copiar.dataset.iaCopiar));
        avisar("Copiado. Pégalo en tu petición o donde lo necesites.");
      } catch (err) {
        avisar("Tu navegador no dejó copiar. Selecciona el texto y cópialo a mano.");
      }
    }
    return null;
  });

  document.addEventListener("change", (e) => {
    const campo = e.target.closest("[data-ia-archivos]");
    if (!campo || !campo.files.length) return;
    const id = campo.closest("[data-ia-contrato]").dataset.iaContrato;
    const archivos = [...campo.files];
    correr(id, (ctx) => analizarDocumentos(id, archivos, ctx));
  });

  return { pintarInicio, abrirPanel };
})();
