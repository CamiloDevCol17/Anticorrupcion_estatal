"""Pruebas de la API con una base sintética."""
import importlib
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    path = tmp_path_factory.mktemp("api") / "secop.db"
    os.environ["SECOP_DB_PATH"] = str(path)
    os.environ["VIGIA_DISABLE_BACKGROUND"] = "1"
    import db
    import demo_data
    conn = db.connect(path)
    db.init_schema(conn)
    db.upsert_records(conn, demo_data.generate(n=800))
    conn.commit()
    conn.close()
    import api
    importlib.reload(api)
    from fastapi.testclient import TestClient
    with TestClient(api.app) as c:
        assert c.post("/api/scan/run").json()["status"] == "ok"
        yield c


def test_health_y_resumen(client):
    assert client.get("/api/health").json()["status"] == "ok"
    s = client.get("/api/stats/summary").json()
    assert s["total_contratos"] > 800


def test_filtro_municipio_funciona(client):
    """Antes fallaba: la columna municipio no existía en contratos."""
    muns = client.get("/api/municipios", params={"departamento": "Antioquia"}).json()
    assert "Medellín" in muns
    r = client.get("/api/contratos", params={"municipio": "Medellín"}).json()
    assert r["total"] > 0 and all(x["municipio"] == "Medellín" for x in r["results"])


def test_contratos_ordenados_por_prioridad_y_filtrados(client):
    r = client.get("/api/contratos", params={"orden": "prioridad", "nivel": "alto,critico,medio"}).json()
    pr = [x["priority"] for x in r["results"]]
    assert pr == sorted(pr, reverse=True) and r["total"] > 0
    r = client.get("/api/contratos", params={"regla": "R16_PAGO_EXCEDE_VALOR"}).json()
    assert [x["id_contrato"] for x in r["results"]] == ["ANOM-R16-0"]


def test_detalle_alertas(client):
    d = client.get("/api/contratos/ANOM-R12-0/alertas").json()
    assert d["risk_score"] > 0 and any(a["rule_id"] == "R12_EJECUCION_CORTA_VALOR_ALTO" for a in d["alertas"])
    assert d["alertas"][0]["rule_name"]
    assert client.get("/api/contratos/NO-EXISTE/alertas").status_code == 404


def test_rankings_y_reglas(client):
    provs = client.get("/api/riesgo/proveedores").json()
    ents = client.get("/api/riesgo/entidades").json()
    assert provs and ents and "valor_riesgo_alto" in provs[0]
    cola = client.get("/api/riesgo/contratos", params={"limit": 5}).json()
    assert len(cola) == 5 and "alertas" in cola[0]
    reglas = client.get("/api/reglas").json()
    assert len(reglas) >= 20 and all("nombre" in r for r in reglas)


def test_exportacion_csv(client):
    r = client.get("/api/export/contratos.csv", params={"nivel": ""})
    assert r.status_code == 200 and "text/csv" in r.headers["content-type"]
    lines = r.content.decode("utf-8-sig").splitlines()
    assert lines[0].startswith("priority;risk_score") and len(lines) > 1
    assert client.get("/api/export/proveedores.csv").status_code == 200
    assert client.get("/api/export/otra.csv").status_code == 404


def test_importacion_archivo(client):
    csv_text = "id_contrato,nombre_entidad,departamento,proveedor_adjudicado,valor_del_contrato,fecha_de_firma,modalidad_de_contratacion,valor_pagado\nIMP-1,GOBERNACION TEST,Nariño,X SAS,10000000,2026-02-02,Contratación directa,90000000\n"
    r = client.post("/api/import", files={"file": ("lote.csv", csv_text.encode(), "text/csv")})
    assert r.status_code == 200 and r.json()["importados"] == 1
    for _ in range(100):
        if client.get("/api/jobs/actual").json()["job"]["status"] != "running":
            break
        time.sleep(0.1)
    d = client.get("/api/contratos/IMP-1/alertas").json()
    assert any(a["rule_id"] == "R16_PAGO_EXCEDE_VALOR" for a in d["alertas"])
    bad = client.post("/api/import", files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")})
    assert bad.status_code == 400


def test_path_traversal_bloqueado(client):
    r = client.get("/..%2F..%2Fbackend%2Fapi.py")
    assert "FastAPI" not in r.text


def test_casos_api_y_documentos(client):
    cases = client.get("/api/casos", params={"limit": 5}).json()
    assert cases and {"id", "solidez", "autoridades", "resumen"} <= set(cases[0])
    cid = cases[0]["id"]
    det = client.get(f"/api/casos/{cid}").json()
    assert det["ruta"] and det["hallazgos"]
    r = client.post(f"/api/casos/{cid}/documento", json={"tipo": "peticion_entidad", "peticionario": {"nombre": "Ana Prueba"}})
    assert r.status_code == 200 and r.content[:2] == b"PK" and "attachment" in r.headers["content-disposition"]
    assert client.post(f"/api/casos/{cid}/documento", json={"tipo": "otro"}).status_code == 400
    assert client.post("/api/casos/xxxx/documento", json={"tipo": "peticion_entidad"}).status_code == 404
    z = client.post("/api/casos/paquete", json={"limit": 3})
    assert z.status_code == 200 and z.content[:2] == b"PK"
    assert client.post("/api/casos/paquete", params={"departamento": "NoExiste"}, json={"limit": 3}).status_code == 404


def test_los_archivos_de_excel_no_ejecutan_formulas():
    import reports
    malo = '=HYPERLINK("http://malo.example","ver")'
    filas = reports.to_csv([{"nombre": malo, "b": "+57 300", "c": "@SUM(A1)", "d": "ALCALDÍA", "valor": -5.0, "e": " =1+1"}]).splitlines()[1]
    assert filas.startswith("\"'=HYPERLINK") and ";'+57 300;'@SUM(A1);ALCALDÍA;-5;' =1+1" in filas


def test_ningun_sitio_puede_hacerse_pasar_por_este_computador(client):
    for host in ("ataque.example:8001", "127.0.0.1.ataque.example", "localhost.ataque.example"):
        for metodo, ruta in (("GET", "/api/respaldo.zip"), ("GET", "/api/seguimiento"), ("GET", "/"), ("POST", "/api/scan/run")):
            assert client.request(metodo, ruta, headers={"Host": host}).status_code == 403, (host, ruta)
    for host in ("127.0.0.1:8001", "localhost:8001", "[::1]:8001", "192.168.1.20:8001", "mi-pc", "mi-pc.local:8001"):
        assert client.get("/api/health", headers={"Host": host}).status_code == 200, host


def test_un_nombre_propio_se_puede_autorizar(client, monkeypatch):
    monkeypatch.setenv("VIGIA_HOSTS_LOCALES", "vigia.miempresa.co")
    assert client.get("/api/health", headers={"Host": "vigia.miempresa.co"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "otra.miempresa.co"}).status_code == 403
