"""
docgen.py — Genera los documentos para radicar (Word .docx) a partir de un caso.

  * Derecho de petición a la entidad (paso 1)
  * Solicitud / denuncia ante Contraloría, Procuraduría, Fiscalía o
    Secretaría de Transparencia (paso 2), con la evidencia como anexo
  * Guía de radicación y archivo de seguimiento para un paquete de casos

El .docx se arma a mano (WordprocessingML mínimo) para no depender de
librerías externas. Los campos del peticionario que falten quedan resaltados
en amarillo para completarlos antes de firmar.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import date
from typing import Any
from xml.sax.saxutils import escape

from legal import AUTORIDAD_TEXTO, AUTORIDADES, NORMAS_PETICION
from reports import sin_formula

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]

PETICIONARIO_CAMPOS = {
    "nombre": "[NOMBRE COMPLETO]",
    "cedula": "[NÚMERO DE CÉDULA]",
    "ciudad": "[CIUDAD]",
    "correo": "[CORREO ELECTRÓNICO]",
    "direccion": "[DIRECCIÓN DE NOTIFICACIÓN]",
    "telefono": "[TELÉFONO]",
}


_XML_INVALIDO = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _money(v: float | None) -> str:
    return f"${(v or 0):,.0f}".replace(",", ".")


def fecha_larga(d: date | None = None) -> str:
    d = d or date.today()
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


# ---------------------------------------------------------------------------
# Escritor .docx mínimo
# ---------------------------------------------------------------------------

class Doc:
    def __init__(self) -> None:
        self.body: list[str] = []

    @staticmethod
    def _runs(text: str, bold: bool = False, size: int | None = None) -> str:
        """Texto con marcadores [CAMPO] resaltados en amarillo."""
        out = []
        text = _XML_INVALIDO.sub(" ", text)
        for part in re.split(r"(\[[A-ZÁÉÍÓÚÑ ]+\])", text):
            if not part:
                continue
            props = '<w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>'
            if bold:
                props += "<w:b/>"
            props += f'<w:sz w:val="{size or 22}"/>'
            if part.startswith("[") and part.endswith("]"):
                props += '<w:highlight w:val="yellow"/>'
            out.append(f'<w:r><w:rPr>{props}</w:rPr><w:t xml:space="preserve">{escape(part)}</w:t></w:r>')
        return "".join(out)

    def p(self, text: str = "", bold: bool = False, align: str = "both", size: int | None = None,
          after: int = 120, indent: int = 0) -> "Doc":
        ind = f'<w:ind w:left="{indent}" w:hanging="{min(indent, 360)}"/>' if indent else ""
        self.body.append(
            f'<w:p><w:pPr><w:jc w:val="{align}"/><w:spacing w:after="{after}" w:line="276" w:lineRule="auto"/>{ind}</w:pPr>'
            f"{self._runs(text, bold, size)}</w:p>"
        )
        return self

    def mixed(self, parts: list[tuple[str, bool]], align: str = "both", after: int = 120) -> "Doc":
        runs = "".join(self._runs(t, b) for t, b in parts)
        self.body.append(f'<w:p><w:pPr><w:jc w:val="{align}"/><w:spacing w:after="{after}"/></w:pPr>{runs}</w:p>')
        return self

    def items(self, items: list[str], numbered: bool = True) -> "Doc":
        for i, t in enumerate(items, 1):
            self.p(f"{i}. {t}" if numbered else f"• {t}", indent=360, after=80)
        return self

    def table(self, header: list[str], rows: list[list[str]], widths: list[int]) -> "Doc":
        def cell(t: str, w: int, bold: bool = False) -> str:
            return (f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/></w:tcPr>'
                    f'<w:p><w:pPr><w:spacing w:after="0"/></w:pPr>{self._runs(t, bold, 16)}</w:p></w:tc>')
        border = '<w:{0} w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
        borders = "".join(border.format(b) for b in ("top", "left", "bottom", "right", "insideH", "insideV"))
        xml = [f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/><w:tblBorders>{borders}</w:tblBorders></w:tblPr>',
               "<w:tblGrid>" + "".join(f'<w:gridCol w:w="{w}"/>' for w in widths) + "</w:tblGrid>",
               "<w:tr>" + "".join(cell(h, w, True) for h, w in zip(header, widths)) + "</w:tr>"]
        for r in rows:
            xml.append("<w:tr>" + "".join(cell(str(v), w) for v, w in zip(r, widths)) + "</w:tr>")
        xml.append("</w:tbl>")
        self.body.append("".join(xml))
        self.p("", after=60)
        return self

    def page_break(self) -> "Doc":
        self.body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        return self

    def to_bytes(self) -> bytes:
        document = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>" + "".join(self.body) +
            '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
            '<w:pgMar w:top="1417" w:right="1417" w:bottom="1417" w:left="1417" w:header="708" w:footer="708" w:gutter="0"/>'
            "</w:sectPr></w:body></w:document>"
        )
        content_types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>"
        )
        rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", content_types)
            z.writestr("_rels/.rels", rels)
            z.writestr("word/document.xml", document)
        return buf.getvalue()


# ---------------------------------------------------------------------------
# Piezas comunes
# ---------------------------------------------------------------------------

def _pet(peticionario: dict[str, Any] | None) -> dict[str, str]:
    peticionario = peticionario or {}
    return {k: (str(peticionario.get(k) or "").strip() or ph) for k, ph in PETICIONARIO_CAMPOS.items()}


def hallazgos_relevantes(case: dict[str, Any]) -> list[dict[str, Any]]:
    """Los indicios débiles solo se incluyen si no hay nada más sólido (no diluyen el documento)."""
    fuertes = [h for h in case["hallazgos"] if h["solidez"] != "debil"]
    return fuertes or case["hallazgos"]


def _hechos(case: dict[str, Any]) -> list[str]:
    hechos = [
        f"En el Sistema Electrónico de Contratación Pública (SECOP II), administrado por la Agencia Nacional de "
        f"Contratación Pública – Colombia Compra Eficiente, aparecen publicados {case['num_contratos']} contrato(s) "
        f"celebrados por {case['entidad']} con {case['proveedor']}"
        f"{' (identificado con documento ' + case['documento_proveedor'] + ')' if case.get('documento_proveedor') else ''}, "
        f"por un valor total de {_money(case['valor_total'])}. El detalle se relaciona en el Anexo 1.",
    ]
    ctx = case.get("contexto") or {}
    if ctx.get("participacion", 0) >= 0.05:
        hechos.append(
            f"Según la misma fuente, este contratista suma {ctx['contratos_par']} contrato(s) con la entidad, "
            f"equivalentes aproximadamente al {ctx['participacion']:.0%} del valor contratado por ella en el periodo consultado."
        )
    for h in hallazgos_relevantes(case):
        evid = " / ".join(e.rstrip(".") for e in h["evidencia"][:3])
        hechos.append(f"{h['nombre']}. {h['explicacion']} Datos observados en SECOP II: {evid}.")
    hechos.extend(_hechos_revision(case))
    hechos.append(
        "Estas observaciones provienen exclusivamente del análisis de datos abiertos publicados por la propia entidad. "
        "Pueden obedecer a errores de registro; por ello se solicita su verificación y no constituyen una acusación "
        "contra ninguna persona."
    )
    return hechos


def _cita(e: dict[str, Any], n: int = 260) -> str:
    frag = re.sub(r"\s+", " ", e.get("fragmento") or "").strip()
    if len(frag) > n:
        frag = frag[:n].rsplit(" ", 1)[0] + "…"
    pag = f", pág. {e['pagina']}" if e.get("pagina") not in (None, "", "s/p") else ""
    return f"documento «{e.get('documento')}»{pag}: «{frag}»" if frag else f"documento «{e.get('documento')}»{pag}"


def _hechos_revision(case: dict[str, Any]) -> list[str]:
    """Hallazgos de la revisión de los documentos del contrato (si el usuario la hizo)."""
    out = []
    for rd in case.get("revision_documental") or []:
        for h in rd["hallazgos"][:6]:
            if h.get("codigo") == "DOCUMENTOS_FALTANTES":
                continue
            evid = "; ".join(_cita(e) for e in (h.get("evidencia") or [])[:2])
            out.append(f"Revisión de los documentos del contrato {rd['id_contrato']} — {h['titulo']}. {h['detalle']}"
                       + (f" Soporte: {evid}." if evid else ""))
    if out:
        out.insert(0, "Adicionalmente, revisé los documentos del expediente contractual disponibles y observé lo siguiente, "
                      "que solicito verificar:")
    return out


def _anexo(doc: Doc, case: dict[str, Any]) -> None:
    doc.p("ANEXO 1. Contratos relacionados (fuente: SECOP II – datos abiertos)", bold=True, after=120)
    rows = []
    for c in case["contratos"][:60]:
        rows.append([
            c["id_contrato"], (c.get("fecha_de_firma") or "")[:10], _money(c.get("valor_del_contrato")),
            c.get("modalidad_de_contratacion") or "", (c.get("objeto_del_contrato") or "")[:140],
        ])
    doc.table(["ID contrato", "Firma", "Valor", "Modalidad", "Objeto"], rows, [1900, 1000, 1500, 1500, 3500])
    if len(case["contratos"]) > 60:
        doc.p(f"(Se relacionan 60 de {len(case['contratos'])} contratos.)", size=18)
    links = [c["urlproceso"] for c in case["contratos"] if c.get("urlproceso")][:15]
    if links:
        doc.p("Enlaces de consulta en SECOP II:", bold=True, size=18, after=60)
        for link in links:
            doc.p(link, size=16, after=20, align="left")


def _firma(doc: Doc, pet: dict[str, str]) -> None:
    doc.p("Atentamente,", after=600)
    doc.p("_______________________________", after=0)
    doc.p(pet["nombre"], bold=True, after=0)
    doc.p(f"C.C. {pet['cedula']}", after=0)
    doc.p(f"Correo: {pet['correo']} · Tel.: {pet['telefono']}", after=0)
    doc.p(f"Dirección: {pet['direccion']}", after=240)


# ---------------------------------------------------------------------------
# Documentos
# ---------------------------------------------------------------------------

def peticion_entidad(case: dict[str, Any], peticionario: dict[str, Any] | None = None) -> bytes:
    pet = _pet(peticionario)
    ids = ", ".join(c["id_contrato"] for c in case["contratos"][:5]) + ("…" if len(case["contratos"]) > 5 else "")
    d = Doc()
    d.p(f"{pet['ciudad']}, {fecha_larga()}", align="left", after=360)
    d.p("Señores", align="left", after=0)
    d.p(case["entidad"] or "[ENTIDAD]", bold=True, align="left", after=0)
    if case.get("nit_entidad"):
        d.p(f"NIT {case['nit_entidad']}", align="left", after=0)
    d.p(f"{case.get('municipio') or ''}{', ' if case.get('municipio') else ''}{case.get('departamento') or ''}", align="left", after=0)
    d.p("Oficina de atención al ciudadano / PQRSD", align="left", after=360)
    d.mixed([("Asunto: ", True), (f"Derecho de petición de información pública sobre el (los) contrato(s) {ids}.", False)], after=240)
    d.p(f"Yo, {pet['nombre']}, identificado(a) con cédula de ciudadanía No. {pet['cedula']}, en ejercicio del derecho "
        f"fundamental de petición consagrado en el {NORMAS_PETICION}, respetuosamente presento la siguiente solicitud:")
    d.p("I. HECHOS", bold=True)
    d.items(_hechos(case))
    d.p("II. PETICIONES", bold=True)
    pide = [f"Copia digital de: {doc_}" for doc_ in case["documentos_a_pedir"]]
    pide += [f"Que se informe: {q}" for q in case["preguntas"]]
    pide.append("Que se informe el nombre y cargo del supervisor o interventor de cada contrato y del ordenador del gasto.")
    pide.append("En caso de que alguna de las situaciones descritas obedezca a un error de registro en el SECOP II, "
                "que se indique el dato correcto y se proceda a su corrección en la plataforma.")
    d.items(pide)
    d.p("III. FUNDAMENTOS", bold=True)
    d.p("De acuerdo con el artículo 14 de la Ley 1437 de 2011, sustituido por el artículo 1 de la Ley 1755 de 2015, las "
        "peticiones de documentos y de información deben resolverse dentro de los diez (10) días hábiles siguientes a su "
        "recepción. Conforme al principio de gratuidad del artículo 3 de la Ley 1712 de 2014, solicito que la información "
        "sea entregada en formato digital, sin costo, al correo electrónico indicado. Si la entidad no es competente para "
        "responder alguno de los puntos, solicito dar traslado a la autoridad competente según el artículo 21 de la Ley 1437 de 2011.")
    d.p("IV. NOTIFICACIONES", bold=True)
    d.p(f"Recibiré respuesta en el correo electrónico {pet['correo']} o en la dirección {pet['direccion']}, {pet['ciudad']}.")
    _firma(d, pet)
    d.page_break()
    _anexo(d, case)
    return d.to_bytes()


def solicitud_autoridad(case: dict[str, Any], autoridad: str, peticionario: dict[str, Any] | None = None) -> bytes:
    if autoridad not in AUTORIDAD_TEXTO:
        raise ValueError(f"Autoridad no soportada: {autoridad}")
    pet = _pet(peticionario)
    t = AUTORIDAD_TEXTO[autoridad]
    d = Doc()
    d.p(f"{pet['ciudad']}, {fecha_larga()}", align="left", after=360)
    d.p("Señores", align="left", after=0)
    destinatario = t["destinatario"]
    if autoridad == "contraloria":
        destinatario = case.get("contraloria_sugerida", destinatario).split(" (")[0].split(". Si")[0].rstrip(".").upper()
    d.p(destinatario, bold=True, align="left", after=0)
    d.p("E. S. D.", align="left", after=360)
    d.mixed([("Asunto: ", True), (f"{t['asunto']} sobre contratación de {case['entidad']} con {case['proveedor']}.", False)], after=240)
    d.p(f"Yo, {pet['nombre']}, identificado(a) con cédula de ciudadanía No. {pet['cedula']}, en ejercicio del derecho "
        "de participación ciudadana en el control de la gestión pública (artículos 23 y 270 de la Constitución Política "
        "y Ley 850 de 2003), pongo en su conocimiento los siguientes hechos:")
    d.p("I. HECHOS", bold=True)
    hechos = _hechos(case)
    hechos.insert(-1, "El día ____ de ______________ de ______ radiqué ante la entidad un derecho de petición solicitando "
                      "los soportes de estos contratos (radicado No. __________). [Completar si aplica; si la entidad "
                      "respondió, adjuntar la respuesta; si no respondió dentro del término legal, indicarlo.]")
    d.items(hechos)
    normas = []
    for h in hallazgos_relevantes(case):
        normas.extend(h["normas"])
    for rd in case.get("revision_documental") or []:
        normas.extend(h["norma"] for h in rd["hallazgos"] if h.get("norma"))
    normas = list(dict.fromkeys(normas))
    if normas:
        d.p("II. NORMAS QUE PODRÍAN ESTAR COMPROMETIDAS", bold=True)
        d.p("Sin perjuicio de la valoración que corresponde a esa autoridad, los hechos podrían relacionarse con:")
        d.items(normas, numbered=False)
    d.p("III. SOLICITUD", bold=True)
    d.items([
        t["solicitud"],
        "Que se requiera a la entidad los documentos precontractuales, contractuales y de ejecución de los contratos relacionados en el Anexo 1.",
        "Que se me informe el número de radicado y el trámite dado a esta solicitud.",
    ])
    d.p("IV. PRUEBAS", bold=True)
    pruebas = [
        "Relación de contratos y enlaces de consulta pública en SECOP II (Anexo 1).",
        "Copia del derecho de petición radicado ante la entidad y de su respuesta, si la hubo. [Adjuntar si aplica]",
    ]
    if case.get("revision_documental"):
        pruebas.append("Informe de revisión de los documentos del expediente contractual, con las citas de cada hallazgo. "
                       "[Adjuntar el informe descargado de Vigía]")
    d.items(pruebas)
    if autoridad == "fiscalia":
        d.p("Manifiesto que los hechos aquí narrados se fundamentan exclusivamente en información pública disponible en el "
            "SECOP II y que no he presentado otra denuncia por los mismos hechos.")
    d.p("V. NOTIFICACIONES", bold=True)
    d.p(f"Correo electrónico: {pet['correo']}. Dirección: {pet['direccion']}, {pet['ciudad']}. Teléfono: {pet['telefono']}.")
    _firma(d, pet)
    d.page_break()
    _anexo(d, case)
    return d.to_bytes()


def documento(case: dict[str, Any], tipo: str, peticionario: dict[str, Any] | None = None) -> bytes:
    if tipo in ("peticion_entidad", "entidad"):
        return peticion_entidad(case, peticionario)
    return solicitud_autoridad(case, tipo.replace("solicitud_", ""), peticionario)


# ---------------------------------------------------------------------------
# Paquete de varios casos (.zip)
# ---------------------------------------------------------------------------

def _slug(s: str | None, n: int = 40) -> str:
    import unicodedata
    s = unicodedata.normalize("NFD", s or "").encode("ascii", "ignore").decode()
    s = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")
    return s[:n] or "sin_nombre"


def guia(cases: list[dict[str, Any]]) -> bytes:
    d = Doc()
    d.p("GUÍA DE RADICACIÓN", bold=True, align="center", size=28)
    d.p(f"Generada el {fecha_larga()} · {len(cases)} caso(s)", align="center", after=240)
    d.p("Cómo usar este paquete", bold=True)
    d.items([
        "Revisa la tabla de casos (abajo). Están ordenados de mayor a menor solidez de la evidencia y prioridad.",
        "Antes de radicar, abre uno de los enlaces de SECOP II del Anexo 1 y confirma en 2 minutos que el dato coincide "
        "(valor, fechas, proveedor). Si es un error evidente de registro, descarta el caso.",
        "Completa tus datos donde aparezcan resaltados en amarillo, firma y guarda en PDF.",
        "Paso 1 — radica la petición a la entidad (archivo 1_peticion_entidad). Anota el número de radicado en seguimiento.csv.",
        "Paso 2 — en los casos de evidencia FUERTE puedes radicar en paralelo ante la Contraloría/Procuraduría; en los "
        "demás, espera la respuesta de la entidad (10 días hábiles) y radica después, adjuntando la petición y la respuesta.",
        "Si la entidad no responde en el plazo, puedes presentar una acción de tutela por violación del derecho de petición. "
        "La personería municipal puede orientarte gratuitamente.",
    ])
    d.p("Dónde radicar", bold=True)
    for k in ("entidad", "contraloria", "procuraduria", "sic", "fiscalia", "transparencia"):
        a = AUTORIDADES[k]
        d.mixed([(f"{a['nombre']}: ", True), (f"{a['para_que']} Canal: {a['canal']}", False)])
    d.p("Casos", bold=True)
    rows = [[f"{i:02d}", c["solidez"].upper(), (c["entidad"] or "")[:45], (c["proveedor"] or "")[:35],
             str(c["num_contratos"]), _money(c["valor_total"]), ", ".join(a for a in c["autoridades"] if a != "entidad")]
            for i, c in enumerate(cases, 1)]
    d.table(["#", "Solidez", "Entidad", "Proveedor", "Contr.", "Valor", "Después de la petición"], rows,
            [500, 900, 2600, 2100, 700, 1500, 1600])
    d.p("Las alertas son patrones estadísticos sobre datos públicos que ameritan verificación; no constituyen acusación. "
        "Esta guía es orientativa y no reemplaza la asesoría jurídica.", size=18)
    return d.to_bytes()


def paquete(cases: list[dict[str, Any]], peticionario: dict[str, Any] | None = None) -> bytes:
    buf = io.BytesIO()
    seguimiento = io.StringIO()
    seguimiento.write("﻿")
    w = csv.writer(seguimiento, delimiter=";")
    w.writerow(["caso", "carpeta", "solidez", "entidad", "proveedor", "contratos", "valor_total", "documento",
                "autoridad", "radicar_cuando", "fecha_radicado", "numero_radicado", "vence_respuesta", "respuesta", "observaciones"])
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("00_GUIA_DE_RADICACION.docx", guia(cases))
        for i, c in enumerate(cases, 1):
            folder = f"{i:02d}_{_slug(c['entidad'], 30)}__{_slug(c['proveedor'], 25)}"
            z.writestr(f"{folder}/1_peticion_entidad.docx", peticion_entidad(c, peticionario))
            n = 2
            for paso in c["ruta"]:
                doc_key = paso.get("documento")
                if doc_key and doc_key.startswith("solicitud_"):
                    aut = doc_key.replace("solicitud_", "")
                    z.writestr(f"{folder}/{n}_solicitud_{aut}.docx", solicitud_autoridad(c, aut, peticionario))
                    n += 1
            resumen = [f"CASO {i:02d} — evidencia {c['solidez'].upper()}", "", c["resumen"], "", "RUTA:"]
            for paso in c["ruta"]:
                resumen.append(f"  {paso['paso']}. {paso['accion']} ({paso['cuando']})")
                resumen.append(f"     {paso['detalle']}")
            resumen += ["", "ENLACES SECOP II:"] + [f"  {x['urlproceso']}" for x in c["contratos"] if x.get("urlproceso")][:20]
            z.writestr(f"{folder}/LEEME.txt", "\n".join(resumen))
            for paso in c["ruta"]:
                if paso.get("documento"):
                    w.writerow([c["id"], folder, c["solidez"], sin_formula(c["entidad"]), sin_formula(c["proveedor"]), c["num_contratos"],
                                f"{c['valor_total']:.0f}", paso["documento"], paso["autoridad"], paso["cuando"],
                                "", "", c["vence_respuesta"] if paso["autoridad"] == "entidad" else "", "", ""])
        z.writestr("seguimiento.csv", seguimiento.getvalue())
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Informe de la revisión documental
# ---------------------------------------------------------------------------

def informe_revision(contrato: dict[str, Any], rev: dict[str, Any]) -> bytes:
    """Informe en Word de la revisión de documentos de un contrato (sirve como anexo)."""
    d = Doc()
    d.p("INFORME DE REVISIÓN DOCUMENTAL", bold=True, align="center", size=28)
    d.p(f"Contrato {contrato.get('id_contrato')} · revisión del {rev.get('creado', '')[:10]}", align="center", after=240)
    d.table(["Dato (SECOP II)", "Valor"], [
        ["Entidad", contrato.get("nombre_entidad") or ""],
        ["Contratista", f"{contrato.get('proveedor_adjudicado') or ''} ({contrato.get('documento_proveedor') or ''})"],
        ["Valor", _money(contrato.get("valor_del_contrato"))],
        ["Modalidad", contrato.get("modalidad_de_contratacion") or ""],
        ["Firma / inicio / fin", f"{(contrato.get('fecha_de_firma') or '')[:10]} / {(contrato.get('fecha_inicio') or '')[:10]} / {(contrato.get('fecha_fin') or '')[:10]}"],
        ["Objeto", (contrato.get("objeto_del_contrato") or "")[:400]],
    ], [2400, 6600])
    ia = rev.get("ia") if rev.get("ia_estado") == "listo" else None
    d.p("Resumen", bold=True)
    d.p(ia["resumen"] if ia else rev.get("resumen", ""))
    if ia:
        d.p("Análisis con IA de los documentos", bold=True)
        for i, h in enumerate(ia.get("hallazgos", []), 1):
            d.p(f"{i}. {h['titulo']} (severidad {h['severidad']}, etapa {h['etapa']})", bold=True, after=60)
            d.p(h["descripcion"], after=60)
            for e in h.get("evidencia", [])[:4]:
                marca = {True: " [cita comprobada en el documento]",
                         False: " [ATENCIÓN: esta cita no se encontró textualmente en el documento; verifíquela antes de usarla]"}
                d.p("• " + _cita({"documento": e["documento"], "pagina": e.get("pagina"), "fragmento": e["cita"]}, 400)
                    + marca.get(e.get("verificada"), ""), indent=360, after=40, size=20)
            if h.get("norma"):
                d.p(f"Norma relacionada: {h['norma']}", size=20, after=40)
            if h.get("pregunta"):
                d.p(f"Pregunta para la entidad: {h['pregunta']}", size=20, after=160)
        if ia.get("pistas_descartadas"):
            d.p("Pistas automáticas descartadas por el análisis", bold=True)
            d.items([f"{x['codigo']}: {x['motivo']}" for x in ia["pistas_descartadas"]], numbered=False)
    d.p("Verificaciones automáticas", bold=True)
    for i, h in enumerate(rev.get("hallazgos", []), 1):
        d.p(f"{i}. {h['titulo']} (severidad {h['severidad']})", bold=True, after=60)
        d.p(h["detalle"], after=60)
        for e in (h.get("evidencia") or [])[:4]:
            d.p("• " + _cita(e, 400), indent=360, after=40, size=20)
        if h.get("norma"):
            d.p(f"Norma relacionada: {h['norma']}", size=20, after=40)
        if h.get("pregunta"):
            d.p(f"Pregunta para la entidad: {h['pregunta']}", size=20, after=160)
    faltantes = list(dict.fromkeys((rev.get("faltantes") or []) + ((ia or {}).get("documentos_faltantes") or [])))
    if faltantes:
        d.p("Documentos que no se encontraron entre los revisados", bold=True)
        d.items(faltantes, numbered=False)
    d.p("Documentos revisados", bold=True)
    d.table(["Archivo", "Tipo detectado", "Págs.", "Lectura"],
            [[x["nombre"][:70], x.get("tipo_nombre") or "", str(x.get("paginas") or ""),
              "Sí" if x.get("legible") else (x.get("nota") or "No")[:80]] for x in rev.get("documentos", [])],
            [3600, 2600, 700, 2100])
    if ia and rev.get("ia_modelo"):
        cv = ia.get("citas_verificadas") or {}
        d.p(f"Análisis con IA realizado con {rev['ia_modelo']}."
            + (f" De {cv['total']} citas, {cv['encontradas']} se comprobaron automáticamente en los documentos"
               + (f" y {cv['no_encontradas']} no se encontraron textualmente" if cv.get("no_encontradas") else "") + "."
               if cv.get("total") else ""), size=18)
    d.p("Este informe se generó automáticamente a partir de los documentos suministrados. Los hallazgos son indicios que "
        "ameritan verificación y no constituyen acusación contra ninguna persona. Verifique cada cita en el documento original.", size=18)
    return d.to_bytes()
