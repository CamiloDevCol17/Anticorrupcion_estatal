"""
revision.py — Revisión automática de los documentos de un contrato.

Recibe los archivos del expediente (estudios previos, pliego, evaluación,
contrato, pólizas, informes de supervisión…), extrae su texto y busca
irregularidades que una persona tardaría horas en encontrar a mano:

  * documentos que deberían existir según la modalidad y no aparecen;
  * valores que no cuadran (contrato por encima del presupuesto oficial o del CDP,
    adiciones de más del 50 %, anticipos de más del 50 %);
  * fechas incoherentes (estudios previos o CDP posteriores a la firma, acta de
    inicio antes del contrato, informes antes del inicio);
  * requisitos que podrían restringir la competencia (marcas sin «o equivalente»,
    experiencia o indicadores financieros desproporcionados, domicilio exigido);
  * proponente único o rechazo de varias ofertas;
  * informes de supervisión copiados entre sí o «a satisfacción» sin soportes.

Cada hallazgo trae la cita del documento y la página donde está, la norma que
podría estar comprometida y la pregunta para hacerle a la entidad.

Son verificaciones automáticas sobre texto: ameritan revisión humana y no
constituyen acusación. Para una lectura más profunda se puede añadir el
análisis con IA (revision_ia.py).
"""

from __future__ import annotations

import bisect
import html
import io
import json
import re
import sqlite3
import unicodedata
import zipfile
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable
from xml.etree import ElementTree

MAX_FILE_BYTES = 40 * 1024 * 1024
MAX_FILES = 80
MAX_PDF_PAGES = 600
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp"}
TEXT_EXT = {".txt", ".csv", ".json", ".xml", ".md", ".htm", ".html"}


# ---------------------------------------------------------------------------
# Texto: normalización con correspondencia 1:1 de posiciones
# ---------------------------------------------------------------------------

def norm(s: str) -> str:
    """Minúsculas sin tildes, conservando la longitud (cada carácter → uno)."""
    out = []
    for c in s:
        base = unicodedata.normalize("NFD", c)[:1] or c
        low = base.lower()[:1] or base
        out.append(low)
    return "".join(out)


def _xml_text(xml: bytes, para_tag: str = "p") -> str:
    s = xml.decode("utf-8", "ignore")
    s = re.sub(r"<w:tab/>|<w:tab [^>]*/>", "\t", s)
    s = re.sub(r"<w:br[^>]*/>", "\n", s)
    s = re.sub(rf"</w:{para_tag}>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s)


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        parts = [n for n in z.namelist() if re.match(r"word/(document|header\d*|footer\d*)\.xml$", n)]
        parts.sort(key=lambda n: (not n.endswith("document.xml"), n))
        return "\n".join(_xml_text(z.read(n)) for n in parts)


def _xlsx_text(data: bytes) -> str:
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ElementTree.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
        lines = []
        sheets = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        for n in sheets:
            root = ElementTree.fromstring(z.read(n))
            lines.append(f"[Hoja {n.rsplit('/', 1)[-1][5:-4]}]")
            for row in root.iter(f"{{{ns['m']}}}row"):
                vals = []
                for c in row.findall("m:c", ns):
                    v = c.find("m:v", ns)
                    if c.get("t") == "s" and v is not None and v.text and v.text.isdigit() and int(v.text) < len(shared):
                        vals.append(shared[int(v.text)])
                    elif c.get("t") == "inlineStr":
                        vals.append("".join(t.text or "" for t in c.iter(f"{{{ns['m']}}}t")))
                    elif v is not None and v.text:
                        vals.append(v.text)
                if vals:
                    lines.append(" | ".join(vals))
        return "\n".join(lines)


def _pdf_pages(data: bytes) -> list[str]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - depende de la instalación
        raise RuntimeError("Falta la librería pypdf para leer PDF: python -m pip install pypdf") from exc
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("PDF protegido con contraseña") from exc
    pages = []
    for i, page in enumerate(reader.pages):
        if i >= MAX_PDF_PAGES:
            break
        try:
            pages.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - una página dañada no debe tumbar todo el documento
            pages.append("")
    return pages


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "ignore")


def _ext(nombre: str) -> str:
    m = re.search(r"\.[A-Za-z0-9]{1,5}$", nombre or "")
    return m.group(0).lower() if m else ""


def _sniff_ext(nombre: str, data: bytes) -> str:
    ext = _ext(nombre)
    if data[:4] == b"%PDF":
        return ".pdf"
    if data[:2] == b"PK" and ext not in (".docx", ".xlsx", ".zip"):
        try:
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        except zipfile.BadZipFile:
            return ext
        if "word/document.xml" in names:
            return ".docx"
        if "xl/workbook.xml" in names:
            return ".xlsx"
        return ".zip"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    return ext


def _ocr_listo() -> bool:
    try:
        import ocr
    except ImportError:  # pragma: no cover
        return False
    return ocr.disponible()


def _ocr_pdf(doc: dict[str, Any], data: bytes) -> None:
    """Escaneo: si hay OCR (Tesseract), se lee el texto de las imágenes de cada página."""
    if not _ocr_listo():
        doc["nota"] += " Instala el lector de escaneos (OCR) para leerlo automáticamente."
        return
    import ocr

    try:
        paginas, total = ocr.pdf(data)
    except Exception as exc:  # noqa: BLE001
        doc["nota"] += f" El OCR no pudo leerlo ({exc})."
        return
    if not ocr.util(paginas):
        doc["nota"] = "PDF escaneado: el OCR no encontró texto legible (¿foto borrosa o página en blanco?)."
        return
    doc.update(paginas=paginas, legible=True, ocr=True, binario=None,
               nota="Escaneado: texto leído con OCR (puede tener errores de lectura)."
                    + (f" Se leyeron {len(paginas)} de {total} páginas." if total > len(paginas) else ""))


def _ocr_imagen(doc: dict[str, Any], data: bytes) -> None:
    if not _ocr_listo():
        return
    import ocr

    texto = ocr.imagen(data)
    if ocr.util([texto]):
        doc.update(paginas=[texto], ocr=True, binario=None, nota="Imagen: texto leído con OCR (puede tener errores de lectura).")


def extract(nombre: str, data: bytes, _depth: int = 0) -> list[dict[str, Any]]:
    """Devuelve uno o varios documentos (un .zip se expande) con su texto por página."""
    nombre = (nombre or "documento").replace("\\", "/").rsplit("/", 1)[-1]
    ext = _sniff_ext(nombre, data)
    doc: dict[str, Any] = {"nombre": nombre, "ext": ext, "bytes": len(data), "paginas": [], "legible": False, "nota": None,
                           "media_type": None, "binario": None}
    if len(data) > MAX_FILE_BYTES:
        doc["nota"] = f"Archivo de {len(data) / 1e6:.0f} MB: supera el máximo de {MAX_FILE_BYTES // 1_000_000} MB."
        return [doc]
    try:
        if ext == ".zip":
            if _depth > 1:
                doc["nota"] = "ZIP dentro de ZIP: descomprímelo y sube los archivos."
                return [doc]
            out: list[dict[str, Any]] = []
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for info in z.infolist():
                    if info.is_dir() or info.filename.startswith("__MACOSX") or len(out) >= MAX_FILES:
                        continue
                    if info.file_size > MAX_FILE_BYTES:
                        out.append({**doc, "nombre": info.filename.rsplit("/", 1)[-1],
                                    "nota": "Archivo demasiado grande dentro del ZIP."})
                        continue
                    out.extend(extract(info.filename, z.read(info), _depth + 1))
            return out
        if ext == ".pdf":
            doc["_original"] = data  # para los pantallazos de las citas (capturas.py)
            doc["paginas"] = _pdf_pages(data)
            n = len(doc["paginas"]) or 1
            chars = sum(len(p.strip()) for p in doc["paginas"])
            doc["legible"] = chars >= 40 * n * 0.5 or chars > 800
            doc["media_type"] = "application/pdf"
            if not doc["legible"]:
                doc["nota"] = "PDF escaneado (imagen): no tiene texto que leer automáticamente. El análisis con IA sí puede leerlo."
                doc["binario"] = data
                _ocr_pdf(doc, data)
        elif ext == ".docx":
            doc["paginas"] = [_docx_text(data)]
        elif ext == ".xlsx":
            doc["paginas"] = [_xlsx_text(data)]
        elif ext in TEXT_EXT:
            text = _decode(data)
            if ext in (".htm", ".html"):
                text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", text)))
            doc["paginas"] = [text]
        elif ext in IMAGE_TYPES:
            doc["_original"] = data
            doc["media_type"] = IMAGE_TYPES[ext]
            doc["binario"] = data
            doc["nota"] = "Imagen: no se lee automáticamente. El análisis con IA sí puede leerla."
            _ocr_imagen(doc, data)
        elif ext == ".doc":
            doc["nota"] = "Formato .doc antiguo: ábrelo en Word y guárdalo como .docx o PDF."
        else:
            doc["nota"] = f"Formato {ext or 'desconocido'} no soportado (usa PDF, DOCX, XLSX, TXT o ZIP)."
    except Exception as exc:  # noqa: BLE001 - archivo dañado: se reporta y se sigue con los demás
        doc["nota"] = f"No se pudo leer: {exc}"
        doc["paginas"] = []
    if doc["paginas"] and ext != ".pdf":
        doc["legible"] = sum(len(p.strip()) for p in doc["paginas"]) > 20
    return [doc]


# ---------------------------------------------------------------------------
# Clasificación del tipo de documento
# ---------------------------------------------------------------------------

TIPOS: list[tuple[str, str, list[str]]] = [
    ("informe_supervision", "Informe de supervisión / interventoría", [
        r"informe\s+(mensual\s+|parcial\s+|final\s+)?(de\s+)?(supervision|interventoria)", r"informe\s+de\s+(actividades|ejecucion)",
        r"certificad[oa]\s+de\s+cumplimiento", r"informe\s+del\s+supervisor", r"informe\s+de\s+avance"]),
    ("acta_liquidacion", "Acta de liquidación / recibo final", [
        r"acta\s+de\s+liquidacion", r"acta\s+de\s+recibo\s+(final|a\s+satisfaccion)", r"acta\s+de\s+terminacion", r"acta\s+de\s+entrega"]),
    ("acta_inicio", "Acta de inicio", [r"acta\s+de\s+inicio"]),
    ("modificacion", "Otrosí / adición / prórroga", [
        r"otro\s*si\b", r"modificatorio", r"modificacion\s+(no\.?|n°|numero|al\s+contrato)", r"adicion\s+(no\.?|n°|numero|al\s+contrato|en\s+valor)", r"prorroga"]),
    ("garantia", "Garantía / póliza", [r"poliza", r"garantia\s+unica", r"aprobacion\s+de\s+(la\s+)?garantia", r"seguro\s+de\s+cumplimiento"]),
    ("cdp", "Certificado de disponibilidad presupuestal (CDP)", [r"certificado\s+de\s+disponibilidad", r"disponibilidad\s+presupuestal", r"\bcdp\b"]),
    ("rp", "Registro presupuestal (RP)", [r"registro\s+presupuestal", r"\bcrp\b"]),
    ("adjudicacion", "Acto de adjudicación / aceptación de oferta", [
        r"resolucion\s+de\s+adjudicacion", r"por\s+(la|medio\s+de\s+la)\s+cual\s+se\s+adjudica", r"aceptacion\s+de\s+(la\s+)?oferta", r"acto\s+de\s+adjudicacion"]),
    ("evaluacion", "Informe de evaluación de ofertas", [
        r"informe\s+(final\s+|preliminar\s+|definitivo\s+)?de\s+evaluacion", r"evaluacion\s+de\s+(las\s+)?(ofertas|propuestas)",
        r"verificacion\s+de\s+requisitos\s+habilitantes", r"informe\s+de\s+verificacion"]),
    ("justificacion_directa", "Justificación de contratación directa", [
        r"justificacion\s+de\s+(la\s+)?(contratacion|modalidad)", r"acto\s+administrativo\s+de\s+justificacion"]),
    ("idoneidad", "Certificado de idoneidad / insuficiencia de personal", [
        r"idoneidad", r"inexistencia\s+(o\s+insuficiencia\s+)?de\s+personal", r"insuficiencia\s+de\s+personal"]),
    ("adenda", "Adenda", [r"\badenda"]),
    ("pliego", "Pliego de condiciones / invitación", [
        r"pliego\s+de\s+condiciones", r"invitacion\s+publica", r"invitacion\s+a\s+(presentar|cotizar|ofertar)", r"proyecto\s+de\s+pliego",
        r"condiciones\s+de\s+la\s+invitacion"]),
    ("analisis_sector", "Análisis del sector / estudio de mercado", [
        r"analisis\s+del\s+sector", r"estudio\s+de\s+mercado", r"estudio\s+del\s+sector", r"analisis\s+de\s+precios"]),
    ("estudios_previos", "Estudios previos", [r"estudios?\s+(y\s+documentos\s+)?previos?", r"estudio\s+de\s+conveniencia", r"documentos?\s+previos?"]),
    ("contrato", "Contrato / minuta", [
        r"contrato\s+(de\s+\w+\s+)?(no\.?|n°|numero|nro)", r"minuta", r"clausulado", r"clausula\s+primera", r"contrato\s+de\s+(prestacion|obra|compraventa|suministro|consultoria|interventoria)"]),
    ("propuesta", "Propuesta / oferta", [r"\bpropuesta\b", r"\boferta\b", r"cotizacion"]),
    ("soportes_contratista", "Hoja de vida / soportes del contratista", [
        r"hoja\s+de\s+vida", r"formato\s+unico", r"\brut\b", r"certificado\s+de\s+existencia", r"camara\s+de\s+comercio", r"antecedentes"]),
]
TIPO_NOMBRE = {k: v for k, v, _ in TIPOS} | {"otro": "Otro documento"}
_TIPOS_RE = [(k, [re.compile(p) for p in pats]) for k, _, pats in TIPOS]


def clasificar(nombre: str, texto: str) -> str:
    fname = norm(re.sub(r"[_\-\.]+", " ", nombre or ""))
    for k, pats in _TIPOS_RE:
        if any(p.search(fname) for p in pats):
            return k
    head = norm((texto or "")[:2500])
    for k, pats in _TIPOS_RE:
        if any(p.search(head) for p in pats):
            return k
    return "otro"


# ---------------------------------------------------------------------------
# Utilidades de búsqueda
# ---------------------------------------------------------------------------

class Texto:
    """Texto de un documento con mapa de páginas para citar."""

    def __init__(self, doc: dict[str, Any]):
        self.doc = doc
        self.raw = ""
        self.offsets: list[int] = []
        for p in doc["paginas"]:
            self.offsets.append(len(self.raw))
            self.raw += p + "\n"
        self.n = norm(self.raw)

    def pagina(self, pos: int) -> int | None:
        if len(self.offsets) <= 1:
            return None
        return bisect.bisect_right(self.offsets, pos)

    def cita(self, start: int, end: int, margen: int = 120) -> dict[str, Any]:
        a = max(0, start - margen)
        b = min(len(self.raw), end + margen)
        frag = re.sub(r"\s+", " ", self.raw[a:b]).strip()
        return {"documento": self.doc["nombre"], "pagina": self.pagina(start),
                "fragmento": ("…" if a > 0 else "") + frag + ("…" if b < len(self.raw) else "")}


def parse_money(s: str) -> float | None:
    s = s.strip().replace(" ", "")
    s = re.sub(r"[^\d\.,]", "", s)
    if not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        th = "." if dec == "," else ","
        s = s.replace(th, "").replace(dec, ".")
    elif "." in s or "," in s:
        sep = "." if "." in s else ","
        parts = s.split(sep)
        if len(parts) > 2 or len(parts[-1]) == 3:
            s = s.replace(sep, "")
        else:
            s = s.replace(sep, ".")
    try:
        return float(s)
    except ValueError:
        return None


_MONEY = re.compile(r"\$\s*([\d][\d\.,\s]{2,22}\d)|(\d{1,3}(?:[\.,]\d{3}){2,5}(?:,\d{1,2})?)\s*(?:pesos|m/?cte|mcte|cop)")


def montos_cerca(t: Texto, frase: str, ventana: int = 260, minimo: float = 100_000) -> list[tuple[float, int, int]]:
    """Montos que aparecen poco después de una frase (p. ej. «presupuesto oficial»)."""
    out = []
    for m in re.finditer(frase, t.n):
        zona = t.raw[m.end(): m.end() + ventana]
        for mm in _MONEY.finditer(zona):
            v = parse_money(mm.group(1) or mm.group(2))
            if v and v >= minimo:
                out.append((v, m.start(), m.end() + mm.end()))
                break
    return out


_MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
          "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
_FECHA = re.compile(
    r"\b(\d{1,2})\s*(?:\(\d{1,2}\)\s*)?(?:de\s+|del?\s+mes\s+de\s+)?(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre)"
    r"\s+(?:de|del)\s+(?:dos\s+mil\s+[a-z]+\s*)?\(?(\d{4})\)?"
    r"|\b(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})\b|\b(\d{4})-(\d{2})-(\d{2})\b"
)
_NORMA_ANTES = re.compile(
    r"(decreto|ley|resolucion|sentencia|acuerdo|circular|ordenanza|concepto|codigo)(\s+[a-z]{1,3})?\s*(n[o°º]\.?\s*|numero\s*)?"
    r"[\d][\d\.\-]*\s*(de\s+|del\s+)?(\(\s*)?$")


def fechas(t: Texto, limite: int | None = None) -> list[tuple[date, int]]:
    out = []
    texto = t.n if limite is None else t.n[:limite]
    for m in _FECHA.finditer(texto):
        try:
            if m.group(2):
                d = date(int(m.group(3)), _MESES[m.group(2)], int(m.group(1)))
            elif m.group(4):
                d = date(int(m.group(6)), int(m.group(5)), int(m.group(4)))
            else:
                d = date(int(m.group(7)), int(m.group(8)), int(m.group(9)))
        except (ValueError, KeyError):
            continue
        if _NORMA_ANTES.search(texto[max(0, m.start() - 60): m.start()]):
            continue  # «Decreto 1082 del 26 de mayo de 2015» no es la fecha del documento
        out.append((d, m.start()))
    return out


def fecha_documento(t: Texto, minimo: date | None = None) -> tuple[date, int] | None:
    """Fecha de expedición probable: la indicada tras «fecha», o la primera del encabezado."""
    validas = [(d, p) for d, p in fechas(t) if (minimo is None or d >= minimo) and d <= date.today() + timedelta(days=60)]
    if not validas:
        return None
    for d, p in validas:
        if re.search(r"(fecha|expedicion|expide|elaboracion|suscri|firma)[^.\n]{0,40}$", t.n[max(0, p - 60): p]):
            return d, p
    head = [x for x in validas if x[1] < 3000]
    return (head or validas)[0]


def _to_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _money(v: float | None) -> str:
    return f"${(v or 0):,.0f}".replace(",", ".")


# ---------------------------------------------------------------------------
# Documentos esperados por modalidad
# ---------------------------------------------------------------------------

def documentos_esperados(contrato: dict[str, Any]) -> list[str]:
    mod = norm(contrato.get("modalidad_de_contratacion") or "")
    tipo = norm(f"{contrato.get('tipo_de_contrato') or ''} {contrato.get('objeto_del_contrato') or ''}")
    servicios = "prestacion de servicios" in tipo or "apoyo a la gestion" in tipo
    if "directa" in mod:
        esperados = ["estudios_previos", "cdp", "contrato"]
        esperados.append("idoneidad" if servicios else "justificacion_directa")
    elif "minima" in mod:
        esperados = ["estudios_previos", "cdp", "pliego", "evaluacion", "adjudicacion"]
    elif "especial" in mod:
        esperados = ["estudios_previos", "cdp", "contrato"]
    else:
        esperados = ["estudios_previos", "analisis_sector", "cdp", "pliego", "evaluacion", "adjudicacion", "contrato", "garantia"]
    inicio = _to_date(contrato.get("fecha_inicio")) or _to_date(contrato.get("fecha_de_firma"))
    if inicio and inicio <= date.today() - timedelta(days=45):
        esperados.append("informe_supervision")
    return esperados


# ---------------------------------------------------------------------------
# Verificaciones
# ---------------------------------------------------------------------------

def _h(codigo: str, titulo: str, severidad: str, detalle: str, evidencia: list[dict[str, Any]], norma: str, pregunta: str) -> dict[str, Any]:
    return {"codigo": codigo, "titulo": titulo, "severidad": severidad, "detalle": detalle,
            "evidencia": evidencia[:5], "norma": norma, "pregunta": pregunta, "origen": "automatico"}


MARCAS = ["microsoft", "windows", "office 365", "cisco", "hewlett", "hp", "dell", "lenovo", "apple", "macbook", "ipad", "iphone",
          "samsung", "epson", "canon", "xerox", "ricoh", "oracle", "sap", "autodesk", "autocad", "huawei", "hikvision", "dahua",
          "fortinet", "caterpillar", "komatsu", "john deere", "toyota", "chevrolet", "nissan", "mitsubishi", "hino", "kenworth",
          "mercedes benz", "volvo", "honda", "yamaha", "bosch", "makita", "dewalt", "stihl", "motorola", "kaspersky", "eset",
          "adobe", "intel", "amd", "nvidia", "logitech", "lg", "sony", "panasonic", "philips", "siemens", "schneider", "abb",
          "eternit", "corona", "argos", "cemex", "holcim", "pavco", "sika", "pintuco"]
_MARCA_RE = re.compile(r"\b(" + "|".join(re.escape(m) for m in sorted(MARCAS, key=len, reverse=True)) + r")\b")
_EQUIV = re.compile(r"equivalente|similar|o superior|de referencia|referencia|tipo\s|o mejor|homolog")
_SOPORTE = re.compile(r"registro fotografico|fotografia|evidencia|soporte|anexo|lista(do)? de asistencia|entregable|acta de recibo|"
                      r"medicion|cantidades|bitacora|planilla de asistencia|informe tecnico|muestra|ensayo|pruebas de laboratorio")


# 1.000.000 de SMMLV con un salario conservador (2024): por encima, el Decreto 1082 de 2015
# (art. 2.2.1.2.3.1.12) admite garantías de cumplimiento menores al 10 %.
_UMBRAL_GARANTIA_ESCALONADA = 1_000_000 * 1_300_000


def analizar(contrato: dict[str, Any], docs: list[dict[str, Any]]) -> dict[str, Any]:
    """Corre todas las verificaciones y devuelve hallazgos, faltantes y resumen."""
    for d in docs:
        if "tipo" not in d:
            d["tipo"] = clasificar(d["nombre"], "\n".join(d.get("paginas") or []))
        d["tipo_nombre"] = TIPO_NOMBRE.get(d["tipo"], d["tipo"])
    legibles = [d for d in docs if d.get("legible")]
    textos = {id(d): Texto(d) for d in legibles}
    por_tipo: dict[str, list[Texto]] = {}
    for d in legibles:
        por_tipo.setdefault(d["tipo"], []).append(textos[id(d)])

    hallazgos: list[dict[str, Any]] = []
    valor = contrato.get("valor_del_contrato") or 0
    firma = _to_date(contrato.get("fecha_de_firma"))
    inicio = _to_date(contrato.get("fecha_inicio"))
    min_fecha = (firma - timedelta(days=730)) if firma else None

    # 1. Presupuesto oficial / CDP inferiores al valor del contrato
    for t in por_tipo.get("estudios_previos", []) + por_tipo.get("pliego", []) + por_tipo.get("analisis_sector", []):
        for v, a, b in montos_cerca(t, r"presupuesto\s+oficial|valor\s+estimado\s+del\s+contrato|presupuesto\s+estimado"):
            if valor and valor > v * 1.001 and v >= valor * 0.2:
                hallazgos.append(_h(
                    "PRESUPUESTO_SUPERADO", "El contrato vale más que el presupuesto oficial", "alta",
                    f"SECOP II registra un valor de {_money(valor)}, pero «{t.doc['nombre']}» fija un presupuesto oficial de "
                    f"{_money(v)} ({(valor / v - 1):.0%} más). Las ofertas por encima del presupuesto oficial normalmente deben "
                    "rechazarse; si hubo una adición, debe existir el documento que la soporte.",
                    [t.cita(a, b)], "Ley 80 de 1993, art. 25 núm. 6 y 7 (planeación y disponibilidad presupuestal); Decreto 1082 de 2015, art. 2.2.1.1.2.1.1.",
                    "¿Por qué el valor del contrato supera el presupuesto oficial del proceso? Remitan la adición o el soporte presupuestal correspondiente."))
                break
    for t in por_tipo.get("cdp", []):
        montos = montos_cerca(t, r"valor|por\s+(la\s+suma|valor)\s+de|suma\s+de|\$", ventana=120)
        if montos and valor:
            v, a, b = max(montos)
            if valor > v * 1.001 and v >= valor * 0.1:
                hallazgos.append(_h(
                    "CDP_INSUFICIENTE", "El CDP no cubre el valor del contrato", "alta",
                    f"El certificado de disponibilidad presupuestal «{t.doc['nombre']}» ampara {_money(v)}, menos que el valor del "
                    f"contrato ({_money(valor)}). No se pueden asumir compromisos sin apropiación presupuestal suficiente.",
                    [t.cita(a, b)], "Decreto 111 de 1996, art. 71; Ley 80 de 1993, art. 25 núm. 6.",
                    "Remitan todos los CDP y registros presupuestales que amparan el valor total del contrato."))

    # 2. Valor del contrato en el documento distinto del registrado
    for t in por_tipo.get("contrato", [])[:3]:
        montos = montos_cerca(t, r"valor\s+(total\s+)?del\s+(presente\s+)?contrato|valor\s+total|por\s+la\s+suma\s+de")
        if montos and valor:
            v, a, b = montos[0]
            if abs(v - valor) / max(valor, 1) > 0.10:
                hallazgos.append(_h(
                    "VALOR_DISTINTO", "El valor escrito en el contrato no coincide con SECOP II", "media",
                    f"El documento «{t.doc['nombre']}» indica {_money(v)} y SECOP II registra {_money(valor)}. Puede ser un error de "
                    "registro, una modificación no publicada o un documento que no corresponde.",
                    [t.cita(a, b)], "Decreto 1082 de 2015, art. 2.2.1.1.1.7.1 (publicidad en el SECOP).",
                    "¿Cuál es el valor real del contrato y qué documento explica la diferencia con lo publicado en SECOP II?"))

    # 3. Adiciones mayores al 50 % y prórrogas sucesivas
    mods = por_tipo.get("modificacion", [])
    if mods and valor:
        adiciones, evid = 0.0, []
        for t in mods:
            for v, a, b in montos_cerca(t, r"adicion(ar|a)?\s+(en\s+)?(el\s+)?(valor|la\s+suma)|adicionar\s+el\s+contrato|valor\s+de\s+la\s+adicion", ventana=200):
                adiciones += v
                evid.append(t.cita(a, b))
        if adiciones > valor * 0.5:
            especial = "regimen especial" in norm(contrato.get("modalidad_de_contratacion") or "")
            hallazgos.append(_h(
                "ADICIONES_MAYORES_50", "Adiciones por más del 50 % del valor inicial", "media" if especial else "alta",
                f"Las modificaciones suman adiciones por {_money(adiciones)}, el {adiciones / valor:.0%} del valor registrado "
                f"({_money(valor)}). La ley prohíbe adicionar más del 50 % del valor inicial, expresado en salarios mínimos"
                + (". Esta entidad contrata por régimen especial: el límite de la Ley 80 no le aplica directamente; "
                   "revisa lo que diga su manual de contratación." if especial else
                   ". Si el valor registrado ya incluye adiciones, el porcentaje real sobre el valor inicial es mayor."),
                evid, "Ley 80 de 1993, art. 40 parágrafo.",
                "Remitan todas las adiciones con su justificación técnica, el CDP de cada una y el valor inicial del contrato."))
    if len(mods) >= 2:
        hallazgos.append(_h(
            "MODIFICACIONES_SUCESIVAS", f"{len(mods)} modificaciones (otrosíes, adiciones o prórrogas)", "media",
            "Varias modificaciones al mismo contrato pueden indicar fallas de planeación o que se está ampliando el contrato "
            "en lugar de hacer un nuevo proceso competitivo.",
            [t.cita(0, min(200, len(t.raw)), 0) for t in mods],
            "Ley 80 de 1993, art. 25 núm. 7 y 12 (planeación).",
            "¿Qué hechos imprevisibles justificaron cada modificación y por qué no se previeron en los estudios previos?"))

    # 4. Anticipo o pago anticipado superior al 50 %
    for t in por_tipo.get("contrato", []) + por_tipo.get("pliego", []) + por_tipo.get("estudios_previos", []) + mods:
        for m in re.finditer(r"(anticipo|pago\s+anticipado)[^.%]{0,160}?(\d{1,3}(?:[\.,]\d+)?)\s*%", t.n):
            pct = float(m.group(2).replace(",", "."))
            if 50 < pct <= 100:
                hallazgos.append(_h(
                    "ANTICIPO_EXCESIVO", "Anticipo o pago anticipado mayor al 50 %", "alta",
                    f"«{t.doc['nombre']}» pacta un {m.group(1)} del {pct:g} %. En los contratos estatales el anticipo o pago "
                    "anticipado no puede superar el 50 % del valor.",
                    [t.cita(m.start(), m.end())], "Ley 80 de 1993, art. 40 parágrafo; Ley 1474 de 2011, art. 91 (fiducia para anticipos).",
                    "¿Cuánto se giró por anticipo, cuándo, y en qué fiducia o patrimonio autónomo se manejó?"))
                break

    # 5. Garantía de cumplimiento por debajo del 10 %
    for t in por_tipo.get("pliego", []) + por_tipo.get("estudios_previos", []) + por_tipo.get("contrato", []) + por_tipo.get("garantia", []):
        for m in re.finditer(r"(amparo\s+de\s+)?cumplimiento[^.%]{0,120}?(\d{1,2}(?:[\.,]\d+)?)\s*%\s*(del\s+valor|de\s+el\s+valor|del\s+contrato)", t.n):
            pct = float(m.group(2).replace(",", "."))
            if pct < 10 and not (valor and valor > _UMBRAL_GARANTIA_ESCALONADA):
                hallazgos.append(_h(
                    "GARANTIA_INSUFICIENTE", "Garantía de cumplimiento por debajo del 10 %", "media",
                    f"«{t.doc['nombre']}» fija el amparo de cumplimiento en {pct:g} % del valor del contrato; la norma exige "
                    "al menos el 10 % (solo los contratos de más de 1.000.000 de salarios mínimos admiten porcentajes menores).",
                    [t.cita(m.start(), m.end())], "Decreto 1082 de 2015, art. 2.2.1.2.3.1.12.",
                    "Remitan la garantía única aprobada (póliza) y el acta de aprobación."))
                break

    # 6. Marcas sin «o equivalente»
    marcas_ev = []
    for t in por_tipo.get("pliego", []) + por_tipo.get("estudios_previos", []) + por_tipo.get("analisis_sector", []) + por_tipo.get("adenda", []):
        vistas = set()
        for m in _MARCA_RE.finditer(t.n):
            marca = m.group(1)
            if marca in vistas:
                continue
            zona = t.n[max(0, m.start() - 160): m.end() + 200]
            if not _EQUIV.search(zona):
                vistas.add(marca)
                marcas_ev.append(t.cita(m.start(), m.end(), 90))
    if marcas_ev:
        hallazgos.append(_h(
            "MARCA_SIN_EQUIVALENTE", "Se piden marcas específicas sin «o equivalente»", "media",
            "Las especificaciones mencionan marcas comerciales sin admitir productos equivalentes, lo que puede dejar por "
            "fuera a otros proveedores y favorecer a quien distribuye esa marca.",
            marcas_ev, "Ley 80 de 1993, art. 24 y 25 (transparencia y selección objetiva); Ley 1150 de 2007, art. 5.",
            "¿Por qué se exigió esa marca en particular y se admitieron productos equivalentes? Remitan el estudio de mercado."))

    # 7. Requisitos habilitantes posiblemente desproporcionados
    req_ev = []
    for t in por_tipo.get("pliego", []) + por_tipo.get("estudios_previos", []) + por_tipo.get("adenda", []):
        for m in re.finditer(r"experiencia[^.]{0,200}?\b(\d{1,2})\s*(\(\d{1,2}\)\s*)?anos", t.n):
            if int(m.group(1)) >= 10:
                req_ev.append(t.cita(m.start(), m.end(), 60))
        for m in re.finditer(r"experiencia[^.]{0,250}?(\d{3,4})\s*%\s*(del|de\s+el)\s+(valor\s+del\s+)?presupuesto", t.n):
            if int(m.group(1)) >= 200:
                req_ev.append(t.cita(m.start(), m.end(), 60))
        for m in re.finditer(r"(indice\s+de\s+)?liquidez[^.]{0,60}?(mayor|superior|igual)[^.\d]{0,30}(\d+(?:[\.,]\d+)?)", t.n):
            if float(m.group(3).replace(",", ".")) >= 3:
                req_ev.append(t.cita(m.start(), m.end(), 60))
        for m in re.finditer(r"(nivel\s+de\s+)?endeudamiento[^.]{0,60}?(menor|inferior|igual)[^.\d]{0,30}(\d+(?:[\.,]\d+)?)\s*%", t.n):
            if float(m.group(3).replace(",", ".")) <= 30:
                req_ev.append(t.cita(m.start(), m.end(), 60))
        for m in re.finditer(r"capital\s+de\s+trabajo[^.]{0,120}?(\d{3})\s*%", t.n):
            if int(m.group(1)) >= 100:
                req_ev.append(t.cita(m.start(), m.end(), 60))
        for m in re.finditer(r"(domicilio|sede|oficina|establecimiento\s+de\s+comercio)[^.]{0,60}?(en\s+el|en\s+la|dentro\s+del)\s+(municipio|ciudad|departamento|distrito)", t.n):
            if "mipyme" in t.n[max(0, m.start() - 300): m.end() + 300]:
                continue  # limitar a Mipyme del lugar de ejecución es legal (Decreto 1082 de 2015, art. 2.2.1.2.4.2.3)
            req_ev.append(t.cita(m.start(), m.end(), 80))
    if req_ev:
        hallazgos.append(_h(
            "REQUISITOS_RESTRICTIVOS", "Requisitos que podrían restringir la competencia", "media",
            "Se encontraron exigencias altas de experiencia, indicadores financieros o domicilio. Si no guardan proporción "
            "con el valor y la complejidad del contrato, pueden limitar la competencia y estar hechas a la medida de un oferente. "
            "Exigir domicilio local solo es válido cuando la convocatoria se limita a Mipyme del lugar de ejecución.",
            req_ev, "Ley 1150 de 2007, art. 5 num. 1 (requisitos habilitantes «adecuados y proporcionales» a la naturaleza y "
            "el valor del contrato); Decreto 1082 de 2015, art. 2.2.1.2.4.2.3 (limitación territorial solo para Mipyme).",
            "¿Qué análisis justificó cada requisito habilitante (experiencia, indicadores financieros, domicilio)? Remitan el análisis del sector."))

    # 8. Proponente único y rechazos
    for t in por_tipo.get("evaluacion", []) + por_tipo.get("adjudicacion", []):
        m = re.search(r"unico\s+(proponente|oferente)|unica\s+(oferta|propuesta)|se\s+(recibio|presento|allego)\s+(una|un|1)\s*(\(1\)\s*)?(sola\s+)?(oferta|propuesta)", t.n)
        if m:
            hallazgos.append(_h(
                "PROPONENTE_UNICO", "Solo se presentó una oferta", "media",
                "La ley permite adjudicar con una sola oferta si cumple el pliego, pero un proceso con un único proponente no "
                "tuvo competencia real. Es necesario verificar si los requisitos o los plazos desestimularon la participación "
                "de otros interesados.",
                [t.cita(m.start(), m.end())], "Decreto 1082 de 2015, art. 2.2.1.1.2.2.6 (adjudicación con oferta única); "
                "Ley 1150 de 2007, art. 5 num. 1; Ley 80 de 1993, art. 24.",
                "¿Cuántos interesados descargaron el pliego o hicieron observaciones, y por qué solo hubo una oferta?"))
            break
    for t in por_tipo.get("evaluacion", []):
        rech = list(re.finditer(r"\b(rechaz\w*|no\s+habilitad\w*|no\s+cumple)\b", t.n))
        if len(rech) >= 3:
            hallazgos.append(_h(
                "OFERTAS_RECHAZADAS", f"Varias ofertas rechazadas o no habilitadas ({len(rech)} menciones)", "media",
                "Cuando se descartan varias ofertas y queda una sola, hay que verificar que los motivos no hayan sido requisitos "
                "formales que se podían subsanar.",
                [t.cita(m.start(), m.end(), 100) for m in rech[:4]],
                "Ley 1150 de 2007, art. 5 parágrafo 1 (requisitos que no otorgan puntaje son subsanables).",
                "¿Se pidió a los oferentes subsanar antes de rechazarlos? Remitan los requerimientos y respuestas."))

    # 9. Fechas incoherentes
    if firma:
        for tipo, nombre in (("estudios_previos", "Los estudios previos"), ("cdp", "El CDP"), ("analisis_sector", "El análisis del sector")):
            for t in por_tipo.get(tipo, []):
                fd = fecha_documento(t, min_fecha)
                if fd and fd[0] > firma + timedelta(days=1):
                    hallazgos.append(_h(
                        "PLANEACION_POSTERIOR", f"{nombre} tienen fecha posterior a la firma del contrato", "alta",
                        f"«{t.doc['nombre']}» tiene fecha {fd[0].isoformat()} y el contrato se firmó el {firma.isoformat()}. "
                        "Los documentos de planeación y presupuesto deben existir antes de contratar; si se elaboraron después, "
                        "pudieron hacerse solo para «legalizar» el contrato.",
                        [t.cita(fd[1], fd[1] + 20)],
                        "Ley 80 de 1993, art. 25 núm. 7 y 12; Decreto 111 de 1996, art. 71; Decreto 1082 de 2015, art. 2.2.1.1.2.1.1.",
                        "¿En qué fecha se elaboraron y aprobaron los estudios previos y se expidió el CDP? Remitan la trazabilidad en SECOP II."))
        for t in por_tipo.get("acta_inicio", []):
            fd = fecha_documento(t, min_fecha)
            if fd and fd[0] < firma:
                hallazgos.append(_h(
                    "INICIO_ANTES_DE_FIRMA", "El acta de inicio es anterior a la firma del contrato", "alta",
                    f"El acta de inicio tiene fecha {fd[0].isoformat()} y el contrato se firmó el {firma.isoformat()}. "
                    "Ejecutar antes de perfeccionar el contrato es irregular.",
                    [t.cita(fd[1], fd[1] + 20)], "Ley 80 de 1993, art. 41; Ley 1150 de 2007, art. 23.",
                    "¿Desde qué fecha se ejecutó realmente el objeto del contrato?"))
    ref_inicio = inicio or firma
    if ref_inicio:
        for t in por_tipo.get("garantia", []):
            fd = fecha_documento(t, min_fecha)
            if fd and fd[0] > ref_inicio + timedelta(days=5):
                hallazgos.append(_h(
                    "GARANTIA_TARDIA", "La garantía es posterior al inicio de la ejecución", "media",
                    f"«{t.doc['nombre']}» tiene fecha {fd[0].isoformat()} y la ejecución inició el {ref_inicio.isoformat()}. "
                    "La garantía debe estar aprobada antes de iniciar.",
                    [t.cita(fd[1], fd[1] + 20)], "Ley 80 de 1993, art. 41; Decreto 1082 de 2015, art. 2.2.1.2.3.1.1 y ss.",
                    "¿En qué fecha se aprobó la garantía y en qué fecha inició realmente la ejecución?"))
        for t in por_tipo.get("informe_supervision", []):
            fd = fecha_documento(t, min_fecha)
            if fd and fd[0] < ref_inicio - timedelta(days=1):
                hallazgos.append(_h(
                    "INFORME_ANTES_DE_INICIO", "Informe de supervisión con fecha anterior al inicio", "media",
                    f"«{t.doc['nombre']}» tiene fecha {fd[0].isoformat()}, antes del inicio ({ref_inicio.isoformat()}).",
                    [t.cita(fd[1], fd[1] + 20)], "Ley 1474 de 2011, arts. 83 y 84 (deberes del supervisor).",
                    "¿A qué periodo de ejecución corresponde cada informe de supervisión?"))

    # 10. Informes de supervisión copiados y «a satisfacción» sin soportes
    informes = por_tipo.get("informe_supervision", []) + por_tipo.get("acta_liquidacion", [])
    sin_soporte = []
    for t in informes:
        m = re.search(r"a\s+entera\s+satisfaccion|a\s+satisfaccion|cumplio\s+(a\s+cabalidad|con\s+(el|la|las|los)\s+(objeto|obligaciones))", t.n)
        if m and not _SOPORTE.search(t.n):
            sin_soporte.append(t.cita(m.start(), m.end()))
    if sin_soporte:
        hallazgos.append(_h(
            "SATISFACCION_SIN_SOPORTE", "Se certifica cumplimiento «a satisfacción» sin soportes", "media",
            "El informe o acta certifica el cumplimiento, pero no se observan evidencias (fotografías, entregables, mediciones, "
            "listas de asistencia, facturas). El supervisor debe verificar y documentar la ejecución real antes de autorizar pagos.",
            sin_soporte, "Ley 1474 de 2011, arts. 83 y 84; Ley 80 de 1993, art. 26.",
            "Remitan los soportes de cumplimiento (entregables, registros fotográficos, mediciones) que respaldan cada pago."))
    sup = por_tipo.get("informe_supervision", [])
    if len(sup) >= 2:
        sims = []
        for i in range(len(sup)):
            for j in range(i + 1, len(sup)):
                s = similitud(sup[i].n, sup[j].n)
                if s >= 0.85:
                    sims.append((s, sup[i], sup[j]))
        if sims:
            sims.sort(key=lambda x: -x[0])
            hallazgos.append(_h(
                "INFORMES_COPIADOS", "Informes de supervisión prácticamente idénticos", "alta" if len(sims) >= 2 else "media",
                "Hay informes de periodos distintos con el mismo texto (" + ", ".join(
                    f"«{a.doc['nombre']}» y «{b.doc['nombre']}»: {s:.0%} igual" for s, a, b in sims[:3]) +
                "). Un informe copiado sugiere que la supervisión no verificó lo ejecutado en cada periodo.",
                [{"documento": f"{a.doc['nombre']} / {b.doc['nombre']}", "pagina": None, "fragmento": f"Similitud del texto: {s:.0%}"}
                 for s, a, b in sims[:5]],
                "Ley 1474 de 2011, arts. 83 y 84 (responsabilidad del supervisor).",
                "¿Cómo verificó el supervisor el avance de cada periodo? Remitan los soportes de cada informe."))

    # 11. El contratista registrado no aparece en el contrato
    doc_prov = re.sub(r"\D", "", contrato.get("documento_proveedor") or "")
    if len(doc_prov) >= 6:
        for t in por_tipo.get("contrato", [])[:1]:
            digitos = re.sub(r"\D", "", t.raw)
            if doc_prov[:9] not in digitos:
                hallazgos.append(_h(
                    "CONTRATISTA_NO_COINCIDE", "El documento del contratista registrado no aparece en el contrato", "baja",
                    f"El NIT/cédula {contrato.get('documento_proveedor')} que figura en SECOP II no se encontró en «{t.doc['nombre']}». "
                    "Puede tratarse de otro documento o de un error de registro.",
                    [t.cita(0, min(160, len(t.raw)), 0)], "Decreto 1082 de 2015, art. 2.2.1.1.1.7.1.",
                    "Confirmen la identificación del contratista y remitan el contrato firmado."))

    # 12. Documentos que no se pudieron leer
    ilegibles = [d for d in docs if not d.get("legible")]
    if ilegibles:
        hallazgos.append(_h(
            "DOCUMENTOS_NO_LEIDOS", f"{len(ilegibles)} documento(s) no se pudieron leer automáticamente", "baja",
            "Son escaneos, imágenes o formatos no soportados. Revísalos a mano o usa el análisis con IA, que sí lee escaneos.",
            [{"documento": d["nombre"], "pagina": None, "fragmento": d.get("nota") or ""} for d in ilegibles],
            "", ""))

    # Documentos esperados que no aparecen
    tipos_presentes = {d["tipo"] for d in docs}
    faltantes = [TIPO_NOMBRE[t] for t in documentos_esperados(contrato) if t not in tipos_presentes]
    if "adjudicacion" in documentos_esperados(contrato) and "contrato" in tipos_presentes and "minima" in norm(contrato.get("modalidad_de_contratacion") or ""):
        faltantes = [f for f in faltantes if f != TIPO_NOMBRE["adjudicacion"]]  # en mínima cuantía la aceptación es el contrato
    if faltantes and docs:
        criticos = {TIPO_NOMBRE["estudios_previos"], TIPO_NOMBRE["cdp"], TIPO_NOMBRE["informe_supervision"]}
        hallazgos.append(_h(
            "DOCUMENTOS_FALTANTES", "Documentos que deberían existir y no están entre los revisados", "media" if criticos & set(faltantes) else "baja",
            "Según la modalidad del contrato deberían existir estos documentos: " + "; ".join(faltantes) + ". Si tampoco están "
            "publicados en SECOP II, la entidad pudo incumplir el deber de publicidad, y deben requerirse a la entidad.",
            [], "Decreto 1082 de 2015, art. 2.2.1.1.1.7.1 (publicar en SECOP dentro de los 3 días siguientes a su expedición); Ley 1712 de 2014, art. 9 lit. e) y art. 10.",
            "Remitan copia de: " + "; ".join(faltantes) + ", e indiquen la fecha en que se publicaron en SECOP II."))

    orden = {"alta": 0, "media": 1, "baja": 2}
    hallazgos.sort(key=lambda h: orden[h["severidad"]])
    sev = [h["severidad"] for h in hallazgos if h["codigo"] not in ("DOCUMENTOS_NO_LEIDOS",)]
    nivel = "alto" if "alta" in sev else "medio" if "media" in sev else "bajo"
    n_alta, n_media = sev.count("alta"), sev.count("media")
    resumen = (f"Se revisaron {len(docs)} documento(s) ({len(legibles)} legibles). "
               + (f"Se encontraron {n_alta} hallazgo(s) de severidad alta y {n_media} de severidad media."
                  if (n_alta or n_media) else "No se encontraron irregularidades con las verificaciones automáticas.")
               + " Verifica cada cita en el documento original antes de usarla.")
    return {"nivel": nivel, "resumen": resumen, "hallazgos": hallazgos, "faltantes": faltantes,
            "documentos": [resumen_documento(d) for d in docs]}


def resumen_documento(d: dict[str, Any]) -> dict[str, Any]:
    return {"nombre": d["nombre"], "tipo": d.get("tipo"), "tipo_nombre": d.get("tipo_nombre"), "paginas": len(d.get("paginas") or []),
            "caracteres": sum(len(p) for p in d.get("paginas") or []), "legible": bool(d.get("legible")), "nota": d.get("nota"),
            "bytes": d.get("bytes"), "adjuntar": bool(d.get("binario")), "ocr": bool(d.get("ocr"))}


def _shingles(s: str, k: int = 5) -> set[int]:
    words = re.findall(r"[a-z]{3,}", s)
    return {hash(" ".join(words[i:i + k])) for i in range(max(0, len(words) - k + 1))}


def similitud(a: str, b: str) -> float:
    sa, sb = _shingles(a), _shingles(b)
    if len(sa) < 20 or len(sb) < 20:
        return 0.0
    return len(sa & sb) / len(sa | sb)


# ---------------------------------------------------------------------------
# Almacenamiento
# ---------------------------------------------------------------------------

def init_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS revisiones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            id_contrato TEXT NOT NULL,
            creado TEXT, actualizado TEXT,
            nivel TEXT, resumen TEXT,
            documentos_json TEXT, hallazgos_json TEXT, faltantes_json TEXT, fuentes_json TEXT,
            ia_estado TEXT DEFAULT 'no_solicitada', ia_json TEXT, ia_error TEXT, ia_modelo TEXT, ia_costo_usd REAL
        );
        CREATE INDEX IF NOT EXISTS idx_revisiones_contrato ON revisiones(id_contrato, id);
        CREATE TABLE IF NOT EXISTS revision_textos (
            revision_id INTEGER, indice INTEGER, nombre TEXT, tipo TEXT, paginas_json TEXT, media_type TEXT, binario BLOB,
            PRIMARY KEY (revision_id, indice)
        );
        """
    )
    columnas = {r[1] for r in conn.execute("PRAGMA table_info(revision_textos)")}
    if "sha256" not in columnas:  # huella del archivo original, para los pantallazos
        conn.execute("ALTER TABLE revision_textos ADD COLUMN sha256 TEXT")


def _now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def guardar(conn: sqlite3.Connection, id_contrato: str, resultado: dict[str, Any], docs: list[dict[str, Any]],
            fuentes: list[str], ia_estado: str = "no_solicitada") -> int:
    init_tables(conn)
    cur = conn.execute(
        """INSERT INTO revisiones (id_contrato, creado, actualizado, nivel, resumen, documentos_json, hallazgos_json,
                                   faltantes_json, fuentes_json, ia_estado)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (id_contrato, _now(), _now(), resultado["nivel"], resultado["resumen"], json.dumps(resultado["documentos"], ensure_ascii=False),
         json.dumps(resultado["hallazgos"], ensure_ascii=False), json.dumps(resultado["faltantes"], ensure_ascii=False),
         json.dumps(fuentes, ensure_ascii=False), ia_estado),
    )
    rid = int(cur.lastrowid)
    import capturas

    for d in docs:
        if d.get("_original") and not d.get("sha256"):
            d["sha256"] = capturas.guardar_original(d["_original"])
    conn.executemany(
        "INSERT INTO revision_textos (revision_id, indice, nombre, tipo, paginas_json, media_type, binario, sha256) "
        "VALUES (?,?,?,?,?,?,?,?)",
        [(rid, i, d["nombre"], d.get("tipo"), json.dumps(d.get("paginas") or [], ensure_ascii=False), d.get("media_type"),
          d.get("binario"), d.get("sha256")) for i, d in enumerate(docs)],
    )
    return rid


def cargar_documentos(conn: sqlite3.Connection, rid: int) -> list[dict[str, Any]]:
    init_tables(conn)
    docs = []
    for r in conn.execute("SELECT * FROM revision_textos WHERE revision_id = ? ORDER BY indice", (rid,)):
        paginas = json.loads(r["paginas_json"] or "[]")
        docs.append({"nombre": r["nombre"], "tipo": r["tipo"], "tipo_nombre": TIPO_NOMBRE.get(r["tipo"], r["tipo"]),
                     "paginas": paginas, "legible": sum(len(p.strip()) for p in paginas) > 20 and r["binario"] is None,
                     "media_type": r["media_type"], "binario": r["binario"],
                     "sha256": r["sha256"] if "sha256" in r.keys() else None})
    return docs


def originales(conn: sqlite3.Connection, rid: int) -> list[dict[str, Any]]:
    """Nombre y huella de los archivos originales guardados de una revisión (para los pantallazos)."""
    init_tables(conn)
    return [{"nombre": r["nombre"], "sha256": r["sha256"]}
            for r in conn.execute("SELECT nombre, sha256 FROM revision_textos WHERE revision_id = ? ORDER BY indice", (rid,))]


def archivo(conn: sqlite3.Connection, rid: int, indice: int) -> tuple[str, str | None, bytes] | None:
    """Archivo original guardado (escaneos e imágenes), para adjuntarlo en claude.ai."""
    r = conn.execute("SELECT nombre, media_type, binario FROM revision_textos WHERE revision_id = ? AND indice = ?",
                     (rid, indice)).fetchone()
    return (r["nombre"], r["media_type"], r["binario"]) if r and r["binario"] is not None else None


def actualizar_ia(conn: sqlite3.Connection, rid: int, estado: str, data: dict[str, Any] | None = None,
                  error: str | None = None, modelo: str | None = None, costo: float | None = None) -> None:
    conn.execute(
        "UPDATE revisiones SET ia_estado = ?, ia_json = COALESCE(?, ia_json), ia_error = ?, ia_modelo = COALESCE(?, ia_modelo), "
        "ia_costo_usd = COALESCE(?, ia_costo_usd), actualizado = ? WHERE id = ?",
        (estado, json.dumps(data, ensure_ascii=False) if data is not None else None, error, modelo, costo, _now(), rid),
    )


def _row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    for k in ("documentos", "hallazgos", "faltantes", "fuentes"):
        d[k] = json.loads(d.pop(f"{k}_json") or "[]")
    d["ia"] = json.loads(d.pop("ia_json")) if d.get("ia_json") else None
    return d


def obtener(conn: sqlite3.Connection, rid: int) -> dict[str, Any] | None:
    init_tables(conn)
    r = conn.execute("SELECT * FROM revisiones WHERE id = ?", (rid,)).fetchone()
    return _row(r) if r else None


def listar(conn: sqlite3.Connection, id_contrato: str) -> list[dict[str, Any]]:
    init_tables(conn)
    return [_row(r) for r in conn.execute("SELECT * FROM revisiones WHERE id_contrato = ? ORDER BY id DESC LIMIT 20", (id_contrato,))]


def ultimas(conn: sqlite3.Connection, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Última revisión de cada contrato (para integrarla a los casos y a las peticiones)."""
    init_tables(conn)
    ids = list(ids)
    out: dict[str, dict[str, Any]] = {}
    for i in range(0, len(ids), 900):
        chunk = ids[i:i + 900]
        for r in conn.execute(
            f"""SELECT * FROM revisiones WHERE id IN (
                    SELECT MAX(id) FROM revisiones WHERE id_contrato IN ({','.join('?' * len(chunk))}) GROUP BY id_contrato)""",
            chunk,
        ):
            out[r["id_contrato"]] = _row(r)
    return out


def hallazgos_finales(rev: dict[str, Any]) -> list[dict[str, Any]]:
    """Hallazgos para usar en documentos: los de la IA si existen (ya verificados), si no los automáticos relevantes."""
    ia = rev.get("ia") or {}
    if rev.get("ia_estado") == "listo" and ia:
        out = []
        for h in ia.get("hallazgos", []):
            evidencia = h.get("evidencia") or []
            # Las citas que no aparecen en los documentos no van a una petición; si ninguna aparece, el hallazgo tampoco.
            buenas = [e for e in evidencia if e.get("verificada") is not False]
            if evidencia and not buenas:
                continue
            out.append({"titulo": h["titulo"], "severidad": h["severidad"], "detalle": h["descripcion"], "norma": h.get("norma", ""),
                        "pregunta": h.get("pregunta", ""), "origen": "ia",
                        "evidencia": [{"documento": e["documento"], "pagina": e.get("pagina"), "fragmento": e["cita"],
                                       "verificada": e.get("verificada")} for e in buenas]})
        return out
    return [h for h in rev.get("hallazgos", []) if h["severidad"] in ("alta", "media") and h["codigo"] != "DOCUMENTOS_NO_LEIDOS"]
