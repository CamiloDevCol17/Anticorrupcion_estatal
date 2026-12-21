// =====================================================================
// VIGÍA — versión de internet. Se activa sola cuando el servidor dice que
// es público. No hay cuentas: los casos que sigues y lo que vigilas quedan
// en tu navegador, y el servidor los recibe solo para responderte.
// =====================================================================

const Publico = (() => {
  const REPO = "https://github.com/CamiloDevCol17/Anticorrupcion_estatal";
  const SEGUIMIENTO = "VIGIA_SEGUIMIENTO";
  const VIGILADOS = "VIGIA_VIGILADOS";
  const TIPOS = { entidad: "Entidad", proveedor: "Contratista", municipio: "Municipio", departamento: "Departamento", palabra: "Palabra en el objeto" };
  const DEPENDE_DE_MIS_CASOS = /^\/api\/(casos(\/[0-9a-f]{10}(\/documento|\/seguimiento)?)?|contratos\/[^/]+\/(ruta|documento|seguimiento)|seguimiento(\.csv|\.ics)?)$/;
  let datos = null; // información de los datos publicados; null = Vigía corre en tu computador
  let vigilancia = null; // última respuesta, para no preguntar lo mismo dos veces
  const esperar = (ms) => new Promise((r) => setTimeout(r, ms));

  // -- lo que guarda el navegador -----------------------------------------

  function leer(clave, vacio) {
    try {
      return JSON.parse(localStorage.getItem(clave)) || vacio;
    } catch (e) {
      return vacio;
    }
  }

  function guardar(clave, valor) {
    try {
      localStorage.setItem(clave, JSON.stringify(valor));
    } catch (e) {
      throw new Error("Tu navegador no deja guardar datos en esta página (¿ventana privada?).");
    }
  }

  const misCasos = () => leer(SEGUIMIENTO, { seguimiento: [], eventos: [] });
  const misVigilados = () => leer(VIGILADOS, []);

  // -- pedidos al servidor --------------------------------------------------

  // Si el servidor está despertando o hay mucha gente, se espera un poco y se intenta otra vez.
  async function pedir(ruta, opciones) {
    for (let intento = 0; ; intento++) {
      let res = null;
      try {
        res = await fetch(`${API_BASE}${ruta}`, opciones);
      } catch (e) {
        if (intento >= 2) throw new Error("No hay conexión con Vigía. Revisa tu internet e intenta otra vez.");
      }
      if (res && (![429, 502, 503, 504].includes(res.status) || intento >= 2)) return res;
      await esperar(4000 * (intento + 1));
    }
  }

  async function leerJson(res) {
    const d = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(d.detail || `Error ${res.status}`);
    return d;
  }

  const enviar = (ruta, cuerpo) => pedir(ruta, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cuerpo) });
  const conMisCasos = (metodo, ruta, cuerpo) => enviar("/api/mio", { metodo, ruta, cuerpo, ...misCasos() });

  async function novedades() {
    const lista = misVigilados();
    if (!lista.length) return { vigilados: [], sin_ver: 0, novedades: [], tipos: TIPOS };
    const firma = JSON.stringify(lista);
    if (!vigilancia || vigilancia.firma !== firma) vigilancia = { firma, r: enviar("/api/vigilancia", { vigilados: lista }).then(leerJson) };
    try {
      return await vigilancia.r;
    } catch (e) {
      vigilancia = null;
      throw e;
    }
  }

  function vigilar({ tipo, clave, nombre }) {
    clave = String(clave || "").trim().replace(/\s+/g, " ");
    if (tipo === "palabra" && clave.length < 4) throw new Error("Escribe al menos 4 letras para vigilar una palabra.");
    const lista = misVigilados();
    const ya = lista.find((v) => v.tipo === tipo && v.clave === clave);
    if (ya) return { ...ya, ya_existia: true };
    if (lista.length >= 40) throw new Error("Ya vigilas 40 cosas: quita alguna antes de agregar otra.");
    const v = { id: Math.max(0, ...lista.map((x) => x.id)) + 1, tipo, clave, nombre: nombre || clave.replace("|", ", "), desde: datos.version, visto: datos.version };
    guardar(VIGILADOS, [...lista, v]);
    return { ...v, ya_existia: false };
  }

  // Devuelve null si la página corre en tu computador o si el pedido va normal al servidor.
  function atender(metodo, camino, cuerpo) {
    if (!datos) return null;
    const ruta = camino.split("?")[0];
    if (ruta === "/api/vigilados" && metodo === "GET") return novedades();
    if (ruta === "/api/novedades" && metodo === "GET") return novedades();
    if (ruta === "/api/vigilados") return (async () => vigilar(cuerpo))();
    if (ruta.startsWith("/api/vigilados/")) return (async () => guardar(VIGILADOS, misVigilados().filter((v) => v.id !== Number(ruta.split("/").pop()))))();
    if (ruta === "/api/novedades/vistas") return (async () => guardar(VIGILADOS, misVigilados().map((v) => ({ ...v, visto: datos.version }))))();
    if (ruta === "/api/seguimiento" && !misCasos().seguimiento.length) return Promise.resolve({ por_estado: {}, en_curso: 0, vencidos: 0, por_vencer: 0, alertas: [] });
    if (metodo === "PUT") {
      return conMisCasos("PUT", camino, cuerpo).then(leerJson).then((r) => {
        guardar(SEGUIMIENTO, r.guardar);
        return r.respuesta;
      });
    }
    if (metodo === "GET" && DEPENDE_DE_MIS_CASOS.test(ruta) && misCasos().seguimiento.length) return conMisCasos("GET", camino).then(leerJson);
    if (metodo === "GET" && ruta.startsWith("/api/ficha/")) {
      return pedir(camino).then(leerJson).then((f) => ({ ...f, vigilado_id: (misVigilados().find((v) => v.tipo === f.tipo && v.clave === f.clave) || {}).id || null }));
    }
    return metodo === "GET" ? pedir(camino).then(leerJson) : enviar(camino, cuerpo).then(leerJson);
  }

  // Cartas en Word: la respuesta es un archivo
  const documento = (camino, cuerpo) =>
    !datos ? null : DEPENDE_DE_MIS_CASOS.test(camino.split("?")[0]) && misCasos().seguimiento.length ? conMisCasos("POST", camino, cuerpo) : enviar(camino, cuerpo);

  // -- la página --------------------------------------------------------------

  const fechaDatos = () => fmtDate(datos.version.slice(0, 10));

  function acerca() {
    document.getElementById("acerca-datos").innerHTML = `Vigía revisó <strong>${fmtNum(datos.revisados)} contratos</strong> firmados entre el ${fmtDate(datos.desde)} y el ${fmtDate(datos.hasta)}, los publicados en SECOP II en todo el país. Los datos son del ${fechaDatos()} y se renuevan cada día.`;
    document.getElementById("acerca-publicados").textContent = `Se pueden abrir ${fmtNum(datos.publicados)}: los que tienen alertas importantes, los de más de 100 millones, los que no son de prestación de servicios y los demás contratos de esas mismas empresas y personas. Los totales de cada entidad y municipio sí cuentan todos.`;
  }

  async function activar(salud) {
    document.documentElement.classList.add("es-publico");
    document.querySelectorAll("[data-repo]").forEach((a) => (a.href = REPO + (a.dataset.repo || "")));
    const texto = document.getElementById("db-status-text");
    const el = document.getElementById("db-status");
    for (let n = 0; !salud.datos; n++) {
      texto.textContent = "Preparando los datos…";
      document.getElementById("despertando").hidden = false;
      await esperar(n < 10 ? 5000 : 15000);
      salud = await pedir("/api/health").then((r) => r.json()).catch(() => salud);
    }
    document.getElementById("despertando").hidden = true;
    datos = salud.datos;
    state.abiertosPedidos = true; // los procesos abiertos vienen con los datos de cada día
    el.className = "conexion is-ok";
    el.dataset.ir = "acerca";
    el.title = "De dónde salen los datos y cómo se cuida tu privacidad";
    texto.textContent = `Datos del ${fechaDatos()}`;
    acerca();
    document.addEventListener("click", (e) => {
      const a = e.target.closest('a[href*="/api/seguimiento."]');
      if (a) {
        e.preventDefault();
        const camino = a.getAttribute("href").slice(a.getAttribute("href").indexOf("/api/"));
        guardarArchivo(conMisCasos("GET", camino), camino.split("/").pop()).catch((err) => avisar(err.message));
      }
      const c = e.target.closest("[data-compartir]");
      if (c) compartir(c.dataset.compartir, c.dataset.compartirTexto);
    });
  }

  // Enlaces que se comparten: ?contrato=… o ?ficha=municipio&clave=…
  function abrirEnlace() {
    if (!datos) return;
    const p = new URLSearchParams(location.search);
    if (!p.toString()) return;
    history.replaceState(null, "", location.pathname + location.hash);
    if (p.get("contrato")) openAlerts(p.get("contrato"));
    else if (FICHA_TITULO[p.get("ficha")] && p.get("clave")) abrirFicha(p.get("ficha"), p.get("clave"));
  }

  async function compartir(consulta, texto) {
    const url = `${location.origin}/?${consulta}`;
    if (navigator.share) {
      try {
        await navigator.share({ title: "Vigía", text: texto, url });
      } catch (e) {
        /* la persona cerró el menú de compartir */
      }
      return;
    }
    try {
      await navigator.clipboard.writeText(url);
      avisar("Enlace copiado. Pégalo en WhatsApp, en un correo o donde quieras.");
    } catch (e) {
      avisar(url);
    }
  }

  const botonCompartir = (consulta, texto) =>
    datos ? `<button type="button" class="btn btn--small" data-compartir="${escapeHtml(consulta)}" data-compartir-texto="${escapeHtml(texto)}">Compartir</button>` : "";

  // Con filtros distintos al lugar, las cuentas salen solo de los contratos publicados: se dice claro.
  function notas() {
    if (!datos) return;
    const f = state.filters;
    const parcial = Boolean(f.q || f.modalidad || f.fechaInicio || f.fechaFin);
    const incompleta = !f.nivel || /medio|bajo|sin_alertas/.test(f.nivel);
    const corto = `De los ${fmtNum(datos.revisados)} contratos revisados, aquí se pueden abrir ${fmtNum(datos.publicados)}.`;
    document.getElementById("nota-estadisticas").textContent = parcial
      ? `Con estos filtros las cifras cuentan solo los contratos que se pueden abrir aquí. ${corto} Filtra solo por lugar para ver los totales completos.`
      : `Cuentan los ${fmtNum(datos.revisados)} contratos revisados en todo el país.`;
    document.getElementById("nota-contratos").innerHTML = incompleta ? `${corto} <button type="button" class="link-btn" data-ir="acerca">Por qué</button>` : "";
  }

  return { activar, atender, documento, pedir, abrirEnlace, botonCompartir, notas, activo: () => Boolean(datos), datos: () => datos };
})();
