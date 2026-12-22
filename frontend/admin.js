// =====================================================================
// VIGÍA — administración: personas en línea, usuarios, asignaciones y
// actividad. Se descarga solo cuando entra un administrador (cuenta.js);
// quien no lo es puede leer este archivo, pero el servidor no le responde.
// =====================================================================

window.Admin = (() => {
  const { pedir, enlace, plazoTexto, ESTADOS } = Cuenta;
  const SECCION = {
    inicio: "Inicio", contratos: "Lista de contratos", contrato: "Un contrato", ficha: "Una entidad, empresa o lugar", abiertos: "Abiertos hoy", casos: "Casos y denuncias",
    vigilancia: "Vigilancia", lote: "Revisar muchos", estadisticas: "Estadísticas", estado: "Estado y respaldo", acerca: "Acerca de", cuenta: "Ingreso del equipo", admin: "Administración",
  };
  const PESTANAS = { resumen: "En línea y visitas", usuarios: "Usuarios", asignaciones: "Asignaciones", actividad: "Actividad" };
  const el = (id) => document.getElementById(id);
  let pestana = "resumen";
  let reloj = null;
  let filtro = { persona: "", estado: "abiertas" };
  let datosAsignaciones = null;

  const plural = (n, uno, varios) => `${fmtNum(n)} ${n === 1 ? uno : varios}`;

  function hace(iso) {
    if (!iso) return "Nunca";
    const min = Math.round((Date.now() - new Date(iso)) / 60000);
    if (min < 2) return "Hace un momento";
    if (min < 60) return `Hace ${min} minutos`;
    if (min < 1440) return `Hace ${plural(Math.round(min / 60), "hora", "horas")}`;
    return min < 43200 ? `Hace ${plural(Math.round(min / 1440), "día", "días")}` : fmtDate(iso);
  }

  const fechaHora = (iso) => new Date(iso).toLocaleString("es-CO", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
  const cifra = (valor, texto, sub = "", id = "") => `<div><dt>${texto}</dt><dd${id ? ` id="${id}"` : ""}>${valor}</dd>${sub ? `<dd class="cifras__sub">${sub}</dd>` : ""}</div>`;

  // -- resumen -----------------------------------------------------------------

  function enLineaHtml(x) {
    const filas = Object.entries(x.secciones).map(([k, n]) => ({ nombre: SECCION[k] || k, valor: n }));
    return `<p class="en-vivo"><span class="en-vivo__punto" aria-hidden="true"></span><strong>${fmtNum(x.total)}</strong> <span>${x.total === 1 ? "persona en línea ahora" : "personas en línea ahora"}</span></p>
      <p class="nota">${x.total ? `${fmtNum(x.celular)} desde el celular y ${fmtNum(x.total - x.celular)} desde un computador.` : "En este momento nadie tiene Vigía abierta."}${x.equipo.length ? ` Del equipo: ${escapeHtml(x.equipo.join(", "))}.` : ""}</p>
      ${filas.length ? `<h3>Qué están viendo</h3>${barras(filas)}` : ""}`;
  }

  function columnasDia(dias) {
    const max = Math.max(...dias.map((d) => d.visitas), 1);
    return `<div class="columnas" role="img" aria-label="Personas que entraron cada día, últimos 30 días">
        <span class="columnas__max">${fmtNum(max)}</span>
        ${dias.map((d, i) => `<div class="columna" tabindex="0"><span class="columna__globo">${fechaCorta(d.dia)}<br><b>${plural(d.visitas, "persona", "personas")}</b><br>Hasta ${fmtNum(d.pico)} a la vez</span>
            <i style="height:${((100 * d.visitas) / max).toFixed(1)}%"></i><small>${(dias.length - 1 - i) % 7 === 0 ? fechaCorta(d.dia).replace(/ \d+$/, "") : ""}</small></div>`).join("")}
      </div>
      <details class="plegable"><summary>Ver los números</summary><div class="table-wrap"><table><thead><tr><th>Día</th><th class="num">Personas</th><th class="num">Máximo a la vez</th></tr></thead>
        <tbody>${dias.slice().reverse().map((d) => `<tr><td>${fechaCorta(d.dia)}</td><td class="num">${fmtNum(d.visitas)}</td><td class="num">${fmtNum(d.pico)}</td></tr>`).join("")}</tbody></table></div></details>`;
  }

  async function resumen() {
    const r = await pedir("GET", "/api/admin/resumen");
    const s = r.servidor;
    const vistas = Object.entries(r.hoy.secciones).slice(0, 6).map(([k, n]) => ({ nombre: SECCION[k] || k, valor: n }));
    el("admin-cuerpo").innerHTML = `
      ${Cuenta.avisoClave()}
      ${s.permanente ? "" : `<div class="tarjeta tarjeta--aviso"><h2>Los usuarios se van a borrar</h2><p>Este servidor pierde sus archivos cada vez que se reinicia. Para conservar los usuarios y las visitas, conecta una base de datos: en Render, crea una PostgreSQL y pon su dirección interna en la variable <strong>VIGIA_CUENTAS_URL</strong>.</p></div>`}
      <div class="rejilla">
        <article class="tarjeta" id="admin-en-linea" aria-live="polite">${enLineaHtml(r.en_linea)}</article>
        <article class="tarjeta"><h2>Hoy</h2>
          <dl class="cifras cifras--dentro">
            ${cifra(fmtNum(r.hoy.visitas), "Personas que entraron", r.hoy.visitas ? `${Math.round((100 * r.hoy.celular) / r.hoy.visitas)} % desde el celular` : "")}
            ${cifra(fmtNum(r.hoy.pico), "Máximo a la vez")}
          </dl>
          ${vistas.length ? `<h3>Lo más visto</h3>${barras(vistas)}` : ""}</article>
        <article class="tarjeta tarjeta--ancha"><h2>Personas por día</h2><p class="nota">Cada navegador cuenta una vez al día. No se guarda quién es ni su dirección IP.</p>${columnasDia(r.dias)}</article>
        <article class="tarjeta"><h2>Equipo</h2>
          <p>${plural(r.usuarios.activos, "usuario activo", "usuarios activos")} y ${plural(r.asignaciones_abiertas, "asignación sin terminar", "asignaciones sin terminar")}.</p>
          <div class="acciones"><button type="button" class="btn btn--small" data-admin-tab="usuarios">Ver usuarios</button><button type="button" class="btn btn--small" data-admin-tab="asignaciones">Ver asignaciones</button></div></article>
        <article class="tarjeta"><h2>Servidor</h2>
          <p>${s.datos ? `Datos del ${fmtDate(s.datos.version.slice(0, 10))}: ${fmtNum(s.datos.revisados)} contratos revisados y ${fmtNum(s.datos.publicados)} publicados.` : s.publico ? "Todavía está preparando los datos." : "Vigía corre en este computador."}</p><p class="nota">Encendido desde: ${fechaHora(s.encendido)}</p></article>
      </div>`;
    vigilarEnLinea();
  }

  function vigilarEnLinea() {
    clearInterval(reloj);
    reloj = setInterval(async () => {
      const caja = el("admin-en-linea");
      if (!caja || state.vista !== "admin") return clearInterval(reloj);
      if (document.visibilityState !== "visible") return;
      try {
        caja.innerHTML = enLineaHtml(await pedir("GET", "/api/admin/en-linea"));
      } catch (e) {
        /* se intenta en la próxima */
      }
    }, 15000);
  }

  // -- usuarios -------------------------------------------------------------------

  const opciones = (o, actual) => Object.entries(o).map(([k, v]) => `<option value="${escapeHtml(k)}"${String(k) === String(actual) ? " selected" : ""}>${escapeHtml(v)}</option>`).join("");
  const QUE_HACE = { admin: "Administrador: ve todo y gestiona usuarios", equipo: "Equipo: ve y responde lo que le asignen" };

  function accesoHtml(a) {
    const texto = `Hola, ${a.nombre}. Ya tienes cuenta en Vigía.\nEntra a ${location.origin}/#cuenta\nUsuario: ${a.usuario}\nClave temporal: ${a.clave}\nAl entrar te pide cambiarla.`;
    return `<div class="tarjeta tarjeta--aviso acceso-nuevo"><h2>Datos para ${escapeHtml(a.nombre)}</h2>
        <p>Usuario <strong>${escapeHtml(a.usuario)}</strong><br>Clave temporal <strong class="clave">${escapeHtml(a.clave)}</strong></p>
        <p class="nota">Envíaselos ahora: la clave no se vuelve a mostrar. Al entrar tendrá que cambiarla.</p>
        <button type="button" class="btn btn--primary" data-admin-copiar="${escapeHtml(texto)}">Copiar para enviar</button></div>`;
  }

  function usuarioHtml(u, yo) {
    const mio = u.id === yo;
    const pendiente = u.debe_cambiar ? "Todavía no ha cambiado la clave temporal" : "";
    return `<article class="tarjeta usuario${u.activo ? "" : " usuario--inactivo"}">
        <div class="usuario__t"><h3>${escapeHtml(u.nombre)}${mio ? " (tú)" : ""}</h3>
          <p class="nota">${escapeHtml(u.usuario)} · ${u.rol === "admin" ? "Administrador" : "Equipo"}${u.activo ? "" : " · Desactivado"}</p></div>
        <p class="usuario__d">Último ingreso: ${hace(u.ultimo_ingreso).toLowerCase()}${u.sesiones.length ? ` (${escapeHtml(u.sesiones[0].equipo)})` : ""}<br>
          ${u.asignadas ? `${plural(u.abiertas, "asignación sin terminar", "asignaciones sin terminar")} de ${fmtNum(u.asignadas)}` : "Sin asignaciones"}${pendiente ? `<br>${pendiente}` : ""}</p>
        <details class="usuario__mas"><summary>Gestionar</summary>
          <form class="formulario formulario--fila" data-admin-form="editar" data-id="${u.id}">
            <label class="campo"><span>Nombre</span><input name="nombre" value="${escapeHtml(u.nombre)}" maxlength="80" required /></label>
            <label class="campo"><span>Rol</span><select name="rol"${mio ? " disabled" : ""}>${opciones(QUE_HACE, u.rol)}</select></label>
            <button type="submit" class="btn btn--small">Guardar</button>
            <p class="error" role="alert" hidden></p>
          </form>
          <div class="acciones">
            ${mio ? `<button type="button" class="btn btn--small" data-ir="cuenta">Cambiar mi clave</button>` : `
            <button type="button" class="btn btn--small" data-admin-accion="clave" data-id="${u.id}">Dar clave nueva</button>
            <button type="button" class="btn btn--small" data-admin-accion="${u.activo ? "desactivar" : "activar"}" data-id="${u.id}">${u.activo ? "Desactivar" : "Activar"}</button>`}
            ${u.sesiones.length > (mio ? 1 : 0) ? `<button type="button" class="btn btn--small" data-admin-accion="cerrar" data-id="${u.id}">${mio ? "Cerrar mis otras sesiones" : "Cerrar sus sesiones"}</button>` : ""}
            ${mio ? "" : `<button type="button" class="btn btn--small btn--peligro" data-admin-accion="borrar" data-id="${u.id}" data-seguro="Toca otra vez para eliminar">Eliminar</button>`}
          </div>
        </details>
      </article>`;
  }

  async function usuarios(acceso) {
    const r = await pedir("GET", "/api/admin/usuarios");
    el("admin-cuerpo").innerHTML = `
      ${acceso ? accesoHtml(acceso) : ""}
      <details class="plegable" ${r.usuarios.length < 2 && !acceso ? "open" : ""}><summary>Crear un usuario</summary>
        <form class="formulario formulario--fila" data-admin-form="crear">
          <label class="campo"><span>Nombre</span><input name="nombre" maxlength="80" placeholder="Nombre y apellido" autocomplete="off" required /></label>
          <label class="campo"><span>Usuario</span><input name="usuario" maxlength="30" placeholder="Sin espacios ni tildes" autocomplete="off" autocapitalize="none" spellcheck="false" required /></label>
          <label class="campo"><span>Rol</span><select name="rol">${opciones(QUE_HACE, "equipo")}</select></label>
          <label class="campo"><span>Clave temporal</span><input name="clave" minlength="10" placeholder="Vacía: Vigía crea una" autocomplete="off" /></label>
          <button type="submit" class="btn btn--primary">Crear usuario</button>
          <p class="error" role="alert" hidden></p>
        </form></details>
      <div class="lista">${r.usuarios.map((u) => usuarioHtml(u, r.yo)).join("")}</div>`;
    if (acceso) document.querySelector(".acceso-nuevo").scrollIntoView({ block: "center" });
  }

  async function accionUsuario(b) {
    const { adminAccion: a, id } = b.dataset;
    const ruta = `/api/admin/usuarios/${id}`;
    if (a === "clave") return usuarios(await pedir("POST", `${ruta}/clave`, {}));
    if (a === "activar" || a === "desactivar") await pedir("PUT", ruta, { activo: a === "activar" });
    if (a === "cerrar") await pedir("POST", `${ruta}/cerrar`, {});
    if (a === "borrar") await pedir("DELETE", ruta);
    avisar({ activar: "Ya puede entrar.", desactivar: "Ya no puede entrar.", cerrar: "Sesiones cerradas.", borrar: "Usuario eliminado. Lo que tenía asignado quedó sin dueño." }[a]);
    return usuarios();
  }

  // -- asignaciones -----------------------------------------------------------------

  const listaPersonas = (ps, actual, vacio) => `${vacio ? `<option value="">${vacio}</option>` : ""}${ps.map((p) => `<option value="${p.id}"${String(p.id) === String(actual) ? " selected" : ""}>${escapeHtml(p.nombre)}</option>`).join("")}`;

  function asignacionHtml(a, personas) {
    const activa = personas.some((p) => p.id === a.usuario_id);
    return `<article class="tarjeta asignado asignado--${a.estado}">
        <p class="asignado__meta"><span class="ficha-estado ficha-estado--${a.estado}">${ESTADOS[a.estado]}</span> ${plazoTexto(a)} <span>${a.persona ? escapeHtml(a.persona) : "<strong>Sin dueño</strong>"}</span></p>
        <h3>${enlace(a)}</h3>
        ${a.nota ? `<p class="asignado__nota">${escapeHtml(a.nota)}</p>` : ""}
        ${a.respuesta ? `<div class="asignado__respuesta"><strong>Lo que encontró</strong><p>${escapeHtml(a.respuesta)}</p></div>` : ""}
        <details class="usuario__mas"><summary>Gestionar</summary>
          <form class="formulario formulario--fila" data-admin-form="reasignar" data-id="${a.id}">
            <label class="campo"><span>A quién</span><select name="usuario_id" required>${listaPersonas(personas, a.usuario_id, activa ? "" : "Elige a alguien")}</select></label>
            <label class="campo"><span>Estado</span><select name="estado">${opciones(ESTADOS, a.estado)}</select></label>
            <label class="campo"><span>Para cuándo</span><input type="date" name="plazo" value="${escapeHtml(a.plazo || "")}" /></label>
            <label class="campo campo--todo"><span>Qué debe revisar</span><textarea name="nota" rows="2" maxlength="2000">${escapeHtml(a.nota || "")}</textarea></label>
            <button type="submit" class="btn btn--small">Guardar</button>
            <button type="button" class="btn btn--small btn--peligro" data-admin-accion="quitar" data-id="${a.id}" data-seguro="Toca otra vez para quitar">Quitar</button>
            <p class="error" role="alert" hidden></p>
          </form></details>
      </article>`;
  }

  function formAsignar(personas, fijo) {
    return `<form class="formulario formulario--fila" data-admin-form="asignar"${fijo ? ` data-tipo="${escapeHtml(fijo.tipo)}" data-clave="${escapeHtml(fijo.clave)}" data-titulo="${escapeHtml(fijo.titulo)}"` : ""}>
        ${fijo ? "" : `<label class="campo"><span>Número del contrato</span><input name="contrato" placeholder="CO1.PCCNTR.…" autocomplete="off" spellcheck="false" required /></label>`}
        <label class="campo"><span>A quién</span><select name="usuario_id" required>${listaPersonas(personas, "", "Elige a alguien")}</select></label>
        <label class="campo"><span>Para cuándo (opcional)</span><input type="date" name="plazo" /></label>
        <label class="campo campo--todo"><span>Qué debe revisar (opcional)</span><textarea name="nota" rows="2" maxlength="2000" placeholder="Por ejemplo: pide los informes de ejecución y mira si la obra existe"></textarea></label>
        <button type="submit" class="btn btn--primary">Asignar</button>
        <p class="error" role="alert" hidden></p>
      </form>`;
  }

  function pintarAsignaciones() {
    const { asignaciones: todas, personas } = datosAsignaciones;
    const ver = todas.filter((a) => (!filtro.persona || (filtro.persona === "nadie" ? !a.persona : String(a.usuario_id) === filtro.persona)) && (filtro.estado === "abiertas" ? a.estado !== "listo" : !filtro.estado || a.estado === filtro.estado));
    el("admin-lista").innerHTML = `<p class="nota">${plural(ver.length, "asignación", "asignaciones")}</p>
      ${ver.length ? `<div class="lista">${ver.map((a) => asignacionHtml(a, personas)).join("")}</div>` : `<p>${todas.length ? "No hay ninguna con ese filtro." : "Todavía no has asignado nada. También puedes abrir cualquier contrato, entidad o municipio y tocar «Asignar a alguien»."}</p>`}`;
  }

  async function asignaciones() {
    datosAsignaciones = await pedir("GET", "/api/admin/asignaciones");
    const { asignaciones: todas, personas } = datosAsignaciones;
    el("admin-cuerpo").innerHTML = `
      <details class="plegable" ${todas.length ? "" : "open"}><summary>Asignar un contrato</summary>${formAsignar(personas)}</details>
      <div class="formulario formulario--fila">
        <label class="campo"><span>De quién</span><select data-admin-filtro="persona">${listaPersonas(personas, filtro.persona, "Todos")}${todas.some((a) => !a.persona) ? `<option value="nadie"${filtro.persona === "nadie" ? " selected" : ""}>Sin dueño</option>` : ""}</select></label>
        <label class="campo"><span>Estado</span><select data-admin-filtro="estado">${opciones({ abiertas: "Sin terminar", "": "Todas", ...ESTADOS }, filtro.estado)}</select></label>
      </div>
      <div id="admin-lista"></div>`;
    pintarAsignaciones();
  }

  async function ventanaAsignar(tipo, clave, titulo) {
    const turno = entrarVentana(`asignar:${tipo}:${clave}`, "Asignar a alguien", () => ventanaAsignar(tipo, clave, titulo));
    try {
      const r = await pedir("GET", "/api/admin/asignaciones");
      if (turno !== state.turno) return;
      const ya = r.asignaciones.filter((a) => a.tipo === tipo && a.clave === clave);
      el("modal-body").innerHTML = `<h3>${escapeHtml(titulo)}</h3>
        ${ya.length ? `<p class="nota">Ya lo tiene: ${ya.map((a) => `${escapeHtml(a.persona || "sin dueño")} (${ESTADOS[a.estado].toLowerCase()})`).join(", ")}.</p>` : ""}
        ${formAsignar(r.personas, { tipo, clave, titulo })}`;
    } catch (err) {
      errorVentana(turno, err);
    }
  }

  async function asignar(form, d) {
    const cuerpo = { usuario_id: d.usuario_id, plazo: d.plazo, nota: d.nota, tipo: form.dataset.tipo, clave: form.dataset.clave, titulo: form.dataset.titulo };
    if (!cuerpo.tipo) {
      const id = d.contrato.trim().toUpperCase();
      const c = (await apiGet(`/api/contratos/${encodeURIComponent(id)}/alertas`).catch(() => ({}))).contrato;
      if (!c || !c.nombre_entidad) throw new Error("Vigía no tiene ese contrato. Revisa el número: empieza por CO1.PCCNTR.");
      Object.assign(cuerpo, { tipo: "contrato", clave: id, titulo: tituloContrato(c) });
    }
    const r = await pedir("POST", "/api/admin/asignaciones", cuerpo);
    avisar(`Asignado a ${r.persona}.`);
    if (form.dataset.tipo) volverVentana();
    else await asignaciones();
  }

  // -- actividad ----------------------------------------------------------------------

  async function actividad() {
    const { registro } = await pedir("GET", "/api/admin/registro");
    el("admin-cuerpo").innerHTML = `<p class="nota">Lo último que hizo el equipo. De quienes solo visitan la página no se guarda nada.</p>
      ${registro.length ? `<ul class="registro">${registro.map((r) => `<li><time datetime="${escapeHtml(r.fecha)}">${fechaHora(r.fecha)}</time><span><strong>${escapeHtml(r.usuario || "Servidor")}</strong> ${escapeHtml(r.accion.charAt(0).toLowerCase() + r.accion.slice(1))}${r.detalle ? `: ${escapeHtml(r.detalle)}` : ""}</span></li>`).join("")}</ul>` : "<p>Todavía no hay actividad.</p>"}`;
  }

  // -- general --------------------------------------------------------------------------

  async function ver(cual) {
    pestana = PESTANAS[cual] ? cual : "resumen";
    clearInterval(reloj);
    el("admin-tabs").innerHTML = Object.entries(PESTANAS).map(([k, v]) => `<button type="button" role="tab" class="tabs__tab${k === pestana ? " is-active" : ""}" aria-selected="${k === pestana}" data-admin-tab="${k}">${v}</button>`).join("");
    el("admin-cuerpo").innerHTML = `<p class="nota"><span class="spinner"></span> Cargando…</p>`;
    try {
      await { resumen, usuarios, asignaciones, actividad }[pestana]();
    } catch (err) {
      el("admin-cuerpo").innerHTML = `<p>${escapeHtml(err.message)}</p><button type="button" class="btn" data-admin-tab="${pestana}">Intentar otra vez</button>`;
    }
  }

  async function enviar(form) {
    const d = Object.fromEntries(new FormData(form));
    const error = form.querySelector(".error");
    const boton = form.querySelector("[type=submit]");
    error.hidden = true;
    boton.disabled = true;
    try {
      const accion = form.dataset.adminForm;
      if (accion === "crear") await usuarios(await pedir("POST", "/api/admin/usuarios", d));
      if (accion === "asignar") await asignar(form, d);
      if (accion === "editar" || accion === "reasignar") {
        await pedir("PUT", `/api/admin/${accion === "editar" ? "usuarios" : "asignaciones"}/${form.dataset.id}`, d);
        avisar("Guardado.");
        await (accion === "editar" ? usuarios() : asignaciones());
        if (accion === "editar") Cuenta.revisar().catch(() => {});
      }
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
    } finally {
      boton.disabled = false;
    }
  }

  document.addEventListener("submit", (e) => {
    const f = e.target.closest("[data-admin-form]");
    if (!f) return;
    e.preventDefault();
    enviar(f);
  });

  document.addEventListener("change", (e) => {
    const s = e.target.closest("[data-admin-filtro]");
    if (!s) return;
    filtro = { ...filtro, [s.dataset.adminFiltro]: s.value };
    pintarAsignaciones();
  });

  document.addEventListener("click", async (e) => {
    const t = e.target.closest("[data-admin-tab]");
    if (t) return ver(t.dataset.adminTab);
    const copiar = e.target.closest("[data-admin-copiar]");
    if (copiar) return navigator.clipboard.writeText(copiar.dataset.adminCopiar).then(() => avisar("Copiado. Pégalo en WhatsApp o en un correo."), () => avisar("Tu navegador no deja copiar: escríbelo a mano."));
    const b = e.target.closest("[data-admin-accion]");
    if (!b) return;
    if (b.dataset.seguro && !b.dataset.confirmado) { // lo que no se puede deshacer pide un segundo toque
      const antes = b.textContent;
      b.textContent = b.dataset.seguro;
      b.dataset.confirmado = "1";
      setTimeout(() => {
        b.textContent = antes;
        delete b.dataset.confirmado;
      }, 5000);
      return;
    }
    b.disabled = true;
    try {
      if (b.dataset.adminAccion === "quitar") {
        await pedir("DELETE", `/api/admin/asignaciones/${b.dataset.id}`);
        avisar("Asignación quitada.");
        await asignaciones();
      } else await accionUsuario(b);
    } catch (err) {
      avisar(err.message);
    } finally {
      b.disabled = false;
    }
  });

  return { abrir: () => ver(pestana), ventanaAsignar };
})();
