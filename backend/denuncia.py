"""
denuncia.py — Denuncia ciudadana ANÓNIMA de un contrato, lista para enviar.

Con lo que Vigía sabe de un contrato (alertas de los datos abiertos, revisión de
documentos y análisis con IA con citas comprobadas) arma:
  * a quién enviarla (Procuraduría, Contraloría, Fiscalía, Personería…) y por qué,
    con sus correos y sitios oficiales (destinatarios.json, editable);
  * el texto del correo (asunto y cuerpo) y un enlace mailto: que lo abre listo;
  * un PDF anónimo con los hechos, las citas textuales (archivo y página), las
    normas, lo que se solicita y las preguntas para la entidad.

El documento no lleva nombre, cédula ni datos de quien denuncia. Para que una
denuncia anónima se tramite, la ley exige datos concretos y verificables: por eso
se incluyen solo hechos que constan en documentos públicos, con su cita.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

import revision
from legal import AUTORIDAD_TEXTO, LEGAL, es_territorial
from revision import norm

ARCHIVO_DESTINATARIOS = Path(__file__).resolve().parent / "destinatarios.json"
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
_ORDEN_SEV = {"alta": 0, "media": 1, "baja": 2}
_DINERO = re.compile(r"valor|precio|pag[oa]|adici|sobrecost|costo|presupuest|cdp|recurso|cupo|tarifa", re.I)


def _cargar_destinatarios() -> dict[str, Any]:
    return json.loads(ARCHIVO_DESTINATARIOS.read_text(encoding="utf-8"))


def _money(v: Any) -> str:
    try:
        return f"${float(v or 0):,.0f}".replace(",", ".")
    except (TypeError, ValueError):
        return "valor no informado"


def _fecha(d: date | None = None) -> str:
    d = d or date.today()
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


def _url(contrato: dict[str, Any]) -> str | None:
    u = contrato.get("urlproceso")
    if isinstance(u, dict):
        u = u.get("url")
    return u or None


# ---------------------------------------------------------------------------
# Hechos del contrato
# ---------------------------------------------------------------------------

def contexto(contrato: dict[str, Any], alertas: list[dict[str, Any]] | None = None,
             rev: dict[str, Any] | None = None) -> dict[str, Any]:
    """Reúne en un solo lugar lo que se puede denunciar de un contrato."""
    hallazgos: list[dict[str, Any]] = []
    preguntas: list[str] = []
    documentos: list[str] = []
    ia = (rev or {}).get("ia") if rev and rev.get("ia_estado") == "listo" else None
    if rev:
        for h in revision.hallazgos_finales(rev):
            hallazgos.append({**h, "etapa": h.get("etapa")})
        if ia:
            preguntas += [p for p in ia.get("preguntas_peticion") or [] if p]
            documentos += [d for d in ia.get("documentos_faltantes") or [] if d]
        documentos += [f for f in rev.get("faltantes") or [] if isinstance(f, str)]
    for a in alertas or []:
        legal = LEGAL.get(a.get("rule_id"), {})
        if legal.get("solidez") == "debil" and hallazgos:
            continue  # los indicios débiles no diluyen una denuncia que ya tiene pruebas documentales
        hallazgos.append({
            "titulo": a.get("rule_name") or a.get("rule_id"), "severidad": "media" if legal.get("solidez") == "fuerte" else "baja",
            "detalle": " ".join(x for x in (legal.get("explicacion"), a.get("description")) if x),
            "norma": "; ".join(legal.get("normas", [])[:2]), "pregunta": (legal.get("preguntas") or [""])[0], "origen": "datos",
            "evidencia": [{"documento": "Datos abiertos de SECOP II (datos.gov.co)", "pagina": None, "fragmento": a.get("description"),
                           "verificada": None}],
        })
        documentos += legal.get("documentos", [])
    hallazgos.sort(key=lambda h: (_ORDEN_SEV.get(h.get("severidad"), 3), 0 if h.get("origen") == "ia" else 1))
    preguntas += [h["pregunta"] for h in hallazgos if h.get("pregunta")]
    return {
        "contrato": contrato,
        "hallazgos": hallazgos,
        "preguntas": list(dict.fromkeys(p.strip() for p in preguntas if p and p.strip()))[:15],
        "documentos": list(dict.fromkeys(d.strip() for d in documentos if d and d.strip()))[:15],
        "resumen": (ia or {}).get("resumen") or (rev or {}).get("resumen"),
        "nivel": (ia or {}).get("nivel_preocupacion") or (rev or {}).get("nivel"),
        "revision_id": (rev or {}).get("id"),
        "con_ia": bool(ia),
    }


# ---------------------------------------------------------------------------
# A quién enviarla
# ---------------------------------------------------------------------------

def destinatarios(ctx: dict[str, Any]) -> list[dict[str, Any]]:
    """Autoridades a las que conviene enviar la denuncia, en orden, con el motivo y sus canales."""
    cfg = _cargar_destinatarios()
    nac, terr = cfg["nacionales"], cfg.get("territoriales", {})
    c = ctx["contrato"]
    local = terr.get(norm(c.get("municipio") or "").replace(" ", "_"), {}) or terr.get(norm(c.get("municipio") or ""), {})
    hallazgos = ctx["hallazgos"]
    altas = [h for h in hallazgos if h.get("severidad") == "alta"]
    texto = " ".join(f"{h.get('titulo', '')} {h.get('detalle', '')}" for h in hallazgos)
    territorial = es_territorial(c.get("nombre_entidad"))
    out: list[dict[str, Any]] = []

    def agregar(clave: str, datos: dict[str, Any], motivo: str, recomendado: bool, plantilla: str) -> None:
        out.append({"clave": clave, "plantilla": plantilla, "recomendado": recomendado, "motivo": motivo,
                    **{k: datos.get(k) for k in ("nombre", "para_que", "correos", "web", "telefonos", "anonimo")}})

    if not hallazgos:
        return out
    agregar("procuraduria", nac["procuraduria"],
            "Los hallazgos tocan la forma en que los servidores planearon, eligieron al contratista o supervisaron.", True, "procuraduria")
    dinero = bool(_DINERO.search(texto))
    if territorial and local.get("contraloria"):
        agregar("contraloria_local", local["contraloria"],
                "La entidad es del orden territorial: el control fiscal le corresponde a esta contraloría.", dinero or bool(altas), "contraloria")
        agregar("contraloria", nac["contraloria"],
                "Puede intervenir de forma concurrente o prevalente, sobre todo si hay recursos de la Nación (SGP, regalías).", False, "contraloria")
    else:
        motivo = ("Hay hallazgos sobre el uso del dinero (valores, pagos, adiciones)." if dinero
                  else "Vigila que los recursos públicos del contrato se usen bien.")
        if territorial:
            motivo += (f" Como la entidad es territorial, envíala también a la contraloría de {c.get('departamento') or 'su departamento'}"
                       " (o la del municipio, si tiene una).")
        agregar("contraloria", nac["contraloria"], motivo, dinero or bool(altas), "contraloria")
    if altas:
        agregar("fiscalia", nac["fiscalia"],
                f"Hay {len(altas)} hallazgo(s) de severidad alta que podrían configurar un delito; la Fiscalía decide si investiga.",
                len(altas) >= 2, "fiscalia")
    if local.get("personeria"):
        agregar("personeria", local["personeria"], "Puede vigilar y acompañar el caso en el municipio.", False, "procuraduria")
    agregar("transparencia", nac["transparencia"], "Articula con los órganos de control los reportes de posible corrupción.", False,
            "transparencia")
    return out


# ---------------------------------------------------------------------------
# Correo
# ---------------------------------------------------------------------------

def correo(ctx: dict[str, Any], dest: dict[str, Any]) -> dict[str, Any]:
    c = ctx["contrato"]
    asunto = (f"Denuncia anónima: posibles irregularidades en el contrato {c.get('id_contrato')} "
              f"({(c.get('nombre_entidad') or '')[:70]})")
    lineas = [
        f"Señores {dest['nombre']}:",
        "",
        "De forma anónima, y con base exclusivamente en documentos públicos de SECOP II, pongo en su conocimiento "
        f"posibles irregularidades en el contrato {c.get('id_contrato')} de {c.get('nombre_entidad')} con "
        f"{c.get('proveedor_adjudicado')}, por {_money(c.get('valor_del_contrato'))}.",
        "",
        "Principales hechos que ameritan verificación:",
    ]
    for i, h in enumerate(ctx["hallazgos"][:6], 1):
        lineas.append(f"{i}. {h['titulo']}")
    if len(ctx["hallazgos"]) > 6:
        lineas.append(f"(y {len(ctx['hallazgos']) - 6} más en el documento adjunto)")
    lineas += [
        "",
        "Adjunto un documento PDF con el detalle de cada hecho, las citas textuales de los documentos del expediente "
        "(archivo y página) para que puedan verificarlas, y las preguntas que podrían formularse a la entidad.",
    ]
    if _url(c):
        lineas.append(f"Proceso en SECOP II: {_url(c)}")
    lineas += ["", "Agradezco que le den el trámite que corresponda.", "", "Atentamente,", "Un ciudadano (denuncia anónima)"]
    cuerpo = "\n".join(lineas)
    para = ",".join(dest.get("correos") or [])
    mailto = f"mailto:{para}?subject={quote(asunto)}&body={quote(cuerpo)}" if para else None
    if mailto and len(mailto) > 1900:  # algunos programas de correo no abren enlaces muy largos
        corto = "\n".join(lineas[:5] + ["", "Detalle en el PDF adjunto.", "", "Atentamente,", "Un ciudadano (denuncia anónima)"])
        mailto = f"mailto:{para}?subject={quote(asunto)}&body={quote(corto)}"
    return {"para": dest.get("correos") or [], "asunto": asunto, "cuerpo": cuerpo, "mailto": mailto}


def resumen_json(ctx: dict[str, Any]) -> dict[str, Any]:
    """Lo que muestra la interfaz al final de cada contrato."""
    dests = destinatarios(ctx)
    return {
        "id_contrato": ctx["contrato"].get("id_contrato"),
        "nivel": ctx["nivel"], "con_ia": ctx["con_ia"], "revision_id": ctx["revision_id"],
        "hallazgos": [{"titulo": h["titulo"], "severidad": h.get("severidad"), "origen": h.get("origen")} for h in ctx["hallazgos"]],
        "preguntas": ctx["preguntas"], "documentos": ctx["documentos"],
        "destinatarios": [{**d, "correo": correo(ctx, d)} for d in dests],
    }


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

_REEMPLAZOS = {"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", "…": "...",
               "•": "-", "→": "->", "✓": "", "⚠": "", " ": " ", "​": "", "": "-"}


def _t(s: Any) -> str:
    """Texto apto para las fuentes estándar del PDF (latín-1, que cubre el español)."""
    s = "" if s is None else str(s)
    for a, b in _REEMPLAZOS.items():
        s = s.replace(a, b)
    s = re.sub(r"[\x00-\x08\x0b-\x1f]", " ", s)
    return s.encode("latin-1", "replace").decode("latin-1")


class _PDF:
    def __init__(self, titulo: str) -> None:
        try:
            from fpdf import FPDF
        except ImportError as exc:  # pragma: no cover - depende de la instalación
            raise RuntimeError("Falta la librería para crear PDF: python -m pip install fpdf2") from exc
        self.pdf = FPDF(format="Letter")
        self.pdf.set_margins(22, 20, 22)
        self.pdf.set_auto_page_break(True, margin=18)
        self.pdf.set_title(_t(titulo))
        self.pdf.set_creator("Vigia - control ciudadano")
        self.pdf.add_page()

    def p(self, texto: str, size: float = 10.5, estilo: str = "", alto: float = 5.2, despues: float = 2.5, sangria: float = 0,
          align: str = "J") -> None:
        self.pdf.set_font("Helvetica", estilo, size)
        if sangria:
            self.pdf.set_x(self.pdf.l_margin + sangria)
        self.pdf.multi_cell(0, alto, _t(texto), new_x="LMARGIN", new_y="NEXT", align=align)
        self.pdf.ln(despues)

    def titulo(self, texto: str) -> None:
        self.pdf.ln(1.5)
        self.p(texto, 11.5, "B", despues=2)

    def salida(self) -> bytes:
        return bytes(self.pdf.output())


def pdf(ctx: dict[str, Any], clave: str) -> bytes:
    """PDF anónimo para la autoridad indicada (clave de destinatarios())."""
    dests = {d["clave"]: d for d in destinatarios(ctx)}
    if clave not in dests:
        raise ValueError("Destinatario no válido para este contrato.")
    dest = dests[clave]
    t = AUTORIDAD_TEXTO.get(dest["plantilla"], AUTORIDAD_TEXTO["procuraduria"])
    c = ctx["contrato"]
    doc = _PDF(f"Denuncia anónima contrato {c.get('id_contrato')}")
    doc.p(f"Colombia, {_fecha()}", despues=5)
    doc.p("Señores", despues=0)
    doc.p(dest["nombre"].upper(), estilo="B", despues=0)
    doc.p("E. S. D.", despues=5)
    doc.p(f"Asunto: {t['asunto']} (anónima) sobre el contrato {c.get('id_contrato')} de {c.get('nombre_entidad')} con "
          f"{c.get('proveedor_adjudicado')}.", estilo="B", despues=4)
    doc.p("En ejercicio del derecho de participación ciudadana en el control de la gestión pública (artículos 23 y 270 de la "
          "Constitución Política, Ley 850 de 2003 y Ley 1757 de 2015), presento esta denuncia de forma anónima, por razones de "
          "seguridad. La legislación permite dar trámite a las denuncias anónimas cuando aportan datos concretos y medios de "
          "prueba que permitan verificar los hechos (entre otros, artículo 27 de la Ley 24 de 1992, artículo 38 de la Ley 190 "
          "de 1995 y artículo 69 de la Ley 906 de 2004). Por eso cada hecho se acompaña de la cita textual del documento "
          "público donde consta, con el nombre del archivo y la página.")

    doc.titulo("I. DATOS DEL CONTRATO (SECOP II)")
    datos = [
        ("Contrato", c.get("id_contrato")), ("Proceso", c.get("proceso_de_compra")), ("Entidad", c.get("nombre_entidad")),
        ("Contratista", f"{c.get('proveedor_adjudicado') or ''}" + (f" (NIT/CC {c.get('documento_proveedor')})" if c.get("documento_proveedor") else "")),
        ("Objeto", c.get("objeto_del_contrato")), ("Modalidad", c.get("modalidad_de_contratacion")),
        ("Valor", _money(c.get("valor_del_contrato"))), ("Fecha de firma", (c.get("fecha_de_firma") or "")[:10]),
        ("Plazo", f"{(c.get('fecha_inicio') or '')[:10]} a {(c.get('fecha_fin') or '')[:10]}"),
        ("Lugar", ", ".join(x for x in (c.get("municipio"), c.get("departamento")) if x)), ("Enlace público", _url(c)),
    ]
    for etiqueta, valor in datos:
        if valor and str(valor).strip(" ,a"):
            doc.p(f"{etiqueta}: {valor}", despues=0.8, align="L")
    doc.pdf.ln(2)

    doc.titulo("II. HECHOS Y POSIBLES IRREGULARIDADES")
    if ctx.get("resumen"):
        doc.p(ctx["resumen"])
    for i, h in enumerate(ctx["hallazgos"], 1):
        etiqueta = {"alta": "severidad alta", "media": "severidad media", "baja": "severidad baja"}.get(h.get("severidad"), "")
        fuente = {"ia": "revisión de documentos", "datos": "datos abiertos de SECOP II"}.get(h.get("origen"), "revisión de documentos")
        doc.p(f"{i}. {h['titulo']} ({etiqueta}; fuente: {fuente})", estilo="B", despues=1)
        if h.get("detalle"):
            doc.p(h["detalle"], despues=1.5)
        for e in h.get("evidencia") or []:
            if not e.get("fragmento"):
                continue
            donde = e.get("documento") or ""
            if e.get("pagina") and str(e.get("pagina")) not in ("s/p", "None"):
                donde += f", página {e['pagina']}"
            marca = " [cita comprobada en el documento]" if e.get("verificada") is True else ""
            doc.p(f"«{e['fragmento'][:600]}» - {donde}{marca}", size=9.5, estilo="I", sangria=6, despues=1, align="L")
        if h.get("norma"):
            doc.p(f"Normas que podrían estar comprometidas: {h['norma']}", size=9.5, despues=3)
        else:
            doc.pdf.ln(2)

    doc.titulo("III. SOLICITUD")
    solicitudes = [
        t["solicitud"],
        "Que se requiera a la entidad los documentos precontractuales, contractuales y de ejecución del contrato, en especial "
        "los que se relacionan en el punto IV.",
        "Que, si la autoridad no es competente para alguno de los hechos, dé traslado a la que corresponda (artículo 21 de la "
        "Ley 1437 de 2011).",
    ]
    for i, s in enumerate(solicitudes, 1):
        doc.p(f"{i}. {s}", despues=1.5)

    if ctx["documentos"] or ctx["preguntas"]:
        doc.titulo("IV. DOCUMENTOS Y PREGUNTAS PARA VERIFICAR CON LA ENTIDAD")
        for d in ctx["documentos"]:
            doc.p(f"- {d}", despues=0.8)
        if ctx["preguntas"]:
            doc.pdf.ln(1.5)
            for i, q in enumerate(ctx["preguntas"], 1):
                doc.p(f"{i}. {q}", despues=1)

    doc.titulo("V. PRUEBAS")
    pruebas = ["Documentos públicos del proceso, consultables en SECOP II" + (f": {_url(c)}" if _url(c) else ".")]
    if ctx.get("revision_id"):
        pruebas.append("Citas textuales transcritas en el punto II, con el nombre del archivo y la página del expediente.")
    for p in pruebas:
        doc.p(f"- {p}", despues=1, align="L")

    doc.titulo("VI. CONSTANCIA")
    doc.p("Los hechos se basan exclusivamente en información pública de SECOP II. Se describen como posibles irregularidades que "
          "ameritan verificación por parte de la autoridad competente; no se imputan conductas a personas determinadas. "
          "La denuncia se presenta de forma anónima y no indica dirección de notificación: su trámite podrá consultarse por "
          "los canales públicos de la entidad.")
    return doc.salida()


def nombre_archivo(ctx: dict[str, Any], clave: str) -> str:
    ident = re.sub(r"[^A-Za-z0-9._-]+", "_", str(ctx["contrato"].get("id_contrato") or "contrato")).strip("_")[:50]
    return f"denuncia_{clave}_{ident}.pdf"


def zip_lote(contextos: list[dict[str, Any]]) -> bytes:
    """ZIP con la denuncia principal de cada contrato y un índice con a quién enviarla."""
    buf = io.BytesIO()
    filas = ["contrato;entidad;valor;nivel;hallazgos;enviar_a;correos;archivo;asunto"]
    guia = ["DENUNCIAS ANÓNIMAS GENERADAS POR VIGÍA", "", f"Fecha: {_fecha()}", "",
            "Cómo enviarlas sin revelar tu identidad:",
            "1. Usa un correo creado solo para esto (por ejemplo una cuenta nueva de Proton Mail o Tuta), sin tu nombre.",
            "2. Adjunta el PDF de cada contrato y copia el asunto del índice (indice.csv).",
            "3. No agregues datos personales al correo ni al PDF.",
            "4. Si una autoridad no tiene correo en el índice, usa el formulario de su sitio web.", "",
            "Antes de enviar, lee cada PDF: los hallazgos se basan en documentos públicos y deben verificarse.", ""]
    vistos: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for ctx in contextos:
            ident = str(ctx["contrato"].get("id_contrato"))
            if ident in vistos:  # el mismo contrato dos veces: una sola denuncia
                continue
            vistos.add(ident)
            dests = destinatarios(ctx)
            if not dests:
                continue
            principal = next((d for d in dests if d["recomendado"] and d.get("correos")), dests[0])
            archivo = nombre_archivo(ctx, principal["clave"])
            z.writestr(archivo, pdf(ctx, principal["clave"]))
            otros = [d for d in dests if d["recomendado"] and d["clave"] != principal["clave"]]
            for d in otros:
                z.writestr(nombre_archivo(ctx, d["clave"]), pdf(ctx, d["clave"]))
            c = ctx["contrato"]
            for d in [principal, *otros]:
                mail = correo(ctx, d)
                filas.append(";".join(str(x).replace(";", ",").replace("\n", " ") for x in (
                    c.get("id_contrato"), c.get("nombre_entidad"), round(float(c.get("valor_del_contrato") or 0)), ctx.get("nivel") or "",
                    len(ctx["hallazgos"]), d["nombre"], " ".join(d.get("correos") or []) or d.get("web") or "",
                    nombre_archivo(ctx, d["clave"]), mail["asunto"])))
        z.writestr("indice.csv", "﻿" + "\n".join(filas))
        z.writestr("LEEME.txt", "\n".join(guia))
    return buf.getvalue()
