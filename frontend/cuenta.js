// =====================================================================
// VIGÍA — ingreso del equipo y señal de que la página sigue abierta.
// Para buscar, denunciar y vigilar no hace falta cuenta. El panel de
// administración está en admin.js y solo se descarga si entra un admin.
// =====================================================================

const Cuenta = (() => {
  const PISTA = "VIGIA_CUENTA"; // solo dice «aquí entró alguien del equipo»: la sesión va en una cookie que la página no puede leer
  const DIA = "VIGIA_DIA";
  const CADA = 45000;
  let info = null; // respuesta de /api/cuenta; null = todavía no se ha preguntado
  let panel = null; // promesa de admin.js

  async function pedir(metodo, ruta, cuerpo) {
    let res;
    try {
      res = await fetch(`${API_BASE}${ruta}`, {
        method: metodo,
        headers: cuerpo === undefined ? {} : { "Content-Type": "application/json" },
        body: cuerpo === undefined ? undefined : JSON.stringify(cuerpo),
      });
    } catch (e) {
      throw new Error("No hay conexión con Vigía. Revisa tu internet e intenta otra vez.");
    }
    const d = await res.json().catch(() => ({}));
    if (res.status === 401 && info && info.usuario) {
      info = { usuario: null };
      pintarBarra();
      if (["cuenta", "admin"].includes(state.vista)) mostrarVista("cuenta");
    }
    if (!res.ok) throw new Error(d.detail || `Error ${res.status}`);
    return d;
  }

  const yo = () => (info && info.usuario) || null;
  const esAdmin = () => Boolean(yo() && yo().rol === "admin" && !yo().debe_cambiar);

  function recordar(valor) {
    try {
      if (valor) localStorage.setItem(PISTA, "1");
      else localStorage.removeItem(PISTA);
    } catch (e) {
      /* sin almacenamiento: solo se pierde el atajo */
    }
  }

  async function revisar() {
    info = await pedir("GET", "/api/cuenta");
    recordar(Boolean(yo()));
    pintarBarra();
    return info;
  }

  function pintarBarra() {
    const b = document.getElementById("btn-cuenta");
    const u = yo();
    b.innerHTML = u ? `${escapeHtml(u.nombre.split(" ")[0])}${info.pendientes ? ` <span class="nav__badge nav__badge--alerta" title="Asignaciones sin terminar">${fmtNum(info.pendientes)}</span>` : ""}` : "Entrar";
    b.title = u ? "Tu cuenta y lo que te asignaron" : "Ingreso del equipo de Vigía";
    document.getElementById("tab-admin").hidden = !esAdmin();
  }

  // -- la vista ---------------------------------------------------------------

  const campoClave = (nombre, texto, uso) =>
    `<label class="campo"><span>${texto}</span><input type="password" name="${nombre}" autocomplete="${uso}" required${uso === "new-password" ? ' minlength="10"' : ""} /></label>`;
  const caja = (titulo, texto, cuerpo) =>
    `<article class="tarjeta entrada"><h2>${titulo}</h2>${texto ? `<p>${texto}</p>` : ""}${cuerpo}</article>`;
  const formulario = (accion, campos, boton) =>
    `<form class="formulario" data-cuenta-form="${accion}">${campos}<p class="error" role="alert" hidden></p><button type="submit" class="btn btn--primary">${boton}</button></form>`;

  const ESTADOS = { pendiente: "Pendiente", en_curso: "En curso", listo: "Listo" };

  function plazoTexto(a) {
    if (!a.plazo) return "";
    const hoy = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    const tarde = a.estado !== "listo" && a.plazo < hoy;
    return `<span class="${tarde ? "tarde" : ""}">${tarde ? "Venció el" : "Para el"} ${fechaCorta(a.plazo)}</span>`;
  }

  // Lo asignado abre directamente el contrato o la ficha
  const enlace = (a) =>
    a.tipo === "contrato"
      ? `<button type="button" class="link-btn" data-alerts="${escapeHtml(a.clave)}">${escapeHtml(a.titulo)}</button>`
      : `<button type="button" class="link-btn" data-ficha="${escapeHtml(a.tipo)}" data-ficha-clave="${escapeHtml(a.clave)}">${escapeHtml(a.titulo)}</button>`;

  function trabajoHtml(a) {
    return `<article class="tarjeta asignado asignado--${a.estado}">
        <p class="asignado__meta"><span class="ficha-estado ficha-estado--${a.estado}">${ESTADOS[a.estado]}</span> ${plazoTexto(a)} <span>Asignado el ${fechaCorta(a.creada)}</span></p>
        <h3>${enlace(a)}</h3>
        ${a.nota ? `<p class="asignado__nota">${escapeHtml(a.nota)}</p>` : ""}
        <form class="formulario" data-cuenta-form="avanzar" data-id="${a.id}">
          <label class="campo"><span>En qué va</span><select name="estado">${Object.entries(ESTADOS).map(([k, v]) => `<option value="${k}"${k === a.estado ? " selected" : ""}>${v}</option>`).join("")}</select></label>
          <label class="campo"><span>Lo que encontraste</span><textarea name="respuesta" rows="3" maxlength="4000">${escapeHtml(a.respuesta || "")}</textarea></label>
          <p class="error" role="alert" hidden></p>
          <button type="submit" class="btn btn--small btn--primary">Guardar</button>
        </form>
      </article>`;
  }

  async function mostrar() {
    const v = document.getElementById("cuenta-cuerpo");
    if (!info) v.innerHTML = `<p class="nota"><span class="spinner"></span> Cargando…</p>`;
    try {
      await revisar();
    } catch (err) {
      v.innerHTML = caja("No se pudo entrar", escapeHtml(err.message), `<button type="button" class="btn" data-ir="cuenta">Intentar otra vez</button>`);
      return;
    }
    const u = yo();
    document.getElementById("cuenta-titulo").textContent = u ? `Hola, ${u.nombre}` : "Ingreso del equipo";
    document.getElementById("cuenta-sub").textContent = u ? "" : "Es solo para quienes administran Vigía. Para buscar, denunciar y vigilar no necesitas cuenta.";
    if (!u && info.primera_vez) {
      v.innerHTML = caja("Crea la clave de administrador", "Es la primera vez que entras. El usuario es <strong>admin</strong> y la clave la escoges tú ahora.",
        formulario("crear-admin", campoClave("clave", "Clave (mínimo 10 caracteres)", "new-password") + campoClave("repetir", "Escríbela otra vez", "new-password"), "Crear y entrar"));
    } else if (!u && info.sin_configurar) {
      v.innerHTML = caja("Falta la clave de administrador", "En Render, abre el servicio, entra a <strong>Environment</strong> y agrega la variable <strong>VIGIA_ADMIN_CLAVE</strong> con la clave que quieras. El usuario es <strong>admin</strong>.", "");
    } else if (!u) {
      v.innerHTML = caja("Entrar", "", formulario("entrar",
        `<label class="campo"><span>Usuario</span><input type="text" name="usuario" autocomplete="username" autocapitalize="none" spellcheck="false" required /></label>${campoClave("clave", "Clave", "current-password")}`, "Entrar"));
      if (window.matchMedia("(min-width: 700px)").matches) v.querySelector("input").focus();
    } else if (u.debe_cambiar) {
      v.innerHTML = caja("Escoge tu clave", "La que te dieron es temporal. Escribe una que solo sepas tú.", cambioClave());
    } else {
      const t = await pedir("GET", "/api/cuenta/trabajo").catch(() => ({ asignaciones: [] }));
      v.innerHTML = `
        ${avisoClave(false)}
        ${esAdmin() ? `<div class="llamado"><p><strong>Administras Vigía.</strong> Mira cuánta gente hay en línea, crea usuarios y reparte el trabajo.</p><button type="button" class="btn btn--primary" data-ir="admin">Abrir administración</button></div>` : ""}
        <div class="seccion"><header class="seccion__head"><h2>Lo que te asignaron</h2></header>
          ${t.asignaciones.length ? `<div class="lista">${t.asignaciones.map(trabajoHtml).join("")}</div>` : `<p class="nota">No tienes nada asignado por ahora.</p>`}</div>
        <div class="seccion"><header class="seccion__head"><h2>Tu cuenta</h2></header>
          <details class="plegable"${u.clave_facil ? " open" : ""}><summary>Cambiar mi clave</summary>${cambioClave()}</details>
          <button type="button" class="btn" data-cuenta-salir>Cerrar sesión</button></div>`;
    }
  }

  const avisoClave = (boton = true) =>
    yo() && yo().clave_facil
      ? `<div class="llamado llamado--alerta"><p><strong>Tu clave es fácil de adivinar.</strong> Cámbiala por tres o cuatro palabras que no tengan relación. Con ella se administra toda la página.</p>${boton ? `<button type="button" class="btn btn--primary" data-ir="cuenta">Cambiar mi clave</button>` : ""}</div>`
      : "";

  const cambioClave = () =>
    formulario("clave", campoClave("actual", "Clave actual", "current-password") + campoClave("nueva", "Clave nueva (mínimo 10 caracteres)", "new-password") + campoClave("repetir", "Escríbela otra vez", "new-password"), "Guardar clave");

  async function enviar(form) {
    const accion = form.dataset.cuentaForm;
    const d = Object.fromEntries(new FormData(form));
    const error = form.querySelector(".error");
    const boton = form.querySelector("[type=submit]");
    error.hidden = true;
    if ("repetir" in d && d.repetir !== (d.nueva ?? d.clave)) {
      error.textContent = "Las dos claves no son iguales.";
      error.hidden = false;
      return;
    }
    delete d.repetir;
    const texto = boton.textContent;
    boton.disabled = true;
    boton.textContent = "Un momento…"; // revisar la clave es lento a propósito: así cuesta adivinarla
    try {
      if (accion === "avanzar") {
        await pedir("POST", `/api/cuenta/trabajo/${form.dataset.id}`, d);
        avisar("Guardado.");
        return await mostrar();
      }
      await pedir("POST", `/api/cuenta/${accion}`, d);
      form.reset();
      if (accion === "clave") avisar("Tu clave quedó cambiada.");
      await revisar();
      if (accion !== "clave" && esAdmin()) mostrarVista("admin");
      else await mostrar();
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
    } finally {
      boton.disabled = false;
      boton.textContent = texto;
    }
  }

  async function salir() {
    await pedir("POST", "/api/cuenta/salir", {}).catch(() => {});
    info = { usuario: null };
    recordar(false);
    pintarBarra();
    mostrarVista("cuenta");
  }

  // -- administración ------------------------------------------------------------

  function cargarPanel() {
    panel = panel || new Promise((ok, mal) => {
      const s = document.createElement("script");
      s.src = `admin.js?v=${window.VIGIA_JS_VERSION}`;
      s.onload = () => ok(window.Admin);
      s.onerror = () => {
        panel = null;
        mal(new Error("No se pudo cargar la administración. Revisa tu internet."));
      };
      document.head.append(s);
    });
    return panel;
  }

  async function mostrarAdmin() {
    if (!info) await revisar().catch(() => {});
    if (!esAdmin()) return mostrarVista("cuenta");
    try {
      (await cargarPanel()).abrir();
    } catch (err) {
      avisar(err.message);
    }
  }

  const botonAsignar = (tipo, clave, titulo) =>
    esAdmin() ? `<button type="button" class="btn btn--small" data-asignar="${tipo}" data-asignar-clave="${escapeHtml(clave)}" data-asignar-titulo="${escapeHtml(titulo)}">Asignar a alguien</button>` : "";

  // -- personas en línea ------------------------------------------------------------
  // El navegador se cuenta con un número al azar que cambia cada día. No dice quién es la persona ni qué busca.

  let ultima = 0;
  let respaldo = null; // si el navegador no deja guardar, el número dura lo que dure la página

  function numero() {
    const dia = new Date().toDateString();
    let n = respaldo;
    try {
      n = JSON.parse(localStorage.getItem(DIA)) || n;
    } catch (e) {
      /* se usa el de la página */
    }
    if (!n || n.dia !== dia) n = { dia, id: Array.from(crypto.getRandomValues(new Uint8Array(12)), (x) => x.toString(16).padStart(2, "0")).join(""), contada: false };
    return n;
  }

  function guardarNumero(n) {
    respaldo = n;
    try {
      localStorage.setItem(DIA, JSON.stringify(n));
    } catch (e) {
      /* queda en la página */
    }
  }

  async function senal() {
    if (document.visibilityState !== "visible") return;
    ultima = Date.now();
    const n = numero();
    guardarNumero(n);
    const seccion = state.ventana ? state.ventana.clave.split(":")[0] : state.vista;
    try {
      const res = await fetch(`${API_BASE}/api/presencia`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: n.id, nueva: !n.contada, seccion }) });
      if (res.ok && !n.contada) guardarNumero({ ...n, contada: true });
    } catch (e) {
      /* se intenta en la próxima */
    }
  }

  let reloj = null;
  function cambioSeccion() {
    if (!ultima) return; // todavía no ha empezado
    clearTimeout(reloj);
    reloj = setTimeout(senal, 4000); // quien solo pasa de largo no cuenta
  }

  async function iniciar() {
    document.addEventListener("submit", (e) => {
      const f = e.target.closest("[data-cuenta-form]");
      if (!f) return;
      e.preventDefault();
      enviar(f);
    });
    document.addEventListener("click", (e) => {
      if (e.target.closest("[data-cuenta-salir]")) salir();
      const a = e.target.closest("[data-asignar]");
      if (a) cargarPanel().then((p) => p.ventanaAsignar(a.dataset.asignar, a.dataset.asignarClave, a.dataset.asignarTitulo)).catch((err) => avisar(err.message));
    });
    senal();
    setInterval(senal, CADA);
    document.addEventListener("visibilitychange", () => Date.now() - ultima > CADA / 2 && senal());
    let pista = null;
    try {
      pista = localStorage.getItem(PISTA);
    } catch (e) {
      /* sin atajo */
    }
    if (pista) await revisar().catch(() => {});
  }

  return { iniciar, mostrar, mostrarAdmin, esAdmin, yo, pedir, avisoClave, botonAsignar, cambioSeccion, enlace, plazoTexto, ESTADOS, revisar };
})();
