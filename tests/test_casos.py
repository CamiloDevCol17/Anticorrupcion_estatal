"""Pruebas de casos para radicar y generación de documentos."""
import io
import sys
import zipfile
from datetime import date
from pathlib import Path
from xml.dom import minidom

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import casos  # noqa: E402
import db  # noqa: E402
import demo_data  # noqa: E402
import docgen  # noqa: E402
from irregularity_engine import IrregularityEngine  # noqa: E402


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    path = tmp_path_factory.mktemp("casos") / "secop.db"
    c = db.connect(path)
    db.init_schema(c)
    db.upsert_records(c, demo_data.generate(n=1000))
    c.commit()
    IrregularityEngine(path).run_full_scan()
    yield c
    c.close()


def _docx_text(content: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(content))
    assert {"[Content_Types].xml", "_rels/.rels", "word/document.xml"} <= set(z.namelist())
    xml = z.read("word/document.xml").decode("utf-8")
    minidom.parseString(xml)  # XML bien formado
    return xml


def test_casos_agrupan_y_ordenan(conn):
    cases = casos.list_cases(conn, limit=500)
    assert cases and cases[0]["solidez"] == "fuerte"
    orden = [casos.SOLIDEZ_ORDEN[c["solidez"]] for c in cases]
    assert orden == sorted(orden, reverse=True)
    frac = [c for c in cases if any(r["id"] == "R1_FRACCIONAMIENTO" for r in c["reglas"])]
    assert frac and frac[0]["num_contratos"] == 5 and "procuraduria" in frac[0]["autoridades"]


def test_red_de_empresas_es_un_solo_caso(conn):
    cases = casos.list_cases(conn, limit=100)
    red = [c for c in cases if c["proveedor_key"].startswith("REP-")]
    assert len(red) == 1
    assert red[0]["num_contratos"] == 2 and "EMPRESA HERMANA 0" in red[0]["proveedor"] and "EMPRESA HERMANA 1" in red[0]["proveedor"]
    full = casos.get_case(conn, red[0]["id"])
    # Compartir representante legal no es ilegal por sí mismo: la posible colusión la investiga la SIC,
    # y la Fiscalía solo se sugiere con evidencia fuerte.
    assert full and full["num_contratos"] == 2 and "sic" in full["autoridades"] and "fiscalia" not in full["autoridades"]


def test_fiscalia_solo_con_evidencia_fuerte(conn):
    for c in casos.list_cases(conn, limit=100):
        if "fiscalia" in c["autoridades"]:
            assert c["solidez"] == "fuerte"


def test_detalle_y_ruta(conn):
    c = casos.list_cases(conn, limit=1)[0]
    full = casos.get_case(conn, c["id"])
    assert full["hallazgos"] and full["documentos_a_pedir"] and full["preguntas"]
    assert full["ruta"][0]["documento"] == "peticion_entidad"
    assert casos.get_case(conn, "noexiste00") is None


def test_documentos_word_validos(conn):
    c = casos.full_cases(conn, limit=1)[0]
    pet = {"nombre": "Ciudadana Prueba", "cedula": "123", "correo": "a@b.co"}
    xml = _docx_text(docgen.peticion_entidad(c, pet))
    assert "Ciudadana Prueba" in xml and "Ley 1755 de 2015" in xml and "[CIUDAD]" in xml
    for aut in ("contraloria", "procuraduria", "sic", "fiscalia", "transparencia"):
        xml = _docx_text(docgen.solicitud_autoridad(c, aut, None))
        assert "[NOMBRE COMPLETO]" in xml and "ANEXO 1" in xml


def test_documentos_no_acusan(conn):
    """Los textos piden verificación; no afirman delitos ni culpables."""
    c = casos.full_cases(conn, limit=1)[0]
    xml = _docx_text(docgen.peticion_entidad(c)).lower()
    for palabra in ("corrupto", "robó", "culpable", "delincuente"):
        assert palabra not in xml
    assert "no constituyen una acusación" in xml


def test_paquete_zip(conn):
    cases = casos.full_cases(conn, limit=5)
    z = zipfile.ZipFile(io.BytesIO(docgen.paquete(cases)))
    names = z.namelist()
    assert "00_GUIA_DE_RADICACION.docx" in names and "seguimiento.csv" in names
    assert sum(n.endswith("1_peticion_entidad.docx") for n in names) == len(cases)
    _docx_text(z.read("00_GUIA_DE_RADICACION.docx"))


def test_festivos_y_dias_habiles():
    f = casos.festivos_colombia(2026)
    for d in (date(2026, 1, 12), date(2026, 4, 2), date(2026, 4, 3), date(2026, 5, 18), date(2026, 6, 8),
              date(2026, 6, 15), date(2026, 8, 17), date(2026, 11, 2), date(2026, 11, 16), date(2026, 12, 8)):
        assert d in f, d
    # Viernes 18-dic-2026 + 10 hábiles (25-dic festivo, 1-ene festivo) = 5-ene-2027
    assert casos.sumar_dias_habiles(date(2026, 12, 18), 10) == date(2027, 1, 5)
