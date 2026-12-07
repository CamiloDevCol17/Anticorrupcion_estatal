"""Pantallazos de las citas y denuncia escrita en primera persona."""
import copy
import io
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

import capturas  # noqa: E402
import denuncia  # noqa: E402
import ocr  # noqa: E402
import revision  # noqa: E402
import revision_ia  # noqa: E402
from docs_fixture import make_docx, make_pdf  # noqa: E402
from test_lote_denuncia import CONTRATO_MED, _pdf_escaneado  # noqa: E402
from test_revision import RESPUESTA_IA, expediente_irregular  # noqa: E402

pytest.importorskip("pypdfium2")
pytest.importorskip("PIL")


def _docs_con_originales():
    docs = []
    for nombre, data in expediente_irregular():
        for d in revision.extract(nombre, data):
            original = d.pop("_original", None)
            d["sha256"] = capturas.guardar_original(original) if original else None
            docs.append(d)
    return docs


def _jpeg(img: bytes) -> tuple[int, int]:
    from PIL import Image

    im = Image.open(io.BytesIO(img))
    assert im.format == "JPEG"
    return im.size


def test_guarda_y_lee_el_original_verificando_la_huella():
    data = make_pdf(["ORIGINAL DE PRUEBA"])
    sha = capturas.guardar_original(data)
    assert sha and len(sha) == 64 and capturas.leer_original(sha) == data
    assert capturas.guardar_original(data) == sha  # mismo contenido, mismo archivo
    assert capturas.leer_original("0" * 64) is None and capturas.leer_original("../../etc/passwd") is None


def test_pantallazo_de_una_cita_en_pdf_con_texto():
    sha = capturas.guardar_original(make_pdf([
        "ESTUDIOS PREVIOS\nNecesidad: dotar las sedes de computadores.",
        "Especificaciones tecnicas\nPresupuesto oficial: $ 100.000.000 incluido IVA.\nPlazo: seis meses.",
    ]))
    docs = [{"nombre": "estudios_previos.pdf", "sha256": sha}]
    res = capturas.para_evidencia(docs, "Estudios_Previos.PDF", None, "Presupuesto oficial: $ 100.000.000 incluido IVA")
    assert res and res["pagina"] == 2 and res["documento"] == "estudios_previos.pdf"
    ancho, alto = _jpeg(res["imagen"])
    assert ancho > 200 and alto < 600  # recorte de la zona, no la página entera
    # La página indicada se prueba primero, pero si está mal igual se encuentra
    assert capturas.para_evidencia(docs, "estudios_previos.pdf", "1", "presupuesto oficial 100.000.000")["pagina"] == 2
    assert capturas.para_evidencia(docs, "estudios_previos.pdf", None, "texto que no esta en el documento") is None
    assert capturas.para_evidencia(docs, "otro.pdf", None, "Presupuesto oficial") is None


@pytest.mark.skipif(not ocr.disponible(), reason="Tesseract no está instalado")
def test_pantallazo_de_una_cita_en_un_escaneo():
    sha = capturas.guardar_original(_pdf_escaneado(
        "ACTA DE RECIBO A SATISFACCION\nEl supervisor recibe los bienes del contrato\nValor pagado: 150.000.000 pesos"))
    res = capturas.para_evidencia([{"nombre": "acta.pdf", "sha256": sha}], "acta.pdf", "1",
                                  "El supervisor recibe los bienes del contrato")
    assert res and res["pagina"] == 1
    _jpeg(res["imagen"])


def test_sin_pantallazo_para_word_o_sin_original(monkeypatch):
    sha = capturas.guardar_original(make_docx(["El proponente deberá acreditar domicilio en el municipio."]))
    assert capturas.para_evidencia([{"nombre": "pliego.docx", "sha256": sha}], "pliego.docx", None, "acreditar domicilio") is None
    assert capturas.para_evidencia([{"nombre": "pliego.docx", "sha256": None}], "pliego.docx", None, "acreditar") is None
    monkeypatch.setenv("VIGIA_GUARDAR_ORIGINALES", "0")
    assert capturas.guardar_original(b"%PDF-1.4 algo") is None


def test_revision_guarda_la_huella_de_los_originales():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE revision_textos (revision_id INTEGER, indice INTEGER, nombre TEXT, tipo TEXT, "
                 "paginas_json TEXT, media_type TEXT, binario BLOB)")  # tabla de una versión anterior
    revision.init_tables(conn)
    assert "sha256" in [r[1] for r in conn.execute("PRAGMA table_info(revision_textos)")]
    docs = []
    for nombre, data in expediente_irregular():
        docs.extend(revision.extract(nombre, data))
    res = revision.analizar(dict(CONTRATO_MED), docs)
    rid = revision.guardar(conn, CONTRATO_MED["id_contrato"], res, docs, ["subida"])
    huellas = {d["nombre"]: d["sha256"] for d in revision.originales(conn, rid)}
    assert huellas["estudios_previos.pdf"] and huellas["escaneo_poliza.pdf"]
    assert huellas["contrato.docx"] is None  # de Word no hay pantallazo: no se guarda el original
    assert capturas.leer_original(huellas["estudios_previos.pdf"]).startswith(b"%PDF")
    assert {d["nombre"]: d["sha256"] for d in revision.cargar_documentos(conn, rid)} == huellas


def _texto_pdf(contenido: bytes) -> tuple[str, int]:
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    doc = pdfium.PdfDocument(contenido)
    texto, imagenes = [], 0
    for pagina in doc:
        texto.append(pagina.get_textpage().get_text_range())
        imagenes += sum(1 for o in pagina.get_objects() if o.type == raw.FPDF_PAGEOBJ_IMAGE)
    return "\n".join(texto), imagenes


def test_denuncia_pdf_en_primera_persona_con_pantallazos():
    pytest.importorskip("fpdf")
    docs = _docs_con_originales()
    res = revision.analizar(CONTRATO_MED, docs)
    rev = {"id": 7, "hallazgos": res["hallazgos"], "resumen": res.get("resumen"), "nivel": res["nivel"], "faltantes": [],
           "ia_estado": "listo", "ia": revision_ia.verificar_citas(copy.deepcopy(RESPUESTA_IA), docs),
           "documentos": [revision.resumen_documento(d) for d in docs]}
    ctx = denuncia.contexto(dict(CONTRATO_MED, nombre_entidad="ALCALDIA DE MEDELLIN"), [], rev, docs)
    texto, imagenes = _texto_pdf(denuncia.pdf(ctx, "procuraduria"))
    plano = " ".join(texto.split())
    assert "Lo que encontré" in plano and "solicito" in plano and "Aporto como pruebas" in plano
    assert "Verifica cada cita" not in plano and "Se revisaron" not in plano
    assert "El resaltado es mío" in plano and imagenes >= 1
    # Sin los originales (revisiones anteriores) la denuncia sale igual, sin imágenes
    ctx_sin = denuncia.contexto(dict(CONTRATO_MED, nombre_entidad="ALCALDIA DE MEDELLIN"), [], rev)
    texto2, imagenes2 = _texto_pdf(denuncia.pdf(ctx_sin, "procuraduria"))
    assert imagenes2 == 0 and "Lo que encontré" in " ".join(texto2.split())


def test_primera_persona_corrige_frases_dirigidas_al_usuario():
    t = denuncia._primera_persona("Faltan los informes. Verifica cada cita en el documento original antes de usarla. "
                                  "Conviene revisar el contrato; pídelos en la petición.")
    assert "Verifica" not in t and "Conviene" not in t and "pídelos" not in t
    assert t.startswith("Faltan los informes.") and "Es necesario verificar el contrato" in t
