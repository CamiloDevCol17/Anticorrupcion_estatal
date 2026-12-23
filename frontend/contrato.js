// =====================================================================
// VIGÍA — ventana de detalle: contrato, ruta para actuar, comparación de
// precio y ficha de entidad / contratista / municipio.
// Solo define funciones: usa las utilidades de apps.js cuando se llaman.
// =====================================================================

// ---------------------------------------------------------------------
// Textos legibles: SECOP II escribe casi todo en mayúsculas sostenidas
// ---------------------------------------------------------------------

const SIGLAS = new Set(
  "SAS SA ESE EPS IPS UT PAE ICBF SENA INVIAS IDU EPM ESP ESAP DIAN CAR CREG PTAP PTAR SISBEN UNAD UPTC UPME ANI ANM ADRES INS INPEC USPEC TIC BIC EICE EU LTDA NIT COVID II III IV VI VII VIII IX XI".split(" ")
);
const MENORES = new Set("de del la las los el y e o u para por en con al a sin".split(" "));
const _LETRAS = "A-Za-zÁÉÍÓÚÜÑáéíóúüñ";

function _enMayusculas(s) {
  const letras = String(s).replace(new RegExp(`[^${_LETRAS}]`, "g"), "");
  if (letras.length < 4) return false;
  return letras.replace(/[^A-ZÁÉÍÓÚÜÑ]/g, "").length / letras.length > 0.7;
}

function _sigla(p) {
  const limpia = p.replace(/\./g, "").toUpperCase();
  if (SIGLAS.has(limpia)) return true;
  return limpia.length > 1 && limpia.length <= 4 && !/[AEIOUÁÉÍÓÚ]/.test(limpia) && limpia !== "Y"; // «GSP», «JJ»
}

const _capital = (p) => p.charAt(0).toUpperCase() + p.slice(1).toLowerCase();

// Nombres de personas, empresas y entidades: «ALCALDIA MUNICIPAL DE X» → «Alcaldia Municipal de X»
function nombreLegible(s) {
  if (!s) return "Sin dato";
  const t = String(s).trim().replace(/\s+/g, " ").replace(/[\s/,;:-]+$/, "");
  if (!_enMayusculas(t) && t !== t.toLowerCase()) return t;
  let primera = true;
  return t.replace(new RegExp(`[${_LETRAS}.]+`, "g"), (p) => {
    const inicio = primera;
    primera = false;
    if (_sigla(p)) return p.toUpperCase();
    if (!inicio && MENORES.has(p.toLowerCase())) return p.toLowerCase();
    return _capital(p);
  });
}

// Objetos de contrato: solo la primera letra en mayúscula, respetando siglas y los nombres propios que ya conocemos
function fraseLegible(s, propios = []) {
  if (!s) return "Sin descripción";
  let t = String(s).trim().replace(/\s+/g, " ").replace(/^["'“”«]+|["'“”»]+$/g, "");
  if (!t.includes(",")) t = t.replace(/;\s*/g, ", "); // los datos abiertos cambian las comas por punto y coma
  if (!_enMayusculas(t)) return t.charAt(0).toUpperCase() + t.slice(1);
  t = t.replace(new RegExp(`[${_LETRAS}.]+`, "g"), (p) => (_sigla(p) && !MENORES.has(p.toLowerCase()) ? p.toUpperCase() : p.toLowerCase()));
  propios.filter((n) => n && n.length > 3).forEach((n) => {
    t = t.replace(new RegExp(`(^|[^${_LETRAS}])(${n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})(?![${_LETRAS}])`, "gi"), (_m, a) => a + nombreLegible(n.toUpperCase()));
  });
  return t.replace(new RegExp(`(^|\\.\\s+)([${_LETRAS}])`, "g"), (_m, a, b) => a + b.toUpperCase());
}

// «3 día(s)» → «3 días»; y los nombres en mayúsculas, legibles
function textoClaro(t, nombres = []) {
  let s = String(t || "").replace(/(\d[\d.]*)((?:\s+[a-záéíóúñ]+\((?:s|es)\))+)/gi, (_m, n, palabras) => n + palabras.replace(/\((s|es)\)/g, (_x, f) => (n === "1" ? "" : f)));
  s = s.replace(/\((s|es)\)/g, "$1");
  nombres.filter((n) => n && n.length > 5).forEach((n) => (s = s.split(n).join(nombreLegible(n))));
  return s;
}

const urlSegura = (u) => (/^https?:\/\//i.test(u || "") ? escapeHtml(u) : "");

function enlaceSecop(url, texto = "Ver en SECOP II ↗") {
  const u = urlSegura(url);
  return u ? `<a class="link" href="${u}" target="_blank" rel="noopener">${texto}</a>` : "";
}

function botonFicha(tipo, clave, nombre) {
  if (!clave) return escapeHtml(nombreLegible(nombre));
  return `<button type="button" class="link-btn" data-ficha="${tipo}" data-ficha-clave="${escapeHtml(clave)}" title="Ver todos sus contratos">${escapeHtml(nombreLegible(nombre))}</button>`;
}

function explicaModalidad(m) {
  const t = (m || "").toLowerCase();
  if (/directa/.test(t)) return "Sin concurso: la entidad escogió al contratista directamente. Es legal solo en los casos que permite la ley.";
  if (/régimen especial|regimen especial/.test(t)) return "La entidad usó sus propias reglas de contratación.";
  if (/mínima cuantía|minima cuantia/.test(t)) return "Proceso corto para compras pequeñas: gana el precio más bajo.";
  if (/menor cuant|abreviada|subasta/.test(t)) return "Concurso con menos pasos que una licitación.";
  if (/licitaci/.test(t)) return "Concurso abierto: puede participar cualquiera que cumpla los requisitos.";
  if (/méritos|meritos/.test(t)) return "Concurso para consultorías: se escoge por experiencia.";
  return "";
}

// ---------------------------------------------------------------------
// La ventana: recuerda por dónde venías para poder volver
// ---------------------------------------------------------------------

function entrarVentana(clave, titulo, abrir) {
  const capa = document.getElementById("alert-modal");
  const abierta = capa.classList.contains("is-open");
  if (!abierta) {
    state.pila = [];
    state.foco = document.activeElement;
  } else if (state.ventana && state.ventana.clave !== clave && !state.volviendo) {
    state.pila.push(state.ventana);
  }
  state.volviendo = false;
  state.ventana = { clave, abrir, pestana: null };
  Cuenta.cambioSeccion();
  state.turno = (state.turno || 0) + 1;
  document.getElementById("modal-title").textContent = titulo;
  document.getElementById("modal-back").hidden = !state.pila.length;
  const cuerpo = document.getElementById("modal-body");
  cuerpo.innerHTML = `<p class="nota"><span class="spinner"></span> Cargando…</p>`;
  capa.classList.add("is-open");
  document.body.classList.add("sin-scroll");
  cuerpo.scrollTop = 0;
  if (!abierta) capa.querySelector(".modal").focus({ preventScroll: true });
  return state.turno;
}

function volverVentana() {
  const antes = (state.pila || []).pop();
  if (!antes) return closeModal();
  state.volviendo = true;
  antes.abrir(antes.pestana);
}

function errorVentana(turno, err) {
  if (turno === state.turno) document.getElementById("modal-body").innerHTML = `<p class="nota">No se pudo cargar: ${escapeHtml(err.message)}</p>`;
}

// ---------------------------------------------------------------------
// Contrato
// ---------------------------------------------------------------------

const ORDEN_SOLIDEZ = { fuerte: 0, media: 1, debil: 2 };

// Señales que salen de un modelo (aprendizaje.py): se dice, y se puede ver cuánto acierta
const deModelo = (a) => a.rule_id === "R31_CAUSAL_NO_CORRESPONDE" || (a.rule_id === "R27_HONORARIOS_ATIPICOS" && /objeto muy parecido/.test(a.description));

function senalHtml(a, nombres) {
  return `<article class="motivo motivo--${escapeHtml(a.solidez || "debil")}">
      <h4>${escapeHtml(a.titulo || a.rule_name)}</h4>
      <p class="motivo__dato">${escapeHtml(textoClaro(a.description, nombres))}</p>
      ${a.explicacion ? `<p class="motivo__exp">${escapeHtml(a.explicacion)}</p>` : ""}
      ${deModelo(a) ? `<p class="nota">La encontró un programa que aprendió de los contratos del país: confírmala en los documentos. <button type="button" class="link-btn" data-ir="estadisticas" data-hasta="modelos">Cuánto acierta</button></p>` : ""}
      ${a.norma ? `<details><summary>Qué dice la ley</summary><p>${escapeHtml(a.norma)}</p></details>` : ""}
    </article>`;
}

function cambiosHtml(cambios) {
  if (!cambios || !cambios.length) return "";
  return `<h3>Qué cambió desde que Vigía lo sigue</h3>
    <ul class="cambios">${cambios
      .map((x) => {
        const v = (y) => (/valor/i.test(x.campo) && !isNaN(Number(y)) ? fmtCOP(Number(y)) : /fecha/i.test(x.campo) ? fechaCorta(y) : y || "vacío");
        return `<li><strong>${escapeHtml(x.nombre)}</strong>: ${escapeHtml(v(x.antes))} → ${escapeHtml(v(x.ahora))} <span class="nota">(${fechaCorta(x.detectado)})</span></li>`;
      })
      .join("")}</ul>`;
}

// Lo que más dice de un contrato va primero; el resto queda a un toque.
const TIPOS_CLAVE = ["estudios_previos", "analisis_sector", "justificacion_directa", "idoneidad", "pliego", "evaluacion", "adjudicacion", "contrato", "modificacion", "informe_supervision", "acta_liquidacion"];

async function cargarDocumentos(panel, id) {
  const caja = panel.querySelector(".archivos");
  caja.innerHTML = `<p class="nota"><span class="spinner"></span> Buscando los archivos en SECOP II…</p>`;
  let r;
  try {
    r = await apiGet(`/api/contratos/${encodeURIComponent(id)}/documentos`);
  } catch (err) {
    delete panel.dataset.listo; // al volver a la pestaña se intenta de nuevo
    caja.innerHTML = `<p class="nota">No se pudo traer la lista de archivos: ${escapeHtml(err.message)}.</p>`;
    return;
  }
  if (!r.total) {
    caja.innerHTML = `<p>Los datos abiertos no muestran archivos de este contrato. Pueden tardar unos días en aparecer: mira en SECOP II antes de sacar conclusiones.</p>`;
    return;
  }
  const fila = (d) => `<li><a class="link" href="${urlSegura(d.url)}" target="_blank" rel="noopener">${escapeHtml(d.nombre)}</a>${d.fecha ? ` <span class="nota">${fmtDate(d.fecha)}</span>` : ""}</li>`;
  const grupo = (t) => r.documentos.filter((d) => d.tipo === t);
  const clave = TIPOS_CLAVE.filter((t) => grupo(t).length);
  const resto = r.documentos.filter((d) => !TIPOS_CLAVE.includes(d.tipo));
  caja.innerHTML = `
    <p>La entidad publicó <strong>${fmtNum(r.total)} ${r.total === 1 ? "archivo" : "archivos"}</strong>. Toca uno para abrirlo en SECOP II.</p>
    ${clave.map((t) => `<h4>${escapeHtml(r.tipos[t])}</h4><ul class="archivos__lista">${grupo(t).map(fila).join("")}</ul>`).join("")}
    ${resto.length ? `<details class="plegable"${clave.length ? "" : " open"}><summary>${clave.length ? "Los demás archivos" : "Archivos"} (${fmtNum(resto.length)})</summary><ul class="archivos__lista">${resto.map(fila).join("")}</ul></details>` : ""}
    <p class="nota">Se ordenan por el nombre que les puso la entidad. Si no ves un documento, puede estar con otro nombre o dentro de un ZIP.</p>`;
}

// En la versión de internet los documentos se abren en SECOP II y los lee la IA con la clave de cada persona (gemini.js).
function documentosPublico(c) {
  return `<div data-solo-publico>
      <div class="llamado">
        <p><strong>No tienes que leerlos tú.</strong> La IA te dice cuáles importan y los lee completos, también los escaneados.</p>
        <button type="button" class="btn btn--primary" data-abrir-tab="ia">Que los lea la IA</button>
      </div>
      <h3>Qué mirar en ellos</h3>
      <ul>
        <li>Si el objeto dice con claridad qué se compra, cuánto y para cuándo.</li>
        <li>De dónde salió el precio: los estudios previos deben explicarlo.</li>
        <li>Si pidieron requisitos que solo una empresa podía cumplir.</li>
        <li>Si los informes y las fotos muestran que el trabajo sí se hizo.</li>
      </ul>
    </div>`;
}

const tituloContrato = (c) => `${nombreLegible(c.nombre_entidad)} con ${nombreLegible(c.proveedor_adjudicado)}, ${fmtCOPShort(c.valor_del_contrato)}`;

function contratoHtml(d, id) {
  const c = d.contrato || {};
  const lugar = [c.municipio, c.departamento].filter(Boolean).join(", ");
  const alertas = [...d.alertas].sort((a, b) => (ORDEN_SOLIDEZ[a.solidez] ?? 3) - (ORDEN_SOLIDEZ[b.solidez] ?? 3) || b.score - a.score);
  const importantes = alertas.filter((a) => a.solidez !== "debil");
  const debiles = alertas.filter((a) => a.solidez === "debil");
  const principales = importantes.length ? importantes : debiles;
  const resto = importantes.length ? debiles : [];
  const nombres = [c.proveedor_adjudicado, c.nombre_entidad];
  const prov = d.proveedor && d.proveedor.contratos > 1
    ? `${fmtNum(d.proveedor.contratos)} contratos en Vigía por ${fmtCOPShort(d.proveedor.valor_total)}`
    : "Es su único contrato en Vigía";
  const dato = (t, v, extra = "") => `<div><dt>${t}</dt><dd>${v}${extra ? `<small>${extra}</small>` : ""}</dd></div>`;
  return `
    <div class="contrato-top">
      <div class="contrato-top__fila">${riskBadge(d.risk_level, d.risk_score)} <span class="nota">${escapeHtml(id)}</span> ${enlaceSecop(c.urlproceso)} ${Publico.botonCompartir(`contrato=${encodeURIComponent(id)}`, `Mira este contrato de ${nombreLegible(c.nombre_entidad)} por ${fmtCOPShort(c.valor_del_contrato)}`)} ${Cuenta.botonAsignar("contrato", id, tituloContrato(c))}</div>
      <h3 class="contrato-top__objeto">${escapeHtml(fraseLegible(c.objeto_del_contrato, [c.municipio, c.departamento]))}</h3>
      <dl class="partes">
        ${dato("Quién paga", botonFicha("entidad", c.nombre_entidad, c.nombre_entidad), escapeHtml(lugar))}
        ${dato("Quién recibe", botonFicha("proveedor", c.proveedor_key, c.proveedor_adjudicado), prov)}
        ${dato("Cuánto", `<strong class="monto">${fmtCOPShort(c.valor_del_contrato)}</strong>`, d.alertas.some((a) => a.rule_id === VALOR_DUDOSO) ? "Por confirmar: parece mal escrito en SECOP" : fmtCOP(c.valor_del_contrato))}
      </dl>
    </div>
    <div data-tabs-root>
      <div class="tabs" role="tablist">
        <button type="button" role="tab" class="tabs__tab is-active" data-tab="pasa">Qué pasa</button>
        <button type="button" role="tab" class="tabs__tab" data-solo-publico data-tab="ia">Análisis con IA</button>
        <button type="button" role="tab" class="tabs__tab tabs__tab--accion" data-tab="actuar">Qué puedo hacer</button>
        <button type="button" role="tab" class="tabs__tab" data-tab="historia">Línea de tiempo</button>
        <button type="button" role="tab" class="tabs__tab" data-tab="precio">Comparar precio</button>
        <button type="button" role="tab" class="tabs__tab" data-tab="documentos">Documentos</button>
      </div>
      <div data-pane="pasa">
        ${
          principales.length
            ? `<h3>Por qué llama la atención</h3><div class="motivos">${principales.map((a) => senalHtml(a, nombres)).join("")}</div>
               ${resto.length ? `<details class="plegable"><summary>Otras señales menores (${resto.length})</summary><div class="motivos">${resto.map((a) => senalHtml(a, nombres)).join("")}</div></details>` : ""}
               <p class="nota">Son indicios para revisar, no acusaciones. Un error al registrar los datos también puede causarlos.</p>`
            : `<p>Vigía no encontró señales de alerta en este contrato. Aun así puedes pedirle explicaciones a la entidad.</p>`
        }
        <p data-solo-publico><button type="button" class="btn" data-abrir-tab="ia">Que la IA lo revise a fondo</button></p>
        ${cambiosHtml(d.cambios)}
        <div class="llamado">
          <p><strong>¿Quieres hacer algo con este contrato?</strong> Vigía te dice a quién pedirle explicaciones, dónde denunciar y cómo demandar.</p>
          <button type="button" class="btn btn--primary" data-abrir-tab="actuar">Qué puedo hacer</button>
        </div>
        <h3>Datos del contrato</h3>
        <dl class="datos">
          ${dato("Cómo se contrató", escapeHtml(c.modalidad_de_contratacion || "Sin dato"), escapeHtml(explicaModalidad(c.modalidad_de_contratacion)))}
          ${dato("Estado", escapeHtml(c.estado_contrato || "Sin dato"))}
          ${dato("Se firmó", fmtDate(c.fecha_de_firma))}
          ${dato("Empieza y termina", `${fmtDate(c.fecha_inicio)} a ${fmtDate(c.fecha_fin)}`)}
          ${dato("Pagado hasta ahora", c.valor_pagado != null ? fmtCOP(c.valor_pagado) : "Sin dato", c.valor_pagado ? "" : "Muchas entidades no registran los pagos en SECOP II.")}
          ${dato("Quién lo supervisa", escapeHtml(c.supervisor_nombre ? nombreLegible(c.supervisor_nombre) : "SECOP II no lo muestra"))}
          ${Publico.activo() && !c.documento_proveedor ? "" : dato("Documento del contratista", escapeHtml(c.documento_proveedor || "Sin dato"))}
          ${d.rues ? dato("Registro mercantil", `Matrícula del ${escapeHtml(d.rues.fecha_matricula)}`, escapeHtml([d.rues.municipio_matricula, d.rues.estado_matricula].filter(Boolean).join(" · "))) : ""}
        </dl>
      </div>
      <div data-pane="ia" data-cargar="ia" data-id="${escapeHtml(id)}" hidden></div>
      <div data-pane="actuar" data-cargar="ruta" data-id="${escapeHtml(id)}" hidden><p class="nota">Preparando tu ruta…</p></div>
      <div data-pane="historia" data-cargar="historia" data-id="${escapeHtml(id)}" hidden>
        <section class="expediente" data-expediente="${escapeHtml(id)}"><p class="nota"><span class="spinner"></span> Consultando la historia del contrato en SECOP II…</p></section>
      </div>
      <div data-pane="precio" data-cargar="precio" data-id="${escapeHtml(id)}" hidden><p class="nota"><span class="spinner"></span> Buscando contratos parecidos…</p></div>
      <div data-pane="documentos" data-cargar="documentos" data-id="${escapeHtml(id)}" hidden>
        <h3>Documentos del contrato</h3>
        <div class="archivos" aria-live="polite"></div>
        <p>${enlaceSecop(c.urlproceso, "Ver el proceso completo en SECOP II ↗")}</p>
        ${documentosPublico(c)}
        <div data-solo-local>
        <h3>Vigía lee los documentos por ti</h3>
        <p>Descarga los que te interesen de la lista de arriba y súbelos aquí. Vigía los lee, también los escaneados, y te muestra lo que no cuadra con la cita y la página.</p>
        <button type="button" class="btn btn--primary" data-revisar="${escapeHtml(id)}">Revisar los documentos</button>
        <p class="nota">Lo que encuentre se agrega a las cartas y a la denuncia de este contrato.</p>
        </div>
      </div>
    </div>`;
}

async function openAlerts(id, pestana) {
  const turno = entrarVentana(`contrato:${id}`, "Contrato", (p) => openAlerts(id, p));
  try {
    const d = await apiGet(`/api/contratos/${encodeURIComponent(id)}/alertas`);
    if (turno !== state.turno) return;
    const cuerpo = document.getElementById("modal-body");
    cuerpo.innerHTML = contratoHtml(d, id);
    if (pestana && pestana !== "pasa") irAPestana(pestana);
  } catch (err) {
    errorVentana(turno, err);
  }
}

function irAPestana(nombre) {
  const tab = document.querySelector(`#modal-body [data-tab="${nombre}"]`);
  if (tab) abrirPestana(tab);
}

function abrirPestana(tab) {
  const raiz = tab.closest("[data-tabs-root]");
  if (!raiz) return;
  raiz.querySelectorAll(":scope > .tabs [data-tab]").forEach((b) => {
    b.classList.toggle("is-active", b === tab);
    b.setAttribute("aria-selected", b === tab ? "true" : "false");
  });
  tab.scrollIntoView({ block: "nearest", inline: "center" });
  raiz.querySelectorAll(":scope > [data-pane]").forEach((p) => {
    p.hidden = p.dataset.pane !== tab.dataset.tab;
    if (p.hidden || !p.dataset.cargar || p.dataset.listo) return;
    p.dataset.listo = "1";
    ({ ruta: cargarRuta, precio: cargarComparacion, documentos: cargarDocumentos, ia: IA.abrirPanel, historia: (_p, id) => cargarExpediente(id) })[p.dataset.cargar](p, p.dataset.id);
  });
  if (state.ventana && raiz.parentElement && raiz.parentElement.id === "modal-body") state.ventana.pestana = tab.dataset.tab;
}

// ---------------------------------------------------------------------
// Ruta para actuar: a quién pedir explicaciones, dónde denunciar, cómo demandar
// ---------------------------------------------------------------------

const ESTADO_PASO = { hecho: "Hecho", ahora: "Sigue este", despues: "" };

function botonDocumento(id, a) {
  return `<button type="button" class="btn btn--small${a.principal ? " btn--primary" : ""}" data-doc-contrato="${escapeHtml(a.documento)}" data-contrato="${escapeHtml(id)}">${escapeHtml(a.texto)}</button>`;
}

function radicarForm(r, estado, titulo, ante) {
  const s = r.seguimiento || {};
  const hoy = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  const mismo = s.estado === estado;
  return `<form class="radicar" data-radicar="${escapeHtml(r.id_contrato)}" data-estado="${estado}">
      <p><strong>${titulo}</strong> Anótalo y Vigía lleva la cuenta del plazo.</p>
      ${
        ante.length > 1
          ? `<label class="campo"><span>¿Ante quién?</span><select name="radicado_ante">${ante.map((a) => `<option value="${a.clave}"${s.radicado_ante === a.clave ? " selected" : ""}>${escapeHtml(a.nombre.split(" (")[0])}</option>`).join("")}</select></label>`
          : `<input type="hidden" name="radicado_ante" value="${ante[0].clave}" />`
      }
      <label class="campo"><span>¿Qué día la enviaste?</span><input type="date" name="fecha_radicado" max="${hoy}" value="${escapeHtml(mismo && s.fecha_radicado ? s.fecha_radicado : hoy)}" required /></label>
      <label class="campo"><span>Número de radicado (si te lo dieron)</span><input name="radicado_numero" maxlength="80" value="${escapeHtml(mismo ? s.radicado_numero || "" : "")}" /></label>
      <button class="btn" type="submit">Guardar</button>
      <span class="nota" data-radicar-msg></span>
    </form>`;
}

function pasoExtra(r, p) {
  const id = r.id_contrato;
  if (p.n === 1) {
    return `
      ${
        r.preguntas.length
          ? `<details class="plegable"><summary>Qué pregunta la carta (${r.preguntas.length} preguntas)</summary><ol>${r.preguntas.map((q) => `<li>${escapeHtml(q)}</li>`).join("")}</ol>
             ${r.documentos.length ? `<p><strong>Y pide estos documentos:</strong></p><ul>${r.documentos.map((q) => `<li>${escapeHtml(q)}</li>`).join("")}</ul>` : ""}</details>`
          : ""
      }
      <details class="plegable"><summary>Poner mis datos en la carta</summary><div data-pet-campos></div></details>
      ${radicarForm(r, "peticion_radicada", "¿Ya la enviaste?", [{ clave: "entidad", nombre: r.entidad }])}`;
  }
  if (p.n === 2 && p.estado === "ahora") {
    return `<p><button type="button" class="btn btn--small" data-paso-estado="respuesta_recibida" data-contrato="${escapeHtml(id)}">Ya me respondieron</button></p>`;
  }
  if (p.n === 3) {
    const aut = p.autoridades || [];
    const cartas = aut
      .map(
        (a) => `<li class="autoridad"><strong>${escapeHtml(a.nombre)}</strong>
          <p>${escapeHtml(a.que_hace)} ${escapeHtml(a.para_que)}</p>
          ${a.documento ? `<button type="button" class="btn btn--small" data-doc-contrato="${escapeHtml(a.documento)}" data-contrato="${escapeHtml(id)}">Carta con mi nombre (Word)</button>` : ""}</li>`
      )
      .join("");
    return `
      ${p.anonima ? `<div data-denuncia="${escapeHtml(id)}"></div><h4>Si prefieres firmarla</h4>` : ""}
      <ul class="autoridades">${cartas}</ul>
      ${p.anonima ? radicarForm(r, "escalado", "¿Ya denunciaste?", aut) : `<button type="button" class="btn btn--small" data-solo-local data-revisar="${escapeHtml(id)}">Buscar problemas en los documentos</button>`}`;
  }
  if (p.n === 4) {
    return `<div class="demandas">${(p.demandas || [])
      .map(
        (d) => `<article class="demanda">
          <p class="demanda__si">${escapeHtml(d.si)}</p>
          <h4>${escapeHtml(d.accion)}</h4>
          <dl>
            <dt>Quién puede</dt><dd>${escapeHtml(d.quien_puede)}</dd>
            <dt>Ante quién</dt><dd>${escapeHtml(d.donde)}</dd>
            <dt>Tiempo</dt><dd>${escapeHtml(d.tiempo)}</dd>
          </dl>
          <p class="demanda__ojo">${escapeHtml(d.ojo)}</p>
          <div class="acciones">${d.acciones.map((a) => botonDocumento(id, a)).join("")}</div>
          <details><summary>Qué dice la ley</summary><p>${escapeHtml(d.norma)}</p></details>
        </article>`
      )
      .join("")}</div>`;
  }
  return "";
}

function rutaHtml(r) {
  const s = r.seguimiento;
  const pasos = r.pasos
    .map(
      (p) => `<li class="paso paso--${p.estado}" id="paso-${p.n}">
        <details${p.estado === "ahora" ? " open" : ""}>
          <summary>
            <span class="paso__n" aria-hidden="true">${p.estado === "hecho" ? "✓" : p.n}</span>
            <span class="paso__t"><strong>${escapeHtml(p.titulo)}</strong><small>${escapeHtml(p.n === 3 || p.n === 4 ? p.quien : nombreLegible(p.quien))}</small></span>
            ${ESTADO_PASO[p.estado] ? `<span class="paso__e">${ESTADO_PASO[p.estado]}</span>` : ""}
          </summary>
          <div class="paso__c">
            <p>${escapeHtml(p.texto)}</p>
            ${p.como.length ? `<ol class="paso__como">${p.como.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ol>` : ""}
            ${
              p.acciones.length || p.enlaces.length
                ? `<div class="acciones">${p.acciones.map((a) => botonDocumento(r.id_contrato, a)).join("")}${p.enlaces
                    .map((e) => `<a class="link" href="${urlSegura(e.url)}" target="_blank" rel="noopener">${escapeHtml(e.texto)} ↗</a>`)
                    .join("")}</div>`
                : ""
            }
            ${pasoExtra(r, p)}
          </div>
        </details>
      </li>`
    )
    .join("");
  const enCurso = s && !["nuevo", "en_revision"].includes(s.estado);
  return `
    <div class="atajos" role="group" aria-label="¿Qué quieres hacer?">
      <span>¿Qué quieres hacer?</span>
      <button type="button" class="btn" data-ir-paso="1">Pedir explicaciones</button>
      <button type="button" class="btn" data-ir-paso="3">Denunciar</button>
      <button type="button" class="btn" data-ir-paso="4">Demandar</button>
    </div>
    ${
      enCurso
        ? `<p class="en-curso${r.vencido ? " en-curso--vencido" : ""}">${estadoBadge(s)} ${s.radicado_numero ? `<span>Radicado ${escapeHtml(s.radicado_numero)}</span>` : ""}
             <button type="button" class="link-btn" data-caso="${escapeHtml(r.case_id)}">Ver o corregir el seguimiento</button></p>`
        : ""
    }
    <h3>Quién responde por este contrato</h3>
    <ul class="responsables">${r.responsables
      .map((x) => `<li><small>${escapeHtml(x.rol)}</small><strong>${escapeHtml(x.nombre ? nombreLegible(x.nombre) : "Sin publicar")}</strong><span>${escapeHtml(x.explica)}</span></li>`)
      .join("")}</ul>
    <h3>Tu ruta, paso a paso</h3>
    <ol class="pasos-ruta">${pasos}</ol>
    <h3>Quién te ayuda gratis</h3>
    <ul class="responsables responsables--ayuda">${r.ayuda.map((x) => `<li><strong>${escapeHtml(x.nombre)}</strong><span>${escapeHtml(x.texto)}</span></li>`).join("")}</ul>
    <p class="nota">${escapeHtml(r.aviso)}</p>`;
}

async function cargarRuta(panel, id) {
  try {
    const r = await apiGet(`/api/contratos/${encodeURIComponent(id)}/ruta`);
    if (!panel.isConnected) return;
    panel.innerHTML = rutaHtml(r);
  } catch (err) {
    panel.innerHTML = `<p class="nota">No se pudo preparar la ruta: ${escapeHtml(err.message)}</p>`;
  }
}

function recargarRuta(id) {
  const panel = document.querySelector(`#modal-body [data-cargar="ruta"][data-id="${CSS.escape(id)}"]`);
  if (panel) cargarRuta(panel, id);
}

function irAPaso(n) {
  const li = document.getElementById(`paso-${n}`);
  if (!li) return;
  li.querySelector("details").open = true;
  li.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function guardarRadicado(form) {
  const msg = form.querySelector("[data-radicar-msg]");
  const datos = { estado: form.dataset.estado };
  new FormData(form).forEach((v, k) => (datos[k] = String(v).trim()));
  const btn = form.querySelector("button");
  btn.disabled = true;
  try {
    const s = await apiSend("PUT", `/api/contratos/${encodeURIComponent(form.dataset.radicar)}/seguimiento`, datos);
    avisar(s.fecha_vence ? `Guardado. Deben responder a más tardar el ${fmtDate(s.fecha_vence)}.` : "Guardado.");
    recargarRuta(form.dataset.radicar);
    loadCasos();
  } catch (err) {
    msg.textContent = "No se pudo guardar: " + err.message;
    btn.disabled = false;
  }
}

async function cambiarPaso(btn) {
  btn.disabled = true;
  try {
    await apiSend("PUT", `/api/contratos/${encodeURIComponent(btn.dataset.contrato)}/seguimiento`, { estado: btn.dataset.pasoEstado });
    recargarRuta(btn.dataset.contrato);
    loadCasos();
  } catch (err) {
    avisar("No se pudo guardar: " + err.message);
    btn.disabled = false;
  }
}

async function documentoContrato(btn) {
  const tipo = btn.dataset.docContrato;
  const antes = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Preparando…";
  try {
    const datos = peticionario();
    await downloadPost(`/api/contratos/${encodeURIComponent(btn.dataset.contrato)}/documento`, { tipo, peticionario: datos }, `${tipo}.docx`);
    avisar(datos.nombre ? "Carta descargada. Léela y fírmala antes de enviarla." : "Carta descargada. Los espacios en amarillo son para tus datos.");
  } catch (err) {
    avisar("No se pudo preparar el documento: " + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = antes;
  }
}

// ---------------------------------------------------------------------
// Comparar precio
// ---------------------------------------------------------------------

async function cargarComparacion(panel, id) {
  let c;
  try {
    c = await apiGet(`/api/contratos/${encodeURIComponent(id)}/comparar`);
  } catch (err) {
    panel.innerHTML = `<p class="nota">No se pudo comparar: ${escapeHtml(err.message)}</p>`;
    return;
  }
  if (!c.similares || !c.similares.length) {
    panel.innerHTML = `<h3>No hay con qué comparar</h3><p>${escapeHtml(c.mensaje || "Tu base no tiene contratos parecidos. Con más departamentos descargados puede aparecer alguno.")}</p>`;
    return;
  }
  const mensual = c.base_comparacion === "mensual";
  const medir = (x) => (mensual ? x.valor_mensual : x.valor);
  const filas = [
    { nombre: "Este contrato", valor: medir(c), destacado: true },
    { nombre: "Valor central de los parecidos", valor: c.mediana, tenue: true },
    ...c.similares.filter((x) => medir(x)).slice(0, 8).map((x) => ({
      nombre: `${nombreLegible(x.entidad)}${x.lugar ? ` (${x.lugar})` : ""}`, valor: medir(x), attr: `data-alerts="${escapeHtml(x.id_contrato)}"`, titulo: fraseLegible(x.objeto),
    })),
  ];
  panel.innerHTML = `
    <h3>${c.veces_mediana >= 1.5 ? `Cuesta ${String(c.veces_mediana).replace(".", ",")} veces lo normal` : c.veces_mediana && c.veces_mediana < 0.67 ? "Cuesta menos que los parecidos" : "Cuesta parecido a los demás"}</h3>
    <p>${escapeHtml(c.lectura || "")}</p>
    ${mensual ? `<p class="nota">Se compara el valor por mes, porque los contratos duran distinto.</p>` : ""}
    ${barras(filas, { formato: (v) => `${fmtCOPShort(v)}${mensual ? " al mes" : ""}` })}
    <details class="plegable"><summary>Ver qué se contrató en cada uno</summary>
      <div class="table-wrap"><table><thead><tr><th>Entidad y objeto</th><th>Contratista</th><th class="num">Valor</th><th class="num">Meses</th></tr></thead><tbody>
      ${c.similares
        .filter((x) => x.id_contrato)
        .map(
          (x) => `<tr class="is-clickable" data-alerts="${escapeHtml(x.id_contrato)}"><td><strong>${escapeHtml(nombreLegible(x.entidad))}</strong><br>${escapeHtml(truncate(fraseLegible(x.objeto), 140))}</td>
          <td>${escapeHtml(nombreLegible(x.proveedor))}</td><td class="num">${fmtCOP(x.valor)}</td><td class="num">${x.meses ?? "—"}</td></tr>`
        )
        .join("")}</tbody></table></div></details>
    <p class="nota">${escapeHtml(c.aviso || "")}</p>`;
}

// ---------------------------------------------------------------------
// Ficha de una entidad, un contratista, un municipio o un departamento
// ---------------------------------------------------------------------

const FICHA_TITULO = { entidad: "Entidad", proveedor: "Contratista", municipio: "Municipio", departamento: "Departamento" };

function redHtml(red) {
  if (!red || red.nodos.length < 3) return "";
  const W = 860, H = 440, cx = W / 2, cy = H / 2;
  const otros = red.nodos.filter((n) => !n.centro);
  const max = Math.max(...otros.map((n) => n.valor || 0), 1);
  const pos = {};
  red.nodos.forEach((n) => n.centro && (pos[n.id] = { x: cx, y: cy, r: 20 }));
  otros.forEach((n, i) => {
    const a = -Math.PI / 2 + (2 * Math.PI * i) / otros.length;
    pos[n.id] = { x: cx + 330 * Math.cos(a), y: cy + 160 * Math.sin(a), r: 8 + 12 * Math.sqrt((n.valor || 0) / max) };
  });
  const lineas = red.enlaces
    .filter((e) => pos[e.a] && pos[e.b])
    .map((e) => `<line x1="${pos[e.a].x}" y1="${pos[e.a].y}" x2="${pos[e.b].x}" y2="${pos[e.b].y}" class="red__linea${e.tipo === "representante" ? " red__linea--rep" : ""}"><title>${
      e.tipo === "representante" ? `Mismo representante legal${e.nombre ? `: ${escapeHtml(nombreLegible(e.nombre))}` : ""}` : `${fmtNum(e.n)} contrato(s)`}</title></line>`)
    .join("");
  const figura = (n, p) =>
    n.tipo === "entidad"
      ? `<rect x="${p.x - p.r}" y="${p.y - p.r}" width="${2 * p.r}" height="${2 * p.r}" rx="4" />`
      : n.tipo === "conectada"
        ? `<rect x="${p.x - p.r}" y="${p.y - p.r}" width="${2 * p.r}" height="${2 * p.r}" transform="rotate(45 ${p.x} ${p.y})" />`
        : `<circle cx="${p.x}" cy="${p.y}" r="${p.r}" />`;
  const nodos = red.nodos
    .map((n) => {
      const p = pos[n.id];
      const abajo = n.centro || p.y >= cy;
      const tipo = n.tipo === "entidad" ? "entidad" : "proveedor";
      const attr = n.centro ? "" : ` role="button" tabindex="0" data-ficha="${tipo}" data-ficha-clave="${escapeHtml(n.clave)}"`;
      return `<g class="red__nodo red__nodo--${n.tipo}"${attr}><title>${escapeHtml(nombreLegible(n.nombre))}${n.valor ? `: ${fmtNum(n.contratos)} contrato(s) por ${fmtCOPShort(n.valor)}` : ""}</title>
        ${figura(n, p)}<text x="${p.x}" y="${abajo ? p.y + p.r + 18 : p.y - p.r - 9}" text-anchor="middle">${escapeHtml(truncate(nombreLegible(n.nombre), n.centro ? 40 : 24))}</text></g>`;
    })
    .join("");
  const hay = (t) => red.nodos.some((n) => n.tipo === t);
  const rep = red.enlaces.some((e) => e.tipo === "representante");
  return `<h3>Con quién se relaciona</h3>
    <div class="red"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Mapa de relaciones">${lineas}${nodos}</svg></div>
    <ul class="leyenda">
      ${hay("entidad") ? `<li><i class="leyenda__m leyenda__m--entidad"></i>Entidad</li>` : ""}
      ${hay("proveedor") ? `<li><i class="leyenda__m leyenda__m--proveedor"></i>Contratista</li>` : ""}
      ${hay("conectada") ? `<li><i class="leyenda__m leyenda__m--conectada"></i>Empresa con el mismo representante</li>` : ""}
      ${rep ? `<li><i class="leyenda__l"></i>Comparten representante legal</li>` : ""}
      <li>Más grande es más plata. Toca uno para verlo.</li>
    </ul>`;
}

function fichaHtml(f) {
  const t = f.totales;
  const cifra = (n, txt, cls = "") => `<div class="${cls}"><dt>${txt}</dt><dd>${n}</dd></div>`;
  const datos = [f.info.nit && `NIT ${f.info.nit}`, f.info.documento && `Documento ${f.info.documento}`, [f.info.municipio, f.info.departamento].filter(Boolean).join(", ")].filter(Boolean);
  const lista = (filas, tipo, total) =>
    barras(
      filas.slice(0, 8).map((x) => ({
        nombre: nombreLegible(x.nombre), valor: x.valor, nota: `${fmtNum(x.contratos)} contrato${x.contratos === 1 ? "" : "s"}${x.altos ? `, ${fmtNum(x.altos)} con alerta alta` : ""}`,
        attr: `data-ficha="${tipo}" data-ficha-clave="${escapeHtml(x.clave)}"`,
      })),
      { formato: (v) => `${fmtCOPShort(v)}${total ? ` (${Math.round((100 * v) / total)} %)` : ""}` }
    );
  const siri = (f.antecedentes && f.antecedentes.siri) || [];
  const multas = (f.antecedentes && f.antecedentes.multas) || [];
  const rango = t.desde && t.hasta ? `Contratos firmados entre ${fechaCorta(t.desde)} y ${fechaCorta(t.hasta)}.` : "";
  return `
    <div class="contrato-top">
      <h3 class="contrato-top__objeto">${escapeHtml(nombreLegible(f.nombre))}</h3>
      <p class="nota">${escapeHtml(datos.join(" · "))}${datos.length ? ". " : ""}${rango}</p>
      <div class="acciones">
        <button type="button" class="btn${f.vigilado_id ? "" : " btn--primary"}" data-vigilar-tipo="${f.tipo}" data-vigilar-clave="${escapeHtml(f.clave)}" data-vigilar-nombre="${escapeHtml(f.nombre)}" data-vigilado="${f.vigilado_id || ""}">${f.vigilado_id ? "Dejar de vigilar" : "Vigilar"}</button>
        <a class="btn" href="${API_BASE}/api/ficha/${f.tipo}/informe.pdf?clave=${encodeURIComponent(f.clave)}" download>Descargar informe (PDF)</a>
        ${Publico.botonCompartir(`ficha=${f.tipo}&clave=${encodeURIComponent(f.clave)}`, `Mira en qué contrata ${nombreLegible(f.nombre)}`)}
        ${Cuenta.botonAsignar(f.tipo, f.clave, nombreLegible(f.nombre))}
        <button type="button" class="btn" data-ver-contratos="${f.tipo}" data-ver-clave="${escapeHtml(f.clave)}" data-ver-nombre="${escapeHtml(f.nombre)}">Ver sus contratos</button>
      </div>
    </div>
    ${f.llama_la_atencion.length ? `<div class="atencion"><h3>Lo que llama la atención</h3><ul>${f.llama_la_atencion.map((x) => `<li>${escapeHtml(textoClaro(x, [...f.entidades, ...f.proveedores, ...f.conectadas].map((n) => n.nombre)))}</li>`).join("")}</ul></div>` : ""}
    <dl class="cifras">
      ${cifra(fmtNum(t.contratos), "Contratos")}
      ${cifra(fmtCOPShort(t.valor), "Valor total")}
      ${f.tipo === "proveedor" ? cifra(fmtNum(t.entidades), "Entidades") : cifra(fmtNum(t.proveedores), "Contratistas")}
      ${cifra(`${Math.round(t.directa_valor || 0)} %`, "Del dinero, sin concurso")}
      ${cifra(fmtNum(t.altos), "Con alerta alta o crítica", t.altos ? "cifras__alerta" : "")}
    </dl>
    ${f.entidades.length ? `<h3>${f.tipo === "proveedor" ? "Quién lo contrata" : "Entidades"}</h3>${lista(f.entidades, "entidad", t.valor)}` : ""}
    ${f.proveedores.length ? `<h3>Quién recibe más</h3>${lista(f.proveedores, "proveedor", t.valor)}` : ""}
    ${f.revisar.length ? `<h3>Para revisar primero</h3><div class="lista">${f.revisar.slice(0, 6).map((r) => contratoTarjeta({ ...r, nombre_entidad: r.entidad, proveedor_adjudicado: r.proveedor, valor_del_contrato: r.valor, fecha_de_firma: r.fecha, objeto_del_contrato: r.objeto, risk_score: r.total_score }, { compacta: true })).join("")}</div>` : ""}
    ${
      siri.length || multas.length
        ? `<h3>Antecedentes publicados</h3><ul>${siri.map((r) => `<li>Procuraduría (SIRI ${escapeHtml(r.numero_siri)}): ${escapeHtml(r.sancion)} desde ${fechaCorta(r.desde)}${r.hasta ? ` hasta ${fechaCorta(r.hasta)}` : ""}</li>`).join("")}
           ${multas.map((r) => `<li>Multa o sanción de ${escapeHtml(nombreLegible(r.entidad))}, ${fechaCorta(r.fecha)}${r.valor ? `, ${fmtCOP(r.valor)}` : ""}</li>`).join("")}</ul>
           <p class="nota">Coinciden por número de documento. Confirma que sea la misma persona y que la sanción siga vigente.</p>`
        : ""
    }
    ${redHtml(f.red)}
    ${f.por_anio.length > 1 ? `<h3>Cuánto se contrató cada año</h3>${barras(f.por_anio.map((x) => ({ nombre: x.anio, valor: x.valor, nota: `${fmtNum(x.contratos)} contratos` })), { formato: fmtCOPShort })}` : ""}
    ${f.modalidades.length ? `<h3>Cómo se contrató</h3>${barras(f.modalidades.map((x) => ({ nombre: x.modalidad, valor: x.valor, nota: `${fmtNum(x.contratos)} contratos` })), { formato: fmtCOPShort })}` : ""}
    <p class="nota">${escapeHtml(f.aviso)}</p>`;
}

async function abrirFicha(tipo, clave) {
  const turno = entrarVentana(`ficha:${tipo}:${clave}`, FICHA_TITULO[tipo] || "Ficha", () => abrirFicha(tipo, clave));
  try {
    const f = await apiGet(`/api/ficha/${tipo}?clave=${encodeURIComponent(clave)}`);
    if (turno === state.turno) document.getElementById("modal-body").innerHTML = fichaHtml(f);
  } catch (err) {
    errorVentana(turno, err);
  }
}
