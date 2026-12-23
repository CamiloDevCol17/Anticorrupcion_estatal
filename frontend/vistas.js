// =====================================================================
// VIGÍA — vistas: inicio y buscador, lista de contratos, procesos abiertos,
// vigilancia, estado y respaldo, y las gráficas (sin librerías externas).
// Solo define funciones: usa las utilidades de apps.js cuando se llaman.
// =====================================================================

// ---------------------------------------------------------------------
// Avisos cortos en pantalla (en lugar de ventanas emergentes)
// ---------------------------------------------------------------------

let _globoReloj = null;

function avisar(texto) {
  const g = document.getElementById("globo");
  g.textContent = texto;
  g.hidden = false;
  clearTimeout(_globoReloj);
  _globoReloj = setTimeout(() => (g.hidden = true), Math.max(4000, texto.length * 70));
}

// ---------------------------------------------------------------------
// Gráficas: barras horizontales y columnas por mes
// ---------------------------------------------------------------------

function barras(filas, { formato = fmtNum } = {}) {
  const datos = filas.filter((f) => f.valor != null);
  if (!datos.length) return `<p class="nota">Sin datos.</p>`;
  const max = Math.max(...datos.map((f) => f.valor), 1);
  return `<ul class="barras">${datos
    .map((f) => {
      const etiqueta = f.attr ? `<button type="button" class="link-btn" ${f.attr}>${escapeHtml(f.nombre)}</button>` : `<span>${escapeHtml(f.nombre)}</span>`;
      return `<li class="barra${f.destacado ? " barra--si" : ""}${f.tenue ? " barra--tenue" : ""}"${f.titulo ? ` title="${escapeHtml(f.titulo)}"` : ""}>
        <div class="barra__t">${etiqueta}<b>${escapeHtml(formato(f.valor))}</b></div>
        <div class="barra__c"><i style="width:${Math.max(0.6, (100 * f.valor) / max).toFixed(1)}%"></i></div>
        ${f.nota ? `<small>${escapeHtml(f.nota)}</small>` : ""}</li>`;
    })
    .join("")}</ul>`;
}

function columnasMes(datos) {
  if (!datos.length) return `<p class="nota">Sin datos.</p>`;
  // Se completan los meses sin contratos para que el eje del tiempo no mienta
  const porMes = Object.fromEntries(datos.map((d) => [d.periodo, d]));
  let [a, m] = datos[Math.max(0, datos.length - 36)].periodo.split("-").map(Number);
  const [fa, fm] = datos[datos.length - 1].periodo.split("-").map(Number);
  const meses = [];
  while ((a < fa || (a === fa && m <= fm)) && meses.length < 60) {
    const p = `${a}-${String(m).padStart(2, "0")}`;
    meses.push({ a, m, n: (porMes[p] || {}).num_contratos || 0, v: (porMes[p] || {}).valor_total || 0 });
    m += 1;
    if (m > 12) (m = 1), (a += 1);
  }
  const max = Math.max(...meses.map((x) => x.n), 1);
  return `<div class="columnas" role="img" aria-label="Contratos firmados por mes">
      <span class="columnas__max">${fmtNum(max)}</span>
      ${meses
        .map(
          (x, i) => `<div class="columna" tabindex="0"><span class="columna__globo">${MESES_CORTOS[x.m - 1]} ${x.a}<br><b>${fmtNum(x.n)} contratos</b><br>${fmtCOPShort(x.v)}</span>
            <i style="height:${((100 * x.n) / max).toFixed(1)}%"></i><small>${i === 0 || x.m === 1 ? x.a : meses.length <= 18 ? MESES_CORTOS[x.m - 1] : ""}</small></div>`
        )
        .join("")}
    </div>
    <details class="plegable"><summary>Ver los números</summary><div class="table-wrap"><table><thead><tr><th>Mes</th><th class="num">Contratos</th><th class="num">Valor</th></tr></thead>
      <tbody>${meses.slice().reverse().map((x) => `<tr><td>${MESES_CORTOS[x.m - 1]} ${x.a}</td><td class="num">${fmtNum(x.n)}</td><td class="num">${fmtCOP(x.v)}</td></tr>`).join("")}</tbody></table></div></details>`;
}

// ---------------------------------------------------------------------
// Tarjeta de un contrato: qué se hizo, quién paga, quién recibe y qué preocupa
// ---------------------------------------------------------------------

function tituloRegla(id) {
  const r = state.rules[id];
  return r ? r.sencillo || r.nombre : id;
}

function senalesOrdenadas(reglas) {
  const peso = { fuerte: 0, media: 1, debil: 2 };
  return String(reglas || "")
    .split(",")
    .filter(Boolean)
    .sort((a, b) => (peso[state.rules[a]?.solidez] ?? 3) - (peso[state.rules[b]?.solidez] ?? 3));
}

// Regla que marca los valores que parecen mal escritos en SECOP
const VALOR_DUDOSO = "R30_VALOR_POR_CONFIRMAR";

function contratoTarjeta(r, { compacta = false } = {}) {
  const id = escapeHtml(r.id_contrato);
  const reglas = senalesOrdenadas(r.rules);
  const nivel = r.risk_level || "sin_alertas";
  const lugar = r.municipio || r.departamento || "";
  return `<article class="contrato contrato--${escapeHtml(nivel)}">
      <div class="contrato__c">
        <p class="contrato__meta">${riskBadge(nivel, r.risk_score)} <span>${[lugar && escapeHtml(lugar), fmtDate(r.fecha_de_firma)].filter(Boolean).join(" · ")}</span></p>
        <h3><button type="button" data-alerts="${id}">${escapeHtml(truncate(fraseLegible(r.objeto_del_contrato, [r.municipio, r.departamento]), compacta ? 110 : 170))}</button></h3>
        <p class="contrato__partes"><span>Paga</span> ${escapeHtml(truncate(nombreLegible(r.nombre_entidad), 70))}<br><span>Recibe</span> ${escapeHtml(truncate(nombreLegible(r.proveedor_adjudicado), 70))}</p>
        ${reglas.length ? `<ul class="senales">${reglas.slice(0, 3).map((x) => `<li>${escapeHtml(tituloRegla(x))}</li>`).join("")}${reglas.length > 3 ? `<li class="senales__mas">y ${reglas.length - 3} más</li>` : ""}</ul>` : ""}
        ${!reglas.length && r.hallazgo ? `<p class="nota">${escapeHtml(r.hallazgo)}</p>` : ""}
      </div>
      <div class="contrato__d">
        <strong class="monto" title="${fmtCOP(r.valor_del_contrato)}">${fmtCOPShort(r.valor_del_contrato)}${(r.rules || "").includes(VALOR_DUDOSO) ? `<small>por confirmar</small>` : ""}</strong>
        <button type="button" class="btn btn--small" data-alerts="${id}">Ver contrato</button>
        <button type="button" class="btn btn--small btn--primary" data-alerts="${id}" data-pestana="actuar">Qué puedo hacer</button>
      </div>
    </article>`;
}

async function loadTable() {
  const caja = document.getElementById("lista-contratos");
  const f = state.filters;
  const turno = (state.turnoLista = (state.turnoLista || 0) + 1);
  caja.classList.add("esta-cargando");
  const q = buildQuery({ ...baseFilterParams(), nivel: f.nivel, regla: f.regla, orden: f.orden, page: state.page, page_size: state.pageSize });
  let data;
  try {
    data = await apiGet(`/api/contratos${q}`);
  } catch (err) {
    if (turno === state.turnoLista) caja.innerHTML = `<p class="nota">No se pudo cargar la lista: ${escapeHtml(err.message)}</p>`;
    throw err;
  } finally {
    if (turno === state.turnoLista) caja.classList.remove("esta-cargando");
  }
  if (turno !== state.turnoLista) return; // ya se pidió otra lista
  document.getElementById("table-count").textContent = `${fmtNum(data.total)} contrato${data.total === 1 ? "" : "s"}${describirFiltros()}`;
  document.getElementById("p-info").textContent = `Página ${fmtNum(data.page)} de ${fmtNum(data.total_pages)}`;
  document.getElementById("p-prev").disabled = data.page <= 1;
  document.getElementById("p-next").disabled = data.page >= data.total_pages;
  caja.innerHTML = data.results.length
    ? data.results.map((r) => contratoTarjeta(r)).join("")
    : state.baseVacia ? `<div class="vacio"><p><strong>Aquí van a salir los contratos cuando los descargues.</strong></p></div>`
    : `<div class="vacio"><p><strong>No hay contratos con estos filtros.</strong></p><p>${f.nivel ? "Prueba a ver todos los contratos, no solo los que tienen alerta." : "Prueba a quitar alguno."}</p>
       ${f.nivel ? `<button type="button" class="btn" data-segmento="">Ver todos</button>` : ""} <button type="button" class="btn" data-limpiar>Limpiar filtros</button></div>`;
}

function describirFiltros() {
  const f = state.filters;
  const nivel = { "critico,alto": "con alerta alta o crítica", critico: "con alerta crítica", medio: "con alerta media", bajo: "con alerta baja", sin_alertas: "sin alertas" }[f.nivel];
  const partes = [nivel, f.municipio || f.departamento ? `en ${f.municipio || f.departamento}` : "", f.q ? `que mencionan «${f.q}»` : "", f.regla ? `con la señal «${tituloRegla(f.regla)}»` : "",
    f.modalidad ? `por ${f.modalidad.toLowerCase()}` : "", f.fechaInicio ? `desde el ${fmtDate(f.fechaInicio)}` : "", f.fechaFin ? `hasta el ${fmtDate(f.fechaFin)}` : ""].filter(Boolean);
  return partes.length ? " " + partes.join(", ") : Publico.activo() ? " para abrir" : " en Vigía";
}

function marcarSegmento() {
  const v = document.getElementById("f-nivel").value;
  document.querySelectorAll(".segmento [data-segmento]").forEach((b) => {
    b.classList.toggle("is-active", b.dataset.segmento === v);
    b.setAttribute("aria-pressed", b.dataset.segmento === v ? "true" : "false");
  });
}

// Lleva a la lista de contratos con los filtros indicados
function verContratos(valores) {
  document.getElementById("filters-form").reset();
  document.getElementById("f-nivel").value = "";
  Object.entries(valores).forEach(([id, v]) => {
    const el = document.getElementById(id);
    if (el.tagName === "SELECT" && ![...el.options].some((o) => o.value === v)) el.add(new Option(v, v));
    el.value = v;
  });
  if (valores["f-regla"]) abrirMasFiltros(true);
  applyFilters();
  closeModal();
  mostrarVista("contratos");
}

function abrirMasFiltros(si) {
  document.getElementById("filtros-mas").hidden = !si;
  const b = document.getElementById("f-mas");
  b.textContent = si ? "Menos filtros" : "Más filtros";
  b.setAttribute("aria-expanded", si ? "true" : "false");
}

// ---------------------------------------------------------------------
// Buscador general (inicio) y de vigilancia
// ---------------------------------------------------------------------

const GRUPOS_BUSQUEDA = [["municipio", "Municipios"], ["entidad", "Entidades"], ["proveedor", "Contratistas"]];

function buscadorHtml(q, d, modo) {
  const op = (attrs, texto, nota = "") => `<button type="button" role="option" class="opcion" ${attrs}><span>${texto}</span>${nota ? `<small>${nota}</small>` : ""}</button>`;
  let html = "";
  if (modo === "abrir") {
    html += (d.contratos || []).map((c) => op(`data-op="contrato" data-clave="${escapeHtml(c.id_contrato)}"`, `Contrato ${escapeHtml(c.id_contrato)}`, escapeHtml(nombreLegible(c.nombre_entidad)))).join("");
  }
  GRUPOS_BUSQUEDA.forEach(([tipo, titulo]) => {
    const filas = d.resultados.filter((r) => r.tipo === tipo).slice(0, 6);
    if (!filas.length) return;
    html += `<p class="opcion__grupo">${titulo}</p>` + filas
      .map((r) => op(`data-op="${tipo}" data-clave="${escapeHtml(r.clave)}" data-nombre="${escapeHtml(r.nombre)}"`, escapeHtml(nombreLegible(r.nombre)),
        `${r.lugar ? `${escapeHtml(r.lugar)} · ` : ""}${fmtNum(r.contratos)} contrato${r.contratos === 1 ? "" : "s"}`))
      .join("");
  });
  if (!html) html = `<p class="opcion__grupo">Vigía no tiene nada con ese nombre</p>`;
  html += `<p class="opcion__grupo">${modo === "abrir" ? "O busca la palabra" : "O sigue un tema"}</p>`;
  html += modo === "abrir"
    ? op(`data-op="texto" data-clave="${escapeHtml(q)}"`, `Contratos que mencionan «${escapeHtml(q)}»`)
    : op(`data-op="palabra" data-clave="${escapeHtml(q)}" data-nombre="${escapeHtml(q)}"`, `Avisarme de contratos que hablen de «${escapeHtml(q)}»`);
  return html;
}

function montarBuscador(raiz) {
  const campo = raiz.querySelector("input");
  const lista = raiz.querySelector(".buscador__lista");
  const modo = raiz.dataset.buscador;
  let turno = 0;
  let pedido = "";
  const cerrar = () => {
    lista.hidden = true;
    campo.setAttribute("aria-expanded", "false");
  };
  const abrir = () => {
    lista.hidden = false;
    campo.setAttribute("aria-expanded", "true");
  };
  const opciones = () => [...lista.querySelectorAll(".opcion")];
  const marcar = (i) => {
    const ops = opciones();
    ops.forEach((o, j) => o.classList.toggle("is-activa", i === j));
    if (ops[i]) ops[i].scrollIntoView({ block: "nearest" });
  };
  const buscar = async () => {
    const q = campo.value.trim();
    if (q.length < 3) return cerrar();
    if (q === pedido && !lista.hidden) return;
    pedido = q;
    const mio = ++turno;
    if (lista.hidden) lista.innerHTML = `<p class="opcion__grupo"><span class="spinner"></span> Buscando…</p>`;
    abrir();
    try {
      const d = await apiGet(`/api/buscar?q=${encodeURIComponent(q.slice(0, 120))}`);
      if (mio === turno) lista.innerHTML = buscadorHtml(q, d, modo);
    } catch (err) {
      if (mio === turno) lista.innerHTML = `<p class="opcion__grupo">No se pudo buscar: ${escapeHtml(err.message)}</p>`;
    }
  };
  const elegir = (o) => {
    cerrar();
    const { op, clave, nombre } = o.dataset;
    if (modo === "vigilar") {
      campo.value = "";
      vigilar(op, clave, nombre);
    } else if (op === "contrato") openAlerts(clave);
    else if (op === "texto") verContratos({ "f-search": clave });
    else abrirFicha(op, clave);
  };
  campo.addEventListener("input", debounce(buscar, 250));
  campo.addEventListener("focus", () => campo.value.trim().length >= 3 && lista.innerHTML && abrir());
  campo.addEventListener("keydown", async (e) => {
    if (e.key === "Escape" && !lista.hidden) {
      e.stopPropagation();
      cerrar();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      const ops = opciones();
      if (lista.hidden || !ops.length) return;
      e.preventDefault();
      const i = ops.findIndex((o) => o.classList.contains("is-activa"));
      marcar((i + (e.key === "ArrowDown" ? 1 : ops.length - (i < 0 ? 0 : 1)) + ops.length) % ops.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (campo.value.trim() !== pedido || lista.hidden) await buscar();
      const ops = opciones();
      const activa = ops.find((o) => o.classList.contains("is-activa"));
      if (activa) elegir(activa);
      else if (ops.length === 1 || (ops[0] && ops[0].dataset.op === "contrato")) elegir(ops[0]);
      else marcar(0);
    }
  });
  lista.addEventListener("click", (e) => {
    const o = e.target.closest(".opcion");
    if (o) elegir(o);
  });
  document.addEventListener("click", (e) => {
    if (!raiz.contains(e.target)) cerrar();
  });
}

// ---------------------------------------------------------------------
// Inicio
// ---------------------------------------------------------------------

// Sin contratos no hay nada que filtrar: en todas las secciones se dice cómo traerlos
function marcarBaseVacia(vacia) {
  const cambio = !!state.baseVacia !== vacia;
  state.baseVacia = vacia;
  document.getElementById("primer-uso").hidden = !vacia;
  if (cambio) loadTable().catch((err) => console.error(err));
}

async function loadInicio() {
  IA.pintarInicio();
  const poner = (id, v) => (document.getElementById(id).textContent = v);
  const [resumen, irr, lista, seg, nov, ab] = await Promise.allSettled([
    apiGet("/api/stats/summary"), apiGet("/api/stats/irregularidades"),
    apiGet("/api/contratos?nivel=critico,alto&orden=prioridad&page_size=3"),
    apiGet("/api/seguimiento"), apiGet("/api/vigilados"), apiGet("/api/abiertos?limit=1&solo_senales=true"),
  ]);
  if (resumen.status === "fulfilled") {
    const s = resumen.value;
    marcarBaseVacia(!s.total_contratos);
    const p = Publico.datos();
    if (p) poner("in-base", `Vigía revisó ${fmtNum(s.total_contratos)} contratos de ${fmtNum(s.num_entidades)} entidades, por ${fmtCOPShort(s.valor_total)}, firmados entre el ${fmtDate(p.desde)} y el ${fmtDate(p.hasta)}. Se renueva cada día.`);
    else poner("in-base", s.total_contratos ? `Vigía tiene ${fmtNum(s.total_contratos)} contratos de ${fmtNum(s.num_entidades)} entidades, por ${fmtCOPShort(s.valor_total)}.` : "");
  }
  if (irr.status === "fulfilled") {
    const lv = irr.value.by_risk_level || {};
    poner("in-riesgo", fmtNum((lv.alto || 0) + (lv.critico || 0)));
    poner("in-riesgo-txt", irr.value.valor_en_riesgo_alto ? `Suman ${fmtCOPShort(irr.value.valor_en_riesgo_alto)}.` : "Los que tienen más señales de alerta.");
  }
  if (lista.status === "fulfilled") {
    document.getElementById("inicio-contratos").innerHTML = lista.value.results.length
      ? lista.value.results.map((r) => contratoTarjeta(r)).join("")
      : `<p class="nota">Todavía no hay contratos con alerta alta. Presiona «Actualizar datos».</p>`;
  }
  if (seg.status === "fulfilled") {
    poner("in-casos", fmtNum(seg.value.en_curso || 0));
    if (seg.value.vencidos) poner("in-casos-txt", `${fmtNum(seg.value.vencidos)} con el plazo de respuesta vencido.`);
  }
  if (nov.status === "fulfilled") {
    poner("in-novedades", fmtNum(nov.value.sin_ver));
    badge("badge-novedades", nov.value.sin_ver ? fmtNum(nov.value.sin_ver) : "", true);
  }
  if (ab.status === "fulfilled") {
    poner("in-abiertos", ab.value.estado.actualizado ? fmtNum(ab.value.con_senales) : "?");
    badge("badge-abiertos", ab.value.con_senales ? fmtNum(ab.value.con_senales) : "");
  }
}

function montarLugar() {
  const dep = document.getElementById("lugar-departamento");
  const mun = document.getElementById("lugar-municipio");
  dep.addEventListener("change", async () => {
    mun.length = 1;
    mun.disabled = !dep.value;
    if (!dep.value) return;
    (await apiGet(`/api/municipios?departamento=${encodeURIComponent(dep.value)}`)).forEach((m) => mun.add(new Option(m, m)));
  });
  document.getElementById("lugar-form").addEventListener("submit", (e) => {
    e.preventDefault();
    if (!dep.value) return dep.focus();
    if (mun.value) abrirFicha("municipio", `${mun.value}|${dep.value}`);
    else abrirFicha("departamento", dep.value);
  });
}

// ---------------------------------------------------------------------
// Procesos abiertos
// ---------------------------------------------------------------------

function diasRestantes(p) {
  if (p.borrador) return p.limite_accion ? `Borrador: recibe observaciones hasta el ${fechaCorta(p.limite_accion)}` : "Borrador: ya debió pasar el plazo para opinar";
  const d = p.dias_restantes;
  if (d == null) return "Sin fecha de cierre";
  return d <= 0 ? "Cierra hoy" : d === 1 ? "Cierra mañana" : `Cierra en ${d} días`;
}

function abiertoHtml(p) {
  const urgente = !p.borrador && p.dias_restantes != null && p.dias_restantes <= 3;
  const objeto = fraseLegible(p.descripcion || p.nombre, [p.municipio, p.departamento]);
  const id = escapeHtml(p.id_proceso);
  return `<article class="abierto">
      <p class="contrato__meta"><span class="plazo${urgente ? " plazo--urgente" : ""}">${escapeHtml(diasRestantes(p))}</span> <span>${escapeHtml([p.municipio, p.departamento].filter(Boolean).join(", "))} · ${escapeHtml(p.modalidad || "")}</span></p>
      <h3>${escapeHtml(truncate(objeto, 260))}</h3>
      <p class="contrato__partes"><span>Contrata</span> ${botonFicha("entidad", p.entidad, p.entidad)}${p.cuantia ? `<br><span>Hasta</span> <strong title="${fmtCOP(p.cuantia)}">${fmtCOPShort(p.cuantia)}</strong>` : ""}</p>
      ${
        p.senales.length
          ? `<h4>Lo que llama la atención</h4><ul class="abierto__senales">${p.senales.map((s) => `<li><strong>${escapeHtml(s.titulo)}.</strong> ${escapeHtml(textoClaro(fechasEnTexto(s.detalle)))}</li>`).join("")}</ul>`
          : `<p class="nota">Vigía no encontró señales en este proceso.</p>`
      }
      ${p.anterior ? `<p class="nota">La última vez algo parecido lo ganó ${escapeHtml(nombreLegible(p.anterior.proveedor))} por ${fmtCOPShort(p.anterior.valor)}. <button type="button" class="link-btn" data-alerts="${escapeHtml(p.anterior.id_contrato)}">Ver ese contrato</button></p>` : ""}
      <div class="abierto__hacer">
        <p><strong>Qué puedes hacer.</strong> ${escapeHtml(fechasEnTexto(p.que_hacer))}</p>
        <div class="acciones">
          <button type="button" class="btn btn--small btn--primary" data-observar="${id}">Escribir mi observación</button>
          ${enlaceSecop(p.url, "Abrir el proceso en SECOP II ↗")}
        </div>
        <div data-observacion="${id}" hidden></div>
      </div>
    </article>`;
}

// «2026-12-23» → «23 dic 2026» dentro de un texto que viene del servidor
const fechasEnTexto = (t) => String(t || "").replace(/\b(\d{4}-\d{2}-\d{2})(T[\d:]+)?\b/g, (_m, f) => fechaCorta(f));

async function loadAbiertos({ mas = false } = {}) {
  const v = (id) => document.getElementById(id);
  const caja = v("ab-lista");
  const desde = mas ? state.abiertosVistos || 0 : 0;
  const turno = (state.turnoAbiertos = (state.turnoAbiertos || 0) + 1);
  if (!mas) caja.classList.add("esta-cargando");
  try {
    const d = await apiGet(`/api/abiertos${buildQuery({ q: v("ab-q").value.trim(), departamento: v("ab-departamento").value, orden: v("ab-orden").value, solo_senales: v("ab-senales").checked, limit: 20, offset: desde })}`);
    if (turno !== state.turnoAbiertos) return;
    if (!d.estado.actualizado || (d.estado.desactualizado && !state.abiertosPedidos)) {
      state.abiertosPedidos = true; // una sola vez por visita
      if (!d.resultados.length) caja.innerHTML = `<p class="nota"><span class="spinner"></span> Trayendo los procesos abiertos de SECOP II. Tarda unos segundos…</p>`;
      return await actualizarAbiertos();
    }
    const html = d.resultados.map(abiertoHtml).join("");
    if (mas) caja.insertAdjacentHTML("beforeend", html);
    else caja.innerHTML = html || `<div class="vacio"><p><strong>No hay procesos abiertos con esta búsqueda.</strong></p>${v("ab-senales").checked ? `<p>Quita «Solo los que tienen señales» para verlos todos.</p>` : ""}</div>`;
    state.abiertosVistos = desde + d.resultados.length;
    v("ab-mas").hidden = state.abiertosVistos >= d.total;
    v("ab-estado").textContent = `${fmtNum(d.total)} proceso${d.total === 1 ? "" : "s"}. Consultado el ${fmtDate(d.estado.actualizado)}${d.estado.ultima_publicacion ? `; SECOP II ha publicado datos hasta el ${fechaCorta(d.estado.ultima_publicacion)}, así que los más nuevos pueden tardar unos días en aparecer` : ""}. Confirma siempre las fechas en SECOP II.`;
  } catch (err) {
    if (turno === state.turnoAbiertos) caja.innerHTML = `<p class="nota">No se pudieron cargar: ${escapeHtml(err.message)}</p>`;
  } finally {
    if (turno === state.turnoAbiertos) caja.classList.remove("esta-cargando");
  }
}

async function actualizarAbiertos() {
  const btn = document.getElementById("ab-actualizar");
  const antes = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Buscando en SECOP II…";
  try {
    await apiSend("POST", "/api/abiertos/actualizar");
    await loadAbiertos();
    loadInicio();
  } catch (err) {
    document.getElementById("ab-estado").textContent = err.message;
    const caja = document.getElementById("ab-lista");
    caja.classList.remove("esta-cargando");
    if (!caja.querySelector(".abierto")) caja.innerHTML = `<div class="vacio"><p>${escapeHtml(err.message)}</p></div>`;
  } finally {
    btn.disabled = false;
    btn.textContent = antes;
  }
}

async function escribirObservacion(btn) {
  const id = btn.dataset.observar;
  const caja = btn.closest(".abierto").querySelector("[data-observacion]");
  if (!caja.hidden) {
    caja.hidden = true;
    btn.textContent = "Escribir mi observación";
    return;
  }
  btn.disabled = true;
  try {
    const o = await apiSend("POST", `/api/abiertos/${encodeURIComponent(id)}/observacion?formato=texto`, { peticionario: peticionario() });
    const ref = `obs-${id.replace(/[^\w-]/g, "_")}`;
    caja.innerHTML = `
      <p>Vigía la escribió con las señales de este proceso. Revísala, cópiala y envíala por SECOP II (botón «Observaciones» del proceso) o al correo que aparece en el aviso.</p>
      <textarea id="${ref}" rows="12">${escapeHtml(o.texto)}</textarea>
      <div class="acciones">
        <button type="button" class="btn btn--small" data-copiar="${ref}">Copiar el texto</button>
        <button type="button" class="btn btn--small" data-observar-word="${escapeHtml(id)}">Descargar en Word</button>
      </div>`;
    caja.hidden = false;
    btn.textContent = "Ocultar la observación";
  } catch (err) {
    avisar(err.message);
  } finally {
    btn.disabled = false;
  }
}

async function observacionWord(btn) {
  btn.disabled = true;
  try {
    await downloadPost(`/api/abiertos/${encodeURIComponent(btn.dataset.observarWord)}/observacion?formato=docx`, { peticionario: peticionario() }, "observacion.docx");
  } catch (err) {
    avisar(err.message);
  } finally {
    btn.disabled = false;
  }
}

// ---------------------------------------------------------------------
// Vigilancia
// ---------------------------------------------------------------------

async function vigilar(tipo, clave, nombre) {
  try {
    const v = await apiSend("POST", "/api/vigilados", { tipo, clave, nombre: nombre || null });
    avisar(v.ya_existia ? "Ya lo estabas vigilando." : `Listo: ahora vigilas ${nombreLegible(v.nombre)}. Te avisará lo que aparezca desde hoy.`);
    loadVigilancia();
    return v;
  } catch (err) {
    avisar(err.message);
    return null;
  }
}

async function alternarVigilar(btn) {
  btn.disabled = true;
  if (btn.dataset.vigilado) {
    await dejarDeVigilar(btn.dataset.vigilado);
    btn.dataset.vigilado = "";
  } else {
    const v = await vigilar(btn.dataset.vigilarTipo, btn.dataset.vigilarClave, btn.dataset.vigilarNombre);
    if (v) btn.dataset.vigilado = v.id;
  }
  btn.textContent = btn.dataset.vigilado ? "Dejar de vigilar" : "Vigilar";
  btn.classList.toggle("btn--primary", !btn.dataset.vigilado);
  btn.disabled = false;
}

async function dejarDeVigilar(id) {
  try {
    await apiSend("DELETE", `/api/vigilados/${id}`);
    avisar("Ya no lo vigilas.");
  } catch (err) {
    avisar(err.message);
  }
  loadVigilancia();
}

const NOVEDAD_TXT = { contrato: "Contrato nuevo", riesgo: "Subió la alerta", abierto: "Proceso abierto", cambio: "Cambió" };

function novedadHtml(n) {
  const abrir = n.tipo === "abierto" ? "" : `data-alerts="${escapeHtml(n.ref || "")}"`;
  const titulo = truncate(fraseLegible(n.objeto), 170);
  return `<article class="contrato novedad${n.vista ? " novedad--vista" : ""}">
      <div class="contrato__c">
        <p class="contrato__meta"><span class="plazo">${NOVEDAD_TXT[n.tipo] || escapeHtml(n.tipo_nombre)}</span> ${n.risk_level ? riskBadge(n.risk_level, n.risk_score) : ""} <span>${escapeHtml(nombreLegible(n.vigilado))}</span></p>
        <h3>${abrir ? `<button type="button" ${abrir}>${escapeHtml(titulo)}</button>` : escapeHtml(titulo)}</h3>
        ${n.cambio ? `<p>${escapeHtml(fechasEnTexto(n.cambio))}</p>` : ""}
        <p class="contrato__partes"><span>Paga</span> ${escapeHtml(nombreLegible(n.entidad))}${n.proveedor ? `<br><span>Recibe</span> ${escapeHtml(nombreLegible(n.proveedor))}` : ""}</p>
      </div>
      <div class="contrato__d"><strong class="monto">${fmtCOPShort(n.valor)}</strong>
        ${abrir ? `<button type="button" class="btn btn--small btn--primary" ${abrir}>Ver contrato</button>` : enlaceSecop(n.url)}</div>
    </article>`;
}

async function loadVigilancia() {
  const [v, n] = await Promise.all([apiGet("/api/vigilados"), apiGet("/api/novedades?todas=true&limit=60")]);
  badge("badge-novedades", v.sin_ver ? fmtNum(v.sin_ver) : "", true);
  document.getElementById("in-novedades").textContent = fmtNum(v.sin_ver);
  document.getElementById("nov-vistas").hidden = !v.sin_ver;
  document.getElementById("vig-vigilados").innerHTML = v.vigilados.length
    ? `<ul class="vigilados">${v.vigilados
        .map((x) => {
          const ficha = x.tipo !== "palabra";
          const nombre = escapeHtml(x.tipo === "palabra" ? `«${x.nombre}»` : nombreLegible(x.nombre));
          return `<li><div><small>${escapeHtml(x.tipo_nombre)}</small>
              ${ficha ? `<button type="button" class="link-btn" data-ficha="${x.tipo}" data-ficha-clave="${escapeHtml(x.clave)}">${nombre}</button>` : `<strong>${nombre}</strong>`}
              <span class="nota">${fmtNum(x.contratos)} contratos, ${fmtNum(x.altos)} con alerta alta${x.nuevas ? `. <b>${fmtNum(x.nuevas)} novedades</b>` : ""}</span></div>
            <button type="button" class="btn btn--small btn--texto" data-dejar="${x.id}">Quitar</button></li>`;
        })
        .join("")}</ul>`
    : `<div class="vacio"><p><strong>Todavía no vigilas nada.</strong></p><p>Empieza por tu alcaldía o tu municipio: escribe el nombre arriba y elígelo de la lista.</p></div>`;
  document.getElementById("nov-lista").innerHTML = n.novedades.length
    ? n.novedades.map(novedadHtml).join("")
    : `<p class="nota">${v.vigilados.length ? "Sin novedades por ahora. Aparecen cuando Vigía actualiza los datos." : "Aquí verás los contratos nuevos, los que cambian y los procesos que abran."}</p>`;
}

async function marcarNovedades() {
  await apiSend("POST", "/api/novedades/vistas");
  loadVigilancia();
}

// ---------------------------------------------------------------------
// Estado y respaldo
// ---------------------------------------------------------------------

async function loadEstado() {
  const caja = document.getElementById("diagnostico");
  document.getElementById("respaldo-bajar").href = `${API_BASE}/api/respaldo.zip`;
  try {
    const d = await apiGet("/api/diagnostico");
    const marca = { ok: ["✓", "Bien"], aviso: ["!", "Atención"], error: ["✕", "Falla"] };
    caja.innerHTML = `<p>${d.avisos ? `Hay ${d.avisos} cosa${d.avisos === 1 ? "" : "s"} por mirar.` : "Todo está funcionando."} Vigía actualiza los datos sola cada ${fmtNum(d.auto_sync_horas)} horas mientras está abierta.</p>
      <ul class="diagnostico">${d.items
        .map((x) => `<li class="diag diag--${x.estado}"><span class="diag__m" title="${marca[x.estado][1]}">${marca[x.estado][0]}</span><div><strong>${escapeHtml(x.titulo)}</strong> ${escapeHtml(fechasEnTexto(x.detalle))}
          ${x.arreglo ? `<p class="nota">${escapeHtml(x.arreglo)}</p>` : ""}</div></li>`)
        .join("")}</ul>
      <p class="nota">Tu base está en ${escapeHtml(d.ruta)}</p>`;
  } catch (err) {
    caja.innerHTML = `<p class="nota">No se pudo revisar: ${escapeHtml(err.message)}</p>`;
  }
}

async function restaurarRespaldo(archivo) {
  const msg = document.getElementById("respaldo-msg");
  msg.textContent = "Restaurando…";
  const fd = new FormData();
  fd.append("file", archivo);
  try {
    const res = await fetch(`${API_BASE}/api/respaldo/restaurar`, { method: "POST", body: fd });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(d.detail || `Error ${res.status}`);
    const n = Object.values(d.restaurado).reduce((a, b) => a + (Number(b) || 0), 0);
    msg.textContent = n ? `Listo: se recuperaron ${fmtNum(n)} registros.` : "Ese respaldo no tenía nada que no estuviera ya aquí.";
    loadCasos();
    loadVigilancia();
    loadInicio();
  } catch (err) {
    msg.textContent = "No se pudo restaurar: " + err.message;
  }
}

// ---------------------------------------------------------------------
// Estadísticas
// ---------------------------------------------------------------------

function loadRulesChart(porRegla) {
  const filas = Object.entries(porRegla).sort((a, b) => b[1] - a[1]).slice(0, 12);
  document.getElementById("chart-reglas").innerHTML = barras(filas.map(([k, n]) => ({ nombre: tituloRegla(k), valor: n, attr: `data-ver-regla="${escapeHtml(k)}"`, titulo: state.rules[k]?.descripcion })));
}

function rankRows(filas, caja, tipo) {
  document.getElementById(caja).innerHTML = barras(
    filas.filter((r) => r.contratos_riesgo_alto > 0).map((r) => ({
      nombre: nombreLegible(r.nombre), valor: r.contratos_riesgo_alto, nota: `De ${fmtNum(r.num_contratos)} contratos. Los que tienen alerta alta suman ${fmtCOPShort(r.valor_riesgo_alto)}.`,
      attr: `data-ficha="${tipo}" data-ficha-clave="${escapeHtml(tipo === "proveedor" ? r.clave : r.nombre)}"`,
    }))
  );
}

async function loadRankings() {
  const qs = buildQuery({ ...baseFilterParams(), limit: 8 });
  const [provs, ents] = await Promise.all([apiGet(`/api/riesgo/proveedores${qs}`), apiGet(`/api/riesgo/entidades${qs}`)]);
  rankRows(provs, "rank-proveedores", "proveedor");
  rankRows(ents, "rank-entidades", "entidad");
}

async function loadTimeline() {
  document.getElementById("chart-timeline").innerHTML = columnasMes(await apiGet(`/api/stats/timeline${buildQuery({ ...baseFilterParams(), group_by: "month" })}`));
}

// Qué hace cada modelo, en palabras de todos los días, y su nota en el examen
const MODELOS = {
  objetos: {
    titulo: "Lee qué se contrató",
    que: "Avisa cuando una obra o una compra se firmó sin concurso como si fueran servicios profesionales.",
    nota: (m) => [m.acierto, "veces acierta al decir que un objeto es una obra o una compra."],
  },
  honorarios: {
    titulo: "Calcula cuánto se paga por un trabajo así",
    que: "Compara el pago mensual de una persona con lo que cobran otras por un trabajo descrito casi igual.",
    nota: (m) => [m.dentro_de_dos, "pagos quedan entre la mitad y el doble de lo que calcula."],
    extra: (m) => (m.normales ? `Hoy evitó ${fmtNum(m.normales)} alertas injustas: pagos altos para la entidad, pero normales para ese trabajo, como el de un médico especialista.` : ""),
  },
  un_oferente: {
    titulo: "Prevé dónde no habrá competencia",
    que: "Avisa en «Abiertos hoy» cuando es probable que llegue una sola oferta, mientras todavía se puede invitar a más gente.",
    nota: (m) => [m.acierto, `veces acierta cuando avisa. Sin él, sería casi adivinar: ${Math.round(m.sin_modelo * 100)} de cada 100 procesos tienen una sola oferta.`],
  },
};

function modeloHtml(m) {
  const d = MODELOS[m.clave];
  if (!d) return "";
  if (!m.usado) {
    const motivo = m.motivo === "pocos_datos" ? "Todavía hay pocos contratos para aprender esto." : "Hoy no aprobó el examen, así que sus señales no se muestran.";
    return `<section><h3>${d.titulo}</h3><p>${d.que}</p><p class="nota">${motivo}</p></section>`;
  }
  const [parte, que] = d.nota(m);
  const extra = d.extra ? d.extra(m) : "";
  return `<section>
      <h3>${d.titulo}</h3>
      <p>${d.que}</p>
      <p class="modelos__nota"><strong>${Math.round(parte * 100)} de cada 100</strong> ${que}</p>
      ${extra ? `<p>${extra}</p>` : ""}
      <p class="nota">Aprendió de ${fmtNum(m.aprendio)} ${m.clave === "un_oferente" ? "procesos" : "contratos"} y se examinó con ${fmtNum(m.examen)} desde el ${fechaCorta(m.desde)}.</p>
    </section>`;
}

async function loadModelos() {
  const caja = document.getElementById("modelos");
  const lista = await apiGet("/api/modelos").catch(() => []);
  caja.hidden = !lista.length;
  document.getElementById("modelos-lista").innerHTML = lista.map(modeloHtml).join("");
  if (state.hasta && !caja.hidden) document.getElementById(state.hasta)?.scrollIntoView({ block: "start" });
  state.hasta = null;
}

async function loadModalidades() {
  const d = await apiGet(`/api/stats/modalidades${buildQuery(baseFilterParams())}`);
  document.getElementById("chart-modalidades").innerHTML = barras(d.slice(0, 9).map((x) => ({ nombre: x.modalidad, valor: x.num_contratos })));
}

async function loadTop(tipo, caja) {
  const d = await apiGet(`/api/stats/top-${tipo}${buildQuery({ ...baseFilterParams(), limit: 8 })}`);
  document.getElementById(caja).innerHTML = barras(d.map((x) => ({ nombre: nombreLegible(x.nombre), valor: x.num_contratos })));
}
