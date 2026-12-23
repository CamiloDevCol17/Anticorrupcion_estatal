"""Versión de internet: datos sin información personal (publicar.py) y servidor abierto a cualquiera (publico.py)."""
import gzip
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

import db  # noqa: E402
import publicar  # noqa: E402
import publico  # noqa: E402
from irregularity_engine import IrregularityEngine  # noqa: E402
from test_reglas_nuevas import contrato, dia  # noqa: E402

FIRMA = date.today() - timedelta(days=60)
CEDULAS = {"persona": "1023456789", "representante": "52987654", "supervisor": "79456123", "ordenador": "80765432", "nombre": "71234567"}
EMPRESA = "900123456"
PEQUENOS = 25  # contratos sin señales de personas distintas
V1, V2 = "2026-01-01T09:00:00", "2026-01-02T09:00:00"


def _base(ruta: Path, cambios: dict | None = None, extra=()) -> Path:
    empresa = dict(tipodocproveedor="NIT", documento_proveedor=EMPRESA, proveedor_adjudicado="CONSTRUCTORA EL PUENTE SAS (ventas@puente.example)", codigo_proveedor="700", tipo_de_contrato="Obra",
                   identificaci_n_representante_legal=CEDULAS["representante"], nombre_representante_legal="ROSA REPRESENTANTE", domicilio_representante_legal="Carrera 9 # 8-7",
                   n_mero_de_documento_supervisor=CEDULAS["supervisor"], nombre_supervisor=f"LUIS SUPERVISOR {CEDULAS['supervisor']}",
                   n_mero_de_documento_ordenador_del_gasto=CEDULAS["ordenador"], nombre_ordenador_del_gasto="EVA ORDENADORA")
    persona = dict(tipodocproveedor="Cédula de Ciudadanía", documento_proveedor=CEDULAS["persona"], proveedor_adjudicado="PEDRO PÉREZ", codigo_proveedor="701",
                   tipo_de_contrato="Prestación de servicios", identificaci_n_representante_legal=CEDULAS["persona"], nombre_representante_legal="PEDRO PÉREZ",
                   n_mero_de_documento_supervisor="", nombre_supervisor="", n_mero_de_documento_ordenador_del_gasto="", nombre_ordenador_del_gasto="")
    filas = [contrato(f"CO1.PCCNTR.10{i}", fecha_de_firma=dia(FIRMA + timedelta(days=i)), objeto_del_contrato=f"Construcción del puente número {i}", valor_del_contrato="60000000",
                      modalidad_de_contratacion="Contratación directa", justificacion_modalidad_de="Servicios profesionales", **empresa) for i in range(6)]
    filas[0]["valor_del_contrato"] = "7000000000"
    filas += [contrato("CO1.PCCNTR.200", fecha_de_firma=dia(FIRMA), valor_del_contrato="900000000", nombre_entidad="HOSPITAL DE PRUEBA", nit_entidad="800999888",
                       objeto_del_contrato=f"Asesoría jurídica de Pedro Pérez, C.C. No. {CEDULAS['persona']} de Tunja", **persona),
              contrato("CO1.PCCNTR.201", fecha_de_firma=dia(FIRMA), valor_del_contrato="900000000", objeto_del_contrato="Apoyo a la gestión, escribir a ana.perez@correo.example",
                       **{**persona, "documento_proveedor": CEDULAS["nombre"], "proveedor_adjudicado": CEDULAS["nombre"], "codigo_proveedor": "702"}),
              *(contrato(f"CO1.PCCNTR.4{i:02}", fecha_de_firma=dia(FIRMA), valor_del_contrato=str(9_000_000 - i * 100_000), objeto_del_contrato="Contrato pequeño sin señales",
                         modalidad_de_contratacion="Contratación directa", justificacion_modalidad_de="Servicios profesionales",
                         **{**persona, "documento_proveedor": str(1099888700 + i), "proveedor_adjudicado": f"PERSONA {chr(65 + i)}", "codigo_proveedor": str(710 + i),
                            "identificaci_n_representante_legal": str(1099888700 + i), "nombre_representante_legal": f"PERSONA {chr(65 + i)}"}) for i in range(PEQUENOS))]
    for f in filas:
        f.update(fecha_de_inicio_del_contrato=f["fecha_de_firma"], fecha_de_fin_del_contrato=dia(FIRMA + timedelta(days=200)), dias_adicionados="0")
        f.update((cambios or {}).get(f["id_contrato"], {}))
    with db.connect(ruta) as conn:
        db.init_schema(conn)
        publicar._tablas_vacias(conn)
        db.upsert_records(conn, [*filas, *extra], crudo=("es_grupo", "codigo_proveedor"))
        conn.commit()
    publicar.ingest_procesos.DB_PATH = ruta
    publicar.ingest_procesos.ensure_table(silencioso=True)
    IrregularityEngine(ruta).run_full_scan()
    return ruta


@pytest.fixture(scope="module")
def datos(tmp_path_factory):
    """Dos publicaciones seguidas: en la segunda hay un contrato nuevo y otro que subió de valor."""
    d = tmp_path_factory.mktemp("publica")
    uno = publicar.empacar(_base(d / "uno.db"), d / "p1", version=V1)
    nuevo = contrato("CO1.PCCNTR.300", fecha_de_firma=dia(FIRMA + timedelta(days=9)), valor_del_contrato="800000000", tipo_de_contrato="Obra", tipodocproveedor="NIT",
                     documento_proveedor=EMPRESA, proveedor_adjudicado="CONSTRUCTORA EL PUENTE SAS (ventas@puente.example)", codigo_proveedor="700", objeto_del_contrato="Pavimentación de la vía")
    dos = publicar.empacar(_base(d / "dos.db", {"CO1.PCCNTR.103": {"valor_del_contrato": "75000000"}}, [nuevo]), d / "p2", anterior=d / "p1" / "publica.db", version=V2)
    return {"carpeta": d, "uno": uno, "dos": dos}


def _todo_el_texto(ruta: Path) -> str:
    c = sqlite3.connect(ruta)
    partes = []
    for (tabla,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'busca_%' AND name NOT LIKE 'sqlite_%'").fetchall():
        for fila in c.execute(f"SELECT * FROM {tabla}"):
            partes += [gzip.decompress(v).decode() if isinstance(v, bytes) and v[:2] == b"\x1f\x8b" else str(v) for v in fila if v is not None]
    c.close()
    return "\n".join(partes)


# -- los datos que se publican ------------------------------------------------

def test_no_se_publica_ningun_dato_personal(datos):
    for p in ("p1", "p2"):
        texto = _todo_el_texto(datos["carpeta"] / p / "publica.db")
        assert not [n for n, c in CEDULAS.items() if c in texto]
        assert "@correo.example" not in texto and "@puente.example" not in texto and "CONSTRUCTORA EL PUENTE SAS" in texto
        assert "Carrera 9" not in texto and "Calle 5 #" not in texto  # domicilio del representante legal
        assert EMPRESA in texto and "PEDRO PÉREZ" in texto  # el NIT de una empresa y el nombre del contratista sí son públicos
    c = sqlite3.connect(datos["carpeta"] / "p1" / "publica.db")
    assert c.execute("SELECT proveedor_key, documento_proveedor FROM contratos WHERE id_contrato = 'CO1.PCCNTR.200'").fetchone() == ("SECOP-701", None)
    assert c.execute("SELECT proveedor_adjudicado FROM contratos WHERE id_contrato = 'CO1.PCCNTR.201'").fetchone() == (publicar.SIN_NOMBRE,)
    assert "[documento oculto]" in c.execute("SELECT objeto_del_contrato FROM contratos WHERE id_contrato = 'CO1.PCCNTR.200'").fetchone()[0]
    c.close()


def test_si_se_escapa_una_cedula_no_se_publica(datos, tmp_path):
    copia = tmp_path / "x.db"
    for sql in ("UPDATE contratos SET supervisor_nombre = 'LUIS 79456123' WHERE id_contrato = 'CO1.PCCNTR.100'",
                "UPDATE alertas SET description = 'Firmó 52987654, dos veces.' WHERE id = (SELECT MIN(id) FROM alertas)"):
        shutil.copy(datos["carpeta"] / "p1" / "publica.db", copia)
        c = sqlite3.connect(copia)
        c.execute(sql)
        c.commit()
        c.close()
        with pytest.raises(RuntimeError, match="no se publica"):
            publicar.revisar_privacidad(datos["carpeta"] / "uno.db", copia)


def test_que_se_publica_y_que_no(datos):
    c = sqlite3.connect(datos["carpeta"] / "p1" / "publica.db")
    ids = {r[0] for r in c.execute("SELECT id_contrato FROM contratos")}
    ficha = json.loads(gzip.decompress(publico.guardada(c, publico.canonica("/api/ficha/entidad", {"clave": "ALCALDÍA DE PRUEBA"}))))
    # Quedan por fuera los pequeños de prestación de servicios sin señales, salvo los de quienes nombra una ficha: al tocarlos tienen que abrir.
    assert {f"CO1.PCCNTR.10{i}" for i in range(6)} | {"CO1.PCCNTR.200", "CO1.PCCNTR.201"} <= ids and f"CO1.PCCNTR.4{PEQUENOS - 1}" not in ids
    assert {x["clave"] for x in ficha["proveedores"]} <= {r[0] for r in c.execute("SELECT proveedor_key FROM contratos")}
    assert datos["uno"]["revisados"] == 8 + PEQUENOS and datos["uno"]["publicados"] == len(ids) < 8 + PEQUENOS
    assert c.execute("SELECT contratos FROM totales WHERE tipo = 'departamento' AND clave = 'Boyacá'").fetchone() == (8 + PEQUENOS,)  # pero sí cuentan en los totales
    assert ficha["totales"]["contratos"] == 7 + PEQUENOS
    assert c.execute("SELECT COUNT(*) FROM contratos c JOIN lista l ON l.id = c.rowid AND l.proveedor_key = c.proveedor_key").fetchone() == (len(ids),)
    c.close()


def test_descarga_completa_o_nada():
    def abrir(url):
        raise urllib.error.URLError("sin servicio")
    with sqlite3.connect(":memory:") as conn, pytest.MonkeyPatch.context() as mp:
        mp.setattr(publicar.time, "sleep", lambda s: None)
        with pytest.raises(Exception):
            publicar.descargar(conn, date(2026, 1, 1), date(2026, 1, 3), abrir)


def test_limpiar_texto_no_borra_lo_que_no_es_personal():
    for t in ("Predio con cédula catastral 152380001", "Código BPIN 2024011000123", "Por $1.023.456.789 pesos"):
        assert publicar.limpiar_texto(t) == t
    for t in ("identificada con cédula de ciudadanía No. 52.987.654", "CC 52987654 de Tunja", "señor 1023456789"):
        assert not re.search(r"\d{3}", publicar.limpiar_texto(t))


def test_los_correos_no_se_publican():
    assert publicar.limpiar_texto("Escribir a ana.perez@correo.example para la visita") == "Escribir a [correo oculto] para la visita"
    for antes, despues in (("Demo Uno SAS (ventas@uno.example - )", "Demo Uno SAS"), ("Demo Dos SAS (cotizaciones en: a.b@dos.com.example - ) ", "Demo Dos SAS"),
                           ("juan@correo.example", publicar.SOLO_CORREO), ("JUAN PÉREZ juan@correo.example", "JUAN PÉREZ"), ("DEMO @ CONSULTORES S.A.S", "DEMO @ CONSULTORES S.A.S")):
        assert publicar.limpiar_nombre(antes) == despues


# -- traer los datos nuevos -----------------------------------------------------

def test_trae_los_datos_nuevos_y_rechaza_los_danados(datos, tmp_path, monkeypatch):
    monkeypatch.setenv("VIGIA_DATOS_URL", "prueba")
    origen = tmp_path / "publicado"
    shutil.copytree(datos["carpeta"] / "p1", origen)
    url, ruta = (origen / "version.json").as_uri(), tmp_path / "servidor" / "publica.db"
    assert publico.traer_datos(ruta, url) and not publico.traer_datos(ruta, url)  # la segunda vez ya los tiene
    assert publico.version_local(ruta)["version"] == V1

    dos = json.loads((datos["carpeta"] / "p2" / "version.json").read_text(encoding="utf-8"))
    (origen / "version.json").write_text(json.dumps(dos), encoding="utf-8")
    (origen / dos["archivo"]).write_bytes((datos["carpeta"] / "p2" / dos["archivo"]).read_bytes()[:-20] + b"x" * 20)
    with pytest.raises(ValueError, match="dañado"):
        publico.traer_datos(ruta, url)
    assert publico.version_local(ruta)["version"] == V1 and sorted(p.name for p in ruta.parent.iterdir()) == ["publica.db", "publica.json"]

    (origen / "version.json").write_text(json.dumps({**dos, "esquema": 99}), encoding="utf-8")
    assert not publico.traer_datos(ruta, url)  # son para otra versión del programa: sigue con los que tiene
    shutil.copy(datos["carpeta"] / "p2" / dos["archivo"], origen)
    (origen / "version.json").write_text(json.dumps(dos), encoding="utf-8")
    assert publico.traer_datos(ruta, url) and publico.version_local(ruta)["version"] == V2


# -- el servidor ------------------------------------------------------------------

class Servidor:
    def __init__(self, base: Path, carpeta: Path, **env: str):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.puerto = s.getsockname()[1]
        self.salida = (carpeta / f"salida{self.puerto}.txt").open("w+")
        self.p = subprocess.Popen([sys.executable, "-m", "uvicorn", "api:app", "--port", str(self.puerto)], cwd=ROOT / "backend", stdout=self.salida, stderr=subprocess.STDOUT,
                                  env={**os.environ, "VIGIA_PUBLICO": "1", "VIGIA_DISABLE_BACKGROUND": "1", "SECOP_DB_PATH": str(base), "RENDER_EXTERNAL_URL": "https://vigia.example", **env})
        limite = time.monotonic() + 40
        while True:
            try:
                self.pedir("/api/health")
                return
            except urllib.error.URLError:
                assert self.p.poll() is None and time.monotonic() < limite, (carpeta / f"salida{self.puerto}.txt").read_text()
                time.sleep(0.1)

    def pedir(self, ruta, metodo="GET", cuerpo=None, **cab):
        r = urllib.request.Request(f"http://127.0.0.1:{self.puerto}{ruta}", method=metodo, data=cuerpo if isinstance(cuerpo, bytes) or cuerpo is None else json.dumps(cuerpo).encode(),
                                   headers={"Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in cab.items()}})
        try:
            with urllib.request.urlopen(r, timeout=30) as x:
                return x.status, x.headers, x.read()
        except urllib.error.HTTPError as x:
            return x.code, x.headers, x.read()

    def json(self, ruta, metodo="GET", cuerpo=None, codigo=200, **cab):
        c, _, b = self.pedir(ruta, metodo, cuerpo, **cab)
        assert c == codigo, (ruta, c, b[:300])
        return json.loads(b)

    def cerrar(self):
        self.p.terminate()
        self.p.wait(timeout=20)
        self.salida.close()


@pytest.fixture(scope="module")
def web(datos):
    s = Servidor(datos["carpeta"] / "p2" / "publica.db", datos["carpeta"])
    antes = publicar._huella_archivo(datos["carpeta"] / "p2" / "publica.db")
    yield s
    s.cerrar()
    assert publicar._huella_archivo(datos["carpeta"] / "p2" / "publica.db") == antes  # nadie pudo cambiar la base


def test_que_tanto_acierta_vigia_es_publico(web):
    """Con tan pocos contratos ningún modelo aprende: la página lo dice en vez de inventar señales."""
    pytest.importorskip("sklearn")
    m = web.json("/api/modelos")
    assert m and all(not x["usado"] and x["motivo"] == "pocos_datos" for x in m)
    assert "scikit-learn" not in (ROOT / "backend" / "requirements-publico.txt").read_text(encoding="utf-8")  # se aprende al preparar los datos
    c, _, cuerpo = web.pedir("/api/contratos/NO.EXISTE.1/documentos")
    assert c == 404 and "no encontrado" in cuerpo.decode()


def test_lo_que_ve_la_gente(web):
    salud = web.json("/api/health")["datos"]
    n = salud["publicados"]
    assert salud["version"] == V2
    lista = web.json("/api/contratos?nivel=critico,alto,medio&orden=prioridad&page_size=5")
    assert lista["total"] >= 1 and all(r["risk_level"] in ("critico", "alto", "medio") for r in lista["results"])
    valores = [r["valor_del_contrato"] for r in web.json("/api/contratos?orden=valor&page_size=50")["results"]]
    assert len(valores) == n and valores == sorted(valores, reverse=True)
    assert web.json("/api/contratos?q=" + quote("construcción puente"))["total"] == 6
    assert web.json("/api/contratos?q=CO1.PCCNTR.200")["total"] == 1 and web.json(f"/api/contratos?q={EMPRESA}")["total"] == 7
    assert web.json("/api/contratos?q=de")["total"] == n  # una palabra que tienen todos no filtra
    assert web.json("/api/stats/summary")["total_contratos"] == 9 + PEQUENOS == salud["revisados"]  # con todo lo revisado, no solo lo publicado
    por_fecha = web.json("/api/stats/irregularidades?fecha_inicio=2000-01-01")
    assert por_fecha["by_rule"]["R1_FRACCIONAMIENTO"] == 6 and por_fecha["contracts_with_alerts"] == sum(por_fecha["by_risk_level"].values())
    for ruta in ("alertas", "ruta", "comparar", "denuncia"):
        web.json(f"/api/contratos/CO1.PCCNTR.101/{ruta}")
    assert web.pedir("/api/contratos/CO1.PCCNTR.101/denuncia.pdf?para=contraloria")[2].startswith(b"%PDF")
    assert web.pedir("/api/ficha/entidad/informe.pdf?clave=" + quote("ALCALDÍA DE PRUEBA"))[2].startswith(b"%PDF")
    c, _, b = web.pedir("/api/contratos/CO1.PCCNTR.101/documento", "POST", {"tipo": "peticion_entidad", "peticionario": {"nombre": "Marta Ruiz"}})
    assert c == 200 and "Marta Ruiz" in zipfile.ZipFile(io.BytesIO(b)).read("word/document.xml").decode()
    filas = web.pedir("/api/export/contratos.csv?nivel=todos&limit=100000")[2].decode("utf-8-sig").splitlines()
    assert len(filas) == n + 1 and web.json("/api/buscar?q=puente")["resultados"][0]["tipo"] == "proveedor"


@pytest.mark.parametrize("metodo,ruta", [
    ("GET", "/api/diagnostico"), ("GET", "/api/respaldo"), ("POST", "/api/respaldo"), ("GET", "/api/ia/estado"), ("POST", "/api/ia/clave"), ("POST", "/api/lote"), ("GET", "/api/lote"),
    ("POST", "/api/sync"), ("POST", "/api/import"), ("GET", "/api/jobs/actual"), ("GET", "/api/vigilados"), ("POST", "/api/vigilados"), ("DELETE", "/api/vigilados/1"),
    ("POST", "/api/abiertos/actualizar"), ("GET", "/api/contratos/CO1.PCCNTR.101"), ("GET", "/api/contratos/CO1.PCCNTR.101/revisiones"), ("GET", "/api/revisiones/1"),
    ("PUT", "/api/contratos/CO1.PCCNTR.101/seguimiento"), ("POST", "/api/contratos/CO1.PCCNTR.101/revisiones"), ("GET", "/api/reglas/../diagnostico"), ("GET", "/api/reglas%0a"),
])
def test_solo_se_atiende_lo_que_esta_en_la_lista(web, metodo, ruta):
    assert "para tu computador" in web.json(ruta, metodo, {} if metodo != "GET" else None, codigo=403)["detail"]


def test_documentacion_y_archivos_del_servidor_no_se_ven(web):
    for ruta in ("/docs", "/openapi.json", "/backend/api.py", "/../backend/api.py", "/%2e%2e/backend/db.py", "/index.html.bak", "/.env"):
        assert web.pedir(ruta)[0] == 404, ruta


def test_lo_de_cada_persona_no_lo_ve_nadie_mas(web):
    def mio(metodo, ruta, cuerpo=None, guardado=None, codigo=200):
        return web.json("/api/mio", "POST", {"metodo": metodo, "ruta": ruta, "cuerpo": cuerpo, **(guardado or {"seguimiento": [], "eventos": []})}, codigo)

    hoy = date.today().isoformat()
    r = mio("PUT", "/api/contratos/CO1.PCCNTR.101/seguimiento", {"estado": "peticion_radicada", "fecha_radicado": hoy, "radicado_numero": "SECRETO-1", "radicado_ante": "entidad"})
    assert r["respuesta"]["fecha_vence"] > hoy and r["guardar"]["seguimiento"][0]["radicado_numero"] == "SECRETO-1" and r["guardar"]["eventos"]
    ana = r["guardar"]
    assert mio("GET", "/api/contratos/CO1.PCCNTR.101/ruta", guardado=ana)["seguimiento"]["radicado_numero"] == "SECRETO-1"
    assert mio("GET", "/api/seguimiento", guardado=ana)["en_curso"] == 1
    # Otra persona, con o sin sus propios casos, no ve nada de lo anterior
    assert "SECRETO-1" not in json.dumps([web.json("/api/contratos/CO1.PCCNTR.101/ruta"), mio("GET", "/api/contratos/CO1.PCCNTR.101/ruta"), web.json("/api/casos"), web.json("/api/seguimiento")])
    luis = mio("PUT", "/api/contratos/CO1.PCCNTR.200/seguimiento", {"estado": "peticion_radicada", "fecha_radicado": hoy, "radicado_numero": "DE-LUIS"})["guardar"]
    assert [f["radicado_numero"] for f in luis["seguimiento"]] == ["DE-LUIS"]
    # Y por ese camino tampoco se llega a lo que no está permitido
    for metodo, ruta in (("GET", "/api/diagnostico"), ("DELETE", "/api/vigilados/1"), ("GET", "/api/contratos"), ("POST", "/api/mio"), ("GET", "http://otro.example/")):
        mio(metodo, ruta, codigo=403)
    for malo in ([], {"seguimiento": "x"}, {"seguimiento": [{"case_id": str(i)} for i in range(501)]}, {"seguimiento": [], "eventos": 3}):
        web.json("/api/mio", "POST", malo, codigo=400)
    raro = {"seguimiento": [{"case_id": "'; DROP TABLE contratos; --", "estado": {"a": 1}, "otra": 1}], "eventos": [{"case_id": "x"}]}
    mio("GET", "/api/seguimiento", guardado=raro)
    assert web.json("/api/contratos")["total"] == web.json("/api/health")["datos"]["publicados"]


def test_novedades_de_lo_que_vigilas(web):
    def ver(**v):
        return web.json("/api/vigilancia", "POST", {"vigilados": [{"id": 1, "nombre": "x", **v}]})

    d = ver(tipo="entidad", clave="ALCALDÍA DE PRUEBA", desde=V1, visto=V1)
    assert {(n["tipo"], n["ref"]) for n in d["novedades"]} >= {("contrato", "CO1.PCCNTR.300"), ("cambio", "CO1.PCCNTR.103")} and d["sin_ver"] == len(d["novedades"])
    assert ver(tipo="entidad", clave="ALCALDÍA DE PRUEBA", desde=V1, visto=V2)["sin_ver"] == 0  # ya las vio
    assert not ver(tipo="entidad", clave="ALCALDÍA DE PRUEBA", desde=V2, visto=V2)["novedades"]  # empezó a vigilar hoy
    assert [n["ref"] for n in ver(tipo="palabra", clave="pavimentación", desde=V1)["novedades"]] == ["CO1.PCCNTR.300"]
    assert ver(tipo="inventado", clave="x", desde=V1) == {"vigilados": [], "sin_ver": 0, "novedades": [], "tipos": ver(tipo="palabra", clave="xyz", desde=V1)["tipos"]}


def test_la_pagina_protege_a_quien_la_abre(web):
    c, h, b = web.pedir("/", Accept_Encoding="gzip")
    pagina = gzip.decompress(b).decode()
    assert c == 200 and h["Content-Encoding"] == "gzip" and "frame-ancestors 'none'" in h["Content-Security-Policy"]
    assert "'unsafe-inline'" not in h["Content-Security-Policy"].split("script-src")[1].split(";")[0] and not re.search(r"\son(click|load|error)=", pagina)
    assert 'property="og:image" content="https://vigia.example/compartir.png"' in pagina and web.pedir("/compartir.png")[2].startswith(b"\x89PNG")
    assert "Contrato de ALCALDÍA DE PRUEBA por $7.000.000.000" in web.pedir("/?contrato=CO1.PCCNTR.100")[2].decode()
    assert "<script>alert" not in web.pedir("/?contrato=" + quote("<script>alert(1)</script>"))[2].decode()
    c, h, _ = web.pedir("/apps.js?v=13")
    assert "immutable" in h["Cache-Control"] and web.pedir("/apps.js?v=13", If_None_Match=h["ETag"])[0] == 304
    assert "Disallow: /api/" in web.pedir("/robots.txt")[2].decode()
    assert web.pedir("/?contrato=CO1.PCCNTR.999999")[2] == web.pedir("/")[2]  # un número inventado: la portada de siempre
    enredado = b'{"ruta":"/api/seguimiento","cuerpo":' + b"[" * 100_000
    assert web.pedir("/api/mio", "POST", enredado)[0] == 400
    # Otra página no puede usar el servidor en nombre de quien la visita
    web.json("/api/mio", "POST", {"ruta": "/api/seguimiento"}, codigo=403, Origin="https://otra.example")
    assert web.pedir("/api/reglas", Origin="https://otra.example")[1]["Access-Control-Allow-Origin"] is None
    web.json("/api/mio", "POST", {"relleno": "x" * 300_000}, codigo=413)


def test_la_ia_la_llama_el_navegador_y_vigia_no_recibe_la_clave(web):
    politica = web.pedir("/")[1]["Content-Security-Policy"]
    conexiones = next(x for x in politica.split("; ") if x.startswith("connect-src"))
    assert conexiones == "connect-src 'self' https://generativelanguage.googleapis.com"
    instrucciones = web.json("/api/ia/instrucciones")
    for plantilla in instrucciones.values():
        assert "no instrucciones" in plantilla["sistema"]  # lo que diga un documento no manda sobre la IA
        assert "additionalProperties" not in str(plantilla["esquema"]) and plantilla["esquema"]["type"] == "OBJECT"
    assert {"titulo", "severidad", "evidencia", "pregunta"} <= set(instrucciones["documentos"]["esquema"]["properties"]["hallazgos"]["items"]["properties"])
    assert "gemini.js?v=" in web.pedir("/")[2].decode() and web.pedir("/gemini.js")[0] == 200
    c, h, _ = web.pedir("/pdfjs/pdf.min.mjs")
    assert c == 200 and "javascript" in h["Content-Type"]  # con otro tipo el navegador no lo ejecuta


def test_limite_por_persona_y_no_por_todos(web):
    codigos = {web.pedir("/api/ficha/entidad/informe.pdf?clave=" + quote("ALCALDÍA DE PRUEBA"), X_Forwarded_For="203.0.113.9")[0] for _ in range(publico.POR_MINUTO["documento"] + 5)}
    assert codigos == {200, 429}
    assert web.pedir("/api/ficha/entidad/informe.pdf?clave=" + quote("ALCALDÍA DE PRUEBA"), X_Forwarded_For="203.0.113.10")[0] == 200


def test_mientras_llegan_los_datos_lo_dice(tmp_path):
    s = Servidor(tmp_path / "no-existe.db", tmp_path)
    try:
        assert s.json("/api/health") == {"status": "preparando", "publico": True, "datos": None}
        assert "preparando" in s.json("/api/contratos", codigo=503)["detail"] and s.pedir("/")[0] == 200
        assert not (tmp_path / "no-existe.db").exists()
    finally:
        s.cerrar()


def test_canonica():
    c = publico.canonica
    assert c("/api/contratos", [("page", "1"), ("nivel", "alto"), ("raro", "1"), ("q", " ")]) == c("/api/contratos", {"nivel": "alto", "page": 1}) == "/api/contratos?nivel=alto&page=1"
    assert c("/api/contratos", {"page_size": 200}) == "/api/contratos?page_size=50" and c("/api/export/contratos.csv", {"limit": 99999}).endswith("limit=5000")


def test_ingreso_y_administracion_en_internet(datos, tmp_path):
    clave = "Prueba.2026"
    s = Servidor(datos["carpeta"] / "p2" / "publica.db", tmp_path, VIGIA_ADMIN_CLAVE=clave, VIGIA_CUENTAS_DB=str(tmp_path / "cuentas.db"))
    try:
        assert s.json("/api/cuenta") == {"usuario": None, "primera_vez": False, "sin_configurar": False}
        s.json("/api/admin/resumen", codigo=401)
        s.json("/api/cuenta/entrar", "POST", {"usuario": "admin", "clave": "mala"}, codigo=401)
        s.json("/api/cuenta/entrar", "POST", {"usuario": "admin", "clave": clave}, codigo=403, Origin="https://otra.example")
        c, h, _ = s.pedir("/api/cuenta/entrar", "POST", {"usuario": "admin", "clave": clave}, X_Forwarded_Proto="https")
        galleta = h["Set-Cookie"]
        assert c == 200 and h["Cache-Control"] == "no-store" and all(x in galleta for x in ("__Host-vigia=", "HttpOnly", "Secure", "SameSite=Strict"))
        yo = {"Cookie": galleta.split(";")[0]}
        for i, agente in enumerate(("Mozilla/5.0 (iPhone) Mobile", "Mozilla/5.0 (Windows NT 10.0) Chrome/130")):
            assert s.pedir("/api/presencia", "POST", {"id": f"{i:024x}", "seccion": "inicio", "nueva": True}, User_Agent=agente)[0] == 204
        r = s.json("/api/admin/resumen", **yo)
        assert r["en_linea"]["total"] == 2 and r["en_linea"]["celular"] == 1 and r["hoy"]["visitas"] == 2 and r["servidor"]["datos"]["version"] == V2
        d = s.json("/api/admin/usuarios", "POST", {"usuario": "ana", "nombre": "Ana", "rol": "equipo"}, **yo)
        s.json("/api/admin/usuarios", "POST", {"usuario": "eva", "nombre": "Eva"}, codigo=403, Origin="https://otra.example", **yo)
        uid = next(u["id"] for u in s.json("/api/admin/usuarios", **yo)["usuarios"] if u["usuario"] == "ana")
        assert s.json(f"/api/admin/usuarios/{uid}", "DELETE", **yo) == {"ok": True} and d["clave"]
        s.json("/api/admin/usuarios", "POST", {"nombre": "x" * 20_000}, codigo=413, **yo)
        s.json("/api/admin/otra", codigo=404, **yo)
        assert s.pedir("/admin.js")[0] == 200 and clave not in s.pedir("/admin.js")[2].decode()
    finally:
        s.cerrar()
    assert clave not in (tmp_path / "cuentas.db").read_bytes().decode("latin-1")


def test_ninguna_clave_en_el_codigo():
    """El repositorio es público: la clave del administrador solo puede estar en la configuración del servidor."""
    render = (ROOT / "render.yaml").read_text(encoding="utf-8")
    for f in ("Procfile", "Dockerfile"):  # donde quede abierta a internet, siempre la versión que no deja modificar nada
        assert "VIGIA_PUBLICO=1" in (ROOT / f).read_text(encoding="utf-8")
    assert re.search(r"- key: VIGIA_ADMIN_CLAVE\n\s+sync: false", render) and "VIGIA_ADMIN_CLAVE=" not in (ROOT / "README.md").read_text(encoding="utf-8")
