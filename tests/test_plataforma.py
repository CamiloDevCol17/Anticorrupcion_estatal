"""Ruta ciudadana, procesos abiertos, vigilancia, fichas, comparador, actualización, respaldo y privacidad local."""
import importlib
import io
import json
import os
import re
import sys
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import abiertos  # noqa: E402
import al_dia  # noqa: E402
import comparador  # noqa: E402
import db  # noqa: E402
import demo_data  # noqa: E402
import escalamiento  # noqa: E402
import mantenimiento  # noqa: E402

PET = {"nombre": "Ana Prueba", "cedula": "123", "correo": "ana@example.com"}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    path = tmp_path_factory.mktemp("plataforma") / "secop.db"
    os.environ["SECOP_DB_PATH"] = str(path)
    os.environ["VIGIA_DISABLE_BACKGROUND"] = "1"
    conn = db.connect(path)
    db.init_schema(conn)
    recs = demo_data.generate(n=500)
    typo = dict(recs[0], id_contrato="TYPO", valor_del_contrato="900000000000", valor_pagado="900000000")
    db.upsert_records(conn, recs + [typo])
    conn.commit()
    conn.close()
    import api
    importlib.reload(api)
    from fastapi.testclient import TestClient
    with TestClient(api.app) as c:
        assert c.post("/api/scan/run").json()["status"] == "ok"
        c.ruta_db = path
        yield c


def _docx(contenido):
    import html
    xml = zipfile.ZipFile(io.BytesIO(contenido)).read("word/document.xml").decode("utf-8")
    return html.unescape(re.sub(r"<[^>]+>", "", xml.replace("</w:p>", "\n")))


# --------------------------------------------------------------------- la ruta de cada contrato

def test_ruta_dice_a_quien_acudir(client):
    r = client.get("/api/contratos/ANOM-R16-0/ruta").json()
    assert [p["n"] for p in r["pasos"]] == [1, 2, 3, 4]
    assert r["pasos"][0]["estado"] == "ahora" and r["pasos"][0]["quien"] == "ALCALDÍA DE MEDELLÍN"
    assert r["pasos"][0]["enlaces"][0]["url"].startswith("https://")
    assert "contraloria" in {a["clave"] for a in r["pasos"][2]["autoridades"]} and r["pasos"][2]["anonima"]
    demandas = r["pasos"][3]["demandas"]
    assert [d["accion"] for d in demandas] == ["Tutela", "Acción popular", "Nulidad del contrato"]
    assert "Juez administrativo" in demandas[1]["donde"]  # entidad territorial
    assert any(x["nombre"] == "Personería de Medellín" for x in r["ayuda"])
    assert client.get("/api/contratos/NO-EXISTE/ruta").status_code == 404


def test_todos_los_contratos_tienen_ruta(client):
    """«una ruta para denunciar cada contrato»: con hallazgos o sin ellos."""
    for nivel in ("critico,alto,medio,bajo", "sin_alertas"):
        filas = client.get("/api/contratos", params={"nivel": nivel, "page_size": 25}).json()["results"]
        assert filas
        for f in filas:
            r = client.get(f"/api/contratos/{f['id_contrato']}/ruta").json()
            assert len(r["pasos"]) == 4 and all(p["texto"] and p["quien"] for p in r["pasos"])


def test_sin_hallazgos_se_pide_pero_no_se_denuncia(client):
    cid = client.get("/api/contratos", params={"nivel": "sin_alertas"}).json()["results"][0]["id_contrato"]
    r = client.get(f"/api/contratos/{cid}/ruta").json()
    assert r["pasos"][2]["anonima"] is False and all(a["documento"] is None for a in r["pasos"][2]["autoridades"])
    doc = lambda t: client.post(f"/api/contratos/{cid}/documento", json={"tipo": t, "peticionario": PET})  # noqa: E731
    assert doc("peticion_entidad").status_code == 200 and doc("tutela").status_code == 200
    assert doc("accion_popular").status_code == 400 and doc("solicitud_procuraduria").status_code == 400


def test_valor_mal_escrito_se_pide_corregir(client):
    fila = client.get("/api/contratos", params={"regla": "R30_VALOR_POR_CONFIRMAR"}).json()["results"]
    assert [f["id_contrato"] for f in fila] == ["TYPO"]
    r = client.get("/api/contratos/TYPO/ruta").json()
    assert any("valor real" in q for q in r["preguntas"])
    otras = [a for a in client.get("/api/contratos/TYPO/alertas").json()["alertas"] if a["rule_id"] != "R30_VALOR_POR_CONFIRMAR"]
    if not otras:
        assert r["pasos"][2]["anonima"] is False and "no se denuncia" in r["pasos"][2]["texto"]
        assert client.get("/api/contratos/TYPO/denuncia").json()["hallazgos"] == []
    assert client.get("/api/stats/summary").json()["valor_total"] < 9e11
    caros = client.get("/api/contratos", params={"orden": "valor"}).json()["results"]
    assert caros[0]["id_contrato"] == "ANOM-R2-0"


@pytest.mark.parametrize("tipo", sorted(escalamiento.DOCUMENTOS))
def test_cartas_para_escalar(client, tipo):
    r = client.post("/api/contratos/ANOM-R16-0/documento", json={"tipo": tipo, "peticionario": PET})
    assert r.status_code == 200, r.text
    texto = _docx(r.content)
    assert "Ana Prueba" in texto and "None" not in texto and "nan" not in texto.split()
    marca = {"tutela": "Decreto 2591", "accion_popular": "472 de 1998", "reclamacion_previa": "144", "insistencia": "26",
             "solicitud_nulidad": "141", "queja_no_respuesta": "1437"}
    assert marca[tipo] in texto


def test_radicar_mueve_la_ruta_y_sale_en_el_calendario(client):
    cid, ayer = "ANOM-R12-0", (date.today() - timedelta(days=1)).isoformat()
    r = client.put(f"/api/contratos/{cid}/seguimiento", json={"estado": "peticion_radicada", "radicado_ante": "entidad",
                                                               "radicado_numero": "2026-001", "fecha_radicado": ayer})
    assert r.status_code == 200 and r.json()["fecha_vence"] > date.today().isoformat()
    pasos = client.get(f"/api/contratos/{cid}/ruta").json()["pasos"]
    assert [p["estado"] for p in pasos] == ["hecho", "ahora", "despues", "despues"] and "Deben responderte" in pasos[1]["texto"]
    ics = client.get("/api/seguimiento.ics").text
    assert "BEGIN:VEVENT" in ics and "VALARM" in ics and all(len(x.encode()) <= 75 for x in ics.split("\r\n"))
    # Vencido: la tutela pasa a ser lo primero
    client.put(f"/api/contratos/{cid}/seguimiento", json={"estado": "peticion_radicada", "radicado_ante": "entidad",
                                                           "fecha_radicado": (date.today() - timedelta(days=90)).isoformat()})
    r = client.get(f"/api/contratos/{cid}/ruta").json()
    assert r["vencido"] and "tutela" in r["pasos"][1]["texto"] and r["pasos"][1]["acciones"][0]["principal"]


# --------------------------------------------------------------------- búsqueda, listas y fichas

def test_buscar_sin_importar_tildes_ni_mayusculas(client):
    con = client.get("/api/contratos", params={"search": "papelería"}).json()["total"]
    assert con > 0
    for q in ("papeleria", "PAPELERÍA", "Papeleria"):
        assert client.get("/api/contratos", params={"search": q}).json()["total"] == con
    d = client.get("/api/buscar", params={"q": "medellin"}).json()
    assert "entidad" in json.dumps(d) and "MEDELLÍN" in json.dumps(d, ensure_ascii=False).upper()


def test_exportar_todos_o_solo_los_filtrados(client):
    n = lambda **p: len(client.get("/api/export/contratos.csv", params={"limit": 5000, **p}).text.strip().splitlines()) - 1  # noqa: E731
    total = client.get("/api/stats/summary").json()["total_contratos"]
    assert n(nivel="todos") == min(total, 5000) > n(nivel="critico,alto") > 0


def test_las_alertas_se_explican_en_lenguaje_sencillo(client):
    a = client.get("/api/contratos/ANOM-R16-0/alertas").json()["alertas"][0]
    assert a["titulo"] == "Pagaron más de lo que vale el contrato" and a["explicacion"] and a["solidez"] == "fuerte"
    assert all(r["sencillo"] for r in client.get("/api/reglas").json())


def test_ficha_e_informe_pdf(client):
    f = client.get("/api/ficha/entidad", params={"clave": "ALCALDÍA DE MEDELLÍN"}).json()
    assert f["totales"]["contratos"] > 0 and f["proveedores"] and f["red"]["nodos"][0]["centro"]
    pdf = client.get("/api/ficha/entidad/informe.pdf", params={"clave": "ALCALDÍA DE MEDELLÍN"})
    assert pdf.content[:5] == b"%PDF-" and len(pdf.content) > 3000
    assert client.get("/api/ficha/entidad", params={"clave": "NO EXISTE"}).status_code == 404
    assert client.get("/api/ficha/otra", params={"clave": "x"}).status_code == 400
    hermanas = client.get("/api/ficha/proveedor", params={"clave": "901000001"}).json()
    assert any("HERMANA 1" in c["nombre"] for c in hermanas["conectadas"])


def test_comparador_por_mes(tmp_path):
    conn = db.connect(tmp_path / "c.db")
    db.init_schema(conn)
    f = lambda d: f"{d.isoformat()}T00:00:00.000"  # noqa: E731
    base = dict(demo_data.generate(n=1)[0], tipo_de_contrato="Prestación de servicios", fecha_de_inicio_del_contrato=f(date(2026, 1, 1)),
                fecha_de_fin_del_contrato=f(date(2026, 6, 30)))
    objeto = "Servicio de vigilancia y seguridad privada para las sedes de la alcaldía {}"
    db.upsert_records(conn, [dict(base, id_contrato=f"V{i}", nombre_entidad=f"ENTIDAD {i}", documento_proveedor=str(900 + i),
                                  proveedor_adjudicado=f"VIGILANTES {i}", objeto_del_contrato=objeto.format(i), valor_del_contrato=str(60_000_000 + i))
                             for i in range(8)] +
                      [dict(base, id_contrato="CARO", objeto_del_contrato=objeto.format("norte"), valor_del_contrato="240000000"),
                       dict(base, id_contrato="CORTO", objeto_del_contrato="Apoyo")])
    r = comparador.comparar(conn, "CARO")
    assert r["base_comparacion"] == "mensual" and r["veces_mediana"] == pytest.approx(4, abs=0.1) and "4 veces" in r["lectura"]
    assert comparador.comparar(conn, "CORTO")["mensaje"] and comparador.comparar(conn, "NADA") is None


# --------------------------------------------------------------------- procesos abiertos

def _crudo(i, **over):
    hoy = abiertos.ahora_colombia()
    r = {"id_del_proceso": f"CO1.REQ.{i}", "referencia_del_proceso": f"LP-{i}", "entidad": "ALCALDÍA DE MEDELLÍN", "nit_entidad": "890000612",
         "departamento_entidad": "Antioquia", "ciudad_entidad": "Medellín", "estado_del_procedimiento": "Publicado", "fase": "Presentación de oferta",
         "modalidad_de_contratacion": "Licitación pública", "tipo_de_contrato": "Obra", "precio_base": "900000000",
         "nombre_del_procedimiento": "Pavimentación de vías (Presentación de oferta)", "urlproceso": {"url": "https://community.secop.gov.co/x"},
         "descripci_n_del_procedimiento": "Pavimentación de la vía principal de la vereda El Roble con placa huella y obras de drenaje",
         "fecha_de_publicacion_del": (hoy - timedelta(days=1)).strftime("%Y-%m-%dT00:00:00.000"),
         "fecha_de_recepcion_de": (hoy + timedelta(days=4)).strftime("%Y-%m-%dT17:00:00.000")}
    r.update(over)
    return r


@pytest.fixture
def con_abiertos(client):
    conn = db.connect(client.ruta_db)
    lejos = (abiertos.ahora_colombia() + timedelta(days=60)).strftime("%Y-%m-%dT17:00:00.000")
    crudos = [_crudo(1), _crudo(2, estado_del_procedimiento="Cancelado"), _crudo(3, descripci_n_del_procedimiento="Apoyo", nombre_del_procedimiento="Apoyo"),
              _crudo(4, referencia_del_proceso="LP-1", fecha_de_publicacion_del="2020-01-01T00:00:00.000"),  # fase vieja con la misma referencia
              _crudo(5, fecha_de_recepcion_de=lejos), _crudo(6, id_del_portafolio="CO1.BDOS.6"), _crudo(7, id_del_portafolio="CO1.BDOS.7")]
    # El borrador del 6 ya cerró: no viene entre los abiertos, solo al preguntar por su portafolio.
    fases = [_crudo(60, id_del_portafolio="CO1.BDOS.6", fecha_de_publicacion_del="2026-01-05T00:00:00.000"), crudos[-1]]
    r = abiertos.actualizar(conn, abrir=lambda url: fases if "id_del_portafolio" in url else crudos)
    yield conn, r
    conn.close()


def test_abiertos_senales_y_observacion(client, con_abiertos):
    _, r = con_abiertos
    assert r["total"] == 5  # sin el cancelado ni la fase vieja
    lista = client.get("/api/abiertos").json()
    por_id = {p["id_proceso"]: p for p in lista["resultados"]}
    codigos = lambda i: {s["codigo"] for s in por_id[f"CO1.REQ.{i}"]["senales"]}  # noqa: E731
    assert "PLAZO_CORTO" in codigos(1) and "OBJETO_VAGO" in codigos(3) and "PLAZO_CORTO" not in codigos(5)
    assert "PLAZO_CORTO" not in codigos(6) and "PLAZO_CORTO" in codigos(7)  # el 6 llevaba meses publicado
    assert por_id["CO1.REQ.1"]["nombre"] == "Pavimentación de vías"
    o = client.post("/api/abiertos/CO1.REQ.3/observacion", json={"peticionario": PET}).json()
    assert "Ana Prueba" in o["texto"] and "Ley 80 de 1993" in o["texto"]
    w = client.post("/api/abiertos/CO1.REQ.3/observacion?formato=docx", json={})
    assert "OBSERVACIONES" in _docx(w.content).upper()
    assert client.get("/api/abiertos/NO").status_code == 404


def test_abiertos_si_falla_la_red_no_se_pierde_lo_guardado(con_abiertos):
    conn, _ = con_abiertos

    def sin_red(url):
        raise TimeoutError("lento")
    with pytest.raises(ConnectionError):
        abiertos.actualizar(conn, abrir=sin_red)
    assert conn.execute("SELECT COUNT(*) FROM procesos_abiertos").fetchone()[0] == 5


def test_plazo_del_borrador():
    p = {"fecha_publicacion": "2026-12-09", "fecha_cierre": "2027-01-20T17:00", "modalidad": "Licitación pública", "fase": "Presentación de observaciones"}
    r = abiertos.plazos(p, hoy=date(2026, 12, 21))
    assert r["borrador"] and r["limite_accion"] == "2026-12-23"  # 10 días hábiles
    r = abiertos.plazos({**p, "fase": "Presentación de oferta"}, hoy=date(2026, 12, 21))
    assert r["limite_accion"] == "2027-01-15"  # adendas: 3 días hábiles antes del cierre en licitación
    r = abiertos.plazos(p, hoy=date(2026, 12, 24))  # venció: ni el texto ni la etiqueta pueden decir que todavía se puede
    assert r["borrador"] and r["limite_accion"] is None and "ya debió pasar" in r["que_hacer"]
    vistas = (Path(__file__).resolve().parents[1] / "frontend" / "vistas.js").read_text(encoding="utf-8")
    assert "todavía recibe observaciones" not in vistas and "Borrador: ya debió pasar el plazo para opinar" in vistas


# --------------------------------------------------------------------- vigilancia

def test_vigilar_avisa_solo_lo_nuevo(client):
    v = client.post("/api/vigilados", json={"tipo": "entidad", "clave": "ALCALDÍA DE CALI"}).json()
    assert not v["ya_existia"] and client.get("/api/novedades").json()["sin_ver"] == 0
    assert client.post("/api/vigilados", json={"tipo": "entidad", "clave": "ALCALDÍA DE CALI"}).json()["ya_existia"]
    assert client.post("/api/vigilados", json={"tipo": "palabra", "clave": "ab"}).status_code == 400
    import vigilados
    conn = db.connect(client.ruta_db)
    db.upsert_records(conn, [dict(demo_data.generate(n=1)[0], id_contrato="NUEVO-CALI", nombre_entidad="ALCALDÍA DE CALI")])
    assert vigilados.calcular(conn) == 1 and vigilados.calcular(conn) == 1  # no se repite
    conn.close()
    n = client.get("/api/novedades").json()["novedades"]
    assert "NUEVO-CALI" in json.dumps(n)
    assert client.post("/api/novedades/vistas").json()["sin_ver"] == 0
    assert client.delete(f"/api/vigilados/{v['id']}").json()["ok"]
    assert client.delete(f"/api/vigilados/{v['id']}").status_code == 404


# --------------------------------------------------------------------- «Actualizar datos» también ve los cambios

def test_al_dia_trae_adiciones_y_publicaciones_tardias(tmp_path):
    conn = db.connect(tmp_path / "d.db")
    db.init_schema(conn)
    firma = f"{(date.today() - timedelta(days=5)).isoformat()}T00:00:00.000"
    base = [dict(demo_data.generate(n=1)[0], id_contrato=f"K{i}", departamento="Boyacá", fecha_de_firma=firma, valor_del_contrato="100000000",
                 ultima_actualizacion="2026-01-01T00:00:00.000") for i in range(10)]
    db.upsert_records(conn, base)
    conn.commit()
    ahora = datetime.now().strftime("%Y-%m-%dT%H:%M:%S.000")
    cambiado = dict(base[3], valor_del_contrato="145000000", ultima_actualizacion=ahora)
    tardio = dict(base[0], id_contrato="TARDE")
    ajeno = dict(base[0], id_contrato="OTRO-DEPTO", departamento="Chocó")
    pedidos = []

    def abrir(url):
        from urllib.parse import parse_qs, urlparse
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        pedidos.append(q["$where"])
        if "in(" in q["$where"]:
            return [r for r in (cambiado, tardio, ajeno) if f"'{r['id_contrato']}'" in q["$where"]]
        if "ultima_actualizacion" in q["$where"]:
            return [{"id_contrato": "K3", "ultima_actualizacion": ahora}]
        return [{"id_contrato": r["id_contrato"], "departamento": r["departamento"]} for r in base + [tardio, ajeno]]
    r = al_dia.poner_al_dia(conn, abrir)
    assert r == {"modificados": 1, "tardios": 1, "cambios": 1, "fallidos": 0}
    ids = {x[0] for x in conn.execute("SELECT id_contrato FROM contratos")}
    assert "TARDE" in ids and "OTRO-DEPTO" not in ids  # no arrastra departamentos que no se siguen
    c = al_dia.cambios_de(conn, "K3")
    assert len(c) == 1 and "145" in json.dumps(c) and "100" in json.dumps(c)
    assert al_dia.poner_al_dia(conn, abrir)["cambios"] == 0


# --------------------------------------------------------------------- estado, respaldo y privacidad

def test_diagnostico(client):
    d = client.get("/api/diagnostico").json()
    assert {"contratos", "disco"} <= {i["clave"] for i in d["items"]} and all(i["titulo"] and i["detalle"] for i in d["items"])


def test_respaldo_de_ida_y_vuelta(client, tmp_path, monkeypatch):
    assert client.get("/api/respaldo.zip").status_code == 403  # tus notas solo salen a tu propio computador
    monkeypatch.setenv("VIGIA_HOSTS_LOCALES", "testclient")
    client.put("/api/contratos/ANOM-R8-0/seguimiento", json={"estado": "en_revision", "notas": "Llamar a la personería"})
    client.post("/api/vigilados", json={"tipo": "municipio", "clave": "Cali|Valle del Cauca"})
    z = client.get("/api/respaldo.zip").content
    texto = zipfile.ZipFile(io.BytesIO(z)).read("respaldo.json").decode()
    assert "Llamar a la personería" in texto and "API_KEY" not in texto
    import revision
    import seguimiento
    import vigilados
    conn = db.connect(tmp_path / "nueva.db")
    for iniciar in (db.init_schema, revision.init_tables, seguimiento.init_tables, vigilados.init_tables):
        iniciar(conn)
    r = mantenimiento.restaurar(conn, z)
    assert r["seguimiento"] >= 1 and r["vigilados"] >= 1
    assert not any(mantenimiento.restaurar(conn, z).values())  # restaurar dos veces no duplica
    for malo in (b"no es un zip", z[:100]):
        with pytest.raises(ValueError):
            mantenimiento.restaurar(conn, malo)
    assert client.post("/api/respaldo/restaurar", files={"file": ("x.zip", b"nada")}).status_code == 400


def test_otra_pagina_web_no_puede_cambiar_nada(client):
    datos = {"json": {"tipo": "palabra", "clave": "intruso"}}
    assert client.post("/api/vigilados", headers={"origin": "https://malo.example"}, **datos).status_code == 403
    assert client.post("/api/vigilados", headers={"origin": "null"}, **datos).status_code == 403
    r = client.get("/api/health", headers={"origin": "https://malo.example"})
    assert "access-control-allow-origin" not in r.headers
    r = client.get("/api/health", headers={"origin": "http://localhost:5500"})
    assert r.headers["access-control-allow-origin"] == "http://localhost:5500"
    assert client.post("/api/novedades/vistas", headers={"origin": "http://127.0.0.1:8000"}).status_code == 200


# --------------------------------------------------------------------- la página

def test_pagina_completa_y_sin_dependencias_externas(client):
    html = client.get("/").text
    versiones = set(re.findall(r'(?:contrato|vistas|apps)\.js\?v=(\d+)|styles\.css\?v=(\d+)', html))
    assert len({x for par in versiones for x in par if x}) == 1
    js = {n: client.get(f"/{n}").text for n in ("contrato.js", "vistas.js", "apps.js")}
    assert f'VIGIA_JS_VERSION = "{max(x for par in versiones for x in par)}"' in js["apps.js"]
    assert html.index("contrato.js") < html.index("vistas.js") < html.index("apps.js")
    assert "cdn.jsdelivr" not in html and "new Chart" not in "".join(js.values())
    # Todo id que el código busca existe en la página o lo crea el propio código
    todo = html + "".join(js.values())
    for i in set(re.findall(r'getElementById\("([\w-]+)"\)', "".join(js.values()))):
        assert re.search(rf'id=\\?["\']{re.escape(i)}["\']', todo), f"falta #{i}"


def test_abiertos_sin_la_primera_publicacion_no_acusa(tmp_path):
    conn = db.connect(tmp_path / "ab.db")
    db.init_schema(conn)
    abiertos.init_tables(conn)

    def abrir(url):
        if "id_del_portafolio" in url:
            raise OSError("sin red")
        return [_crudo(1, id_del_portafolio="CO1.BDOS.1")]

    assert abiertos.actualizar(conn, abrir=abrir)["total"] == 1
    assert "PLAZO_CORTO" not in conn.execute("SELECT senales FROM procesos_abiertos").fetchone()[0]
    conn.close()
