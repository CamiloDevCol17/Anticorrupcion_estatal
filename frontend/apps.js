// =====================================================================
// VIGÍA — base del panel: conexión, filtros, casos, revisión de documentos,
// denuncia, lote y eventos. contrato.js y vistas.js se cargan antes.
// =====================================================================

window.VIGIA_JS_VERSION = "17"; // debe coincidir con index.html (detecta caché vieja)

let API_BASE = "http://127.0.0.1:8001";

const LEVEL_LABEL = { critico: "Alerta crítica", alto: "Alerta alta", medio: "Alerta media", bajo: "Alerta baja", sin_alertas: "Sin alertas" };

const state = {
  page: 1,
  pageSize: 15,
  filters: emptyFilters(),
  rules: {},
  pila: [], // ventanas anteriores, para el botón «Volver»
  ventana: null,
  peticionario: {},
  pollTimer: null,
  iaEstado: null,
};

function emptyFilters() {
  return { q: "", departamento: "", municipio: "", modalidad: "", fechaInicio: "", fechaFin: "", nivel: "critico,alto", regla: "", orden: "prioridad" };
}

// ---------------------------------------------------------------------
// Utilidades
// ---------------------------------------------------------------------

const fmtCOP = (value) =>
  new Intl.NumberFormat("es-CO", { style: "currency", currency: "COP", maximumFractionDigits: 0 }).format(value || 0);

const fmtCOPShort = (value) => {
  const v = value || 0;
  const n = (x, d) => new Intl.NumberFormat("es-CO", { maximumFractionDigits: d }).format(x);
  if (Math.abs(v) >= 1e12) return `$${n(v / 1e12, 1)} billones`;
  if (Math.abs(v) >= 1e6) return `$${n(v / 1e6, v < 1e7 ? 1 : 0)} millones`;
  return fmtCOP(v);
};

const fmtNum = (value) => new Intl.NumberFormat("es-CO").format(value || 0);

const fmtDate = (isoStr) => {
  if (!isoStr) return "—";
  const d = new Date(isoStr.length === 10 ? `${isoStr}T00:00:00` : isoStr);
  if (isNaN(d)) return isoStr;
  return d.toLocaleDateString("es-CO", { year: "numeric", month: "short", day: "2-digit" });
};

async function apiGet(path) {
  const publica = Publico.atender("GET", path);
  if (publica) return publica;
  const res = await fetch(`${API_BASE}${path}`);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Error ${res.status} consultando ${path}`);
  }
  return res.json();
}

function buildQuery(params) {
  const usp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== "" && v !== null && v !== undefined) usp.set(k, v);
  });
  const s = usp.toString();
  return s ? `?${s}` : "";
}

// Filtros comunes (entidad/lugar/fecha) que entienden todos los endpoints
function baseFilterParams() {
  const f = state.filters;
  return { q: f.q, departamento: f.departamento, municipio: f.municipio, modalidad: f.modalidad, fecha_inicio: f.fechaInicio, fecha_fin: f.fechaFin };
}

function truncate(str, n) {
  if (!str) return "Sin dato";
  return str.length > n ? str.slice(0, n - 1) + "…" : str;
}

function escapeHtml(str) {
  if (str == null) return "";
  return String(str).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function riskBadge(level, score) {
  const lvl = level || "sin_alertas";
  const puntos = lvl === "sin_alertas" ? "" : ` title="${Math.round(score || 0)} puntos. Suma lo que pesa cada señal."`;
  return `<span class="nivel-alerta nivel-alerta--${escapeHtml(lvl)}"${puntos}>${escapeHtml(LEVEL_LABEL[lvl] || lvl)}</span>`;
}

// ---------------------------------------------------------------------
// Estado de conexión
// ---------------------------------------------------------------------

async function checkHealth() {
  const el = document.getElementById("db-status");
  const text = document.getElementById("db-status-text");
  const origin = window.location && window.location.origin ? window.location.origin : "";
  const customApi = window.SECOP_API_URL || localStorage.getItem("SECOP_API_URL");

  const candidates = [];
  if (customApi) candidates.push(customApi);
  if (origin.startsWith("http")) candidates.push(origin);
  candidates.push("http://127.0.0.1:8001", "http://127.0.0.1:8000", "http://127.0.0.1:8080");

  for (const base of [...new Set(candidates)]) {
    try {
      const res = await fetch(`${base}/api/health`);
      const salud = res.ok ? await res.json() : {};
      if (salud.publico) {
        API_BASE = base;
        return await Publico.activar(salud);
      }
      if (salud.status === "ok") {
        API_BASE = base;
        el.className = "conexion is-ok";
        text.textContent = "Conectado";
        return;
      }
    } catch (e) {
      /* siguiente candidato */
    }
  }
  el.className = "conexion is-error";
  text.textContent = "Vigía no está encendida";
  throw new Error("API desconectada");
}

// ---------------------------------------------------------------------
// Fichas resumen
// ---------------------------------------------------------------------

async function loadSummary() {
  const qs = buildQuery(baseFilterParams());
  const [s, irr] = await Promise.all([apiGet(`/api/stats/summary${qs}`), apiGet(`/api/stats/irregularidades${qs}`)]);
  document.getElementById("s-total").textContent = fmtNum(s.total_contratos);
  document.getElementById("s-valor").textContent = fmtCOPShort(s.valor_total);
  document.getElementById("s-entidades").textContent = fmtNum(s.num_entidades);
  document.getElementById("s-proveedores").textContent = fmtNum(s.num_proveedores);
  const lv = irr.by_risk_level || {};
  document.getElementById("s-alertas").textContent = fmtNum((lv.alto || 0) + (lv.critico || 0));
  document.getElementById("s-valor-riesgo").textContent = `Suman ${fmtCOPShort(irr.valor_en_riesgo_alto)}`;
  if (irr.last_scan) {
    document.getElementById("last-scan").textContent = `· Último análisis: ${new Date(irr.last_scan + "Z").toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" })}`;
  }
  loadRulesChart(irr.by_rule || {});
}

// ---------------------------------------------------------------------
// Reglas, cola de revisión y rankings
// ---------------------------------------------------------------------

async function loadRules() {
  const rules = await apiGet("/api/reglas");
  const sel = document.getElementById("f-regla");
  rules.forEach((r) => (state.rules[r.id] = r));
  rules.filter((r) => r.alertas).sort((a, b) => a.sencillo.localeCompare(b.sencillo, "es")).forEach((r) => sel.add(new Option(r.sencillo, r.id)));
}

function updateExportLinks() {
  const base = baseFilterParams();
  document.getElementById("exp-todos").href = `${API_BASE}/api/export/contratos.csv${buildQuery({ ...base, nivel: state.filters.nivel || "todos", regla: state.filters.regla, orden: state.filters.orden, limit: Publico.activo() ? 5000 : 100000 })}`;
  document.getElementById("exp-proveedores").href = `${API_BASE}/api/export/proveedores.csv${buildQuery(base)}`;
  document.getElementById("exp-entidades").href = `${API_BASE}/api/export/entidades.csv${buildQuery(base)}`;
}

// ---------------------------------------------------------------------
// Casos listos para radicar
// ---------------------------------------------------------------------

const AUT_LABEL = {
  entidad: "Entidad (petición)",
  contraloria: "Contraloría",
  procuraduria: "Procuraduría",
  fiscalia: "Fiscalía",
  transparencia: "Sec. Transparencia",
};
const DOC_LABEL = {
  peticion_entidad: "Pedir explicaciones a la entidad",
  solicitud_contraloria: "Denuncia a la Contraloría",
  solicitud_procuraduria: "Queja a la Procuraduría",
  solicitud_sic: "Queja a la SIC (acuerdos entre empresas)",
  solicitud_fiscalia: "Denuncia a la Fiscalía",
  solicitud_transparencia: "Reporte a la Secretaría de Transparencia",
};

function peticionario() {
  return Object.fromEntries(Object.entries(state.peticionario).filter(([, v]) => v));
}

const CAMPOS_PET = [["nombre", "Nombre completo", "name"], ["cedula", "Cédula", "off"], ["ciudad", "Ciudad", "address-level2"], ["correo", "Correo", "email"], ["direccion", "Dirección", "street-address"], ["telefono", "Teléfono", "tel"]];

function loadPeticionario() {
  try {
    state.peticionario = JSON.parse(localStorage.getItem("VIGIA_PETICIONARIO") || "{}") || {};
  } catch (e) {
    state.peticionario = {};
  }
  document.addEventListener("input", (e) => {
    const campo = e.target.dataset && e.target.dataset.pet;
    if (!campo) return;
    state.peticionario[campo] = e.target.value.trim();
    localStorage.setItem("VIGIA_PETICIONARIO", JSON.stringify(state.peticionario));
    document.querySelectorAll(`[data-pet="${campo}"]`).forEach((el) => el !== e.target && (el.value = e.target.value));
  });
}

// Cualquier bloque [data-pet-campos] se llena con los campos del firmante
function camposPeticionario(el) {
  el.innerHTML = `<div class="pet-grid">${CAMPOS_PET.map(([k, t, auto]) => `<label class="campo"><span>${t}</span><input data-pet="${k}" autocomplete="${auto}" value="${escapeHtml(state.peticionario[k] || "")}" /></label>`).join("")}</div>
    <p class="nota">Se guardan solo en este navegador.<span data-solo-publico> Al descargar una carta se envían a Vigía únicamente para escribirla; no quedan guardados.</span> Si los dejas vacíos, la carta sale con esos espacios en amarillo para llenarlos a mano.</p>`;
}

async function downloadPost(path, body, fallbackName) {
  const pedido = Publico.documento(path, body) || fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return guardarArchivo(pedido, fallbackName);
}

async function guardarArchivo(pedido, fallbackName) {
  const res = await pedido;
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `Error ${res.status}`);
  }
  const blob = await res.blob();
  const cd = res.headers.get("Content-Disposition") || "";
  const name = (cd.match(/filename="([^"]+)"/) || [])[1] || fallbackName;
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => {
    URL.revokeObjectURL(a.href);
    a.remove();
  }, 1000);
}

function docTypesFor(autoridades) {
  return ["peticion_entidad", ...autoridades.filter((a) => a !== "entidad").map((a) => `solicitud_${a}`)];
}

const ESTADOS = {
  nuevo: "Sin revisar",
  en_revision: "En revisión",
  descartado: "Descartado (no era un problema)",
  peticion_radicada: "Petición enviada",
  respuesta_recibida: "Respuesta recibida",
  escalado: "Denuncia enviada",
  cerrado: "Cerrado",
};

async function apiSend(method, path, body) {
  const publica = Publico.atender(method, path, body);
  if (publica) return publica;
  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Error ${res.status}`);
  return data;
}

function estadoBadge(seg) {
  const estado = seg ? seg.estado : "nuevo";
  let extra = "";
  if (seg && seg.fecha_vence && ["peticion_radicada", "escalado"].includes(estado)) {
    extra = seg.vencido
      ? ` · <strong>plazo vencido el ${fmtDate(seg.fecha_vence)}</strong>`
      : ` · responden a más tardar el ${fmtDate(seg.fecha_vence)}`;
  }
  return `<span class="estado estado--${estado}${seg && seg.vencido ? " estado--vencido" : ""}">${escapeHtml(ESTADOS[estado] || estado)}${extra}</span>`;
}

async function loadSeguimiento() {
  const box = document.getElementById("seg-resumen");
  if (!box) return;
  try {
    const r = await apiGet("/api/seguimiento");
    const n = r.por_estado || {};
    const chip = (estado, label, value, cls = "") =>
      `<button class="seg-chip ${cls}" data-filtro-estado="${estado}" type="button"><strong>${fmtNum(value)}</strong> ${label}</button>`;
    const alertas = (r.alertas || [])
      .slice(0, 5)
      .map(
        (a) =>
          `<li><button class="link-btn" data-caso="${escapeHtml(a.case_id)}">${escapeHtml(truncate(nombreLegible(a.entidad), 40))} y ${escapeHtml(truncate(nombreLegible(a.proveedor), 40))}</button>
           ${a.vencido ? `<span class="estado estado--vencido">venció el ${fmtDate(a.fecha_vence)}</span>` : `<span class="estado">vence el ${fmtDate(a.fecha_vence)}</span>`}
           ${a.radicado_numero ? `<span class="caso__meta">radicado ${escapeHtml(a.radicado_numero)}</span>` : ""}</li>`
      )
      .join("");
    if (!r.en_curso && !r.vencidos && !Object.values(n).some(Boolean)) {
      box.innerHTML = "";
      return;
    }
    box.innerHTML = `
      <div class="tarjeta">
        <header class="tarjeta__head"><h2>Lo que has enviado</h2>
          <span class="acciones"><a class="link" href="${API_BASE}/api/seguimiento.ics" title="Agrega los plazos a Google Calendar, Outlook o el celular">Plazos a mi calendario</a>
          <a class="link" href="${API_BASE}/api/seguimiento.csv">Excel (CSV)</a></span></header>
        <div class="seg-chips">
          ${chip("peticion_radicada", "esperando respuesta", n.peticion_radicada || 0)}
          ${chip("vencidos", "con el plazo vencido", r.vencidos, r.vencidos ? "seg-chip--alerta" : "")}
          ${chip("respuesta_recibida", "respondidas", n.respuesta_recibida || 0)}
          ${chip("escalado", "denuncias enviadas", n.escalado || 0)}
          ${chip("descartado", "descartados", n.descartado || 0)}
        </div>
        ${alertas ? `<ul class="seg-alertas">${alertas}</ul>` : ""}
      </div>`;
  } catch (err) {
    box.innerHTML = "";
  }
}

async function loadCasos() {
  const box = document.getElementById("casos-list");
  const solidez = document.getElementById("casos-solidez").value;
  const estado = document.getElementById("casos-estado").value;
  box.innerHTML = `<p class="nota"><span class="spinner"></span> Cargando casos…</p>`;
  loadSeguimiento();
  let cases;
  try {
    cases = await apiGet(`/api/casos${buildQuery({ ...baseFilterParams(), limit: 15, solidez_min: solidez, estado })}`);
  } catch (err) {
    box.innerHTML = `<p class="nota">No se pudieron cargar los casos: ${escapeHtml(err.message)}</p>`;
    return;
  }
  if (estado === "activos") badge("badge-casos", cases.length ? String(cases.length) + (cases.length >= 15 ? "+" : "") : "");
  if (!cases.length) {
    const msg = estado === "activos" || estado === "todos" ? "No hay casos con estos filtros." : "No hay casos en este estado.";
    box.innerHTML = `<p class="nota">${msg}</p>`;
    return;
  }
  box.innerHTML = cases
    .map(
      (c) => `
    <article class="caso caso--${c.solidez}${c.seguimiento && c.seguimiento.estado === "descartado" ? " caso--descartado" : ""}">
      <p class="contrato__meta"><span class="solidez solidez--${c.solidez}">Evidencia ${c.solidez}</span> ${c.seguimiento ? estadoBadge(c.seguimiento) : ""} <span>${fmtNum(c.num_contratos)} contrato${c.num_contratos === 1 ? "" : "s"} por <strong title="${fmtCOP(c.valor_total)}">${fmtCOPShort(c.valor_total)}</strong></span></p>
      <h3><button type="button" data-caso="${c.id}">${escapeHtml(truncate(nombreLegible(c.entidad), 80))} y ${escapeHtml(truncate(nombreLegible(c.proveedor), 80))}</button></h3>
      <ul class="senales">${c.reglas.slice(0, 5).map((r) => `<li>${escapeHtml(tituloRegla(r.id))}</li>`).join("")}${c.reglas.length > 5 ? `<li class="senales__mas">y ${c.reglas.length - 5} más</li>` : ""}</ul>
      <div class="acciones">
        <button class="btn btn--small btn--primary" type="button" data-caso="${c.id}">Ver el caso y actuar</button>
        <button class="btn btn--small" type="button" data-alerts="${escapeHtml(c.contratos_ids[0])}" data-pestana="actuar">Ruta del contrato principal</button>
        <details class="menu-docs">
          <summary class="btn btn--small">Cartas en Word ▾</summary>
          <div class="menu-docs__lista">${docTypesFor(c.autoridades)
            .map((t) => `<button class="btn btn--small" type="button" data-doc="${t}" data-caso-doc="${c.id}">${DOC_LABEL[t]}</button>`)
            .join("")}</div>
        </details>
        <label class="campo campo--linea"><span>Estado</span><select data-estado-rapido="${c.id}">
          ${Object.entries(ESTADOS)
            .map(([k, v]) => `<option value="${k}"${(c.seguimiento ? c.seguimiento.estado : "nuevo") === k ? " selected" : ""}>${v}</option>`)
            .join("")}
        </select></label>
      </div>
    </article>`
    )
    .join("");
}

async function cambiarEstado(caseId, estado, el) {
  try {
    if (el) el.disabled = true;
    await apiSend("PUT", `/api/casos/${encodeURIComponent(caseId)}/seguimiento`, { estado });
    await loadCasos();
  } catch (err) {
    avisar("No se pudo guardar: " + err.message);
  } finally {
    if (el) el.disabled = false;
  }
}

function seguimientoForm(c) {
  const s = c.seguimiento || { estado: "nuevo", historial: [] };
  const opts = (sel, pairs) => pairs.map(([k, v]) => `<option value="${k}"${sel === k ? " selected" : ""}>${escapeHtml(v)}</option>`).join("");
  const ante = [["", "—"], ...c.autoridades.map((a) => [a, AUT_LABEL[a] || a])];
  return `
    <h3>Anota lo que vas haciendo</h3>
    <form class="seg-form" data-seg-form="${c.id}">
      <label>Estado<select name="estado">${opts(s.estado, Object.entries(ESTADOS))}</select></label>
      <label>Radicado ante<select name="radicado_ante">${opts(s.radicado_ante || "", ante)}</select></label>
      <label>Número de radicado<input name="radicado_numero" value="${escapeHtml(s.radicado_numero || "")}" placeholder="p. ej. 2026-ER-001234" /></label>
      <label>Fecha de radicado<input name="fecha_radicado" type="date" value="${escapeHtml(s.fecha_radicado || "")}" /></label>
      <label>Vence la respuesta<input name="fecha_vence" type="date" value="${escapeHtml(s.fecha_vence || "")}" title="Se calcula sola: 10 días hábiles ante la entidad, 15 ante otros" /></label>
      <label class="seg-form__notas">Notas<textarea name="notas" rows="2" placeholder="Qué respondieron, qué falta, por qué lo descartas…">${escapeHtml(s.notas || "")}</textarea></label>
      <div class="seg-form__actions">
        <button class="btn btn--small btn--primary" type="submit">Guardar seguimiento</button>
        <span class="caso__meta" data-seg-msg>${s.vencido ? "⚠ El plazo de respuesta venció: puedes presentar tutela por violación del derecho de petición o escalar el caso." : ""}</span>
      </div>
    </form>
    ${
      s.historial && s.historial.length
        ? `<details class="seg-historial"><summary>Historial (${s.historial.length})</summary><ul>${s.historial
            .map((h) => `<li><span class="caso__meta">${escapeHtml(h.fecha.replace("T", " "))}</span> ${escapeHtml(h.detalle)}</li>`)
            .join("")}</ul></details>`
        : ""
    }`;
}

async function guardarSeguimiento(form) {
  const caseId = form.dataset.segForm;
  const data = {};
  new FormData(form).forEach((v, k) => (data[k] = String(v).trim()));
  // Si cambió la fecha de radicado o ante quién, el servidor recalcula el vencimiento
  const prev = form.dataset.prevVence;
  if (data.fecha_vence === prev) delete data.fecha_vence;
  const msg = form.querySelector("[data-seg-msg]");
  try {
    const s = await apiSend("PUT", `/api/casos/${encodeURIComponent(caseId)}/seguimiento`, data);
    msg.textContent = `Guardado. ${s.fecha_vence ? `La respuesta vence el ${fmtDate(s.fecha_vence)}.` : ""}`;
    form.querySelector("[name=fecha_vence]").value = s.fecha_vence || "";
    form.dataset.prevVence = s.fecha_vence || "";
    loadCasos();
  } catch (err) {
    msg.textContent = "No se pudo guardar: " + err.message;
  }
}

function revisionCasoHtml(c) {
  const revs = c.revision_documental || [];
  const porContrato = Object.fromEntries(revs.map((r) => [r.id_contrato, r]));
  const filas = c.contratos
    .slice(0, 12)
    .map((x) => {
      const r = porContrato[x.id_contrato];
      const estado = r
        ? `<span class="nivel nivel--${r.nivel}">revisado: ${r.hallazgos.length} hallazgo(s)${r.con_ia ? " · con IA" : ""}</span>`
        : `<span class="caso__meta">sin revisar</span>`;
      return `<tr><td><button type="button" class="link-btn" data-alerts="${escapeHtml(x.id_contrato)}">${escapeHtml(x.id_contrato)}</button></td><td class="num">${fmtCOP(x.valor_del_contrato)}</td><td data-solo-local>${estado}</td><td>${enlaceSecop(x.urlproceso, "SECOP II ↗")}</td>
        <td data-solo-local><button class="btn btn--small" data-revisar="${escapeHtml(x.id_contrato)}" data-revisar-caso="${c.id}">${r ? "Ver / repetir" : "Revisar documentos"}</button></td></tr>`;
    })
    .join("");
  return `
    <h3>Contratos de este caso</h3>
    <p class="ruta__detalle">Abre cada contrato para ver su ruta<span data-solo-local>, o deja que Vigía lea sus documentos: lo que encuentre entra solo en las cartas</span>.</p>
    <table class="compact"><thead><tr><th>Contrato</th><th class="num">Valor</th><th data-solo-local>Documentos</th><th></th><th data-solo-local></th></tr></thead><tbody>${filas}</tbody></table>
    ${c.contratos.length > 12 ? `<p class="ruta__detalle">Se muestran 12 de ${c.contratos.length} contratos.</p>` : ""}
    ${revs
      .filter((r) => r.hallazgos.length)
      .map((r) => `<p class="ruta__detalle"><strong>${escapeHtml(r.id_contrato)}:</strong> ${r.hallazgos.slice(0, 4).map((h) => escapeHtml(h.titulo)).join(" · ")}</p>`)
      .join("")}`;
}

async function openCaso(id) {
  const turno = entrarVentana(`caso:${id}`, "Caso", () => openCaso(id));
  const body = document.getElementById("modal-body");
  try {
    const c = await apiGet(`/api/casos/${encodeURIComponent(id)}`);
    if (turno !== state.turno) return;
    const vencido = c.seguimiento && c.seguimiento.vencido;
    body.innerHTML = `
      <div class="contrato-top">
        <p class="contrato__meta"><span class="solidez solidez--${c.solidez}">Evidencia ${c.solidez}</span> ${estadoBadge(c.seguimiento)} <span>${fmtNum(c.num_contratos)} contrato${c.num_contratos === 1 ? "" : "s"} por ${fmtCOP(c.valor_total)}</span></p>
        <h3 class="contrato-top__objeto">${botonFicha("entidad", c.entidad, c.entidad)} y ${botonFicha("proveedor", c.proveedor_key, c.proveedor)}</h3>
        <p>${escapeHtml(textoClaro(fechasEnTexto(c.resumen_corto || c.resumen), [c.entidad, c.proveedor]))}</p>
      </div>
      ${
        vencido
          ? `<div class="llamado llamado--alerta"><p><strong>Se venció el plazo y no han respondido.</strong> Puedes presentar una tutela: es gratis y no necesitas abogado.</p>
             <div class="acciones">${[["tutela", "Descargar tutela"], ["queja_no_respuesta", "Queja contra quien no respondió"], ["insistencia", "Me lo negaron por reserva: insistir"]]
               .map(([t, x], i) => `<button type="button" class="btn btn--small${i ? "" : " btn--primary"}" data-doc="${t}" data-caso-doc="${c.id}">${x}</button>`)
               .join("")}</div></div>`
          : ""
      }
      <h3>Qué se encontró</h3>
      ${c.hallazgos
        .map(
          (h) => `
        <div class="alert-card alert-card--${h.solidez === "fuerte" ? "critica" : h.solidez === "media" ? "media" : "baja"}">
          <div class="alert-card__header"><span class="alert-card__rule">${escapeHtml(tituloRegla(h.regla))}</span>
          <span class="alert-card__score">${fmtNum(h.contratos_afectados)} contrato${h.contratos_afectados === 1 ? "" : "s"}</span></div>
          <p class="alert-card__desc">${escapeHtml(h.explicacion)}</p>
          ${h.evidencia.slice(0, 3).map((e) => `<p class="ruta__detalle">• ${escapeHtml(textoClaro(e, [c.entidad, c.proveedor]))}</p>`).join("")}
          ${h.normas.length ? `<p class="ruta__detalle"><em>Normas: ${escapeHtml(h.normas.join(" "))}</em></p>` : ""}
        </div>`
        )
        .join("")}
      <h3>Qué hacer, paso a paso</h3>
      <ol class="ruta">
        ${c.ruta
          .map(
            (p) => `<li><span class="ruta__paso">Paso ${p.paso}. ${escapeHtml(p.cuando)}</span><br><strong>${escapeHtml(p.accion)}</strong>
            <div class="ruta__detalle">${escapeHtml(p.detalle)}</div>
            ${p.documento ? `<button class="btn btn--small" style="margin-top:6px" data-doc="${p.documento}" data-caso-doc="${c.id}">Descargar carta (Word)</button>` : ""}</li>`
          )
          .join("")}
      </ol>
      ${seguimientoForm(c)}
      ${revisionCasoHtml(c)}
      <p class="nota">Antes de enviar una carta, abre el contrato en SECOP II y confirma que el valor, las fechas y el contratista coinciden. Si fue un error al registrar los datos, marca el caso como «Descartado». Las cartas son una guía y no reemplazan a un abogado: la personería de tu municipio te orienta gratis.</p>`;
    const form = body.querySelector("[data-seg-form]");
    if (form) form.dataset.prevVence = (c.seguimiento && c.seguimiento.fecha_vence) || "";
  } catch (err) {
    errorVentana(turno, err);
  }
}

// ---------------------------------------------------------------------
// Revisión automática de documentos
// ---------------------------------------------------------------------

const SEV_CLASS = { alta: "critica", media: "media", baja: "baja" };
const NIVEL_LABEL = { alto: "Preocupación alta", critico: "Preocupación crítica", medio: "Preocupación media", bajo: "Sin hallazgos graves" };

const CON_PANTALLAZO = /\.(pdf|jpe?g|png|tiff?|webp|bmp|gif)$/i;

function capturaBtn(rid, e) {
  if (!rid || e.verificada === false || !CON_PANTALLAZO.test(e.documento || "") || !(e.fragmento || e.cita)) return "";
  const url = `${API_BASE}/api/revisiones/${rid}/captura${buildQuery({ documento: e.documento, pagina: e.pagina || "", cita: (e.fragmento || e.cita).slice(0, 600) })}`;
  return `<button type="button" class="link-btn cita__foto" data-captura="${escapeHtml(url)}">📷 Ver en el documento</button>`;
}

function verCaptura(btn) {
  const sig = btn.nextElementSibling;
  if (sig && sig.classList.contains("cita__img-wrap")) {
    sig.remove();
    btn.textContent = "📷 Ver en el documento";
    return;
  }
  const wrap = document.createElement("div");
  wrap.className = "cita__img-wrap";
  wrap.innerHTML = `<p class="caso__meta"><span class="spinner"></span> Buscando la cita en la página…</p>`;
  const img = new Image();
  img.className = "cita__img";
  img.alt = "Recorte de la página del documento con la cita resaltada";
  img.onload = () => {
    wrap.innerHTML = "";
    wrap.appendChild(img);
  };
  img.onerror = () => {
    wrap.innerHTML = `<p class="caso__meta">No hay pantallazo para esta cita (documento Word o Excel, revisión hecha antes de esta función, o la cita no se ubicó en la página).</p>`;
  };
  img.src = btn.dataset.captura;
  btn.after(wrap);
  btn.textContent = "Ocultar pantallazo";
}

const ETAPA_LABEL = { planeacion: "planeación", seleccion: "selección", contratacion: "contratación", ejecucion: "ejecución", liquidacion: "liquidación" };

function hallazgoHtml(h, rid) {
  const evid = (h.evidencia || [])
    .slice(0, 4)
    .map(
      (e) =>
        `<blockquote class="cita"><span class="cita__src">${escapeHtml(e.documento)}${e.pagina && e.pagina !== "s/p" ? ` · pág. ${escapeHtml(e.pagina)}` : ""}${
          e.verificada === true
            ? ` <span class="cita__ok">✓ comprobada en el documento</span>`
            : e.verificada === null
              ? ` <span class="caso__meta">· documento escaneado: compruébala a ojo</span>`
              : ""
        }</span>${escapeHtml(e.fragmento || e.cita || "")}${
          e.verificada === false
            ? `<span class="cita__warn">⚠ No encontré esta cita textual en el documento. Verifícala antes de usarla; no se incluirá en las peticiones.</span>`
            : ""
        }${capturaBtn(rid, e)}</blockquote>`
    )
    .join("");
  return `
    <div class="alert-card alert-card--${SEV_CLASS[h.severidad] || "baja"}">
      <div class="alert-card__header"><span class="alert-card__rule">${escapeHtml(h.titulo)}</span><span class="alert-card__score">${escapeHtml(h.severidad)}${h.etapa ? ` · ${escapeHtml(ETAPA_LABEL[h.etapa] || h.etapa)}` : ""}</span></div>
      <p class="alert-card__desc">${escapeHtml(h.detalle || h.descripcion || "")}</p>
      ${evid}
      ${h.norma ? `<p class="ruta__detalle"><em>Norma: ${escapeHtml(h.norma)}</em></p>` : ""}
      ${h.pregunta ? `<p class="ruta__detalle">Pregunta para la entidad: ${escapeHtml(h.pregunta)}</p>` : ""}
    </div>`;
}

// Análisis con el plan de Claude del usuario (claude.ai): sin API ni costo adicional.
function manualHtml(rev) {
  const docs = (rev.documentos || []).map((d, i) => ({ ...d, i }));
  const adjuntos = docs.filter((d) => d.adjuntar);
  const tokens = 3000 + Math.round(docs.filter((d) => !d.adjuntar).reduce((a, d) => a + (d.caracteres || 0), 0) / 3.2);
  const grande = tokens > 150000;
  return `
    <div class="ia-manual">
      <p><strong>Gratis con tu plan de Claude (Pro, Max…)</strong>: sin clave de API ni pagos adicionales.</p>
      <ol class="ruta__detalle">
        <li><a class="btn btn--small" href="${API_BASE}/api/revisiones/${rev.id}/paquete.md" download>Descargar expediente para Claude</a>
          <span class="caso__meta">(~${Math.max(1, Math.round(tokens / 1000))} mil tokens)</span>
          ${grande ? `<span class="cita__warn">Es muy grande para una sola conversación de claude.ai. Haz otra revisión solo con los documentos clave: estudios previos, pliego, evaluación, contrato e informes de supervisión.</span>` : ""}</li>
        ${
          adjuntos.length
            ? `<li>Descarga también los escaneados (no tienen texto; Claude los lee como imagen): ${adjuntos
                .map((d) => `<a href="${API_BASE}/api/revisiones/${rev.id}/archivos/${d.i}" download>${escapeHtml(truncate(d.nombre, 40))}</a>`)
                .join(", ")}</li>`
            : ""
        }
        <li>Abre <a href="https://claude.ai/new" target="_blank" rel="noopener">claude.ai</a>, adjunta ${adjuntos.length ? "esos archivos" : "ese archivo"} y escribe: <em>«Analiza este expediente siguiendo las instrucciones del archivo»</em>.</li>
        <li>Copia la respuesta completa de Claude, pégala aquí y guarda. Vigía comprueba cada cita contra los documentos.</li>
      </ol>
      <form class="ia-manual__form" data-ia-manual="${rev.id}">
        <textarea name="texto" rows="5" placeholder='Pega aquí la respuesta de Claude: { "resumen": … }' required></textarea>
        <div><button class="btn btn--small btn--primary" type="submit">Guardar análisis</button> <span class="caso__meta" data-ia-manual-msg></span></div>
      </form>
    </div>`;
}

// Otras formas de hacer el análisis profundo (plan de Claude en claude.ai o API de pago), plegadas.
function otrasIAHtml(rev) {
  const apiOk = state.iaEstado && state.iaEstado.disponible;
  return `<details class="ia-otras"><summary class="caso__meta">Otras opciones: con tu plan de Claude (claude.ai) o con la API de pago</summary>
      ${manualHtml(rev)}
      ${
        apiOk
          ? `<p class="ruta__detalle">Automático con la API de Anthropic (de pago): <button class="btn btn--small" data-ia-run="${rev.id}" data-ia-motor="claude">Analizar con la API</button></p>`
          : `<p class="caso__meta">API de Anthropic (de pago, aparte de tu plan): ${escapeHtml((state.iaEstado && state.iaEstado.motivo) || "no activada")}</p>`
      }</details>`;
}

function gratisOk() {
  return !!(state.iaEstado && state.iaEstado.gratis && state.iaEstado.gratis.disponible);
}

function iaHtml(rev) {
  const e = rev.ia_estado;
  const gratis = state.iaEstado && state.iaEstado.gratis;
  const botonGratis = gratisOk()
    ? `<button class="btn btn--small btn--primary" data-ia-run="${rev.id}" data-ia-motor="gratis">Analizar gratis con IA (${escapeHtml(gratis.activo || "")})</button>`
    : "";
  const conectar = gratisOk()
    ? ""
    : `<div class="ia-conectar"><p><strong>Análisis automático y gratis:</strong> conecta una IA gratuita una sola vez y Vigía analizará cada expediente sin que tengas que descargar ni pegar nada.</p>${iaConfigHtml(state.iaEstado, true)}</div>`;
  if (e === "no_solicitada") {
    return `<div class="ia-box"><p class="ruta__detalle">¿Quieres una lectura más profunda? La IA lee todo el expediente, contrasta los documentos entre sí, confirma o descarta estas pistas y Vigía comprueba cada cita.</p>
      ${botonGratis}${conectar}${otrasIAHtml(rev)}</div>`;
  }
  if (e === "procesando") {
    return `<div class="ia-box"><p><span class="spinner"></span> ${escapeHtml(rev.ia_progreso || "La IA está leyendo los documentos…")} Puede tardar unos minutos. Puedes cerrar esta ventana: el resultado queda guardado.</p></div>`;
  }
  if (e === "no_disponible" || e === "error") {
    return `<div class="ia-box ia-box--error"><p>${e === "error" ? "El análisis con IA falló" : "El análisis con IA no está activado"}: ${escapeHtml(rev.ia_error || "")}</p>
      ${botonGratis ? botonGratis.replace("Analizar gratis", "Reintentar gratis") : ""}</div>${conectar}${otrasIAHtml(rev)}`;
  }
  const ia = rev.ia || {};
  const cv = ia.citas_verificadas || {};
  const costo = rev.ia_costo_usd > 0 ? ` · costo US$${rev.ia_costo_usd.toFixed(2)}` : " · sin costo adicional";
  const nf = cv.no_encontradas || 0;
  const ns = cv.sin_comprobar || 0;
  const citas = cv.total
    ? `<p class="ruta__detalle">Citas comprobadas automáticamente en los documentos: <strong>${cv.encontradas} de ${cv.total}</strong>.${
        nf
          ? `<span class="cita__warn">⚠ ${nf === 1 ? "1 cita no se encontró textualmente: no se usará" : `${nf} citas no se encontraron textualmente: no se usarán`} en las peticiones.</span>`
          : ""
      }${ns ? `<br>${ns === 1 ? "1 cita viene de un documento escaneado: compruébala a ojo." : `${ns} citas vienen de documentos escaneados: compruébalas a ojo.`}` : ""}</p>`
    : "";
  // Los hallazgos sin ninguna cita comprobable van al final
  const sinSoporte = (h) => (h.evidencia || []).length > 0 && h.evidencia.every((x) => x.verificada === false);
  const hallazgosIA = [...(ia.hallazgos || [])].sort((a, b) => sinSoporte(a) - sinSoporte(b));
  return `
    <div class="ia-box ia-box--ok">
      <p><span class="nivel nivel--${escapeHtml(ia.nivel_preocupacion)}">${escapeHtml(NIVEL_LABEL[ia.nivel_preocupacion] || ia.nivel_preocupacion)}</span>
        <span class="caso__meta"> · análisis con IA (${escapeHtml(rev.ia_modelo || "")})${costo}</span></p>
      ${citas}
      <p class="caso__resumen">${escapeHtml(ia.resumen || "")}</p>
      ${hallazgosIA.map((h) => hallazgoHtml(h, rev.id)).join("") || `<p class="ruta__detalle">La IA no encontró irregularidades sustentadas en los documentos.</p>`}
      ${
        (ia.pistas_descartadas || []).length
          ? `<details><summary class="caso__meta">Pistas automáticas que la IA descartó (${ia.pistas_descartadas.length})</summary>${ia.pistas_descartadas
              .map((p) => `<p class="ruta__detalle"><strong>${escapeHtml(p.codigo)}:</strong> ${escapeHtml(p.motivo)}</p>`)
              .join("")}</details>`
          : ""
      }
      ${
        (ia.preguntas_peticion || []).length
          ? `<p class="ruta__detalle"><strong>Preguntas para la petición:</strong></p><ul class="ruta__detalle">${ia.preguntas_peticion.map((q) => `<li>${escapeHtml(q)}</li>`).join("")}</ul>`
          : ""
      }
      ${
        ia._uso && ia._uso.recorte
          ? `<p class="caso__meta">${escapeHtml(ia._uso.recorte)}</p>`
          : ""
      }
      <details><summary class="caso__meta">Repetir o reemplazar el análisis</summary>
        ${botonGratis ? `<p>${botonGratis.replace("Analizar gratis", "Repetir gratis")}</p>` : ""}${manualHtml(rev)}</details>
    </div>`;
}

function revisionHtml(rev) {
  const docs = rev.documentos || [];
  const auto = rev.hallazgos || [];
  const relevantes = auto.filter((h) => h.severidad !== "baja");
  const iaLista = rev.ia_estado === "listo" && rev.ia;
  const nHallazgos = iaLista ? (rev.ia.hallazgos || []).length : relevantes.length;
  const ocr = docs.filter((d) => d.ocr).length;
  const automaticas = auto.map((h) => hallazgoHtml(h, rev.id)).join("") || `<p class="ruta__detalle">Sin hallazgos.</p>`;
  return `
    <div class="rev-head">
      <span class="nivel nivel--${rev.nivel}">${escapeHtml(NIVEL_LABEL[rev.nivel] || rev.nivel)}</span>
      <span class="caso__meta">Revisión #${rev.id} · ${escapeHtml((rev.creado || "").replace("T", " "))} · ${docs.length} documento(s)${ocr ? ` (${ocr} leídos con OCR)` : ""}</span>
      <button type="button" class="btn btn--small btn--primary" data-ir-denuncia>Denunciar (anónimo) →</button>
    </div>
    <div data-tabs-root>
      <div class="tabs" role="tablist">
        <button type="button" class="tabs__tab is-active" data-tab="hallazgos">Hallazgos${nHallazgos ? ` (${nHallazgos})` : ""}</button>
        <button type="button" class="tabs__tab" data-tab="denuncia">Denuncia anónima</button>
        <button type="button" class="tabs__tab" data-tab="documentos">Documentos leídos (${docs.length})</button>
      </div>
      <div data-pane="hallazgos">
        <p class="caso__resumen">${escapeHtml(rev.resumen || "")}</p>
        <h4>Análisis profundo con IA</h4>
        <div data-ia-panel="${rev.id}">${iaHtml(rev)}</div>
        ${
          iaLista
            ? `<details class="rev-auto"><summary>Pistas de las verificaciones automáticas (${auto.length}) — la IA ya las confirmó o descartó</summary>${automaticas}</details>`
            : `<h4>Verificaciones automáticas (${auto.length})</h4>${automaticas}`
        }
      </div>
      <div data-pane="denuncia" hidden>
        <div data-denuncia="${escapeHtml(rev.id_contrato)}" data-denuncia-rev="${rev.id}-${escapeHtml(rev.ia_estado || "")}"></div>
      </div>
      <div data-pane="documentos" hidden>
        <p><a class="btn btn--small" href="${API_BASE}/api/revisiones/${rev.id}/informe.docx">Descargar informe de la revisión (.docx)</a></p>
        ${(rev.fuentes || []).map((f) => `<p class="ruta__detalle">• ${escapeHtml(f)}</p>`).join("")}
        <table class="compact"><thead><tr><th>Archivo</th><th>Tipo detectado</th><th>Págs.</th><th>Lectura</th></tr></thead><tbody>
        ${docs
          .map(
            (d) => `<tr><td>${escapeHtml(truncate(d.nombre, 60))}</td><td>${escapeHtml(d.tipo_nombre || "")}</td><td>${d.paginas || ""}</td>
            <td>${d.legible ? (d.ocr ? "✓ con OCR" : "✓") : `<span class="caso__meta">${escapeHtml(d.nota || "no legible")}</span>`}</td></tr>`
          )
          .join("")}
        </tbody></table>
      </div>
    </div>`;
}

async function openRevision(idContrato, caseId) {
  const turno = entrarVentana(`revision:${idContrato}`, "Revisar los documentos", () => openRevision(idContrato, caseId));
  const body = document.getElementById("modal-body");
  let ia = { disponible: false };
  let revs = [];
  let c = {};
  try {
    [ia, revs, c] = await Promise.all([
      apiGet("/api/ia/estado").catch(() => ({ disponible: false, motivo: "No se pudo consultar" })),
      apiGet(`/api/contratos/${encodeURIComponent(idContrato)}/revisiones`),
      apiGet(`/api/contratos/${encodeURIComponent(idContrato)}/alertas`).then((d) => d.contrato || {}),
    ]);
  } catch (err) {
    errorVentana(turno, err);
    return;
  }
  if (turno !== state.turno) return;
  state.iaEstado = ia;
  const precio = ia.precio_entrada_millon
    ? `Costo aproximado con ${escapeHtml(ia.modelo)}: US$${ia.precio_entrada_millon} por millón de tokens leídos (≈ US$0,40–1 por un expediente de 150 páginas).`
    : "";
  const link = enlaceSecop(c.urlproceso, "Abrir el proceso en SECOP II ↗");
  body.innerHTML = `
    <div class="contrato-top">
      <h3 class="contrato-top__objeto"><button type="button" class="link-btn" data-alerts="${escapeHtml(idContrato)}">${escapeHtml(truncate(fraseLegible(c.objeto_del_contrato, [c.municipio, c.departamento]), 160))}</button></h3>
      <p class="nota">${escapeHtml(nombreLegible(c.nombre_entidad))} le contrató a ${escapeHtml(nombreLegible(c.proveedor_adjudicado))} por ${fmtCOP(c.valor_del_contrato)}. Contrato ${escapeHtml(idContrato)}.</p>
    </div>
    ${revs.length ? `<details class="rev-nueva"><summary>Hacer una nueva revisión (subir documentos o traerlos de SECOP II)</summary>` : ""}
    <form class="rev-form" id="rev-form" data-contrato="${escapeHtml(idContrato)}">
      <p class="ruta__detalle">1. Trae los documentos del contrato: estudios previos, pliego o invitación, evaluación, contrato, pólizas, actas, informes de supervisión. ${link}</p>
      <label class="rev-drop">
        <input type="file" id="rev-files" multiple accept=".pdf,.docx,.xlsx,.txt,.csv,.html,.htm,.zip,.jpg,.jpeg,.png" />
        <span>Arrastra aquí los archivos o haz clic para elegirlos (PDF, Word, Excel, ZIP). <span id="rev-files-count"></span></span>
      </label>
      <label class="rev-check"><input type="checkbox" id="rev-secop" ${c.urlproceso || c.proceso_de_compra ? "" : "disabled"} /> Intentar traerlos de SECOP II automáticamente (SECOP II casi siempre exige un navegador; si no los entrega, súbelos tú).</label>
      ${
        ia.gratis && ia.gratis.disponible
          ? `<label class="rev-check"><input type="checkbox" id="rev-ia" checked /> 2. Además, análisis profundo <strong>gratis</strong> con IA (${escapeHtml(ia.gratis.activo || "")}), automático.</label>`
          : ia.disponible
            ? `<label class="rev-check"><input type="checkbox" id="rev-ia" /> 2. Además, análisis profundo con la API de Anthropic (de pago). ${precio}</label>`
            : `<p class="ruta__detalle"><input type="checkbox" id="rev-ia" hidden disabled />2. Después de la revisión automática podrás hacer el análisis profundo con IA: conecta una IA gratuita (abajo) o usa tu plan de Claude.</p>`
      }
      <p class="caso__meta">${
        ia.ocr && ia.ocr.disponible
          ? "✓ Los documentos escaneados se leen automáticamente con OCR."
          : `Documentos escaneados: ${escapeHtml((ia.ocr && ia.ocr.motivo) || "el lector OCR no está disponible")}`
      }</p>
      <button class="btn btn--primary" type="submit">Revisar documentos</button>
      <span class="caso__meta" id="rev-msg"></span>
    </form>
    ${revs.length ? `</details>` : ""}
    <div id="rev-result">${revs.length ? revisionHtml(revs[0]) : ""}</div>
    ${revs.length > 1 ? `<p class="ruta__detalle">Revisiones anteriores: ${revs.slice(1).map((r) => `<button class="link-btn" data-rev-ver="${r.id}">#${r.id} (${escapeHtml(r.creado.slice(0, 10))})</button>`).join(" ")}</p>` : ""}
    <p class="modal__ctx">La revisión busca indicios en el texto de los documentos: verifica cada cita en el original antes de usarla. No constituye acusación. Los hallazgos de la última revisión se incluyen automáticamente en la petición y las solicitudes del caso.</p>`;
  if (revs.length && revs[0].ia_estado === "procesando") pollRevision(revs[0].id);
}

async function enviarRevision(form) {
  const id = form.dataset.contrato;
  const files = document.getElementById("rev-files").files;
  const secop = document.getElementById("rev-secop").checked;
  const ia = document.getElementById("rev-ia").checked;
  const msg = document.getElementById("rev-msg");
  if (!files.length && !secop) {
    msg.textContent = "Elige los archivos o marca «traerlos de SECOP II».";
    return;
  }
  const fd = new FormData();
  Array.from(files).forEach((f) => fd.append("archivos", f, f.name));
  const btn = form.querySelector("button[type=submit]");
  btn.disabled = true;
  msg.innerHTML = `<span class="spinner"></span> ${secop ? "Buscando documentos en SECOP II y leyendo…" : "Leyendo los documentos…"} (los escaneos tardan un poco más: se leen con OCR)`;
  try {
    const res = await fetch(`${API_BASE}/api/contratos/${encodeURIComponent(id)}/revision${buildQuery({ secop: secop || "", ia: ia || "" })}`, {
      method: "POST",
      body: fd,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Error ${res.status}`);
    msg.textContent = data.ia_estimacion
      ? `Listo. Análisis con IA en curso (costo estimado ≈ US$${data.ia_estimacion.costo_aprox_usd}).`
      : data.ia_motor === "gratis"
        ? "Listo. Análisis con IA gratuita en curso: el resultado aparece abajo."
        : "Listo.";
    document.getElementById("rev-result").innerHTML = revisionHtml(data);
    if (data.ia_estado === "procesando") pollRevision(data.id);
  } catch (err) {
    msg.textContent = "No se pudo revisar: " + err.message;
  } finally {
    btn.disabled = false;
  }
}

async function lanzarIA(rid, btn) {
  btn.disabled = true;
  try {
    const rev = await apiSend("POST", `/api/revisiones/${rid}/ia${buildQuery({ motor: btn.dataset.iaMotor || "auto" })}`);
    const panel = document.querySelector(`[data-ia-panel="${rid}"]`);
    if (panel) panel.innerHTML = iaHtml(rev);
    pollRevision(rid);
  } catch (err) {
    avisar("No se pudo iniciar el análisis con IA: " + err.message);
    btn.disabled = false;
  }
}

function pollRevision(rid) {
  clearTimeout(state.pollTimer);
  const tick = async () => {
    const panel = document.querySelector(`[data-ia-panel="${rid}"]`);
    if (!panel) return; // se cerró la ventana
    try {
      const rev = await apiGet(`/api/revisiones/${rid}`);
      if (rev.ia_estado === "procesando") {
        panel.innerHTML = iaHtml(rev);
        state.pollTimer = setTimeout(tick, 4000);
        return;
      }
      panel.innerHTML = iaHtml(rev);
      // La denuncia usa el análisis recién terminado
      document.querySelectorAll(`[data-denuncia="${CSS.escape(rev.id_contrato)}"]`).forEach((el) => cargarDenuncia(el));
    } catch (err) {
      state.pollTimer = setTimeout(tick, 8000);
    }
  };
  state.pollTimer = setTimeout(tick, 3000);
}

async function guardarIAManual(form) {
  const rid = form.dataset.iaManual;
  const msg = form.querySelector("[data-ia-manual-msg]");
  const btn = form.querySelector("button[type=submit]");
  btn.disabled = true;
  msg.textContent = "Comprobando las citas…";
  try {
    const rev = await apiSend("POST", `/api/revisiones/${rid}/ia-manual`, { texto: form.elements.texto.value });
    const cont = document.getElementById("rev-result");
    const panel = document.querySelector(`[data-ia-panel="${rid}"]`);
    if (cont && cont.contains(form)) cont.innerHTML = revisionHtml(rev);
    else if (panel) panel.innerHTML = iaHtml(rev);
  } catch (err) {
    msg.textContent = err.message;
    btn.disabled = false;
  }
}

async function verRevision(rid) {
  try {
    const rev = await apiGet(`/api/revisiones/${rid}`);
    document.getElementById("rev-result").innerHTML = revisionHtml(rev);
    if (rev.ia_estado === "procesando") pollRevision(rid);
  } catch (err) {
    avisar(err.message);
  }
}

async function downloadDoc(caseId, tipo, btn) {
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Generando…";
  try {
    await downloadPost(`/api/casos/${encodeURIComponent(caseId)}/documento`, { tipo, peticionario: peticionario() }, `${tipo}.docx`);
  } catch (err) {
    avisar("No se pudo generar el documento: " + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

async function downloadZip(btn) {
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Preparando paquete…";
  try {
    const solidez = document.getElementById("casos-solidez").value || null;
    await downloadPost(`/api/casos/paquete${buildQuery(baseFilterParams())}`, { limit: 20, solidez_min: solidez, peticionario: peticionario() }, "vigia_casos.zip");
  } catch (err) {
    avisar("No se pudo generar el paquete: " + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

// ---------------------------------------------------------------------
// Gráficas
// ---------------------------------------------------------------------


// ---------------------------------------------------------------------
// Filtros (departamento / municipio / modalidad)
// ---------------------------------------------------------------------

async function loadFilterOptions() {
  const [departamentos, modalidades] = await Promise.all([apiGet("/api/departamentos"), apiGet("/api/stats/modalidades")]);
  const fill = (sel, values) => {
    const current = sel.value;
    sel.length = 1;
    values.forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v;
      opt.textContent = v;
      sel.appendChild(opt);
    });
    sel.value = current;
  };
  ["f-departamento", "ab-departamento", "lugar-departamento"].forEach((id) => fill(document.getElementById(id), departamentos));
  fill(document.getElementById("f-modalidad"), modalidades.map((m) => m.modalidad).filter((m) => m !== "Sin dato"));
}

async function loadMunicipios(departamento) {
  const munSel = document.getElementById("f-municipio");
  munSel.innerHTML = '<option value="">Todos</option>';
  const url = departamento ? `/api/municipios?departamento=${encodeURIComponent(departamento)}` : "/api/municipios";
  try {
    (await apiGet(url)).forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = m;
      munSel.appendChild(opt);
    });
  } catch (err) {
    console.error("Error cargando municipios:", err);
  }
}

// ---------------------------------------------------------------------
// Tabla de contratos
// ---------------------------------------------------------------------

// ---------------------------------------------------------------------
// Modal de hallazgos
// ---------------------------------------------------------------------

// ---------------------------------------------------------------------
// Expediente en vivo (línea de tiempo y señales de SECOP II)
// ---------------------------------------------------------------------

const MESES_CORTOS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];

function fechaCorta(iso) {
  const [y, m, d] = String(iso || "").slice(0, 10).split("-").map(Number);
  return y && m && d ? `${d} ${MESES_CORTOS[m - 1]} ${y}` : "—";
}

function diasTexto(n) {
  if (n == null) return "";
  if (n === 0) return " · el mismo día";
  return ` · ${n} día${n === 1 ? "" : "s"} después`;
}

function htmlExpediente(x) {
  const lineas = (x.linea_tiempo || [])
    .map(
      (e) => `
      <li class="timeline__item${e.futuro ? " is-futuro" : ""}${e.alerta ? " is-alerta" : ""}">
        <span class="timeline__punto" aria-hidden="true"></span>
        <span class="timeline__evento">${escapeHtml(e.evento)}${e.detalle ? ` <small>${escapeHtml(textoClaro(e.detalle))}</small>` : ""}</span>
        <span class="timeline__fecha">${fechaCorta(e.fecha)}${diasTexto(e.dias_desde_anterior)}</span>
      </li>`
    )
    .join("");
  const senales = (x.senales || [])
    .map(
      (s) => `
      <div class="senal senal--${escapeHtml(s.severidad)}">
        <p class="senal__titulo">${escapeHtml(s.titulo)}</p>
        <p class="senal__detalle">${escapeHtml(s.detalle)}</p>
        <p class="senal__explica">${escapeHtml(s.explicacion)}</p>
        ${s.normas && s.normas.length ? `<p class="alert-card__norma">${s.normas.map(escapeHtml).join("<br>")}</p>` : ""}
      </div>`
    )
    .join("");
  const ant = x.antecedentes || {};
  const siri = (ant.siri || [])
    .map((r) => `<li>SIRI ${escapeHtml(r.numero_siri)}${r.de ? ` (${escapeHtml(r.de)})` : ""}: ${escapeHtml(r.sancion)} desde ${fechaCorta(r.desde)}${r.hasta ? ` hasta ${fechaCorta(r.hasta)}` : ""} · ${escapeHtml(r.entidad || "")}</li>`)
    .join("");
  const multas = (ant.multas || [])
    .map((r) => `<li>Multa o sanción ${escapeHtml(r.resolucion)} · ${escapeHtml(r.entidad || "")} · ${fechaCorta(r.fecha)}${r.valor ? ` · ${fmtCOP(r.valor)}` : ""}</li>`)
    .join("");
  const antecedentes =
    siri || multas
      ? `<p class="expediente__titulo">Antecedentes del contratista</p>
         <ul class="expediente__lista">${siri}${multas}</ul>
         <p class="modal__ctx">Coincidencia por número de documento en registros públicos: confirma que sea la misma persona y que la sanción siga vigente antes de afirmar nada.</p>`
      : "";
  const errores = Object.keys(x.errores || {}).length
    ? `<p class="modal__ctx">No respondieron algunas fuentes de SECOP II (${Object.keys(x.errores).map(escapeHtml).join(", ")}); lo demás está completo.</p>`
    : "";
  const cuando = x.actualizado ? `consultado el ${fmtDate(x.actualizado)}${x.en_cache ? " (copia guardada)" : ""}` : "";
  return `
    <div class="expediente__cabecera">
      <p class="expediente__titulo">Línea de tiempo</p>
      <button class="btn btn--small" type="button" data-solo-local data-refrescar-expediente="${escapeHtml(x.id_contrato)}">Actualizar</button>
    </div>
    ${lineas ? `<ol class="timeline">${lineas}</ol>` : `<p class="modal__ctx">SECOP II no tiene fechas del proceso para este contrato.</p>`}
    ${senales ? `<p class="expediente__titulo">Señales para revisar</p>${senales}` : `<p class="modal__ctx">El expediente de SECOP II no muestra señales adicionales.</p>`}
    ${antecedentes}${errores}
    ${x.aviso ? `<p class="modal__ctx">${escapeHtml(x.aviso)}</p>` : ""}
    <p class="modal__ctx">Fuente: datos abiertos de SECOP II (procesos, garantías, ejecución, modificaciones y suspensiones), ${cuando}. Las señales son indicios para verificar, no acusaciones.</p>`;
}

async function cargarExpediente(id, refrescar = false) {
  const caja = document.querySelector(`#modal-body [data-expediente="${CSS.escape(id)}"]`);
  if (!caja) return;
  if (refrescar) caja.innerHTML = `<p class="modal__ctx">Consultando el expediente en SECOP II…</p>`;
  try {
    const x = await apiGet(`/api/contratos/${encodeURIComponent(id)}/expediente${refrescar ? "?refrescar=true" : ""}`);
    const destino = document.querySelector(`#modal-body [data-expediente="${CSS.escape(id)}"]`);
    if (!destino) return; // el usuario ya cerró o cambió de contrato
    destino.innerHTML = x.encontrado
      ? htmlExpediente(x)
      : `<p class="modal__ctx">Este contrato no aparece en los datos abiertos de SECOP II (puede ser de SECOP I o de un archivo importado).</p>`;
  } catch (err) {
    caja.innerHTML = `<p class="modal__ctx">No se pudo consultar el expediente en SECOP II: ${escapeHtml(err.message)}.
      <button class="btn btn--small" type="button" data-refrescar-expediente="${escapeHtml(id)}">Reintentar</button></p>`;
  }
}

function closeModal() {
  document.getElementById("alert-modal").classList.remove("is-open");
  document.body.classList.remove("sin-scroll");
  clearTimeout(state.pollTimer);
  state.pila = [];
  state.ventana = null;
  state.turno = (state.turno || 0) + 1; // lo que venga en camino ya no se pinta
  if (state.foco && state.foco.isConnected) state.foco.focus({ preventScroll: true });
  state.foco = null;
}

// ---------------------------------------------------------------------
// Trabajos en segundo plano (sincronización / importación)
// ---------------------------------------------------------------------

function describeJob(job) {
  if (!job || job.status !== "running") return null;
  if (job.step === "descargando") return `Descargando contratos de SECOP II… ${fmtNum(job.descargados || 0)} recibidos`;
  if (job.step === "cambios") {
    const p = job.cambios || {};
    return p.total ? `Revisando qué contratos cambiaron… ${fmtNum(p.hechos || 0)} de ${fmtNum(p.total)}` : "Buscando contratos que cambiaron…";
  }
  if (job.step === "procesos abiertos") return "Buscando los procesos que están abiertos hoy…";
  if (job.step === "novedades") return "Preparando las novedades de lo que vigilas…";
  if (job.step === "procesos") {
    const p = job.procesos || {};
    return p.total
      ? `Descargando procesos de licitación (fechas y oferentes)… ${fmtNum(p.hechos || 0)} de ${fmtNum(p.total)}`
      : "Buscando procesos de licitación por descargar…";
  }
  if (job.step === "registros de sanciones") return "Descargando sanciones de la Procuraduría y multas…";
  if (job.step === "analizando") {
    const p = job.scan_progress || {};
    return p.total ? `Buscando señales de alerta… ${p.done} de ${p.total}` : "Buscando señales de alerta…";
  }
  return "Procesando…";
}

async function watchJob() {
  const bar = document.getElementById("scan-bar");
  const text = document.getElementById("scan-text");
  let wasRunning = false;
  for (;;) {
    let job;
    try {
      job = (await apiGet("/api/jobs/actual")).job;
    } catch (e) {
      break;
    }
    const msg = describeJob(job);
    if (msg) {
      wasRunning = true;
      bar.classList.add("is-active");
      text.textContent = msg;
      await new Promise((r) => setTimeout(r, 1500));
      continue;
    }
    bar.classList.remove("is-active");
    if (wasRunning) {
      if (job.status === "error") avisar(`El proceso terminó con error: ${job.error}`);
      await Promise.all([loadFilterOptions(), loadRules().catch(() => null), refreshAll()]);
      refrescarVista();
      if (state.vista !== "inicio") loadInicio().catch((err) => console.error(err)); // números de la barra y aviso de base vacía
      if (job.status !== "error") avisar("Datos al día.");
    }
    break;
  }
}

async function startSync() {
  try {
    const res = await fetch(`${API_BASE}/api/ingest/run?lookback_days=30`, { method: "POST" });
    const body = await res.json();
    if (body.status === "busy") avisar("Ya hay una actualización en curso.");
    watchJob();
  } catch (err) {
    avisar("Error al iniciar actualización: " + err.message);
  }
}

async function importFile(file) {
  const bar = document.getElementById("scan-bar");
  const text = document.getElementById("scan-text");
  bar.classList.add("is-active");
  text.textContent = `Importando ${file.name}…`;
  const form = new FormData();
  form.append("file", file);
  try {
    const res = await fetch(`${API_BASE}/api/import`, { method: "POST", body: form });
    const body = await res.json();
    if (!res.ok) throw new Error(body.detail || res.status);
    text.textContent = `${fmtNum(body.importados)} contratos importados. Analizando…`;
    watchJob();
  } catch (err) {
    bar.classList.remove("is-active");
    avisar("No se pudo importar el archivo: " + err.message);
  }
}

// ---------------------------------------------------------------------
// Eventos
// ---------------------------------------------------------------------

function debounce(fn, ms) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

function readFilters() {
  const v = (id) => document.getElementById(id).value;
  state.filters = {
    q: v("f-search").trim(),
    departamento: v("f-departamento"),
    municipio: v("f-municipio"),
    modalidad: v("f-modalidad"),
    fechaInicio: v("f-fecha-inicio"),
    fechaFin: v("f-fecha-fin"),
    nivel: v("f-nivel"),
    regla: v("f-regla"),
    orden: v("f-orden"),
  };
}

// Qué carga cada sección. Al cambiar un filtro se carga la que está abierta; las demás, cuando la persona entra a ellas.
const POR_VISTA = {
  contratos: () => [loadTable(), Publico.activo() ? null : loadSummary()],
  casos: () => [loadCasos()],
  estadisticas: () => [
    loadSummary(),
    loadRankings(),
    loadTimeline(),
    loadModalidades(),
    loadTop("entidades", "chart-entidades"),
    loadTop("proveedores", "chart-proveedores"),
  ],
};
const porCargar = new Set();

function cargarPendiente() {
  if (!porCargar.delete(state.vista)) return Promise.resolve();
  return Promise.allSettled(POR_VISTA[state.vista]()).then((rs) => rs.filter((r) => r.status === "rejected").forEach((r) => console.error(r.reason)));
}

function refreshAll() {
  updateExportLinks();
  Publico.notas();
  Object.keys(POR_VISTA).forEach((v) => porCargar.add(v));
  if (!Publico.activo() && state.vista !== "casos") loadCasos().catch((err) => console.error(err)); // el número de casos de la barra
  return cargarPendiente();
}

function applyFilters(e) {
  if (e && typeof e.preventDefault === "function") e.preventDefault();
  readFilters();
  marcarSegmento();
  state.page = 1;
  refreshAll();
}

// Clics de las vistas nuevas: [selector, qué hacer con el elemento]
const ACCIONES = [
  ["[data-abrir-tab]", (b) => { irAPestana(b.dataset.abrirTab); document.getElementById("modal-body").scrollTop = 0; }],
  ["[data-ir-paso]", (b) => irAPaso(b.dataset.irPaso)],
  ["[data-doc-contrato]", documentoContrato],
  ["[data-paso-estado]", cambiarPaso],
  ["[data-ficha]", (b) => abrirFicha(b.dataset.ficha, b.dataset.fichaClave)],
  ["[data-vigilar-tipo]", alternarVigilar],
  ["[data-dejar]", (b) => dejarDeVigilar(b.dataset.dejar)],
  ["[data-observar]", escribirObservacion],
  ["[data-observar-word]", observacionWord],
  ["[data-sincronizar]", startSync],
  ["[data-limpiar]", limpiarFiltros],
  ["[data-ver-regla]", (b) => verContratos({ "f-regla": b.dataset.verRegla })],
  ["[data-ver-contratos]", (b) => {
    const { verContratos: tipo, verClave: clave, verNombre: nombre } = b.dataset;
    const [mun, dep] = clave.split("|");
    if (tipo === "municipio") verContratos({ "f-departamento": dep || "", "f-municipio": mun });
    else if (tipo === "departamento") verContratos({ "f-departamento": clave });
    else verContratos({ "f-search": tipo === "proveedor" ? clave : nombre });
  }],
  ["[data-segmento]", (b) => {
    document.getElementById("f-nivel").value = b.dataset.segmento;
    applyFilters();
  }],
];

function limpiarFiltros() {
  document.getElementById("filters-form").reset();
  document.getElementById("f-municipio").innerHTML = '<option value="">Todos</option>';
  abrirMasFiltros(false);
  applyFilters();
}

function cambiarPagina(n) {
  state.page += n;
  loadTable();
  document.getElementById("contenido").scrollIntoView({ block: "start" });
}

function wireEvents() {
  document.getElementById("filters-form").addEventListener("submit", applyFilters);
  document.getElementById("f-mas").addEventListener("click", () => abrirMasFiltros(document.getElementById("filtros-mas").hidden));
  document.getElementById("f-scan").addEventListener("click", startSync);
  document.getElementById("f-file").addEventListener("change", (e) => {
    const file = e.target.files[0];
    if (file) importFile(file);
    e.target.value = "";
  });

  document.getElementById("f-search").addEventListener("input", debounce(applyFilters, 400));
  document.getElementById("f-departamento").addEventListener("change", (e) => {
    document.getElementById("f-municipio").value = "";
    loadMunicipios(document.getElementById("f-departamento").value);
    applyFilters(e);
  });
  ["f-municipio", "f-modalidad", "f-fecha-inicio", "f-fecha-fin", "f-nivel", "f-regla"].forEach((id) =>
    document.getElementById(id).addEventListener("change", applyFilters)
  );
  document.getElementById("f-orden").addEventListener("change", () => {
    readFilters();
    state.page = 1;
    updateExportLinks();
    loadTable();
  });
  document.getElementById("f-clear").addEventListener("click", limpiarFiltros);
  document.querySelectorAll("[data-buscador]").forEach(montarBuscador);
  montarLugar();

  // Procesos abiertos, novedades, estado y respaldo
  document.getElementById("ab-form").addEventListener("submit", (e) => e.preventDefault());
  document.getElementById("ab-q").addEventListener("input", debounce(() => loadAbiertos(), 400));
  ["ab-departamento", "ab-orden", "ab-senales"].forEach((id) => document.getElementById(id).addEventListener("change", () => loadAbiertos()));
  document.getElementById("ab-mas").addEventListener("click", () => loadAbiertos({ mas: true }));
  document.getElementById("ab-actualizar").addEventListener("click", actualizarAbiertos);
  document.getElementById("nov-vistas").addEventListener("click", marcarNovedades);
  document.getElementById("diag-repetir").addEventListener("click", loadEstado);
  document.getElementById("respaldo-archivo").addEventListener("change", (e) => {
    if (e.target.files[0]) restaurarRespaldo(e.target.files[0]);
    e.target.value = "";
  });

  document.getElementById("p-prev").addEventListener("click", () => {
    if (state.page > 1) cambiarPagina(-1);
  });
  document.getElementById("p-next").addEventListener("click", () => {
    cambiarPagina(1);
  });

  loadPeticionario();
  document.getElementById("casos-solidez").addEventListener("change", loadCasos);
  document.getElementById("casos-estado").addEventListener("change", loadCasos);
  document.getElementById("casos-zip").addEventListener("click", (e) => downloadZip(e.currentTarget));

  // Delegación: casos, documentos y detalle de alertas
  document.addEventListener("click", (e) => {
    const nuevo = ACCIONES.find(([sel]) => e.target.closest(sel));
    if (nuevo) {
      nuevo[1](e.target.closest(nuevo[0]));
      return;
    }
    const rev = e.target.closest("[data-revisar]");
    if (rev) {
      openRevision(rev.dataset.revisar, rev.dataset.revisarCaso || null);
      return;
    }
    const copiar = e.target.closest("[data-copiar]");
    if (copiar) {
      copiarTexto(copiar);
      return;
    }
    if (e.target.id === "lote-iniciar") {
      iniciarLote(e.target);
      return;
    }
    if (e.target.id === "lote-detener") {
      apiSend("POST", "/api/lote/detener").then(pollLote);
      return;
    }
    const iaBtn = e.target.closest("[data-ia-run]");
    if (iaBtn) {
      lanzarIA(iaBtn.dataset.iaRun, iaBtn);
      return;
    }
    const verRev = e.target.closest("[data-rev-ver]");
    if (verRev) {
      verRevision(verRev.dataset.revVer);
      return;
    }
    if (e.target.closest("#ia-config-resumen")) document.getElementById("ia-config-box").dataset.tocado = "1";
    const ir = e.target.closest("[data-ir]");
    if (ir) {
      if (ir.dataset.hasta) {
        if (ir.closest("#alert-modal")) closeModal();
        state.hasta = ir.dataset.hasta; // la vista baja hasta ahí cuando termina de cargar
      }
      mostrarVista(ir.dataset.ir);
      return;
    }
    const tab = e.target.closest("[data-tab]");
    if (tab) {
      abrirPestana(tab);
      return;
    }
    const foto = e.target.closest("[data-captura]");
    if (foto) {
      verCaptura(foto);
      return;
    }
    const refrescarExp = e.target.closest("[data-refrescar-expediente]");
    if (refrescarExp) {
      cargarExpediente(refrescarExp.dataset.refrescarExpediente, true);
      return;
    }
    const aDenuncia = e.target.closest("[data-ir-denuncia]");
    if (aDenuncia) {
      const destino = document.querySelector("#modal-body [data-denuncia]");
      const pestana = document.querySelector('#modal-body [data-tab="denuncia"]');
      if (pestana) abrirPestana(pestana);
      if (destino) destino.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    const filtro = e.target.closest("[data-filtro-estado]");
    if (filtro) {
      const sel = document.getElementById("casos-estado");
      const v = filtro.dataset.filtroEstado;
      if (![...sel.options].some((o) => o.value === v)) sel.add(new Option(ESTADOS[v] || v, v));
      sel.value = v;
      loadCasos();
      mostrarVista("casos");
      return;
    }
    const docBtn = e.target.closest("[data-doc]");
    if (docBtn) {
      downloadDoc(docBtn.dataset.casoDoc, docBtn.dataset.doc, docBtn);
      return;
    }
    const casoBtn = e.target.closest("[data-caso]");
    if (casoBtn) {
      openCaso(casoBtn.dataset.caso);
      return;
    }
    const el = e.target.closest("[data-alerts]");
    if (el && !e.target.closest("a")) openAlerts(el.dataset.alerts, el.dataset.pestana);
  });

  document.addEventListener("change", (e) => {
    const quick = e.target.closest("[data-estado-rapido]");
    if (quick) cambiarEstado(quick.dataset.estadoRapido, quick.value, quick);
    if (e.target.id === "rev-files") {
      const n = e.target.files.length;
      document.getElementById("rev-files-count").textContent = n ? `— ${n} archivo(s) elegido(s)` : "";
    }
  });
  document.addEventListener("submit", (e) => {
    if (e.target.id === "rev-form") {
      e.preventDefault();
      enviarRevision(e.target);
    } else if (e.target.matches("[data-radicar]")) {
      e.preventDefault();
      guardarRadicado(e.target);
    } else if (e.target.matches("[data-seg-form]")) {
      e.preventDefault();
      guardarSeguimiento(e.target);
    } else if (e.target.matches("[data-ia-manual]")) {
      e.preventDefault();
      guardarIAManual(e.target);
    } else if (e.target.matches("[data-clave-form]")) {
      e.preventDefault();
      guardarClave(e.target);
    }
  });
  ["dragover", "drop"].forEach((ev) =>
    document.addEventListener(ev, (e) => {
      const zone = e.target.closest && e.target.closest(".rev-drop");
      if (!zone) return;
      e.preventDefault();
      if (ev === "drop" && e.dataTransfer.files.length) {
        const input = document.getElementById("rev-files");
        input.files = e.dataTransfer.files;
        input.dispatchEvent(new Event("change", { bubbles: true }));
      }
    })
  );

  document.getElementById("modal-back").addEventListener("click", volverVentana);
  document.getElementById("modal-close").addEventListener("click", closeModal);
  document.getElementById("alert-modal").addEventListener("click", (e) => {
    if (e.target.id === "alert-modal") closeModal();
  });
  document.addEventListener("keydown", (e) => {
    const abierta = document.getElementById("alert-modal").classList.contains("is-open");
    if (e.key === "Escape" && abierta) closeModal();
    if ((e.key === "Enter" || e.key === " ") && e.target.closest && e.target.closest("g[data-ficha]")) {
      e.preventDefault();
      const g = e.target.closest("g[data-ficha]");
      abrirFicha(g.dataset.ficha, g.dataset.fichaClave);
    }
    if (e.key === "Tab" && abierta) {
      // El foco se queda dentro de la ventana
      const caja = document.querySelector("#alert-modal .modal");
      const focos = [...caja.querySelectorAll("button, a[href], input, select, textarea, summary")].filter((x) => !x.disabled && x.offsetParent !== null);
      if (!focos.length) return;
      const [primero, ultimo] = [focos[0], focos[focos.length - 1]];
      if (!caja.contains(document.activeElement)) primero.focus();
      else if (e.shiftKey && (document.activeElement === primero || document.activeElement === caja)) ultimo.focus();
      else if (!e.shiftKey && document.activeElement === ultimo) primero.focus();
      else return;
      e.preventDefault();
    }
  });
}


// ---------------------------------------------------------------------
// IA gratuita y lector de escaneos (OCR): estado y configuración
// ---------------------------------------------------------------------

function provHtml(p, ia) {
  const form =
    p.variable && ia.puede_guardar_claves
      ? `<form class="clave-form" data-clave-form="${escapeHtml(p.id)}">
           <input name="clave" type="password" autocomplete="off" placeholder="Pega aquí tu clave de ${escapeHtml(p.nombre)}" required />
           <button class="btn btn--small btn--primary" type="submit">Guardar</button>
           <span class="caso__meta" data-clave-msg></span>
         </form>`
      : p.variable
        ? `<p class="caso__meta">Define la variable ${escapeHtml(p.variable)} en el archivo .env del proyecto y reinicia Vigía.</p>`
        : "";
  return `<div class="prov ${p.activo ? "prov--ok" : ""}">
      <div><strong>${escapeHtml(p.nombre)}</strong> ${p.activo ? `<span class="cita__ok">✓ conectado${p.modelo ? ` (${escapeHtml(p.modelo)})` : ""}</span>` : ""}</div>
      ${p.activo ? "" : `<p class="ruta__detalle">${escapeHtml(p.pasos)} <a href="${escapeHtml(p.obtener)}" target="_blank" rel="noopener">${p.variable ? "Obtener clave gratis →" : "Descargar →"}</a></p>${form}`}
    </div>`;
}

function iaConfigHtml(ia, compacto) {
  if (!ia || !ia.gratis) return `<p class="caso__meta">Consultando la IA disponible…</p>`;
  const provs = ia.gratis.proveedores || [];
  const activos = provs.filter((p) => p.activo);
  const inactivos = provs.filter((p) => !p.activo);
  // Sin ninguna conectada: la recomendada (Gemini) a la vista y las demás plegadas
  const principal = activos.length ? [] : inactivos.slice(0, 1);
  const resto = inactivos.filter((p) => !principal.includes(p)).filter((p) => !compacto || p.id === "mistral");
  const ocr = ia.ocr || {};
  const estado = activos.length
    ? `<p class="ruta__detalle">✓ IA gratuita lista: ${activos.map((p) => `<strong>${escapeHtml(p.nombre)}</strong>${p.modelo ? ` <span class="caso__meta">(${escapeHtml(p.modelo)})</span>` : ""}`).join(", ")}. Si una agota su cuota del día, Vigía pasa a la siguiente.</p>`
    : compacto
      ? ""
      : `<p class="ruta__detalle"><strong>Conecta la IA gratuita</strong> (un minuto, una sola vez): crea la clave gratis de Google Gemini y pégala aquí.</p>`;
  return `
    ${estado}
    ${principal.map((p) => provHtml(p, ia)).join("")}
    ${
      resto.length
        ? `<details class="ia-mas"><summary class="caso__meta">${activos.length || compacto ? "Agregar un servicio de respaldo" : "Otros servicios gratuitos"}: ${escapeHtml(resto.map((p) => p.nombre).join(", "))}</summary>${resto.map((p) => provHtml(p, ia)).join("")}</details>`
        : ""
    }
    ${compacto ? "" : `<p class="caso__meta">${ocr.disponible ? `✓ Lector de escaneos (OCR) listo: ${escapeHtml(ocr.motor || "")}.` : `⚠ Lector de escaneos (OCR): ${escapeHtml(ocr.motivo || "no disponible")}`}</p>`}
    <p class="caso__meta">Las claves se guardan solo en el archivo .env de tu computador. Los planes gratuitos pueden usar lo enviado para entrenar sus modelos: los documentos de SECOP II son públicos, pero no subas datos personales.</p>`;
}

async function loadIAEstado() {
  try {
    state.iaEstado = await apiGet("/api/ia/estado");
  } catch (err) {
    state.iaEstado = state.iaEstado || null;
  }
  IA.pintarInicio();
  const box = document.getElementById("ia-config");
  if (box) box.innerHTML = iaConfigHtml(state.iaEstado, false);
  const e = state.iaEstado;
  const resumen = document.getElementById("ia-config-resumen");
  if (resumen && e && e.gratis) {
    const ok = e.gratis.disponible;
    const ocrOk = e.ocr && e.ocr.disponible;
    resumen.innerHTML = `IA gratuita y lector de escaneos
      <span class="chip ${ok ? "chip--ok" : "chip--warn"}">${ok ? `✓ ${escapeHtml(e.gratis.activo || "IA")}` : "⚠ IA sin conectar"}</span>
      <span class="chip ${ocrOk ? "chip--ok" : "chip--warn"}">${ocrOk ? "✓ OCR" : "⚠ OCR"}</span>`;
    const caja = document.getElementById("ia-config-box");
    if (caja && !caja.dataset.tocado) caja.open = !ok || !ocrOk;  // abierto solo si falta algo
  }
  return state.iaEstado;
}

async function guardarClave(form) {
  const msg = form.querySelector("[data-clave-msg]");
  const btn = form.querySelector("button");
  btn.disabled = true;
  msg.textContent = "Guardando…";
  try {
    await apiSend("POST", "/api/ia/clave", { proveedor: form.dataset.claveForm, clave: form.elements.clave.value.trim() });
    form.elements.clave.value = "";
    await loadIAEstado();
    // Refrescar los paneles de IA abiertos con el nuevo estado
    document.querySelectorAll("[data-ia-panel]").forEach(async (panel) => {
      try {
        panel.innerHTML = iaHtml(await apiGet(`/api/revisiones/${panel.dataset.iaPanel}`));
      } catch (e) {
        /* sin cambios */
      }
    });
    msg.textContent = "Guardada.";
  } catch (err) {
    msg.textContent = err.message;
    btn.disabled = false;
  }
}

// ---------------------------------------------------------------------
// Denuncia anónima: al final de cada contrato
// ---------------------------------------------------------------------

function denunciaHtml(d) {
  const id = d.id_contrato;
  if (!d.hallazgos.length) {
    return `<section class="denuncia"><h4>Denuncia sin dar tu nombre</h4>
      <p class="ruta__detalle">Todavía no hay hallazgos para denunciar. <span data-solo-local>Haz la <button class="link-btn" data-revisar="${escapeHtml(id)}">revisión de documentos</button> para que Vigía los busque.</span><span data-solo-publico>Primero pídele explicaciones a la entidad: su respuesta puede darte los hechos que faltan.</span></p></section>`;
  }
  const n = d.hallazgos.length;
  const destHtml = (x, i) => {
      const correos = (x.correos || []).length
        ? `<p class="ruta__detalle">Correo: ${x.correos.map((c) => `<code>${escapeHtml(c)}</code>`).join(" · ")}</p>`
        : `<p class="caso__meta">Sin correo verificado: envíala por el formulario de su sitio web.</p>`;
      return `<div class="dest ${x.recomendado ? "dest--rec" : ""}">
        <div class="dest__head"><strong>${escapeHtml(x.nombre)}</strong>${x.recomendado ? ` <span class="dest__tag">Recomendado</span>` : ""}</div>
        <p class="ruta__detalle">${escapeHtml(x.motivo)}</p>
        ${correos}
        <div class="dest__acciones">
          <a class="btn btn--small btn--primary" href="${API_BASE}/api/contratos/${encodeURIComponent(id)}/denuncia.pdf?para=${encodeURIComponent(x.clave)}" download>1. Descargar PDF</a>
          ${x.correo.mailto ? `<a class="btn btn--small" href="${escapeHtml(x.correo.mailto)}">2. Abrir el correo ya escrito</a>` : ""}
          <button class="btn btn--small btn--ghost" type="button" data-copiar="den-${escapeHtml(id)}-${i}">Copiar asunto y texto</button>
          ${urlSegura(x.web) ? `<a class="link" href="${urlSegura(x.web)}" target="_blank" rel="noopener">Sitio oficial →</a>` : ""}
        </div>
        <textarea hidden id="den-${escapeHtml(id)}-${i}">${escapeHtml(`Asunto: ${x.correo.asunto}\n\n${x.correo.cuerpo}`)}</textarea>
        <p class="caso__meta">${escapeHtml(x.anonimo || "")}${x.telefonos ? ` · Tel.: ${escapeHtml(x.telefonos)}` : ""}</p>
      </div>`;
  };
  const todos = d.destinatarios.map((x, i) => ({ x, i }));
  const rec = todos.filter((o) => o.x.recomendado);
  const otros = todos.filter((o) => !o.x.recomendado);
  const dests =
    rec.map((o) => destHtml(o.x, o.i)).join("") +
    (otros.length
      ? `<details class="dest-otros"><summary class="caso__meta">Otras autoridades a las que también puedes enviarla (${otros.length}): ${escapeHtml(otros.map((o) => o.x.nombre).join(", "))}</summary>${otros.map((o) => destHtml(o.x, o.i)).join("")}</details>`
      : "");
  const preguntas = (d.preguntas || []).length
    ? `<details><summary class="caso__meta">Preguntas para pedirle a la entidad (${d.preguntas.length})</summary>
        <ol class="ruta__detalle">${d.preguntas.map((q) => `<li>${escapeHtml(q)}</li>`).join("")}</ol>
        <button class="btn btn--small btn--ghost" type="button" data-copiar="den-preg-${escapeHtml(id)}">Copiar preguntas</button>
        <textarea hidden id="den-preg-${escapeHtml(id)}">${escapeHtml(d.preguntas.map((q, i) => `${i + 1}. ${q}`).join("\n"))}</textarea></details>`
    : "";
  return `<section class="denuncia">
    <div class="denuncia__head">
      <h4>Denuncia sin dar tu nombre</h4>
      <a class="btn btn--small" href="${API_BASE}/api/lote/denuncias.zip?ids=${encodeURIComponent(id)}" download>Descargar todo (.zip)</a>
    </div>
    <p class="ruta__detalle">Vigía ya escribió la denuncia en primera persona, con ${n} hecho${n === 1 ? "" : "s"}${d.con_citas ? ", las citas textuales y los pantallazos de las páginas donde constan" : " tomados de los datos abiertos de SECOP II"}. ${d.con_citas ? "" : `<span data-solo-local>Si revisas los documentos, agrega las citas y los pantallazos. </span>`}El PDF <strong>no lleva tu nombre ni tus datos</strong>.</p>
    <details class="denuncia__consejos"><summary class="caso__meta">Cómo enviarla sin revelar tu identidad</summary>
      <ol class="ruta__detalle"><li>Crea un correo solo para esto (por ejemplo Proton Mail o Tuta), sin tu nombre.</li><li>Descarga el PDF, léelo y adjúntalo.</li><li>Abre el correo ya escrito (o copia el texto) y no agregues datos personales.</li><li>Si la autoridad no tiene correo, usa el formulario de su sitio web.</li></ol></details>
    ${dests}
    ${preguntas}
  </section>`;
}

async function cargarDenuncia(el) {
  const id = el.dataset.denuncia;
  el.innerHTML = `<p class="caso__meta">Preparando la denuncia…</p>`;
  try {
    el.innerHTML = denunciaHtml(await apiGet(`/api/contratos/${encodeURIComponent(id)}/denuncia`));
  } catch (err) {
    el.innerHTML = `<p class="caso__meta">No se pudo preparar la denuncia: ${escapeHtml(err.message)}</p>`;
  }
}

// Cualquier bloque [data-denuncia] que aparezca en pantalla se llena solo (y se recarga si cambia la revisión).
function vigilarDenuncias() {
  const hidratar = () => {
    document.querySelectorAll("[data-pet-campos]:empty").forEach(camposPeticionario);
    document.querySelectorAll("[data-denuncia]").forEach((el) => {
      const firma = el.dataset.denunciaRev || "1";
      if (el.dataset.cargado === firma) return;
      el.dataset.cargado = firma;
      cargarDenuncia(el);
    });
  };
  hidratar();
  new MutationObserver(hidratar).observe(document.body, { childList: true, subtree: true });
}

async function copiarTexto(btn) {
  const src = document.getElementById(btn.dataset.copiar);
  if (!src) return;
  const texto = src.value;
  try {
    await navigator.clipboard.writeText(texto);
  } catch (err) {
    src.hidden = false;
    src.select();
    document.execCommand("copy");
    src.hidden = true;
  }
  const antes = btn.textContent;
  btn.textContent = "Copiado ✓";
  setTimeout(() => (btn.textContent = antes), 1800);
}

// ---------------------------------------------------------------------
// Revisión en lote
// ---------------------------------------------------------------------

const LOTE_IA = {
  listo: "IA ✓",
  error: "IA falló",
  no_solicitada: "sin IA",
  sin_documentos: "sin documentos",
  error_revision: "error",
};

function loteHtml(e) {
  if (!e || e.estado === "inactivo") {
    return `<p class="caso__meta">Aún no has lanzado un lote.</p>`;
  }
  const corriendo = e.estado === "corriendo";
  const items = e.items || [];
  const conHallazgos = items.filter((i) => i.rid && i.hallazgos > 0).length;
  const filas = items
    .slice()
    .reverse()
    .map(
      (i) => `<tr>
        <td>${i.nivel ? `<span class="nivel nivel--${escapeHtml(i.nivel)}">${escapeHtml(NIVEL_LABEL[i.nivel] || i.nivel)}</span>` : "—"}</td>
        <td><button class="link-btn" data-alerts="${escapeHtml(i.id_contrato)}">${escapeHtml(i.id_contrato)}</button><br><small>${escapeHtml(truncate(i.entidad || "", 40))}</small></td>
        <td class="num">${fmtCOP(i.valor)}</td>
        <td class="num">${i.rid ? i.hallazgos : "—"}</td>
        <td>${i.rid ? `${i.documentos} doc.${i.ocr ? ` (${i.ocr} con OCR)` : ""}` : ""} <span class="caso__meta">${escapeHtml(LOTE_IA[i.ia_estado] || i.ia_estado || "")}</span>
          ${i.nota ? `<br><small class="caso__meta">${escapeHtml(truncate(i.nota, 140))}</small>` : ""}</td>
        <td>${i.rid ? `<button class="btn btn--small btn--ghost" data-revisar="${escapeHtml(i.id_contrato)}">Ver y denunciar</button>` : ""}</td>
      </tr>`
    )
    .join("");
  return `
    <p class="ruta__detalle">${
      corriendo
        ? `<span class="spinner"></span> Revisando ${e.hechos + 1} de ${e.total}: ${escapeHtml(e.actual || "")} ${e.progreso ? `— ${escapeHtml(e.progreso)}` : ""}`
        : `Lote ${e.estado === "detenido" ? "detenido" : "terminado"}: ${e.hechos} de ${e.total} contratos revisados.`
    } ${conHallazgos ? `<strong>${conHallazgos}</strong> con hallazgos para denunciar.` : ""}</p>
    ${e.ia_pausada ? `<p class="cita__warn">La IA gratuita se pausó en este lote (cuota agotada); el resto se revisó solo con las verificaciones automáticas.</p>` : ""}
    <div class="lote__acciones">
      ${corriendo ? `<button class="btn btn--small" type="button" id="lote-detener">Detener</button>` : ""}
      ${conHallazgos ? `<a class="btn btn--small btn--primary" href="${API_BASE}/api/lote/denuncias.zip" download>Descargar todas las denuncias anónimas (.zip)</a>` : ""}
    </div>
    ${items.length ? `<div class="table-wrap"><table class="compact"><thead><tr><th>Nivel</th><th>Contrato</th><th class="num">Valor</th><th class="num">Hallazgos</th><th>Lectura</th><th></th></tr></thead><tbody>${filas}</tbody></table></div>` : ""}
    ${(e.registro || []).length ? `<details><summary class="caso__meta">Registro</summary>${e.registro.map((r) => `<p class="caso__meta">${escapeHtml(r)}</p>`).join("")}</details>` : ""}`;
}

async function pollLote() {
  clearTimeout(state.loteTimer);
  try {
    const e = await apiGet("/api/lote");
    document.getElementById("lote-estado").innerHTML = loteHtml(e);
    const conHallazgos = (e.items || []).filter((i) => i.rid && i.hallazgos > 0).length;
    badge("badge-lote", e.estado === "corriendo" ? `${e.hechos}/${e.total}` : conHallazgos ? `${conHallazgos} para denunciar` : "", e.estado === "corriendo");
    if (e.estado === "corriendo") state.loteTimer = setTimeout(pollLote, 4000);
  } catch (err) {
    state.loteTimer = setTimeout(pollLote, 10000);
  }
}

async function iniciarLote(btn) {
  const msg = document.getElementById("lote-msg");
  btn.disabled = true;
  msg.textContent = "";
  const params = {
    ...baseFilterParams(),
    limit: document.getElementById("lote-n").value || 20,
    nivel: document.getElementById("lote-nivel").value,
    ia: document.getElementById("lote-ia").checked,
    solo_nuevos: document.getElementById("lote-nuevos").checked,
  };
  try {
    const e = await apiSend("POST", `/api/lote${buildQuery(params)}`);
    document.getElementById("lote-estado").innerHTML = loteHtml(e);
    pollLote();
  } catch (err) {
    msg.textContent = err.message;
  } finally {
    btn.disabled = false;
  }
}

// ---------------------------------------------------------------------
// Navegación por pasos (vistas)
// ---------------------------------------------------------------------

const VISTAS = ["inicio", "contratos", "abiertos", "casos", "vigilancia", "lote", "estadisticas", "estado", "acerca", "cuenta", "admin"];
const VISTAS_LOCALES = ["lote", "estado"]; // no existen en la versión de internet
const VISTAS_ANTES = { riesgo: "contratos", expedientes: "contratos" }; // enlaces guardados de la versión anterior

function mostrarVista(v, { arriba = true } = {}) {
  v = VISTAS_ANTES[v] || v;
  if (!VISTAS.includes(v)) v = "inicio";
  if (Publico.activo() && VISTAS_LOCALES.includes(v)) v = "acerca";
  document.querySelectorAll("[data-vista]").forEach((el) => (el.hidden = !el.dataset.vista.split(" ").includes(v)));
  document.querySelectorAll("[data-solo-contratos]").forEach((el) => (el.hidden = v !== "contratos"));
  // Los filtros son los mismos en varias vistas: se ponen siempre debajo del título de la que está abierta
  const filtros = document.getElementById("filters-form");
  const titulo = !filtros.hidden && document.querySelector(`section[data-vista="${v}"] > .titulo`);
  if (titulo) titulo.after(filtros);
  document.querySelectorAll(".nav__tab").forEach((b) => {
    const activa = b.dataset.ir === v;
    b.classList.toggle("is-active", activa);
    b.setAttribute("aria-selected", activa ? "true" : "false");
    if (activa) b.parentElement.scrollTo({ left: b.offsetLeft - 60, behavior: "smooth" });
  });
  if (location.hash !== `#${v}`) history.replaceState(null, "", `#${v}`);
  if (arriba) window.scrollTo({ top: 0 });
  state.vista = v;
  Cuenta.cambioSeccion();
  refrescarVista();
}

// Carga lo que solo se necesita al entrar a cada vista
function refrescarVista() {
  if (!state.lista) return; // todavía no hay conexión
  cargarPendiente();
  const cargar = { inicio: loadInicio, abiertos: loadAbiertos, vigilancia: loadVigilancia, estadisticas: loadModelos, estado: loadEstado, cuenta: Cuenta.mostrar, admin: Cuenta.mostrarAdmin }[state.vista];
  if (cargar) Promise.resolve(cargar()).catch((err) => console.error(err));
}

function badge(id, texto, alerta) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = texto || "";
  el.classList.toggle("nav__badge--alerta", !!alerta);
}

// ---------------------------------------------------------------------
// Arranque
// ---------------------------------------------------------------------

async function init() {
  wireEvents();
  vigilarDenuncias();
  mostrarVista((location.hash || "").slice(1), { arriba: false });
  window.addEventListener("hashchange", () => mostrarVista((location.hash || "").slice(1), { arriba: false }));
  await checkHealth();
  state.lista = true;
  Cuenta.iniciar().catch((err) => console.error(err));
  const publica = Publico.activo();
  if (publica) mostrarVista(state.vista, { arriba: false });
  else {
    loadIAEstado();
    pollLote();
  }
  await Promise.allSettled([loadRules(), loadFilterOptions()]);
  readFilters();
  marcarSegmento();
  Publico.abrirEnlace();
  refrescarVista();
  if (state.vista !== "inicio") loadInicio(); // números de la barra de secciones
  await refreshAll();
  if (!publica) watchJob(); // si hay una sincronización automática en curso, mostrar progreso
}

init();
