"""Pruebas de la revisión automática de documentos, la IA (simulada) y el seguimiento de casos."""
import importlib
import io
import json
import os
import sys
import time
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

import revision  # noqa: E402
import revision_ia  # noqa: E402
import seguimiento  # noqa: E402
from docs_fixture import make_docx, make_pdf, make_scanned_pdf  # noqa: E402

CONTRATO = {
    "id_contrato": "CO1.PCCNTR.TEST", "nombre_entidad": "MUNICIPIO DE PRUEBA", "proveedor_adjudicado": "SUMINISTROS XYZ SAS",
    "documento_proveedor": "900123456", "valor_del_contrato": 150_000_000, "fecha_de_firma": "2026-02-01",
    "fecha_inicio": "2026-02-05", "fecha_fin": "2026-08-05", "modalidad_de_contratacion": "Licitación pública",
    "tipo_de_contrato": "Suministro", "objeto_del_contrato": "Suministro de computadores", "proceso_de_compra": "CO1.REQ.1",
}

INFORME = ("INFORME DE SUPERVISIÓN\nPeriodo: {mes}\nEl supervisor deja constancia de que el contratista desarrolló las actividades "
           "previstas en el contrato durante el periodo, atendió las solicitudes de la entidad, mantuvo comunicación permanente con la "
           "supervisión, cumplió el cronograma establecido, entregó los bienes en el almacén general, presentó la factura del periodo "
           "y se encuentra a paz y salvo con el sistema de seguridad social integral. Por lo anterior el contratista cumplió a "
           "satisfacción con el objeto contractual y las obligaciones pactadas, por lo que se autoriza el pago correspondiente al "
           "periodo sin observaciones adicionales por parte de la supervisión del contrato.")


def expediente_irregular() -> list[tuple[str, bytes]]:
    return [
        ("estudios_previos.pdf", make_pdf([
            "ESTUDIOS PREVIOS\nFecha de elaboracion: 20 de febrero de 2026\nNecesidad: dotar las sedes de computadores.\n"
            "Presupuesto oficial: $ 100.000.000 incluido IVA.",
            "Especificaciones: computadores portatiles marca Dell Latitude 5440.\n"
            "Requisitos habilitantes: experiencia minima de 12 anos en suministro de equipos.\n"
            "Indice de liquidez mayor o igual a 5.",
        ])),
        ("pliego.docx", make_docx([
            "PLIEGO DE CONDICIONES - LICITACIÓN PÚBLICA 001 DE 2026",
            "El proponente deberá acreditar domicilio en el municipio al momento del cierre.",
            "Garantía: amparo de cumplimiento equivalente al 5% del valor del contrato.",
            "Se pactará un anticipo del 60% del valor del contrato.",
        ])),
        ("informe_evaluacion.pdf", make_pdf([
            "INFORME DE EVALUACION DE OFERTAS\nSe recibio una (1) oferta dentro del plazo.\n"
            "Oferente A: rechazada por no presentar RUT. Oferente B: no habilitado. Oferente C: no cumple experiencia."])),
        ("contrato.docx", make_docx([
            "CONTRATO DE SUMINISTRO No. 45 DE 2026",
            "Entre el MUNICIPIO DE PRUEBA y SUMINISTROS ABC SAS, NIT 800.555.444-1.",
            "CLÁUSULA SEGUNDA. Valor total del contrato: $ 150.000.000 incluido IVA.",
        ])),
        ("acta_inicio.pdf", make_pdf(["ACTA DE INICIO\nFecha: 25 de enero de 2026\nSe da inicio a la ejecucion del contrato."])),
        ("otrosi_1.pdf", make_pdf(["OTROSI No. 1\nSe acuerda adicionar el valor del contrato en la suma de $ 90.000.000 m/cte."])),
        ("informe_supervision_enero.docx", make_docx([INFORME.format(mes="enero")])),
        ("informe_supervision_febrero.docx", make_docx([INFORME.format(mes="febrero")])),
        ("informe_supervision_marzo.docx", make_docx([INFORME.format(mes="marzo")])),
        ("escaneo_poliza.pdf", make_scanned_pdf()),
    ]


def _analizar(archivos):
    docs = []
    for nombre, data in archivos:
        docs.extend(revision.extract(nombre, data))
    return docs, revision.analizar(dict(CONTRATO), docs)


def test_extraccion_y_clasificacion():
    docs, res = _analizar(expediente_irregular())
    tipos = {d["nombre"]: d["tipo"] for d in docs}
    assert tipos["estudios_previos.pdf"] == "estudios_previos"
    assert tipos["pliego.docx"] == "pliego"
    assert tipos["informe_evaluacion.pdf"] == "evaluacion"
    assert tipos["contrato.docx"] == "contrato"
    assert tipos["acta_inicio.pdf"] == "acta_inicio"
    assert tipos["otrosi_1.pdf"] == "modificacion"
    assert tipos["informe_supervision_enero.docx"] == "informe_supervision"
    escaneo = next(d for d in docs if d["nombre"] == "escaneo_poliza.pdf")
    assert not escaneo["legible"] and escaneo["binario"]  # se guarda para que la IA lo lea
    assert len(next(d for d in docs if d["nombre"] == "estudios_previos.pdf")["paginas"]) == 2


def test_detecta_irregularidades_sembradas():
    _, res = _analizar(expediente_irregular())
    codigos = {h["codigo"] for h in res["hallazgos"]}
    esperados = {
        "PRESUPUESTO_SUPERADO", "PLANEACION_POSTERIOR", "INICIO_ANTES_DE_FIRMA", "ADICIONES_MAYORES_50", "ANTICIPO_EXCESIVO",
        "GARANTIA_INSUFICIENTE", "MARCA_SIN_EQUIVALENTE", "REQUISITOS_RESTRICTIVOS", "PROPONENTE_UNICO", "OFERTAS_RECHAZADAS",
        "INFORMES_COPIADOS", "SATISFACCION_SIN_SOPORTE", "CONTRATISTA_NO_COINCIDE", "DOCUMENTOS_NO_LEIDOS", "DOCUMENTOS_FALTANTES",
    }
    assert esperados <= codigos, esperados - codigos
    assert res["nivel"] == "alto"
    sev = [h["severidad"] for h in res["hallazgos"]]
    assert sev == sorted(sev, key={"alta": 0, "media": 1, "baja": 2}.get)
    # Cada hallazgo trae cita con documento y página cuando aplica
    pres = next(h for h in res["hallazgos"] if h["codigo"] == "PRESUPUESTO_SUPERADO")
    assert pres["evidencia"][0]["documento"] == "estudios_previos.pdf" and pres["evidencia"][0]["pagina"] == 1
    assert "100.000.000" in pres["evidencia"][0]["fragmento"]
    marca = next(h for h in res["hallazgos"] if h["codigo"] == "MARCA_SIN_EQUIVALENTE")
    assert marca["evidencia"][0]["pagina"] == 2 and marca["norma"] and marca["pregunta"]
    falt = next(h for h in res["hallazgos"] if h["codigo"] == "DOCUMENTOS_FALTANTES")
    assert "Certificado de disponibilidad presupuestal (CDP)" in res["faltantes"] and falt["severidad"] == "media"


def test_expediente_limpio_sin_alertas_graves():
    limpio = [
        ("estudios_previos.pdf", make_pdf(["ESTUDIOS PREVIOS\nFecha: 10 de enero de 2026\nPresupuesto oficial: $ 160.000.000\n"
                                           "Computadores portatiles marca Dell o equivalente, de iguales o superiores caracteristicas.\n"
                                           "Experiencia: dos (2) contratos en los ultimos 5 anos."])),
        ("cdp.pdf", make_pdf(["CERTIFICADO DE DISPONIBILIDAD PRESUPUESTAL No. 12\nFecha: 5 de enero de 2026\nValor: $ 160.000.000"])),
        ("contrato.docx", make_docx(["CONTRATO No. 45 DE 2026", "Contratista NIT 900.123.456-7",
                                     "Valor total del contrato: $ 150.000.000", "Garantía de cumplimiento del 10% del valor del contrato."])),
        ("acta_inicio.pdf", make_pdf(["ACTA DE INICIO\nFecha: 5 de febrero de 2026"])),
        ("informe_supervision_1.docx", make_docx(["INFORME DE SUPERVISIÓN No. 1", "Fecha: 5 de marzo de 2026",
                                                  "Se recibieron 40 equipos según acta de recibo y registro fotográfico anexo."])),
    ]
    _, res = _analizar(limpio)
    graves = [h for h in res["hallazgos"] if h["severidad"] == "alta"]
    assert not graves, graves
    assert not {"MARCA_SIN_EQUIVALENTE", "CONTRATISTA_NO_COINCIDE", "SATISFACCION_SIN_SOPORTE", "PLANEACION_POSTERIOR"} & {
        h["codigo"] for h in res["hallazgos"]}


def test_fecha_de_norma_no_se_toma_como_fecha_del_documento():
    t = revision.Texto({"nombre": "x", "paginas": ["Según el Decreto 1082 del 26 de mayo de 2015, se expide el 3 de marzo de 2026."]})
    assert revision.fecha_documento(t)[0] == date(2026, 3, 3)


def test_zip_y_formatos():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("carpeta/estudios previos.docx", make_docx(["ESTUDIOS PREVIOS", "Presupuesto oficial: $ 10.000.000"]))
        z.writestr("carpeta/notas.txt", "Informe de supervisión mensual: cumplió a satisfacción.")
        z.writestr("viejo.doc", b"\xd0\xcf\x11\xe0 binario")
    docs = revision.extract("expediente.zip", buf.getvalue())
    assert [d["nombre"] for d in docs] == ["estudios previos.docx", "notas.txt", "viejo.doc"]
    assert docs[0]["legible"] and docs[1]["legible"] and not docs[2]["legible"] and ".docx" in docs[2]["nota"]
    assert revision.extract("dañado.pdf", b"%PDF-1.4 basura")[0]["nota"]


def test_parse_money():
    assert revision.parse_money("1.234.567,89") == 1234567.89
    assert revision.parse_money("1,234,567.89") == 1234567.89
    assert revision.parse_money("150.000.000") == 150_000_000
    assert revision.parse_money("150,000,000") == 150_000_000


# ---------------------------------------------------------------------------
# IA (cliente simulado: no se llama a la API real)
# ---------------------------------------------------------------------------

RESPUESTA_IA = {
    "resumen": "El expediente muestra un contrato adjudicado por encima del presupuesto oficial y supervisión copiada.",
    "nivel_preocupacion": "alto",
    "hallazgos": [{
        "titulo": "Adjudicación por encima del presupuesto oficial", "severidad": "alta", "etapa": "seleccion",
        "descripcion": "El contrato vale $150 millones y el presupuesto oficial era de $100 millones.",
        "evidencia": [{"documento": "estudios_previos.pdf", "pagina": "1", "cita": "Presupuesto oficial: $ 100.000.000 incluido IVA."}],
        "norma": "Ley 80 de 1993, art. 25", "pregunta": "¿Por qué se adjudicó por encima del presupuesto oficial?",
    }],
    "pistas_descartadas": [{"codigo": "CONTRATISTA_NO_COINCIDE", "motivo": "El contrato corresponde a otra empresa del mismo grupo."}],
    "documentos_faltantes": ["Análisis del sector"],
    "preguntas_peticion": ["¿Quién aprobó el presupuesto oficial?"],
}


class _FakeStream:
    def __init__(self, calls, kwargs):
        calls.append(kwargs)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        usage = SimpleNamespace(input_tokens=50_000, output_tokens=4_000, cache_creation_input_tokens=0, cache_read_input_tokens=0)
        return SimpleNamespace(stop_reason="end_turn", model="claude-opus-5-5", usage=usage,
                               content=[SimpleNamespace(type="thinking", thinking=""),
                                        SimpleNamespace(type="text", text=json.dumps(RESPUESTA_IA))])


@pytest.fixture
def fake_ia(monkeypatch):
    calls = []
    fake = SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: _FakeStream(calls, kw))),
        messages=SimpleNamespace(stream=lambda **kw: _FakeStream(calls, kw)),
    )
    monkeypatch.setattr(revision_ia, "_cliente", lambda: fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-prueba")
    return calls


def test_ia_arma_la_solicitud_y_calcula_costo(fake_ia):
    docs, res = _analizar(expediente_irregular())
    data = revision_ia.revisar(dict(CONTRATO), docs, res["hallazgos"])
    kw = fake_ia[0]
    assert kw["model"] == revision_ia.MODELO and kw["thinking"] == {"type": "adaptive"}
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    bloques = kw["messages"][0]["content"]
    assert any(b.get("type") == "document" for b in bloques)  # el escaneo va como PDF para que la IA lo lea
    assert sum(1 for b in bloques if "cache_control" in b) == 1
    textos = "\n".join(b.get("text", "") for b in bloques)
    assert "[Página 2]" in textos and "PRESUPUESTO_SUPERADO" in textos
    assert data["hallazgos"][0]["severidad"] == "alta"
    assert data["_uso"]["costo_usd"] == pytest.approx(50_000 * 4 / 1e6 + 4_000 * 20 / 1e6)


def test_ia_errores_claros(fake_ia, monkeypatch):
    def refusal(**kw):
        s = _FakeStream([], kw)
        msg = s.get_final_message()
        msg.stop_reason = "refusal"
        s.get_final_message = lambda: msg
        return s
    monkeypatch.setattr(revision_ia, "_cliente", lambda: SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=refusal))))
    docs, res = _analizar(expediente_irregular())
    with pytest.raises(revision_ia.RevisionIAError):
        revision_ia.revisar(dict(CONTRATO), docs, res["hallazgos"])
    monkeypatch.setattr(revision_ia, "MAX_INPUT_TOKENS", 100)
    with pytest.raises(revision_ia.RevisionIAError, match="demasiado grande"):
        revision_ia.revisar(dict(CONTRATO), docs, res["hallazgos"])


def test_ia_estado_sin_credencial(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_CONFIG_DIR", "VIGIA_IA"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    e = revision_ia.estado()
    assert not e["disponible"] and "ANTHROPIC_API_KEY" in e["motivo"]
    # Una carpeta vacía no es una sesión iniciada
    (tmp_path / ".config" / "anthropic").mkdir(parents=True)
    assert not revision_ia.estado()["disponible"]


def test_ia_estado_con_sesion_ant_en_windows(monkeypatch, tmp_path):
    """«ant auth login» en Windows guarda la sesión en %APPDATA%\\Anthropic, no en ~/.config."""
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_CONFIG_DIR", "VIGIA_IA"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(revision_ia.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert not revision_ia.estado()["disponible"]
    cred = tmp_path / "Roaming" / "Anthropic" / "credentials"
    cred.mkdir(parents=True)
    (cred / "default.json").write_text("{}", encoding="utf-8")
    assert revision_ia.estado()["disponible"]
    # ANTHROPIC_CONFIG_DIR tiene prioridad, igual que en la librería
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "otra"))
    assert not revision_ia.estado()["disponible"]


# ---------------------------------------------------------------------------
# Análisis con el plan de Claude del usuario (claude.ai), sin API
# ---------------------------------------------------------------------------

def _respuesta_pegada() -> str:
    resp = {
        "resumen": "Hay sobrecosto y requisitos restrictivos.",
        "nivel_preocupacion": "Crítico",
        "hallazgos": [
            {"titulo": "Requisitos hechos a la medida", "severidad": "Media", "etapa": "Selección",
             "descripcion": "Se exige experiencia desproporcionada.",
             # Cita con puntos suspensivos y página equivocada: debe encontrarse y corregirse a la página 2
             "evidencia": [{"documento": "estudios_previos.pdf", "pagina": "1",
                            "cita": "Requisitos habilitantes: experiencia minima de 12 anos … Indice de liquidez mayor o igual a 5"}],
             "norma": "Ley 1150 de 2007, art. 5", "pregunta": "¿Qué estudio justificó 12 años de experiencia?"},
            {"titulo": "Cláusula inventada", "severidad": "alta", "etapa": "contratacion",
             "descripcion": "Esto no está en los documentos.",
             "evidencia": [{"documento": "contrato.docx", "pagina": "s/p", "cita": "El contratista recibirá un bono de éxito del 30 por ciento"}],
             "norma": "", "pregunta": ""},
            {"titulo": "Adjudicación por encima del presupuesto", "severidad": "ALTA", "etapa": "seleccion",
             "descripcion": "El contrato supera el presupuesto oficial.",
             "evidencia": [{"documento": "Estudios previos", "pagina": "", "cita": "Presupuesto oficial: $ 100.000.000 incluido IVA."},
                           {"documento": "escaneo_poliza.pdf", "pagina": "1", "cita": "Póliza de cumplimiento expedida el 10 de marzo"}],
             "norma": "Ley 80 de 1993, art. 25", "pregunta": "¿Por qué se adjudicó por encima del presupuesto?"},
        ],
        "pistas_descartadas": [{"codigo": "CONTRATISTA_NO_COINCIDE", "motivo": "Es la misma empresa."}],
        "documentos_faltantes": ["Análisis del sector", ""],
        "preguntas_peticion": ["¿Quién aprobó el presupuesto?"],
    }
    return "¡Claro! Este es mi análisis:\n\n```json\n" + json.dumps(resp, ensure_ascii=False, indent=2) + "\n```\n\nEspero que te sirva."


def test_paquete_para_claude_ai():
    docs, res = _analizar(expediente_irregular())
    txt = revision_ia.paquete_manual(dict(CONTRATO), docs, res["hallazgos"])
    assert "Formato obligatorio de tu respuesta" in txt and '"nivel_preocupacion"' in txt
    assert "[Página 2]" in txt and "Presupuesto oficial: $ 100.000.000" in txt and "PRESUPUESTO_SUPERADO" in txt
    # El escaneo no tiene texto: se pide adjuntarlo aparte, no se copia como documento
    assert "- escaneo_poliza.pdf" in txt and 'nombre="escaneo_poliza.pdf"' not in txt
    assert revision_ia.tokens_paquete(docs) > 3000


def test_respuesta_pegada_y_verificacion_de_citas():
    docs, _ = _analizar(expediente_irregular())
    data = revision_ia.leer_respuesta(_respuesta_pegada())
    assert data["nivel_preocupacion"] == "critico" and data["documentos_faltantes"] == ["Análisis del sector"]
    assert [h["severidad"] for h in data["hallazgos"]] == ["alta", "alta", "media"]  # normalizado y ordenado
    assert data["hallazgos"][2]["etapa"] == "seleccion"
    revision_ia.verificar_citas(data, docs)
    por_titulo = {h["titulo"]: h for h in data["hallazgos"]}
    restrictivo = por_titulo["Requisitos hechos a la medida"]["evidencia"][0]
    assert restrictivo["verificada"] is True and restrictivo["pagina"] == "2"
    assert por_titulo["Cláusula inventada"]["evidencia"][0]["verificada"] is False
    presupuesto, poliza = por_titulo["Adjudicación por encima del presupuesto"]["evidencia"]
    assert presupuesto["verificada"] is True and presupuesto["documento"] == "estudios_previos.pdf"
    assert poliza["verificada"] is None  # viene de un escaneo: no se puede comprobar automáticamente
    assert data["citas_verificadas"] == {"total": 4, "encontradas": 2, "no_encontradas": 1, "sin_comprobar": 1}
    # Lo que no se pudo sustentar no pasa a las peticiones
    finales = revision.hallazgos_finales({"ia_estado": "listo", "ia": data, "hallazgos": []})
    assert [h["titulo"] for h in finales] == ["Adjudicación por encima del presupuesto", "Requisitos hechos a la medida"]


def test_respuesta_pegada_invalida():
    with pytest.raises(revision_ia.RevisionIAError, match="Pega"):
        revision_ia.leer_respuesta("   ")
    with pytest.raises(revision_ia.RevisionIAError, match="JSON válido"):
        revision_ia.leer_respuesta("Lo siento, no puedo ayudar con eso.")
    with pytest.raises(revision_ia.RevisionIAError, match="no parece"):
        revision_ia.leer_respuesta('{"nombre": "otra cosa"}')
    # Sin bloque de código y con nivel ausente: se toma el JSON y se deduce el nivel
    data = revision_ia.leer_respuesta('Respuesta: {"resumen": "ok", "hallazgos": [{"titulo": "X", "severidad": "baja"}]}')
    assert data["nivel_preocupacion"] == "bajo" and data["hallazgos"][0]["etapa"] == "documental"


# ---------------------------------------------------------------------------
# Seguimiento
# ---------------------------------------------------------------------------

def test_vencimiento_en_dias_habiles():
    # Radicado el viernes 18/12/2026 ante la entidad: 10 días hábiles saltando festivos de fin de año
    assert seguimiento.calcular_vence("2026-12-18", "entidad") == "2027-01-05"
    # Ante un órgano de control (petición general): 15 días hábiles
    assert seguimiento.calcular_vence("2026-03-02", "contraloria") == "2026-03-24"


# ---------------------------------------------------------------------------
# API de punta a punta
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def client(tmp_path_factory):
    path = tmp_path_factory.mktemp("rev") / "secop.db"
    os.environ["SECOP_DB_PATH"] = str(path)
    os.environ["VIGIA_DISABLE_BACKGROUND"] = "1"
    import db
    import demo_data
    conn = db.connect(path)
    db.init_schema(conn)
    db.upsert_records(conn, demo_data.generate(n=800))
    db.upsert_records(conn, [{
        "id_contrato": CONTRATO["id_contrato"], "nombre_entidad": CONTRATO["nombre_entidad"], "proveedor_adjudicado": CONTRATO["proveedor_adjudicado"],
        "documento_proveedor": CONTRATO["documento_proveedor"], "valor_del_contrato": str(CONTRATO["valor_del_contrato"]),
        "fecha_de_firma": "2026-02-01T00:00:00.000", "fecha_de_inicio_del_contrato": "2026-02-05T00:00:00.000",
        "modalidad_de_contratacion": CONTRATO["modalidad_de_contratacion"], "objeto_del_contrato": CONTRATO["objeto_del_contrato"],
        "departamento": "Antioquia", "ciudad": "Medellín",
    }])
    conn.commit()
    conn.close()
    import api
    importlib.reload(api)
    from fastapi.testclient import TestClient
    with TestClient(api.app) as c:
        assert c.post("/api/scan/run").json()["status"] == "ok"
        yield c


def _subir(client, params=None):
    files = [("archivos", (n, d, "application/octet-stream")) for n, d in expediente_irregular()]
    return client.post(f"/api/contratos/{CONTRATO['id_contrato']}/revision", files=files, params=params or {})


def test_api_revision_documental(client):
    r = _subir(client)
    assert r.status_code == 200, r.text
    rev = r.json()
    assert rev["nivel"] == "alto" and rev["ia_estado"] == "no_solicitada"
    assert any(h["codigo"] == "PRESUPUESTO_SUPERADO" for h in rev["hallazgos"])
    assert len(rev["documentos"]) == 10 and rev["fuentes"]
    assert client.get(f"/api/revisiones/{rev['id']}").json()["id"] == rev["id"]
    assert client.get(f"/api/contratos/{CONTRATO['id_contrato']}/revisiones").json()[0]["id"] == rev["id"]
    informe = client.get(f"/api/revisiones/{rev['id']}/informe.docx")
    assert informe.status_code == 200
    xml = zipfile.ZipFile(io.BytesIO(informe.content)).read("word/document.xml").decode()
    assert "INFORME DE REVISIÓN DOCUMENTAL" in xml and "presupuesto oficial" in xml
    # Sin archivos ni SECOP: error claro
    assert client.post(f"/api/contratos/{CONTRATO['id_contrato']}/revision").status_code == 400
    assert client.post("/api/contratos/NO-EXISTE/revision", files=[("archivos", ("a.txt", b"x", "text/plain"))]).status_code == 404


def test_api_revision_con_ia_en_segundo_plano(client, fake_ia):
    rev = _subir(client, {"ia": "true"}).json()
    # El análisis simulado es instantáneo: puede terminar antes de que la API responda
    assert rev["ia_estado"] in ("procesando", "listo") and rev["ia_estimacion"]["costo_aprox_usd"] > 0
    for _ in range(50):
        rev = client.get(f"/api/revisiones/{rev['id']}").json()
        if rev["ia_estado"] != "procesando":
            break
        time.sleep(0.1)
    assert rev["ia_estado"] == "listo", rev.get("ia_error")
    assert rev["ia"]["hallazgos"][0]["titulo"].startswith("Adjudicación") and rev["ia_costo_usd"] > 0
    # Repetir la IA sobre lo guardado (incluye el PDF escaneado)
    again = client.post(f"/api/revisiones/{rev['id']}/ia").json()
    assert again["ia_estado"] in ("procesando", "listo")
    assert any(b.get("type") == "document" for b in fake_ia[-1]["messages"][0]["content"])


def test_api_ia_no_disponible(client, monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert client.get("/api/ia/estado").json()["disponible"] is False
    rev = _subir(client, {"ia": "true"}).json()
    assert rev["ia_estado"] == "no_disponible" and rev["ia_error"]
    assert client.post(f"/api/revisiones/{rev['id']}/ia").status_code == 400


def test_api_analisis_con_plan_de_claude(client):
    """Descargar el expediente, pegar la respuesta de claude.ai y que entre (sin citas inventadas) a la petición."""
    caso = client.get("/api/casos", params={"estado": "todos", "limit": 4}).json()[3]
    idc = caso["contratos_ids"][0]
    files = [("archivos", (n, d, "application/octet-stream")) for n, d in expediente_irregular()]
    rev = client.post(f"/api/contratos/{idc}/revision", files=files).json()
    rid = rev["id"]
    paquete = client.get(f"/api/revisiones/{rid}/paquete.md")
    assert paquete.status_code == 200 and "attachment" in paquete.headers["content-disposition"]
    assert "Presupuesto oficial" in paquete.text and "Formato obligatorio" in paquete.text
    escaneo = next(i for i, d in enumerate(rev["documentos"]) if d["adjuntar"])
    original = client.get(f"/api/revisiones/{rid}/archivos/{escaneo}")
    assert original.status_code == 200 and original.content.startswith(b"%PDF")
    assert client.get(f"/api/revisiones/{rid}/archivos/0").status_code == 404  # los PDF con texto ya van en el paquete

    assert client.post(f"/api/revisiones/{rid}/ia-manual", json={"texto": "no sé"}).status_code == 400
    r = client.post(f"/api/revisiones/{rid}/ia-manual", json={"texto": _respuesta_pegada()})
    assert r.status_code == 200, r.text
    rev = r.json()
    assert rev["ia_estado"] == "listo" and rev["ia_modelo"] == revision_ia.MODELO_MANUAL and rev["ia_costo_usd"] == 0
    assert rev["ia"]["citas_verificadas"]["no_encontradas"] == 1

    informe = zipfile.ZipFile(io.BytesIO(client.get(f"/api/revisiones/{rid}/informe.docx").content)).read("word/document.xml").decode()
    assert "cita comprobada en el documento" in informe and "no se encontró textualmente" in informe

    doc = client.post(f"/api/casos/{caso['id']}/documento", json={"tipo": "peticion_entidad"})
    xml = zipfile.ZipFile(io.BytesIO(doc.content)).read("word/document.xml").decode()
    assert "Requisitos hechos a la medida" in xml and "Cláusula inventada" not in xml and "bono de éxito" not in xml


def test_seguimiento_y_descartar(client):
    casos_ = client.get("/api/casos", params={"limit": 5}).json()
    c = casos_[0]
    assert c["seguimiento"] is None
    r = client.put(f"/api/casos/{c['id']}/seguimiento", json={"estado": "peticion_radicada", "radicado_ante": "entidad",
                                                              "radicado_numero": "2026-ER-123", "fecha_radicado": "2026-12-18"})
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["fecha_vence"] == "2027-01-05" and s["estado_nombre"] == "Petición radicada" and s["historial"]
    assert client.get(f"/api/casos/{c['id']}").json()["seguimiento"]["radicado_numero"] == "2026-ER-123"
    en_curso = client.get("/api/casos", params={"estado": "en_curso"}).json()
    assert [x["id"] for x in en_curso] == [c["id"]]
    # Radicado vencido
    client.put(f"/api/casos/{c['id']}/seguimiento", json={"fecha_radicado": "2026-01-02"})
    assert client.get("/api/seguimiento").json()["vencidos"] == 1
    assert [x["id"] for x in client.get("/api/casos", params={"estado": "vencidos"}).json()] == [c["id"]]
    # Descartar un falso positivo lo saca de la lista principal
    d = casos_[1]
    client.put(f"/api/casos/{d['id']}/seguimiento", json={"estado": "descartado", "notas": "Error de registro en SECOP"})
    activos = [x["id"] for x in client.get("/api/casos", params={"limit": 200}).json()]
    assert d["id"] not in activos and c["id"] in activos
    assert d["id"] in [x["id"] for x in client.get("/api/casos", params={"estado": "descartado"}).json()]
    assert client.put(f"/api/casos/{d['id']}/seguimiento", json={"estado": "inventado"}).status_code == 400
    assert client.put(f"/api/casos/{d['id']}/seguimiento", json={"fecha_radicado": "18/12/2026"}).status_code == 400
    csv = client.get("/api/seguimiento.csv").text
    assert "2026-ER-123" in csv and "Descartado" in csv


def test_revision_alimenta_la_peticion(client):
    """Los hallazgos de la revisión documental entran como hechos y preguntas en la petición."""
    # Un caso de un solo contrato que valga más que el presupuesto oficial ($100 millones) de los documentos de prueba
    caso = next(c for c in client.get("/api/casos", params={"estado": "todos", "limit": 50}).json()
                if c["num_contratos"] == 1 and c["valor_total"] > 100_000_000)
    idc = caso["contratos_ids"][0]
    files = [("archivos", (n, d, "application/octet-stream")) for n, d in expediente_irregular()]
    assert client.post(f"/api/contratos/{idc}/revision", files=files).status_code == 200
    full = client.get(f"/api/casos/{caso['id']}").json()
    rd = full["revision_documental"]
    assert rd and rd[0]["id_contrato"] == idc and rd[0]["hallazgos"]
    assert any("presupuesto oficial" in q for q in full["preguntas"])
    doc = client.post(f"/api/casos/{caso['id']}/documento", json={"tipo": "peticion_entidad"})
    xml = zipfile.ZipFile(io.BytesIO(doc.content)).read("word/document.xml").decode()
    assert "Revisión de los documentos del contrato" in xml and "estudios_previos.pdf" in xml
    sol = client.post(f"/api/casos/{caso['id']}/documento", json={"tipo": "solicitud_procuraduria"})
    assert "Informe de revisión de los documentos" in zipfile.ZipFile(io.BytesIO(sol.content)).read("word/document.xml").decode()


def test_frontend_sin_cache(client):
    r = client.get("/")
    assert r.headers["cache-control"].startswith("no-cache")
    assert "apps.js?v=" in r.text and "styles.css?v=" in r.text
    assert client.get("/apps.js").headers["cache-control"].startswith("no-cache")
