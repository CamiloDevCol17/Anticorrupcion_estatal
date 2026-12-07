"""OCR, IA gratuita (servicio simulado), revisión en lote y denuncia anónima."""
import contextlib
import copy
import importlib
import io
import json
import os
import sys
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

import config_local  # noqa: E402
import db  # noqa: E402
import denuncia  # noqa: E402
import lote as lote_mod  # noqa: E402
import ocr  # noqa: E402
import revision  # noqa: E402
import revision_gratis  # noqa: E402
import revision_ia  # noqa: E402
import secop_docs  # noqa: E402
from test_revision import CONTRATO, RESPUESTA_IA, expediente_irregular  # noqa: E402

CONTRATO_MED = {**CONTRATO, "departamento": "Antioquia", "municipio": "Medellín"}


def _docs():
    docs = []
    for nombre, data in expediente_irregular():
        docs.extend(revision.extract(nombre, data))
    return docs


# ---------------------------------------------------------------------------
# OCR
# ---------------------------------------------------------------------------

def _pdf_escaneado(texto: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("L", (1700, 2200), 255)
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=44)
    y = 150
    for linea in texto.split("\n"):
        draw.text((150, y), linea, fill=0, font=font)
        y += 70
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=200)
    return buf.getvalue()


@pytest.mark.skipif(not ocr.disponible(), reason="Tesseract no está instalado")
def test_ocr_lee_un_pdf_escaneado():
    data = _pdf_escaneado("ACTA DE RECIBO A SATISFACCION\nEl supervisor recibe los bienes del contrato\n"
                          "Valor pagado: 150.000.000 pesos\nFecha: 3 de marzo de 2026")
    docs = revision.extract("acta_recibo.pdf", data)
    assert docs[0]["legible"] and docs[0]["ocr"] and not docs[0].get("binario")
    texto = " ".join(docs[0]["paginas"]).lower()
    assert "supervisor" in texto and "contrato" in texto
    assert "OCR" in docs[0]["nota"] and revision.resumen_documento(docs[0])["ocr"] is True


def test_estado_ocr_sin_tesseract(monkeypatch):
    monkeypatch.setenv("VIGIA_OCR", "0")
    e = ocr.estado(refrescar=True)
    assert e["disponible"] is False and "VIGIA_OCR" in e["motivo"]
    monkeypatch.delenv("VIGIA_OCR")
    ocr.estado(refrescar=True)


# ---------------------------------------------------------------------------
# Recorte del expediente para modelos con contexto pequeño
# ---------------------------------------------------------------------------

def test_recortar_respeta_el_presupuesto_y_prioriza_documentos_clave():
    docs = _docs()
    completos, nota = revision_ia.recortar(docs, 10_000_000)
    assert nota is None and completos == docs
    anexo = {"nombre": "anexo_tecnico.pdf", "tipo": "otro", "legible": True,
             "paginas": [f"Página técnica {i}. " + "Especificación de materiales y cantidades de obra. " * 60 for i in range(200)]}
    grande = [*docs, anexo]
    chicos, nota = revision_ia.recortar(grande, 30_000)
    assert nota and "anexo_tecnico.pdf" in nota and len(chicos) == len(grande)

    def tokens(ds):
        return sum(revision_ia._tokens_texto(p) + 4 for d in ds if not d.get("binario") for p in d.get("paginas") or [])
    assert tokens(chicos) <= 30_000 - 6000 + 200
    recortado = chicos[-1]
    assert len(recortado["paginas"]) < 200 and "documento recortado" in recortado["paginas"][-1]
    assert next(d for d in chicos if d["nombre"] == "estudios_previos.pdf")["paginas"] == docs[0]["paginas"]  # los cortos, completos
    paquete = revision_ia.paquete_manual(CONTRATO, chicos, [], para_api=True, nota_recorte=nota)
    assert "recortaron" in paquete
    assert revision_ia.SYSTEM not in paquete  # en modo API las instrucciones van como mensaje de sistema


# ---------------------------------------------------------------------------
# Claves en .env
# ---------------------------------------------------------------------------

def test_config_local_guarda_carga_y_borra(tmp_path, monkeypatch):
    archivo = tmp_path / ".env"
    archivo.write_text("# comentario\nOTRA=1\n", encoding="utf-8")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    config_local.guardar("GEMINI_API_KEY", "AIza-prueba_123", archivo)
    assert os.environ["GEMINI_API_KEY"] == "AIza-prueba_123"
    assert "OTRA=1" in archivo.read_text() and "GEMINI_API_KEY=AIza-prueba_123" in archivo.read_text()
    os.environ.pop("GEMINI_API_KEY")
    os.environ.pop("OTRA", None)
    assert config_local.cargar(archivo) == 2 and os.environ["GEMINI_API_KEY"] == "AIza-prueba_123"
    os.environ.pop("OTRA")
    config_local.guardar("GEMINI_API_KEY", "", archivo)
    assert "GEMINI_API_KEY" not in os.environ and "GEMINI" not in archivo.read_text()
    with pytest.raises(ValueError):
        config_local.guardar("PATH", "x", archivo)
    with pytest.raises(ValueError):
        config_local.guardar("GEMINI_API_KEY", "dos palabras", archivo)


# ---------------------------------------------------------------------------
# IA gratuita (servicio simulado)
# ---------------------------------------------------------------------------

class _Resp:
    def __init__(self, status, cuerpo, headers=None):
        self.status_code = status
        self._cuerpo = cuerpo
        self.text = cuerpo if isinstance(cuerpo, str) else json.dumps(cuerpo)
        self.headers = headers or {}

    def json(self):
        return self._cuerpo if not isinstance(self._cuerpo, str) else json.loads(self._cuerpo)


def _ok(contenido=None):
    return _Resp(200, {"choices": [{"message": {"content": json.dumps(contenido or RESPUESTA_IA)}, "finish_reason": "stop"}],
                       "usage": {"prompt_tokens": 1234, "completion_tokens": 321}})


@pytest.fixture(autouse=True)
def _sin_claves_filtradas():
    """config_local.guardar escribe en os.environ: que ninguna prueba deje claves para las siguientes."""
    yield
    for k in ("GEMINI_API_KEY", "MISTRAL_API_KEY", "OTRA", "VIGIA_HOSTS_LOCALES"):
        os.environ.pop(k, None)


@pytest.fixture
def gratis(monkeypatch):
    """Gemini y Mistral «conectados»; cada llamada consume la siguiente respuesta de la lista."""
    monkeypatch.setenv("GEMINI_API_KEY", "clave-gemini")
    monkeypatch.setenv("MISTRAL_API_KEY", "clave-mistral")
    monkeypatch.setenv("VIGIA_IA_GRATIS_ORDEN", "gemini,mistral")
    llamadas, respuestas = [], []

    def post(url, headers, body):
        llamadas.append(SimpleNamespace(url=url, headers=headers, body=body))
        r = respuestas.pop(0) if respuestas else _ok()
        if isinstance(r, Exception):
            raise r
        return r

    # Lo que cada servicio dice ofrecer a la clave (como en diciembre de 2026: gemini-2.5-flash retirado para cuentas nuevas)
    modelos = {
        "gemini": {"models": [
            {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"], "inputTokenLimit": 1048576},
            {"name": "models/gemini-3.5-flash", "supportedGenerationMethods": ["generateContent"], "inputTokenLimit": 1048576},
            {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"], "inputTokenLimit": 1048576},
            {"name": "models/gemini-2.5-flash-image", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]},
        ]},
        "mistral": {"data": [{"id": "mistral-medium-latest", "capabilities": {"completion_chat": True}, "max_context_length": 131072},
                             {"id": "mistral-embed", "capabilities": {"completion_chat": False}}]},
    }
    consultas = []

    def get(url, headers, params=None):
        consultas.append(url)
        pid = "gemini" if "googleapis" in url else "mistral"
        if isinstance(modelos.get(pid), Exception):
            raise modelos[pid]
        return _Resp(200, modelos[pid])

    monkeypatch.setattr(revision_gratis, "_post", post)
    monkeypatch.setattr(revision_gratis, "_get", get)
    revision_gratis._MODELOS_CACHE.clear()
    revision_gratis._NO_DISPONIBLES.clear()
    return SimpleNamespace(llamadas=llamadas, respuestas=respuestas, modelos=modelos, consultas=consultas)


def test_ia_gratis_estado(gratis, monkeypatch):
    e = revision_gratis.estado()
    assert e["disponible"] and e["activo"] == "Google Gemini"
    assert "clave-gemini" not in json.dumps(e)  # nunca devuelve claves
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.delenv("MISTRAL_API_KEY")
    e = revision_gratis.estado()
    assert not e["disponible"] and e["motivo"]


def test_ia_gratis_analiza_y_verifica_citas(gratis):
    docs = _docs()
    data = revision_ia.verificar_citas(revision_gratis.revisar(CONTRATO, docs, []), docs)
    llamada = gratis.llamadas[0]
    assert "generativelanguage.googleapis.com" in llamada.url and llamada.headers["Authorization"] == "Bearer clave-gemini"
    assert llamada.body["messages"][0]["content"] == revision_ia.SYSTEM
    assert llamada.body["response_format"] == {"type": "json_object"}
    assert "estudios_previos.pdf" in llamada.body["messages"][1]["content"]
    assert data["_uso"]["costo_usd"] == 0 and "gratis" in data["_uso"]["modelo"]
    assert data["hallazgos"][0]["evidencia"][0]["verificada"] is True


def test_ia_gratis_elige_modelo_disponible_y_salta_los_retirados(gratis):
    docs = _docs()
    gratis.respuestas += [_Resp(404, {"error": {"message": "models/gemini-3.5-flash is not found for API version v1beta"}}), _ok()]
    data = revision_gratis.revisar(CONTRATO, docs, [])
    assert [ll.body["model"] for ll in gratis.llamadas] == ["gemini-3.5-flash", "gemini-2.5-flash"]
    assert "gemini-2.5-flash" in data["_uso"]["modelo"]
    assert revision_gratis.estado()["proveedores"][0]["modelo"] == "gemini-2.5-flash"
    # El retirado no se vuelve a intentar y la lista de modelos no se consulta otra vez
    revision_gratis.revisar(CONTRATO, docs, [])
    assert gratis.llamadas[-1].body["model"] == "gemini-2.5-flash" and len(gratis.consultas) == 1


def test_ia_gratis_sin_lista_de_modelos_usa_los_de_siempre(gratis):
    gratis.modelos["gemini"] = ConnectionError("sin internet")
    revision_gratis.revisar(CONTRATO, _docs(), [])
    assert gratis.llamadas[0].body["model"] == "gemini-flash-latest"


def test_ia_gratis_rota_modelos_y_servicios(gratis):
    docs = _docs()
    gratis.respuestas += [
        _Resp(429, {"error": {"message": "Quota exceeded for metric: generate_content_free_tier_requests, limit: 20 per day"}}),
        _Resp(429, {"error": {"message": "Resource has been exhausted (daily quota)"}}),
        _Resp(429, {"error": {"message": "Resource has been exhausted (daily quota)"}}),
        _Resp(400, {"message": "Invalid response_format for this model"}),
        _ok(),
    ]
    data = revision_gratis.revisar(CONTRATO, docs, [], dormir=lambda s: None)
    modelos = [ll.body["model"] for ll in gratis.llamadas]
    assert modelos[:3] == ["gemini-3.5-flash", "gemini-2.5-flash", "gemini-3.5-flash-lite"]  # cuota diaria: siguiente modelo
    assert "mistral.ai" in gratis.llamadas[3].url and modelos[3] == "mistral-medium-latest"  # y luego el siguiente servicio
    assert "response_format" in gratis.llamadas[3].body and "response_format" not in gratis.llamadas[4].body
    assert data["_uso"]["proveedor"] == "mistral"


def test_ia_gratis_espera_limite_por_minuto_y_reduce_si_es_grande(gratis):
    anexo = {"nombre": "anexo_tecnico.pdf", "tipo": "otro", "legible": True,
             "paginas": [f"Página técnica {i}. " + "Especificación de materiales y cantidades de obra. " * 60 for i in range(200)]}
    docs = [*_docs(), anexo]
    esperas = []
    gratis.respuestas += [
        _Resp(429, {"error": {"message": "Rate limit reached. Please try again in 7s."}}),
        _Resp(400, {"error": {"message": "The input token count exceeds the maximum context length"}}),
        _Resp(429, {"error": {"message": "Quota exceeded for metric: generativelanguage.googleapis.com/"
                                         "generate_content_free_tier_input_token_count, limit: 50000, model: gemini-3.5-flash"}}),
        _ok(),
    ]
    revision_gratis.revisar(CONTRATO, docs, [], dormir=esperas.append)
    assert esperas == [8.0]
    assert [ll.body["model"] for ll in gratis.llamadas] == ["gemini-3.5-flash"] * 4
    tamanos = [len(ll.body["messages"][1]["content"]) for ll in gratis.llamadas]
    assert tamanos[1] == tamanos[0] and tamanos[2] < tamanos[1] and tamanos[3] < tamanos[2]
    assert tamanos[3] / revision_ia.CHARS_POR_TOKEN < 50000 * 0.8


def test_ia_gratis_sin_servicios_o_sin_texto(monkeypatch, gratis):
    with pytest.raises(revision_ia.RevisionIAError, match="texto"):
        revision_gratis.revisar(CONTRATO, [d for d in _docs() if d.get("binario")], [])
    gratis.respuestas += [_Resp(401, "bad key"), _Resp(401, "bad key")]
    with pytest.raises(revision_ia.RevisionIAError, match="clave no es válida"):
        revision_gratis.revisar(CONTRATO, _docs(), [], dormir=lambda s: None)
    assert len(gratis.llamadas) == 2  # una por servicio: con clave mala no prueba más modelos


# ---------------------------------------------------------------------------
# Lote
# ---------------------------------------------------------------------------

@pytest.fixture
def conn_factory(tmp_path):
    path = tmp_path / "lote.db"
    conn = db.connect(path)
    revision.init_tables(conn)
    conn.commit()
    conn.close()

    @contextlib.contextmanager
    def factory():
        c = db.connect(path)
        try:
            yield c
            c.commit()
        finally:
            c.close()
    return factory


def _buscar(contrato):
    if contrato["id_contrato"].endswith("VACIO"):
        return [], ["SECOP II no devolvió documentos para este proceso."]
    return expediente_irregular(), ["10 documento(s) descargados de SECOP II"]


def _ia_ok(motor, contrato, docs, pistas, avisar):
    avisar("Analizando…")
    return revision_ia.verificar_citas({**copy.deepcopy(RESPUESTA_IA), "_uso": {"modelo": "Simulada (gratis)", "costo_usd": 0.0}}, docs)


def _esperar(lote):
    lote._hilo.join(20)
    assert not lote.corriendo()
    return lote.estado()


def test_lote_revisa_varios_contratos(conn_factory):
    lote = lote_mod.Lote(conn_factory, _ia_ok)
    contratos = [dict(CONTRATO), {**CONTRATO, "id_contrato": "CO1.PCCNTR.VACIO"}, {**CONTRATO, "id_contrato": "CO1.PCCNTR.TEST2"}]
    lote.iniciar(contratos, "gratis", buscar=_buscar, pausa=0)
    e = _esperar(lote)
    assert e["estado"] == "terminado" and e["hechos"] == 3
    a, vacio, b = e["items"]
    assert a["ia_estado"] == "listo" and a["nivel"] == "alto" and a["documentos"] == 10 and a["hallazgos"] >= 1
    assert vacio["ia_estado"] == "sin_documentos" and "SECOP" in vacio["nota"]
    assert b["rid"] and lote.ids_revisados() == [a["rid"], b["rid"]]
    with conn_factory() as conn:
        rev = revision.obtener(conn, a["rid"])
    assert rev["ia_estado"] == "listo" and rev["ia_modelo"] == "Simulada (gratis)"


def test_lote_pausa_la_ia_si_falla_seguido(conn_factory):
    def ia_falla(*a):
        raise revision_ia.RevisionIAError("cuota agotada")

    lote = lote_mod.Lote(conn_factory, ia_falla)
    contratos = [{**CONTRATO, "id_contrato": f"CO1.PCCNTR.T{i}"} for i in range(5)]
    lote.iniciar(contratos, "gratis", buscar=_buscar, pausa=0)
    e = _esperar(lote)
    assert e["ia_pausada"] is True
    assert [i["ia_estado"] for i in e["items"]] == ["error"] * 3 + ["no_solicitada"] * 2
    assert all(i["rid"] for i in e["items"])  # las verificaciones automáticas siguen


def test_lote_se_puede_detener(conn_factory):
    lote = lote_mod.Lote(conn_factory, _ia_ok)
    contratos = [{**CONTRATO, "id_contrato": f"CO1.PCCNTR.D{i}"} for i in range(20)]
    lote.iniciar(contratos, None, "no solicitado", buscar=_buscar, pausa=5)
    time.sleep(0.3)
    lote.detener()
    e = _esperar(lote)
    assert e["estado"] == "detenido" and e["hechos"] < 20
    assert "no solicitado" in e["registro"][0]


# ---------------------------------------------------------------------------
# Denuncia anónima
# ---------------------------------------------------------------------------

def _contexto(con_ia=True):
    docs = _docs()
    res = revision.analizar(CONTRATO_MED, docs)
    rev = {"id": 7, "hallazgos": res["hallazgos"], "resumen": res.get("resumen"), "nivel": res["nivel"], "faltantes": [],
           "ia_estado": "listo" if con_ia else "no_solicitada",
           "ia": revision_ia.verificar_citas(copy.deepcopy(RESPUESTA_IA), docs) if con_ia else None}
    return denuncia.contexto(dict(CONTRATO_MED, nombre_entidad="ALCALDIA DE MEDELLIN"), [], rev)


def test_denuncia_destinatarios_y_correo():
    ctx = _contexto()
    assert ctx["hallazgos"] and ctx["con_ia"] and ctx["preguntas"]
    claves = [d["clave"] for d in denuncia.destinatarios(ctx)]
    assert claves[0] == "procuraduria" and "contraloria_local" in claves and "fiscalia" in claves and "personeria" in claves
    proc = denuncia.destinatarios(ctx)[0]
    mail = denuncia.correo(ctx, proc)
    assert mail["para"] == ["quejas@procuraduria.gov.co"] and mail["mailto"].startswith("mailto:quejas@procuraduria.gov.co?")
    assert "anónima" in mail["asunto"] and len(mail["mailto"]) <= 1900
    assert "ciudadano" in mail["cuerpo"].lower()
    assert denuncia.destinatarios({**ctx, "hallazgos": []}) == []


def test_denuncia_pdf_y_zip():
    pytest.importorskip("fpdf")
    ctx = _contexto()
    contenido = denuncia.pdf(ctx, "procuraduria")
    assert contenido.startswith(b"%PDF") and len(contenido) > 2000
    with pytest.raises(ValueError):
        denuncia.pdf(ctx, "no-existe")
    otro = _contexto(con_ia=False)
    otro["contrato"] = {**otro["contrato"], "id_contrato": "CO1.PCCNTR.TEST9"}
    z = zipfile.ZipFile(io.BytesIO(denuncia.zip_lote([ctx, otro, ctx])))
    nombres = z.namelist()
    assert "indice.csv" in nombres and "LEEME.txt" in nombres
    assert any(n.startswith("denuncia_procuraduria_") for n in nombres)
    indice = z.read("indice.csv").decode("utf-8-sig")
    assert "CO1.PCCNTR.TEST9" in indice and "quejas@procuraduria.gov.co" in indice
    assert len(nombres) == len(set(nombres))  # sin duplicados


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def client(tmp_path_factory):
    path = tmp_path_factory.mktemp("lote") / "secop.db"
    os.environ["SECOP_DB_PATH"] = str(path)
    os.environ["VIGIA_DISABLE_BACKGROUND"] = "1"
    import demo_data
    conn = db.connect(path)
    db.init_schema(conn)
    db.upsert_records(conn, demo_data.generate(n=300))
    db.upsert_records(conn, [{
        "id_contrato": CONTRATO["id_contrato"], "nombre_entidad": "ALCALDIA DE MEDELLIN", "proveedor_adjudicado": CONTRATO["proveedor_adjudicado"],
        "documento_proveedor": CONTRATO["documento_proveedor"], "valor_del_contrato": str(CONTRATO["valor_del_contrato"]),
        "fecha_de_firma": "2026-02-01T00:00:00.000", "modalidad_de_contratacion": CONTRATO["modalidad_de_contratacion"],
        "objeto_del_contrato": CONTRATO["objeto_del_contrato"], "departamento": "Antioquia", "ciudad": "Medellín",
    }])
    conn.commit()
    conn.close()
    import api
    importlib.reload(api)
    from fastapi.testclient import TestClient
    with TestClient(api.app) as c:
        assert c.post("/api/scan/run").json()["status"] == "ok"
        c.api = api
        yield c


def _subir(client, params=None):
    files = [("archivos", (n, d, "application/octet-stream")) for n, d in expediente_irregular()]
    return client.post(f"/api/contratos/{CONTRATO['id_contrato']}/revision", files=files, params=params or {})


def _esperar_ia(client, rid):
    for _ in range(100):
        rev = client.get(f"/api/revisiones/{rid}").json()
        if rev["ia_estado"] != "procesando":
            return rev
        time.sleep(0.05)
    raise AssertionError("la IA no terminó")


def test_api_estado_ia_incluye_gratis_y_ocr(client):
    e = client.get("/api/ia/estado").json()
    assert "gratis" in e and "ocr" in e and e["puede_guardar_claves"] is False  # TestClient no es localhost
    assert {p["id"] for p in e["gratis"]["proveedores"]} >= {"gemini", "mistral"}


def test_api_guardar_clave_solo_desde_este_computador(client, monkeypatch, tmp_path):
    monkeypatch.setattr(config_local, "ARCHIVO", tmp_path / ".env")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert client.post("/api/ia/clave", json={"proveedor": "gemini", "clave": "abc123"}).status_code == 403
    monkeypatch.setenv("VIGIA_HOSTS_LOCALES", "testclient")
    r = client.post("/api/ia/clave", json={"proveedor": "gemini", "clave": "abc123"}, headers={"Origin": "https://malicioso.example"})
    assert r.status_code == 403  # otra página web no puede guardar claves
    r = client.post("/api/ia/clave", json={"proveedor": "gemini", "clave": "abc123"})
    assert r.status_code == 200 and r.json()["disponible"] and "abc123" not in r.text
    assert (tmp_path / ".env").read_text().strip() == "GEMINI_API_KEY=abc123"
    assert client.post("/api/ia/clave", json={"proveedor": "nada", "clave": "x"}).status_code == 400
    assert client.post("/api/ia/clave", json={"proveedor": "gemini", "clave": ""}).json()["disponible"] is False


def test_api_revision_con_ia_gratis(client, gratis):
    rev = _subir(client, {"ia": "true"}).json()  # motor auto: prefiere la gratuita
    rev = _esperar_ia(client, rev["id"])
    assert rev["ia_estado"] == "listo", rev.get("ia_error")
    assert "gratis" in rev["ia_modelo"] and not rev["ia_costo_usd"]
    assert "generativelanguage" in gratis.llamadas[0].url


def test_api_elige_motor(client, gratis, monkeypatch):
    api = client.api
    assert api._elegir_motor("auto") == ("gratis", None)
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.delenv("MISTRAL_API_KEY")
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(Path, "home", lambda: Path("/nonexistent-home"))
    motor, motivo = api._elegir_motor("auto")
    assert motor is None and motivo
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-prueba")
    assert api._elegir_motor("auto") == ("claude", None)
    assert api._elegir_motor("gratis")[0] is None


def test_api_denuncia(client):
    rev = _subir(client).json()
    d = client.get(f"/api/contratos/{CONTRATO['id_contrato']}/denuncia").json()
    assert d["revision_id"] == rev["id"] and d["hallazgos"] and d["preguntas"]
    claves = [x["clave"] for x in d["destinatarios"]]
    assert claves[0] == "procuraduria" and "contraloria_local" in claves
    assert d["destinatarios"][0]["correo"]["mailto"].startswith("mailto:")
    pdf = client.get(f"/api/contratos/{CONTRATO['id_contrato']}/denuncia.pdf", params={"para": "procuraduria"})
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and "attachment" in pdf.headers["content-disposition"]
    assert client.get(f"/api/contratos/{CONTRATO['id_contrato']}/denuncia.pdf", params={"para": "otro"}).status_code == 400
    z = client.get("/api/lote/denuncias.zip", params={"ids": CONTRATO["id_contrato"]})
    assert z.status_code == 200 and "indice.csv" in zipfile.ZipFile(io.BytesIO(z.content)).namelist()


def test_api_lote(client, monkeypatch, gratis):
    monkeypatch.setattr(secop_docs, "buscar", _buscar)
    r = client.post("/api/lote", params={"ids": CONTRATO["id_contrato"], "ia": "true"})
    assert r.status_code == 200, r.text
    lote = client.api.lote
    lote._hilo.join(20)
    e = client.get("/api/lote").json()
    assert e["estado"] == "terminado" and e["motor"] == "gratis"
    assert e["items"][0]["ia_estado"] == "listo" and e["items"][0]["documentos"] == 10
    z = client.get("/api/lote/denuncias.zip")
    assert z.status_code == 200 and any(n.endswith(".pdf") for n in zipfile.ZipFile(io.BytesIO(z.content)).namelist())
    # Los de mayor riesgo que aún no tienen revisión
    r = client.post("/api/lote", params={"limit": 2, "ia": "false"})
    assert r.status_code == 200 and r.json()["total"] == 2 and r.json()["motor"] is None
    lote.detener()
    lote._hilo.join(20)
    assert client.post("/api/lote/detener").json()["estado"] in ("detenido", "terminado")


def test_api_pantallazo_de_una_cita(client):
    rev = _subir(client).json()
    url = f"/api/revisiones/{rev['id']}/captura"
    r = client.get(url, params={"documento": "estudios_previos.pdf", "cita": "Presupuesto oficial: $ 100.000.000 incluido IVA",
                                "pagina": "1"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.headers["x-pagina"] == "1"
    assert r.content[:3] == b"\xff\xd8\xff"
    assert client.get(url, params={"documento": "contrato.docx", "cita": "Valor total del contrato"}).status_code == 404
    assert client.get(url, params={"documento": "estudios_previos.pdf", "cita": "no aparece en ninguna parte"}).status_code == 404
    assert client.get("/api/revisiones/999999/captura", params={"documento": "a.pdf", "cita": "x"}).status_code == 404
    assert client.get(url, params={"documento": "a.pdf", "cita": "x" * 2001}).status_code == 422
