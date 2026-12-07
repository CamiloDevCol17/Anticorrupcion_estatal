// =====================================================================
// VIGÍA — lógica del dashboard
// Consume la API FastAPI (backend/api.py): fichas resumen, cola de revisión
// priorizada, rankings de riesgo, gráficas (Chart.js), tabla paginada,
// detalle de hallazgos, importación de archivos y sincronización con progreso.
// =====================================================================

let API_BASE = "http://127.0.0.1:8001";

const COLORS = {
  gold: "#B9922F",
  rust: "#B33F32",
  slate: "#96A0AC",
  paper: "#ECE6D6",
  gridLine: "#2A333F",
};

const CHART_PALETTE = ["#B9922F", "#B33F32", "#6E9C6B", "#7A8FB0", "#C77D3C", "#8C6FA8"];
const LEVEL_LABEL = { critico: "Crítico", alto: "Alto", medio: "Medio", bajo: "Bajo", sin_alertas: "Sin alertas" };

const state = {
  page: 1,
  pageSize: 25,
  timelineGroup: "day",
  filters: emptyFilters(),
  charts: {},
  rules: {},
};

function emptyFilters() {
  return { q: "", departamento: "", municipio: "", modalidad: "", fechaInicio: "", fechaFin: "", nivel: "", regla: "", orden: "prioridad" };
}

// ---------------------------------------------------------------------
// Utilidades
// ---------------------------------------------------------------------

const fmtCOP = (value) =>
  new Intl.NumberFormat("es-CO", { style: "currency", currency: "COP", maximumFractionDigits: 0 }).format(value || 0);

const fmtCOPShort = (value) => {
  const v = value || 0;
  if (v >= 1e12) return `$${(v / 1e12).toFixed(1)} billones`;
  if (v >= 1e9) return `$${(v / 1e9).toFixed(1)} mil M`;
  if (v >= 1e6) return `$${(v / 1e6).toFixed(0)} M`;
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

function riskBadge(level, score, id) {
  const lvl = level || "sin_alertas";
  const label = LEVEL_LABEL[lvl] || lvl;
  const txt = lvl === "sin_alertas" ? label : `${label} · ${Math.round(score || 0)}`;
  const data = id && lvl !== "sin_alertas" ? ` data-alerts="${escapeHtml(id)}"` : "";
  return `<span class="risk-badge risk-badge--${lvl}"${data}>${txt}</span>`;
}

function ruleChips(rules) {
  if (!rules) return "";
  return rules
    .split(",")
    .map((r) => `<span class="rule-chip" title="${escapeHtml(state.rules[r]?.descripcion || "")}">${escapeHtml(state.rules[r]?.nombre || r)}</span>`)
    .join("");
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
      if (res.ok && (await res.json()).status === "ok") {
        API_BASE = base;
        el.className = "masthead__status is-ok";
        text.textContent = "Conectado a secop.db";
        return;
      }
    } catch (e) {
      /* siguiente candidato */
    }
  }
  el.className = "masthead__status is-error";
  text.textContent = "Sin conexión a la API — revisa que uvicorn esté corriendo";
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
  document.getElementById("s-valor-riesgo").textContent = `${fmtCOPShort(irr.valor_en_riesgo_alto)} comprometidos · ${fmtNum(lv.critico || 0)} críticos`;
  if (irr.last_scan) {
    document.getElementById("last-scan").textContent = `Último análisis: ${new Date(irr.last_scan + "Z").toLocaleString("es-CO")}`;
  }
  loadRulesChart(irr.by_rule || {});
}

// ---------------------------------------------------------------------
// Reglas, cola de revisión y rankings
// ---------------------------------------------------------------------

async function loadRules() {
  const rules = await apiGet("/api/reglas");
  const sel = document.getElementById("f-regla");
  rules.forEach((r) => {
    state.rules[r.id] = r;
    const opt = document.createElement("option");
    opt.value = r.id;
    opt.textContent = r.nombre;
    sel.appendChild(opt);
  });
}

function loadRulesChart(byRule) {
  const entries = Object.entries(byRule).sort((a, b) => b[1] - a[1]);
  upsertChart("reglas", document.getElementById("chart-reglas"), {
    type: "bar",
    data: {
      labels: entries.map(([k]) => truncate(state.rules[k]?.nombre || k, 34)),
      datasets: [{ data: entries.map(([, v]) => v), backgroundColor: COLORS.rust }],
    },
    options: {
      ...baseGridOptions,
      indexAxis: "y",
      maintainAspectRatio: false,
      onClick: (_evt, els) => {
        if (!els.length) return;
        const ruleId = entries[els[0].index][0];
        document.getElementById("f-regla").value = ruleId;
        applyFilters();
        document.querySelector(".dossier").scrollIntoView({ behavior: "smooth" });
      },
    },
  });
}

async function loadQueue() {
  const tbody = document.getElementById("queue-body");
  const params = { ...baseFilterParams(), nivel: state.filters.nivel, regla: state.filters.regla, orden: "prioridad", limit: 15 };
  const rows = await apiGet(`/api/riesgo/contratos${buildQuery(params)}`);
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty">Sin contratos con alertas para estos filtros (¿ya se ejecutó el análisis?).</td></tr>`;
    return;
  }
  tbody.innerHTML = rows
    .map(
      (r) => `
      <tr class="is-clickable" data-alerts="${escapeHtml(r.id_contrato)}">
        <td>${riskBadge(r.risk_level, r.risk_score, r.id_contrato)}</td>
        <td>${escapeHtml(truncate(r.nombre_entidad, 38))}</td>
        <td>${escapeHtml(truncate(r.proveedor_adjudicado, 32))}</td>
        <td class="num">${fmtCOP(r.valor_del_contrato)}</td>
        <td class="reasons">${escapeHtml(truncate((r.alertas || []).map((a) => a.description).join(" · "), 150))}</td>
      </tr>`
    )
    .join("");
}

function rankRows(rows, tbodyId, filterKey) {
  const tbody = document.getElementById(tbodyId);
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="3" class="empty">Sin datos</td></tr>`;
    return;
  }
  tbody.innerHTML = rows
    .map(
      (r) => `
      <tr class="is-clickable" data-search="${escapeHtml(filterKey === "proveedor" ? r.clave : r.nombre)}">
        <td title="${escapeHtml(r.nombre)}">${escapeHtml(truncate(r.nombre, 34))}<br><small style="color:var(--slate)">${fmtNum(r.num_contratos)} contratos · riesgo prom. ${r.riesgo_promedio}</small></td>
        <td class="num">${fmtNum(r.contratos_riesgo_alto)}</td>
        <td class="num">${fmtCOPShort(r.valor_riesgo_alto)}</td>
      </tr>`
    )
    .join("");
}

async function loadRankings() {
  const qs = buildQuery({ ...baseFilterParams(), limit: 10 });
  const [provs, ents] = await Promise.all([apiGet(`/api/riesgo/proveedores${qs}`), apiGet(`/api/riesgo/entidades${qs}`)]);
  rankRows(provs, "rank-proveedores", "proveedor");
  rankRows(ents, "rank-entidades", "entidad");
}

function updateExportLinks() {
  const base = baseFilterParams();
  document.getElementById("exp-contratos").href = `${API_BASE}/api/export/contratos.csv${buildQuery({ ...base, nivel: state.filters.nivel || "alto,critico", regla: state.filters.regla })}`;
  document.getElementById("exp-todos").href = `${API_BASE}/api/export/contratos.csv${buildQuery({ ...base, nivel: state.filters.nivel === "sin_alertas" ? "" : state.filters.nivel, regla: state.filters.regla, orden: state.filters.orden, limit: 100000 })}`;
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
  peticion_entidad: "1 · Petición a la entidad",
  solicitud_contraloria: "Solicitud a Contraloría",
  solicitud_procuraduria: "Queja a Procuraduría",
  solicitud_fiscalia: "Denuncia a Fiscalía",
  solicitud_transparencia: "Reporte a Sec. Transparencia",
};

function peticionario() {
  const data = {};
  document.querySelectorAll("[data-pet]").forEach((el) => {
    if (el.value.trim()) data[el.dataset.pet] = el.value.trim();
  });
  return data;
}

function loadPeticionario() {
  let saved = {};
  try {
    saved = JSON.parse(localStorage.getItem("VIGIA_PETICIONARIO") || "{}");
  } catch (e) {
    saved = {};
  }
  document.querySelectorAll("[data-pet]").forEach((el) => {
    el.value = saved[el.dataset.pet] || "";
    el.addEventListener("change", () => localStorage.setItem("VIGIA_PETICIONARIO", JSON.stringify(peticionario())));
  });
}

async function downloadPost(path, body, fallbackName) {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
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

async function loadCasos() {
  const box = document.getElementById("casos-list");
  const solidez = document.getElementById("casos-solidez").value;
  const cases = await apiGet(`/api/casos${buildQuery({ ...baseFilterParams(), limit: 15, solidez_min: solidez })}`);
  if (!cases.length) {
    box.innerHTML = `<p class="panel__note">No hay casos con estos filtros (¿ya se ejecutó el análisis?).</p>`;
    return;
  }
  box.innerHTML = cases
    .map(
      (c, i) => `
    <div class="caso caso--${c.solidez}">
      <div class="caso__head">
        <p class="caso__title">${String(i + 1).padStart(2, "0")}. ${escapeHtml(c.entidad)} → ${escapeHtml(truncate(c.proveedor, 70))}</p>
        <span class="caso__meta"><span class="solidez solidez--${c.solidez}">evidencia ${c.solidez}</span> · ${fmtNum(c.num_contratos)} contrato(s) · ${fmtCOP(c.valor_total)}</span>
      </div>
      <p class="caso__resumen">${escapeHtml(c.resumen)}</p>
      <div>${c.reglas.map((r) => `<span class="rule-chip">${escapeHtml(r.nombre)}</span>`).join("")}</div>
      <div class="caso__actions">
        <button class="btn btn--small" data-caso="${c.id}">Ver caso y ruta</button>
        ${docTypesFor(c.autoridades)
          .map((t) => `<button class="btn btn--small btn--ghost" data-doc="${t}" data-caso-doc="${c.id}">${DOC_LABEL[t]} (.docx)</button>`)
          .join("")}
      </div>
    </div>`
    )
    .join("");
}

async function openCaso(id) {
  const modal = document.getElementById("alert-modal");
  const body = document.getElementById("modal-body");
  document.getElementById("modal-title").textContent = "Caso para radicar";
  body.innerHTML = `<p class="modal__ctx">Cargando…</p>`;
  modal.classList.add("is-open");
  try {
    const c = await apiGet(`/api/casos/${encodeURIComponent(id)}`);
    body.innerHTML = `
      <p><span class="solidez solidez--${c.solidez}">evidencia ${c.solidez}</span> &nbsp; <span class="caso__meta">${fmtNum(c.num_contratos)} contrato(s) · ${fmtCOP(c.valor_total)}</span></p>
      <p class="caso__resumen">${escapeHtml(c.resumen)}</p>
      <h4>Qué se encontró</h4>
      ${c.hallazgos
        .map(
          (h) => `
        <div class="alert-card alert-card--${h.solidez === "fuerte" ? "critica" : h.solidez === "media" ? "media" : "baja"}">
          <div class="alert-card__header"><span class="alert-card__rule">${escapeHtml(h.nombre)} · evidencia ${h.solidez}</span>
          <span class="alert-card__score">${h.contratos_afectados} contrato(s)</span></div>
          <p class="alert-card__desc">${escapeHtml(h.explicacion)}</p>
          ${h.evidencia.slice(0, 3).map((e) => `<p class="ruta__detalle">• ${escapeHtml(e)}</p>`).join("")}
          ${h.normas.length ? `<p class="ruta__detalle"><em>Normas: ${escapeHtml(h.normas.join(" "))}</em></p>` : ""}
        </div>`
        )
        .join("")}
      <h4>Ruta recomendada</h4>
      <ol class="ruta">
        ${c.ruta
          .map(
            (p) => `<li><span class="ruta__paso">PASO ${p.paso} · ${escapeHtml(AUT_LABEL[p.autoridad] || p.autoridad)} · ${escapeHtml(p.cuando)}</span><br>${escapeHtml(p.accion)}
            <div class="ruta__detalle">${escapeHtml(p.detalle)}</div>
            ${p.documento ? `<button class="btn btn--small" style="margin-top:6px" data-doc="${p.documento}" data-caso-doc="${c.id}">Descargar ${DOC_LABEL[p.documento] || p.documento} (.docx)</button>` : ""}</li>`
          )
          .join("")}
      </ol>
      <h4>Antes de radicar (2 minutos)</h4>
      <p class="ruta__detalle">Abre uno de estos enlaces y confirma que el valor, las fechas y el proveedor coinciden con lo que dice el documento. Si es un error evidente de registro, no radiques.</p>
      ${c.contratos
        .filter((x) => x.urlproceso)
        .slice(0, 6)
        .map((x) => `<p class="ruta__detalle"><a class="link-out" href="${escapeHtml(x.urlproceso)}" target="_blank" rel="noopener">${escapeHtml(x.id_contrato)} · ${fmtCOP(x.valor_del_contrato)} →</a></p>`)
        .join("")}
      <p class="modal__ctx">Documentos orientativos generados a partir de datos públicos; no constituyen acusación ni reemplazan la asesoría jurídica. La personería municipal puede orientarte gratis.</p>`;
  } catch (err) {
    body.innerHTML = `<p class="modal__ctx">No se pudo cargar el caso: ${escapeHtml(err.message)}</p>`;
  }
}

async function downloadDoc(caseId, tipo, btn) {
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Generando…";
  try {
    await downloadPost(`/api/casos/${encodeURIComponent(caseId)}/documento`, { tipo, peticionario: peticionario() }, `${tipo}.docx`);
  } catch (err) {
    alert("No se pudo generar el documento: " + err.message);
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
    alert("No se pudo generar el paquete: " + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

// ---------------------------------------------------------------------
// Gráficas
// ---------------------------------------------------------------------

function upsertChart(key, ctx, config) {
  if (typeof Chart === "undefined") return; // sin CDN de gráficas, el resto del panel sigue funcionando
  if (state.charts[key]) state.charts[key].destroy();
  state.charts[key] = new Chart(ctx, config);
}

const baseGridOptions = {
  scales: {
    x: { grid: { color: COLORS.gridLine }, ticks: { color: COLORS.slate, font: { family: "IBM Plex Mono", size: 10 } } },
    y: { grid: { color: COLORS.gridLine }, ticks: { color: COLORS.slate, font: { family: "IBM Plex Mono", size: 10 } } },
  },
  plugins: { legend: { display: false } },
};

async function loadTimeline() {
  const data = await apiGet(`/api/stats/timeline${buildQuery({ ...baseFilterParams(), group_by: state.timelineGroup })}`);
  upsertChart("timeline", document.getElementById("chart-timeline"), {
    type: "line",
    data: {
      labels: data.map((d) => d.periodo),
      datasets: [
        {
          label: "Contratos",
          data: data.map((d) => d.num_contratos),
          borderColor: COLORS.gold,
          backgroundColor: "rgba(185,146,47,0.15)",
          fill: true,
          tension: 0.25,
          pointRadius: 0,
          borderWidth: 2,
        },
      ],
    },
    options: {
      ...baseGridOptions,
      maintainAspectRatio: false,
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${fmtNum(c.raw)} contratos` } } },
    },
  });
}

async function loadModalidades() {
  const data = await apiGet(`/api/stats/modalidades${buildQuery(baseFilterParams())}`);
  upsertChart("modalidades", document.getElementById("chart-modalidades"), {
    type: "doughnut",
    data: {
      labels: data.map((d) => d.modalidad),
      datasets: [{ data: data.map((d) => d.num_contratos), backgroundColor: CHART_PALETTE, borderColor: "#1B222C", borderWidth: 2 }],
    },
    options: {
      maintainAspectRatio: false,
      plugins: { legend: { position: "bottom", labels: { color: COLORS.slate, font: { family: "IBM Plex Sans", size: 11 }, boxWidth: 12 } } },
    },
  });
  return data;
}

async function loadTop(kind, canvasId, color) {
  const data = await apiGet(`/api/stats/top-${kind}${buildQuery({ ...baseFilterParams(), limit: 8 })}`);
  upsertChart(kind, document.getElementById(canvasId), {
    type: "bar",
    data: { labels: data.map((d) => truncate(d.nombre, 22)), datasets: [{ data: data.map((d) => d.num_contratos), backgroundColor: color }] },
    options: { ...baseGridOptions, indexAxis: "y", maintainAspectRatio: false },
  });
}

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
  fill(document.getElementById("f-departamento"), departamentos);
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

async function loadTable() {
  const tbody = document.getElementById("table-body");
  tbody.innerHTML = `<tr><td colspan="8" class="empty">Cargando expedientes…</td></tr>`;
  const f = state.filters;
  const query = buildQuery({ ...baseFilterParams(), nivel: f.nivel, regla: f.regla, orden: f.orden, page: state.page, page_size: state.pageSize });
  const data = await apiGet(`/api/contratos${query}`);

  document.getElementById("table-count").textContent = `${fmtNum(data.total)} expedientes encontrados`;
  document.getElementById("p-info").textContent = `Página ${data.page} de ${fmtNum(data.total_pages)}`;
  document.getElementById("p-prev").disabled = data.page <= 1;
  document.getElementById("p-next").disabled = data.page >= data.total_pages;

  if (data.results.length === 0) {
    tbody.innerHTML = `<tr><td colspan="8" class="empty">No se encontraron contratos con estos filtros.</td></tr>`;
    return;
  }

  tbody.innerHTML = data.results
    .map((r) => {
      const pillClass = /directa/i.test(r.modalidad_de_contratacion || "") ? "pill pill--directa" : "pill";
      const link = r.urlproceso ? `<a class="link-out" href="${escapeHtml(r.urlproceso)}" target="_blank" rel="noopener">SECOP →</a>` : "";
      const alertsBtn = r.alert_count > 0 ? `<button class="btn-alerts" data-alerts="${escapeHtml(r.id_contrato)}">${r.alert_count} hallazgo${r.alert_count > 1 ? "s" : ""}</button>` : "";
      return `
        <tr class="${r.risk_level === "alto" || r.risk_level === "critico" ? "row--alto" : ""}">
          <td>${riskBadge(r.risk_level, r.risk_score, r.id_contrato)}</td>
          <td>${fmtDate(r.fecha_de_firma)}</td>
          <td>${escapeHtml(r.nombre_entidad) || "—"}</td>
          <td>${escapeHtml(r.proveedor_adjudicado) || "—"}</td>
          <td class="num">${fmtCOP(r.valor_del_contrato)}</td>
          <td><span class="${pillClass}">${escapeHtml(r.modalidad_de_contratacion) || "Sin dato"}</span></td>
          <td>${escapeHtml(r.estado_contrato) || "—"}</td>
          <td>${alertsBtn} ${link}</td>
        </tr>`;
    })
    .join("");
}

// ---------------------------------------------------------------------
// Modal de hallazgos
// ---------------------------------------------------------------------

async function openAlerts(id) {
  const modal = document.getElementById("alert-modal");
  const body = document.getElementById("modal-body");
  document.getElementById("modal-title").textContent = `Contrato ${id}`;
  body.innerHTML = `<p class="modal__ctx">Cargando…</p>`;
  modal.classList.add("is-open");
  try {
    const d = await apiGet(`/api/contratos/${encodeURIComponent(id)}/alertas`);
    const c = d.contrato || {};
    const prov = d.proveedor
      ? `<p class="modal__ctx">Este proveedor tiene ${fmtNum(d.proveedor.contratos)} contratos en la base con ${fmtNum(d.proveedor.entidades)} entidad(es), por ${fmtCOP(d.proveedor.valor_total)}.</p>`
      : "";
    const rues = d.rues
      ? `<div class="rues-card"><div class="rues-card__header">RUES</div>Matrícula: ${escapeHtml(d.rues.fecha_matricula)} · ${escapeHtml(d.rues.municipio_matricula || "")} · ${escapeHtml(d.rues.estado_matricula || "")}</div>`
      : "";
    const link = c.urlproceso ? `<a class="link-out" href="${escapeHtml(c.urlproceso)}" target="_blank" rel="noopener">Ver proceso en SECOP II →</a>` : "";
    body.innerHTML = `
      <p>${riskBadge(d.risk_level, d.risk_score)} &nbsp; ${link}</p>
      <dl class="modal__contract-info">
        <div><dt>Entidad</dt><dd>${escapeHtml(c.nombre_entidad)}</dd></div>
        <div><dt>Proveedor</dt><dd>${escapeHtml(c.proveedor_adjudicado)}<br><small>${escapeHtml(c.documento_proveedor || "")}</small></dd></div>
        <div><dt>Valor</dt><dd>${fmtCOP(c.valor_del_contrato)}</dd></div>
        <div><dt>Pagado</dt><dd>${c.valor_pagado != null ? fmtCOP(c.valor_pagado) : "—"}</dd></div>
        <div><dt>Firma / Inicio / Fin</dt><dd>${fmtDate(c.fecha_de_firma)} · ${fmtDate(c.fecha_inicio)} · ${fmtDate(c.fecha_fin)}</dd></div>
        <div><dt>Modalidad</dt><dd>${escapeHtml(c.modalidad_de_contratacion)}</dd></div>
        <div style="grid-column:1/-1"><dt>Objeto</dt><dd>${escapeHtml(c.objeto_del_contrato || "—")}</dd></div>
      </dl>
      ${prov}${rues}
      ${
        d.alertas.length
          ? d.alertas
              .map(
                (a) => `
        <div class="alert-card alert-card--${escapeHtml(a.severity)}">
          <div class="alert-card__header">
            <span class="alert-card__rule">${escapeHtml(a.rule_name || a.rule_id)} · ${escapeHtml(a.severity)}</span>
            <span class="alert-card__score">+${a.score} pts</span>
          </div>
          <p class="alert-card__desc">${escapeHtml(a.description)}</p>
        </div>`
              )
              .join("")
          : `<p class="modal__ctx">Este contrato no tiene alertas.</p>`
      }
      <p class="modal__ctx">Las alertas son patrones estadísticos que ameritan verificación humana; no constituyen una acusación.</p>`;
  } catch (err) {
    body.innerHTML = `<p class="modal__ctx">No se pudo cargar: ${escapeHtml(err.message)}</p>`;
  }
}

function closeModal() {
  document.getElementById("alert-modal").classList.remove("is-open");
}

// ---------------------------------------------------------------------
// Trabajos en segundo plano (sincronización / importación)
// ---------------------------------------------------------------------

function describeJob(job) {
  if (!job || job.status !== "running") return null;
  if (job.step === "descargando") return `Descargando contratos de SECOP II… ${fmtNum(job.descargados || 0)} recibidos`;
  if (job.step === "analizando") {
    const p = job.scan_progress || {};
    const rule = state.rules[p.step]?.nombre || p.step || "";
    return p.total ? `Analizando con ${p.total} reglas (${p.done}/${p.total}) ${rule}…` : "Analizando contratos…";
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
      if (job.status === "error") alert(`El proceso terminó con error: ${job.error}`);
      await Promise.all([loadFilterOptions(), refreshAll()]);
    }
    break;
  }
}

async function startSync() {
  try {
    const res = await fetch(`${API_BASE}/api/ingest/run?lookback_days=30`, { method: "POST" });
    const body = await res.json();
    if (body.status === "busy") alert("Ya hay una actualización en curso.");
    watchJob();
  } catch (err) {
    alert("Error al iniciar actualización: " + err.message);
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
    alert("No se pudo importar el archivo: " + err.message);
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

function refreshAll() {
  updateExportLinks();
  return Promise.allSettled([
    loadSummary(),
    loadCasos(),
    loadQueue(),
    loadRankings(),
    loadTimeline(),
    loadModalidades(),
    loadTop("entidades", "chart-entidades", COLORS.gold),
    loadTop("proveedores", "chart-proveedores", COLORS.rust),
    loadTable(),
  ]).then((results) => results.filter((r) => r.status === "rejected").forEach((r) => console.error(r.reason)));
}

function applyFilters(e) {
  if (e && typeof e.preventDefault === "function") e.preventDefault();
  readFilters();
  state.page = 1;
  refreshAll();
}

function wireEvents() {
  document.getElementById("filters-form").addEventListener("submit", applyFilters);
  document.getElementById("f-submit").addEventListener("click", applyFilters);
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

  document.getElementById("f-clear").addEventListener("click", (e) => {
    e.preventDefault();
    document.getElementById("filters-form").reset();
    document.getElementById("f-municipio").innerHTML = '<option value="">Todos</option>';
    applyFilters();
  });

  document.getElementById("p-prev").addEventListener("click", () => {
    if (state.page > 1) {
      state.page -= 1;
      loadTable();
    }
  });
  document.getElementById("p-next").addEventListener("click", () => {
    state.page += 1;
    loadTable();
  });

  document.querySelectorAll(".toggle-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".toggle-btn").forEach((b) => b.classList.remove("is-active"));
      btn.classList.add("is-active");
      state.timelineGroup = btn.dataset.group;
      loadTimeline();
    });
  });

  loadPeticionario();
  document.getElementById("casos-solidez").addEventListener("change", loadCasos);
  document.getElementById("casos-zip").addEventListener("click", (e) => downloadZip(e.currentTarget));

  // Delegación: casos, documentos y detalle de alertas
  document.addEventListener("click", (e) => {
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
    if (el && !e.target.closest("a")) {
      openAlerts(el.dataset.alerts);
      return;
    }
    const rank = e.target.closest("[data-search]");
    if (rank) {
      document.getElementById("f-search").value = rank.dataset.search;
      document.getElementById("f-orden").value = "prioridad";
      applyFilters();
      document.querySelector(".dossier").scrollIntoView({ behavior: "smooth" });
    }
  });

  document.getElementById("modal-close").addEventListener("click", closeModal);
  document.getElementById("alert-modal").addEventListener("click", (e) => {
    if (e.target.id === "alert-modal") closeModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeModal();
  });
}

// ---------------------------------------------------------------------
// Arranque
// ---------------------------------------------------------------------

async function init() {
  wireEvents();
  await checkHealth();
  await Promise.allSettled([loadRules(), loadFilterOptions()]);
  readFilters();
  await refreshAll();
  watchJob(); // si hay una sincronización automática en curso, mostrar progreso
}

init();
