"""Pruebas de la revisión legal (reglas ajustadas a la norma) y de las funciones nuevas:
registros de sanciones (SIRI y multas), convenios en periodo electoral y expediente en vivo con línea de tiempo.
Ninguna prueba consulta datos.gov.co: las descargas se simulan."""
import importlib
import io
import json
import os
import sys
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import db  # noqa: E402
import expediente  # noqa: E402
import ingest_procesos  # noqa: E402
import legal  # noqa: E402
import registros  # noqa: E402
from irregularity_engine import RULES, IrregularityEngine, objeto_vago  # noqa: E402


def _rec(i, **over):
    base = {
        "id_contrato": f"T-{i}", "nombre_entidad": "ALCALDÍA DE PRUEBA", "departamento": "Antioquia", "ciudad": "Medellín",
        "orden": "Territorial", "proveedor_adjudicado": f"PROVEEDOR {i}", "documento_proveedor": str(900_000_000 + i),
        "tipodocproveedor": "NIT", "valor_del_contrato": "30000000", "fecha_de_firma": "2025-05-05T00:00:00.000",
        "modalidad_de_contratacion": "Licitación pública", "objeto_del_contrato": f"Construcción de placa huella en la vereda número {i}",
    }
    base.update(over)
    return base


def _escanear(tmp_path, records, preparar=None):
    path = tmp_path / "s.db"
    conn = db.connect(path)
    db.init_schema(conn)
    db.upsert_records(conn, records)
    if preparar:
        preparar(conn)
    conn.commit()
    conn.close()
    IrregularityEngine(path).run_full_scan()
    conn = db.connect(path)
    alertas = {}
    for r in conn.execute("SELECT id_contrato, rule_id, severity, description FROM alertas"):
        alertas.setdefault(r[0], {})[r[1]] = (r[2], r[3])
    conn.close()
    return alertas


# ---------------------------------------------------------------------------
# Base legal coherente
# ---------------------------------------------------------------------------

def test_cada_regla_tiene_base_legal_y_autoridades_validas():
    assert set(RULES) == set(legal.LEGAL)
    for rid, info in legal.LEGAL.items():
        assert info["solidez"] in legal.SOLIDEZ_ORDEN, rid
        for a in info["autoridades"]:
            assert a in legal.AUTORIDADES, (rid, a)
    assert "sic" in legal.AUTORIDAD_TEXTO and "408" in legal.AUTORIDAD_TEXTO["fiscalia"]["solicitud"]


def test_textos_legales_corregidos():
    assert "art. 24 numeral 8" in " ".join(legal.LEGAL["R1_FRACCIONAMIENTO"]["normas"])
    assert "2.2.1.1.2.2.6" in " ".join(legal.LEGAL["R15_OFERENTE_UNICO"]["normas"])
    assert "2.2.1.1.1.5.2" in " ".join(legal.LEGAL["R14_EMPRESA_NUEVA"]["normas"])
    assert "fiscalia" not in legal.LEGAL["R14_EMPRESA_NUEVA"]["autoridades"]
    r19 = legal.LEGAL["R19_LEY_GARANTIAS"]
    assert "C-1153" in " ".join(r19["normas"]) and "urgencia manifiesta" in r19["explicacion"].lower()
    assert "2153" in " ".join(legal.LEGAL["R17_REPRESENTANTE_COMPARTIDO"]["normas"])
    revision_src = (Path(__file__).resolve().parents[1] / "backend" / "revision.py").read_text(encoding="utf-8")
    assert "2.2.1.1.1.6.2" not in revision_src  # el artículo ya no dice «adecuados y proporcionales»
    denuncia_src = (Path(__file__).resolve().parents[1] / "backend" / "denuncia.py").read_text(encoding="utf-8")
    assert "Ley 962 de 2005" in denuncia_src


# ---------------------------------------------------------------------------
# Ley de Garantías (art. 33 y parágrafo del art. 38 de la Ley 996 de 2005)
# ---------------------------------------------------------------------------

def test_ley_de_garantias_excepciones_y_regimen_especial(tmp_path):
    f = "2026-03-10T00:00:00.000"
    recs = [
        _rec(1, modalidad_de_contratacion="Contratación directa", fecha_de_firma=f, justificacion_modalidad_de="Servicios profesionales y apoyo a la gestión"),
        _rec(2, modalidad_de_contratacion="Contratación régimen especial", fecha_de_firma=f, nombre_entidad="EMPRESAS PÚBLICAS DE PRUEBA"),
        _rec(3, modalidad_de_contratacion="Contratación directa", fecha_de_firma=f, justificacion_modalidad_de="Contratos o convenios Interadministrativos (con valor)"),
        _rec(4, modalidad_de_contratacion="Contratación directa", fecha_de_firma=f, justificacion_modalidad_de="Urgencia manifiesta"),
        _rec(5, modalidad_de_contratacion="Contratación directa", fecha_de_firma=f, justificacion_modalidad_de="Defensa y seguridad nacional"),
        _rec(6, modalidad_de_contratacion="Contratación directa", fecha_de_firma=f, nombre_entidad="E.S.E. HOSPITAL SAN JUAN"),
        _rec(7, modalidad_de_contratacion="Contratación directa", fecha_de_firma="2018-03-01T00:00:00.000"),
        _rec(8, fecha_de_firma=f),  # licitación: permitida
        _rec(9, modalidad_de_contratacion="Contratación directa", fecha_de_firma=f, justificacion_modalidad_de="Operaciones de Crédito Público"),
    ]
    a = _escanear(tmp_path, recs)
    r19 = {k: v.get("R19_LEY_GARANTIAS") for k, v in a.items()}
    assert r19.get("T-1")[0] == "media"
    assert r19.get("T-2")  # régimen especial también está cobijado (Circular CCE 006 de 2025)
    assert "interadministrativos" in r19.get("T-3")[1]
    assert r19.get("T-4")[0] == "baja" and "urgencia" in r19.get("T-4")[1].lower()
    assert r19.get("T-7")  # periodo presidencial 2018
    for libre in ("T-5", "T-6", "T-8", "T-9"):
        assert not r19.get(libre), libre


def test_convenios_interadministrativos_en_periodo_electoral(tmp_path):
    just = "Contratos o convenios Interadministrativos (con valor)"
    recs = [
        _rec(1, modalidad_de_contratacion="Contratación directa", justificacion_modalidad_de=just, fecha_de_firma="2025-12-01T00:00:00.000"),
        _rec(2, modalidad_de_contratacion="Contratación directa", justificacion_modalidad_de=just, fecha_de_firma="2025-12-01T00:00:00.000",
             orden="Nacional", nombre_entidad="MINISTERIO DE PRUEBA"),
        _rec(3, modalidad_de_contratacion="Contratación directa", justificacion_modalidad_de="Contratos o convenios Interadministrativos (valor cero)",
             fecha_de_firma="2025-12-01T00:00:00.000"),
        _rec(4, modalidad_de_contratacion="Contratación directa", justificacion_modalidad_de=just, fecha_de_firma="2025-08-01T00:00:00.000"),
        _rec(5, modalidad_de_contratacion="Contratación directa", justificacion_modalidad_de=just, fecha_de_firma="2023-09-15T00:00:00.000"),
    ]
    a = _escanear(tmp_path, recs)
    con = {k for k, v in a.items() if "R23_CONVENIO_PERIODO_ELECTORAL" in v}
    assert con == {"T-1", "T-5"}
    assert "Congreso y Presidencia 2026" in a["T-1"]["R23_CONVENIO_PERIODO_ELECTORAL"][1]


# ---------------------------------------------------------------------------
# Ventana corta, oferente único, empresa nueva y objeto vago
# ---------------------------------------------------------------------------

def test_ventana_segun_modalidad_y_oferente_unico_legal(tmp_path):
    recs = [
        _rec(1, modalidad_de_contratacion="Mínima cuantía", proceso_de_compra="P1"),
        _rec(2, modalidad_de_contratacion="Mínima cuantía", proceso_de_compra="P2"),
        _rec(3, proceso_de_compra="P3"),
        _rec(4, modalidad_de_contratacion="Contratación directa", proceso_de_compra="P4"),
        _rec(5, modalidad_de_contratacion="Selección Abreviada de Menor Cuantía", proceso_de_compra="P5"),
        _rec(6, proceso_de_compra="P6"),
        _rec(7, modalidad_de_contratacion=None, proceso_de_compra="P7"),
    ]

    def procesos(conn):
        conn.execute("CREATE TABLE procesos (proceso_de_compra TEXT PRIMARY KEY, fecha_publicacion TEXT, fecha_cierre TEXT, numero_oferentes INTEGER, primera_publicacion TEXT)")
        conn.executemany("INSERT INTO procesos VALUES (?,?,?,?,?)", [
            ("P1", "2025-05-01", "2025-05-03", 2, "2025-05-01"),   # mínima cuantía, 2 días: legal (mínimo 1 día hábil)
            ("P2", "2025-05-01", "2025-05-01", 2, None),           # mínima cuantía, mismo día (solo tiene una fase)
            ("P3", "2025-05-01", "2025-05-03", 1, "2025-05-01"),   # licitación, 2 días y oferta única
            ("P4", "2025-05-01", "2025-05-01", 1, "2025-05-01"),   # directa: sin convocatoria
            ("P5", "2025-05-19", "2025-05-20", 1, "2025-05-07"),   # la última fase duró 1 día, pero llevaba 13 publicado
            ("P6", "2025-05-01", "2025-05-02", 1, None),           # no se sabe cuándo se publicó por primera vez: no se afirma nada
            ("P7", "2025-05-01", "2025-05-01", 1, "2025-05-01"),   # SECOP no dice la modalidad: tampoco
        ])

    a = _escanear(tmp_path, recs, procesos)
    assert "R15_VENTANA_LICITACION_CORTA" not in a.get("T-1", {})
    assert a["T-2"]["R15_VENTANA_LICITACION_CORTA"][0] == "alta"
    assert a["T-3"]["R15_VENTANA_LICITACION_CORTA"][0] == "alta"
    assert "2025-05-01" in a["T-3"]["R15_VENTANA_LICITACION_CORTA"][1] and "2 día(s)" in a["T-3"]["R15_VENTANA_LICITACION_CORTA"][1]
    assert not {"R15_VENTANA_LICITACION_CORTA", "R15_OFERENTE_UNICO"} & set(a.get("T-7", {}))
    for i in (5, 6):
        assert "R15_VENTANA_LICITACION_CORTA" not in a[f"T-{i}"] and "R15_OFERENTE_UNICO" in a[f"T-{i}"]
    assert a["T-3"]["R15_OFERENTE_UNICO"][0] == "media" and "permite" in a["T-3"]["R15_OFERENTE_UNICO"][1]
    assert not a.get("T-4", {}).get("R15_VENTANA_LICITACION_CORTA") and not a.get("T-4", {}).get("R15_OFERENTE_UNICO")


def test_empresa_nueva_es_indicio_no_critico(tmp_path):
    def rues(conn):
        conn.execute("CREATE TABLE proveedores_enriquecidos (documento_proveedor TEXT, fecha_matricula TEXT)")
        conn.execute("INSERT INTO proveedores_enriquecidos VALUES (?, ?)", ("900000001", "2025-03-01"))
    a = _escanear(tmp_path, [_rec(1)], rues)
    assert a["T-1"]["R14_EMPRESA_NUEVA"][0] == "alta"


def test_objeto_vago():
    assert objeto_vago("Prestación de servicios de apoyo a la gestión de la entidad en las actividades que se requieran")
    assert objeto_vago("PRESTAR SERVICIOS PROFESIONALES PARA APOYAR LA GESTIÓN ADMINISTRATIVA DE LA SECRETARÍA")
    assert not objeto_vago("Construcción de placa huella en concreto hidráulico en la vereda El Tambo, sector La Cruz")
    assert not objeto_vago("Suministro de refrigerios para eventos institucionales de la alcaldía")


def test_objeto_vago_solo_en_contratos_grandes(tmp_path):
    vago = "Prestación de servicios de apoyo a la gestión de la entidad en las actividades que se requieran"
    a = _escanear(tmp_path, [_rec(1, objeto_del_contrato=vago, valor_del_contrato="150000000"),
                             _rec(2, objeto_del_contrato=vago, valor_del_contrato="40000000")])
    assert a["T-1"]["R10_OBJETO_GENERICO"][0] == "media"
    assert "R10_OBJETO_GENERICO" not in a.get("T-2", {})


# ---------------------------------------------------------------------------
# Registros de sanciones: SIRI (R21) y multas SECOP (R22)
# ---------------------------------------------------------------------------

class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _abrir_registros(url):
    ds = urlparse(url).path.rsplit("/", 1)[-1].replace(".json", "")
    offset = int(parse_qs(urlparse(url).query)["$offset"][0])
    if offset:
        return _Resp(b"[]")
    if ds == registros.SIRI_ID:
        filas = [
            {"numero_siri": "1", "numero_identificacion": "71555444", "nombre_tipo_identificacion": "CÉDULA DE CIUDADANÍA",
             "sanciones": "DESTITUCION E INHABILIDAD GENERAL", "duracion_anos": "10", "fecha_efectos_juridicos": "15/01/2023",
             "entidad_sancionado": "MUNICIPIO X", "providencia": "PRIMERA"},
            {"numero_siri": "1", "numero_identificacion": "71555444", "nombre_tipo_identificacion": "CÉDULA DE CIUDADANÍA",
             "sanciones": "DESTITUCION E INHABILIDAD GENERAL", "duracion_anos": "10", "fecha_efectos_juridicos": "15/01/2023",
             "entidad_sancionado": "MUNICIPIO X", "providencia": "SEGUNDA"},
            {"numero_siri": "2", "numero_identificacion": "1088777666", "nombre_tipo_identificacion": "CÉDULA DE CIUDADANÍA",
             "sanciones": "DESTITUCION", "fecha_efectos_juridicos": "01/01/2015", "providencia": "UNICA"},
        ]
    else:
        filas = [{"nombre_entidad": "Z ENTIDAD DE PRUEBA", "documento_contratista": "900123456", "numero_de_resolucion": "X"}]
        for k in range(5):
            filas.append({"nombre_entidad": f"ENTIDAD {k}", "documento_contratista": "900123456-1", "numero_de_resolucion": f"R{k}",
                          "fecha_de_firmeza": f"2024-0{k + 1}-10T00:00:00.000", "valor_sancion": "1000000"})
        for k in range(2):
            filas.append({"nombre_entidad": "ENTIDAD Y", "documento_contratista": "800555444", "numero_de_resolucion": f"S{k}",
                          "fecha_de_firmeza": f"2025-0{k + 1}-10T00:00:00.000"})
        filas.append({"nombre_entidad": "ENTIDAD Z", "documento_contratista": "811222333", "numero_de_resolucion": "V1",
                      "fecha_de_firmeza": "2015-01-10T00:00:00.000"})
        filas.append({"nombre_entidad": "ENTIDAD Z", "documento_contratista": "811222333", "numero_de_resolucion": "V2",
                      "fecha_de_firmeza": "2016-01-10T00:00:00.000"})
    return _Resp(json.dumps(filas).encode())


def test_registros_descarga_normaliza_y_cachea(tmp_path):
    conn = db.connect(tmp_path / "r.db")
    res = registros.actualizar(conn, abrir=_abrir_registros)
    assert res["siri"] == {"filas": 2, "descargado": True}       # la segunda instancia reemplaza a la primera
    assert res["multas"]["filas"] == 9                            # sin el registro de prueba
    assert conn.execute("SELECT COUNT(*) FROM reg_multas WHERE documento = '900123456'").fetchone()[0] == 5
    siri = conn.execute("SELECT destitucion, desde, hasta FROM reg_siri WHERE documento='71555444'").fetchone()
    assert tuple(siri) == (1, "2023-01-15", "2033-01-15")
    # Datos al día: no se vuelve a descargar
    assert registros.actualizar(conn, abrir=lambda url: pytest.fail("no debía descargar"))["siri"]["descargado"] is False
    ant = registros.antecedentes(conn, "900.123.456-1")
    assert len(ant["multas"]) == 5 and ant["siri"] == []
    assert registros.estado(conn)["siri"]["filas"] == 2
    conn.close()


def test_reglas_de_sanciones_y_multas(tmp_path):
    cc = {"tipodocproveedor": "Cédula de Ciudadanía", "modalidad_de_contratacion": "Contratación directa"}
    recs = [
        _rec(1, documento_proveedor="71555444", fecha_de_firma="2025-06-01T00:00:00.000", **cc),            # destituido hace 2 años
        _rec(2, documento_proveedor="1088777666", fecha_de_firma="2025-06-01T00:00:00.000", **cc),          # destitución de 2015: ya pasaron 5 años
        _rec(3, identificaci_n_representante_legal="71555444", fecha_de_firma="2025-06-01T00:00:00.000"),   # representante legal
        _rec(4, documento_proveedor="9001234561", fecha_de_firma="2025-06-01T00:00:00.000"),                # 5 multas (NIT con DV)
        _rec(5, documento_proveedor="800555444", fecha_de_firma="2025-06-01T00:00:00.000"),                 # 2 multas
        _rec(6, documento_proveedor="811222333", fecha_de_firma="2025-06-01T00:00:00.000"),                 # multas viejas
    ]
    a = _escanear(tmp_path, recs, lambda conn: registros.actualizar(conn, abrir=_abrir_registros))
    assert a["T-1"]["R21_SANCIONADO_DESTITUCION"][0] == "alta" and "5 años" in a["T-1"]["R21_SANCIONADO_DESTITUCION"][1]
    assert "R21_SANCIONADO_DESTITUCION" not in a.get("T-2", {})
    assert a["T-3"]["R21_SANCIONADO_DESTITUCION"][0] == "media"
    assert a["T-4"]["R22_MULTAS_REITERADAS"][0] == "alta" and "RUP" in a["T-4"]["R22_MULTAS_REITERADAS"][1]
    assert a["T-5"]["R22_MULTAS_REITERADAS"][0] == "media"
    assert "R22_MULTAS_REITERADAS" not in a.get("T-6", {})


# ---------------------------------------------------------------------------
# Ingesta de procesos: campos reales de p6dx-8zbt
# ---------------------------------------------------------------------------

def test_ingesta_procesos_usa_la_fecha_de_cierre_real():
    r = ingest_procesos.parse_record({
        "id_del_portafolio": "CO1.BDOS.1", "id_del_proceso": "CO1.REQ.2", "fecha_de_publicacion_del": "2026-10-20T21:43:16.602",
        "fecha_de_publicacion_fase_3": "2026-10-20T16:43:16.602", "fecha_de_recepcion_de": "2026-10-29T08:00:00.000",
        "conteo_de_respuestas_a_ofertas": "0", "proveedores_unicos_con": "1", "respuestas_al_procedimiento": "1",
        "visualizaciones_del": "23", "adjudicado": "Si", "fecha_adjudicacion": "2026-11-12T19:57:44.158",
    })
    assert (r["fecha_publicacion"], r["fecha_cierre"], r["numero_oferentes"]) == ("2026-10-20", "2026-10-29", 1)
    assert r["visualizaciones"] == 23 and r["adjudicado"] == 1 and r["fecha_adjudicacion"] == "2026-11-12"


def test_ingesta_procesos_solo_de_los_contratos_locales(tmp_path, monkeypatch):
    path = tmp_path / "p.db"
    conn = db.connect(path)
    db.init_schema(conn)
    db.upsert_records(conn, [_rec(i, proceso_de_compra=f"CO1.BDOS.{i}") for i in range(1, 6)] + [
        # Sin convocatoria pública: R15 no los evalúa, así que no se descargan.
        _rec(8, proceso_de_compra="CO1.BDOS.8", modalidad_de_contratacion="Contratación directa"),
        _rec(9, proceso_de_compra="CO1.BDOS.9", modalidad_de_contratacion="Contratación régimen especial"),
    ])
    conn.commit()
    conn.close()
    monkeypatch.setattr(ingest_procesos, "DB_PATH", path)
    monkeypatch.setattr(ingest_procesos, "LOTE_IDS", 2)
    pedidos = []

    def abrir(url):
        where = parse_qs(urlparse(url).query)["$where"][0]
        ids = [x.strip("'") for x in where[where.index("(") + 1:-1].split(",")]
        pedidos.append(ids)
        # El proceso 5 no está publicado; el 1 llega con dos fases (se conserva la adjudicada).
        filas = [{"id_del_portafolio": i, "fecha_de_publicacion_del": "2025-04-01T00:00:00.000",
                  "fecha_de_recepcion_de": "2025-04-10T00:00:00.000", "proveedores_unicos_con": "3",
                  "adjudicado": "Si"} for i in ids if i != "CO1.BDOS.5"]
        if "CO1.BDOS.1" in ids:
            filas.append({"id_del_portafolio": "CO1.BDOS.1", "fecha_de_publicacion_del": "2025-01-01T00:00:00.000",
                          "adjudicado": "No"})
        return filas

    res = ingest_procesos.ingest_contratos(abrir=abrir, hilos=1)
    assert res == {"pedidos": 5, "encontrados": 4, "fallidos": 0}
    assert [len(p) for p in pedidos] == [2, 2, 1]  # lotes de LOTE_IDS identificadores, sin el dataset completo
    assert not {"CO1.BDOS.8", "CO1.BDOS.9"} & {i for p in pedidos for i in p}
    conn = db.connect(path)
    assert tuple(conn.execute("SELECT fecha_cierre, numero_oferentes, fecha_publicacion, primera_publicacion FROM procesos "
                              "WHERE proceso_de_compra='CO1.BDOS.1'").fetchone()) == ("2025-04-10", 3, "2025-04-01", "2025-01-01")
    conn.close()

    # Al volver a ejecutarlo solo pide lo que falta; con refrescar vuelve a pedir todo.
    pedidos.clear()
    ingest_procesos.ingest_contratos(abrir=abrir, hilos=1)
    assert pedidos == [["CO1.BDOS.5"]]
    pedidos.clear()
    assert ingest_procesos.ingest_contratos(refrescar=True, abrir=abrir, hilos=3)["pedidos"] == 5


def test_analisis_desde_la_consola_sin_servidor(tmp_path, capsys):
    import irregularity_engine
    path = tmp_path / "c.db"
    conn = db.connect(path)
    db.init_schema(conn)
    db.upsert_records(conn, [_rec(1, proceso_de_compra="CO1.BDOS.1", valor_del_contrato="900000000")])
    conn.execute("CREATE TABLE procesos (proceso_de_compra TEXT PRIMARY KEY, fecha_publicacion TEXT, "
                 "fecha_cierre TEXT, numero_oferentes INTEGER)")
    conn.execute("INSERT INTO procesos VALUES ('CO1.BDOS.1', '2025-04-01', '2025-04-20', 1)")
    conn.commit()
    conn.close()
    r = irregularity_engine.analizar_desde_consola(path, ("R15_OFERENTE_UNICO",))
    assert r["status"] == "ok" and r["por_tipo"] == {"R15_OFERENTE_UNICO": 1}
    salida = capsys.readouterr().out
    assert "Oferente único (R15): 1" in salida and "no hace falta el servidor" in salida


# ---------------------------------------------------------------------------
# Expediente en vivo: línea de tiempo y señales
# ---------------------------------------------------------------------------

def _datos_expediente():
    return {
        "errores": {},
        "contrato": {
            "id_contrato": "CO1.PCCNTR.1", "nombre_entidad": "ALCALDÍA X", "proceso_de_compra": "CO1.BDOS.1",
            "modalidad_de_contratacion": "Licitación pública", "valor_del_contrato": "900000000", "estado_contrato": "En ejecución",
            "fecha_de_firma": "2026-08-13T00:00:00.000", "fecha_de_inicio_del_contrato": "2026-08-14T00:00:00.000",
            "fecha_de_fin_del_contrato": "2026-12-31T00:00:00.000", "nombre_supervisor": "No Definido",
            "n_mero_de_documento_supervisor": "No Definido", "documento_proveedor": "900111222",
            "urlproceso": {"url": "https://community.secop.gov.co/x"},
        },
        "procesos": [
            {"id_del_portafolio": "CO1.BDOS.1", "id_contrato": "No definido", "fecha_de_publicacion_del": "2026-07-01T00:00:00.000"},
            {"id_del_portafolio": "CO1.BDOS.1", "id_contrato": "CO1.PCCNTR.1", "fecha_de_publicacion_del": "2026-08-01T00:00:00.000",
             "fecha_de_recepcion_de": "2026-08-03T00:00:00.000", "fecha_adjudicacion": "2026-08-11T00:00:00.000",
             "visualizaciones_del": "0", "proveedores_unicos_con": "1", "adjudicado": "Si"},
        ],
        "garantias": [],
        "ejecucion": [
            {"fechadeentregaesperada": "2026-09-01T17:00:00.000", "fechadeentregareal": "2026-09-20T17:00:00.000"},
            {"fechadeentregaesperada": "2026-10-01T17:00:00.000", "fechadeentregareal": None},
            {"fechadeentregaesperada": "2026-11-01T17:00:00.000", "fechadeentregareal": "2026-11-01T17:00:00.000"},
            {"fechadeentregaesperada": "2027-01-01T17:00:00.000", "fechadeentregareal": None},
        ],
        "modificaciones": [{"fecha_de_aprobacion": "2026-10-15T00:00:00.000"}],
        "suspensiones": [],
        "proveedor": [{"nombre_entidad": "ALCALDÍA X", "n": "11", "valor": "8100000000"},
                      {"nombre_entidad": "OTRA", "n": "2", "valor": "900000000"}],
    }


def test_linea_de_tiempo_y_senales():
    x = expediente.analizar(_datos_expediente(), "CO1.PCCNTR.1", hoy=date(2026, 12, 7))
    eventos = [(e["evento"], e["fecha"], e["dias_desde_anterior"]) for e in x["linea_tiempo"]]
    assert eventos[:5] == [("Proceso publicado", "2026-07-01", None), ("Cierre de ofertas", "2026-08-03", 33),
                           ("Adjudicado", "2026-08-11", 8), ("Firma", "2026-08-13", 2), ("Inicio", "2026-08-14", 1)]
    assert x["linea_tiempo"][-1]["evento"] == "Fin previsto" and x["linea_tiempo"][-1]["futuro"] is True
    claves = {s["clave"]: s for s in x["senales"]}
    assert {"SIN_SUPERVISOR", "SIN_GARANTIA", "ENTREGAS_RETRASADAS", "POCAS_VISUALIZACIONES",
            "OFERENTE_UNICO", "DEPENDENCIA_PROVEEDOR"} <= set(claves)
    assert claves["SIN_GARANTIA"]["severidad"] == "media" and "obligatoria" in claves["SIN_GARANTIA"]["detalle"]
    assert claves["ENTREGAS_RETRASADAS"]["detalle"].startswith("2 de 3")
    assert claves["DEPENDENCIA_PROVEEDOR"]["severidad"] == "info" and "90%" in claves["DEPENDENCIA_PROVEEDOR"]["detalle"]
    assert all(s["normas"] for s in x["senales"] if s["severidad"] != "info")
    # Llevaba un mes publicado: no se dice que dieron pocos días aunque la última fase durara dos.
    assert "VENTANA_CORTA" not in claves
    una_fase = _datos_expediente()
    una_fase["procesos"].pop(0)
    z = {s["clave"]: s for s in expediente.analizar(una_fase, "CO1.PCCNTR.1", hoy=date(2026, 12, 7))["senales"]}
    assert "primera publicación (2026-08-01)" in z["VENTANA_CORTA"]["detalle"]
    # Si la base local ya tiene la alerta R15, el expediente no la repite
    y = expediente.analizar(una_fase, "CO1.PCCNTR.1", hoy=date(2026, 12, 7),
                            alertas_locales={"R15_OFERENTE_UNICO", "R15_VENTANA_LICITACION_CORTA"})
    assert not {"OFERENTE_UNICO", "VENTANA_CORTA"} & {s["clave"] for s in y["senales"]}


def test_garantia_no_se_exige_en_directa_pequena():
    d = _datos_expediente()
    d["contrato"].update(modalidad_de_contratacion="Contratación directa", valor_del_contrato="50000000")
    x = expediente.analizar(d, "CO1.PCCNTR.1", hoy=date(2026, 12, 7))
    assert "SIN_GARANTIA" not in {s["clave"] for s in x["senales"]}


def _abrir_expediente(llamadas):
    datos = _datos_expediente()
    por_dataset = {"gjp9-cutm": [], "mfmm-jqmq": datos["ejecucion"], "u8cx-r425": datos["modificaciones"],
                   "u99c-7mfm": [], "p6dx-8zbt": datos["procesos"]}

    def abrir(url):
        llamadas.append(url)
        ds = urlparse(url).path.rsplit("/", 1)[-1].replace(".json", "")
        q = parse_qs(urlparse(url).query)
        if ds == "jbjy-vk9h":
            return _Resp(json.dumps(datos["proveedor"] if "$group" in q else [datos["contrato"]]).encode())
        return _Resp(json.dumps(por_dataset[ds]).encode())
    return abrir


def test_expediente_con_cache(tmp_path):
    conn = db.connect(tmp_path / "e.db")
    llamadas = []
    x = expediente.obtener(conn, "CO1.PCCNTR.1", abrir=_abrir_expediente(llamadas), hoy=date(2026, 12, 7))
    assert x["encontrado"] and x["en_cache"] is False and len(llamadas) == 7
    y = expediente.obtener(conn, "CO1.PCCNTR.1", abrir=lambda u: pytest.fail("debía usar la copia guardada"))
    assert y["en_cache"] is True and y["linea_tiempo"] == x["linea_tiempo"]
    expediente.obtener(conn, "CO1.PCCNTR.1", refrescar=True, abrir=_abrir_expediente(llamadas), hoy=date(2026, 12, 7))
    assert len(llamadas) == 14

    def caida(url):
        raise OSError("sin red")
    z = expediente.obtener(conn, "CO1.PCCNTR.1", refrescar=True, abrir=caida)
    assert z["en_cache"] is True and "no respondió" in z["aviso"]
    with pytest.raises(ConnectionError):
        expediente.obtener(conn, "OTRO", abrir=caida)
    conn.close()


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    path = tmp_path / "secop.db"
    monkeypatch.setenv("SECOP_DB_PATH", str(path))
    monkeypatch.setenv("VIGIA_DISABLE_BACKGROUND", "1")
    conn = db.connect(path)
    db.init_schema(conn)
    db.upsert_records(conn, [_rec(1, id_contrato="CO1.PCCNTR.1", nombre_entidad="ALCALDÍA X",
                                   identificaci_n_representante_legal="71555000"),
                             _rec(2, nombre_entidad="ALCALDÍA X", identificaci_n_representante_legal="71555000")])
    conn.commit()
    conn.close()
    import api
    importlib.reload(api)
    from fastapi.testclient import TestClient
    with TestClient(api.app) as c:
        yield c, api


def test_api_expediente_y_denuncia(api_client, monkeypatch):
    c, api = api_client
    llamadas = []
    original = expediente.descargar
    monkeypatch.setattr(api.expediente, "descargar", lambda idc, abrir=None: original(idc, _abrir_expediente(llamadas)))
    x = c.get("/api/contratos/CO1.PCCNTR.1/expediente").json()
    assert x["linea_tiempo"] and any(s["clave"] == "SIN_GARANTIA" for s in x["senales"])
    assert c.post("/api/scan/run").json()["status"] == "ok"
    alertas = c.get("/api/contratos/CO1.PCCNTR.1/alertas").json()["alertas"]
    r17 = next(a for a in alertas if a["rule_id"] == "R17_REPRESENTANTE_COMPARTIDO")
    assert r17["norma"] and "2153" in r17["norma"]
    den = c.get("/api/contratos/CO1.PCCNTR.1/denuncia").json()
    titulos = [h["titulo"] for h in den["hallazgos"]]
    assert any("garantía" in t for t in titulos)          # la señal del expediente entra a la denuncia
    assert "sic" in [d["clave"] for d in den["destinatarios"]]  # posible colusión: SIC
    assert c.get("/api/registros").json()["fuentes"]["siri"].startswith("https://www.datos.gov.co/d/iaeu-rcn6")


def test_api_expediente_sin_red(api_client, monkeypatch):
    c, api = api_client

    def caida(idc, abrir=None):
        return {"errores": {"contrato": "sin red"}, "contrato": None}
    monkeypatch.setattr(api.expediente, "descargar", caida)
    r = c.get("/api/contratos/CO1.PCCNTR.9/expediente")
    assert r.status_code == 502 and "SECOP II" in r.json()["detail"]


def test_dashboard_descarga_procesos_al_actualizar(api_client, monkeypatch):
    """El botón «Actualizar» del dashboard también trae los procesos de licitación (R15), con progreso."""
    c, api = api_client
    conn = db.connect(api.DB_PATH)
    conn.execute("UPDATE contratos SET proceso_de_compra = 'CO1.BDOS.' || rowid")
    conn.commit()
    conn.close()
    monkeypatch.delenv("VIGIA_PROCESOS", raising=False)
    monkeypatch.setattr(api.ingest_procesos, "_abrir", lambda url: [
        {"id_del_portafolio": i, "fecha_de_publicacion_del": "2025-04-01T00:00:00.000",
         "fecha_de_recepcion_de": "2025-04-01T00:00:00.000", "proveedores_unicos_con": "1", "adjudicado": "Si"}
        for i in ("CO1.BDOS.1", "CO1.BDOS.2")])
    job = {}
    res = api._actualizar_procesos(job)
    assert res == {"pedidos": 2, "encontrados": 2, "fallidos": 0}
    assert job["step"] == "procesos" and job["procesos"] == {"hechos": 2, "total": 2}
    scan = c.post("/api/scan/run").json()
    assert scan["status"] == "ok" and scan["by_rule"]["R15_VENTANA_LICITACION_CORTA"] >= 2

    # Sin red el escaneo sigue: solo queda un aviso.
    def caida(url):
        raise OSError("sin red")
    monkeypatch.setattr(api.ingest_procesos, "_abrir", caida)
    monkeypatch.setattr(api.ingest_procesos.time, "sleep", lambda s: None)
    conn = db.connect(api.DB_PATH)
    conn.execute("DELETE FROM procesos")
    conn.commit()
    conn.close()
    job = {}
    assert api._actualizar_procesos(job)["fallidos"] == 2
    monkeypatch.setenv("VIGIA_PROCESOS", "0")
    assert api._actualizar_procesos({}) is None


def test_migracion_de_esquema_rapida_y_sin_ciclos(tmp_path, capsys):
    path = tmp_path / "m.db"
    conn = db.connect(path)
    db.init_schema(conn)
    db.upsert_records(conn, [_rec(1, orden="Territorial"), _rec(2, orden="Nacional"), _rec(3, orden="No Definido")])
    conn.execute("UPDATE contratos SET schema_version = 3, orden_entidad = NULL")
    # Fila de una versión vieja cuyo raw_json está dañado, y otra cuyo raw_json ya no da el mismo id.
    conn.execute("UPDATE contratos SET schema_version = 2, raw_json = '{dañado' WHERE id_contrato = 'T-3'")
    conn.execute("INSERT INTO contratos (id_contrato, raw_json, schema_version, ingested_at) "
                 "VALUES ('VIEJO', '{\"x\": 1}', 1, '2025-01-01')")
    conn.commit()
    assert db.backfill_normalized(conn) == 4  # 2 por SQL + 2 re-normalizados (T-3 y VIEJO), sin ciclo infinito
    filas = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT id_contrato, orden_entidad, schema_version FROM contratos")}
    assert filas["T-1"] == ("Territorial", db.SCHEMA_VERSION) and filas["T-2"] == ("Nacional", db.SCHEMA_VERSION)
    assert filas["T-3"][1] == filas["VIEJO"][1] == db.SCHEMA_VERSION
    assert "solo se hace una vez" in capsys.readouterr().out
    assert db.backfill_normalized(conn) == 0
    conn.close()


def test_lista_de_documentos_del_contrato(monkeypatch):
    import secop_docs
    url = "https://community.secop.gov.co/Public/Archive/RetrieveFile/Index?DocumentId="
    f = lambda i, nombre, contrato=None, **x: {"id_documento": str(i), "nombre_archivo": nombre, "proceso": "CO1.BDOS.1", "n_mero_de_contrato": contrato,  # noqa: E731
                                               "tamanno_archivo": "10", "fecha_carga": f"2026-05-0{i}T00:00:00.000", "url_descarga_documento": {"url": url + str(i)}, **x}
    pedidos = []

    def consulta(_abrir, dataset, **p):
        pedidos.append((dataset, p["where"]))
        return [f(1, "ESTUDIOS PREVIOS.pdf"), f(2, "DGRG 2662.pdf", "C1"), f(2, "DGRG 2662.pdf", "C1"), f(3, "Contrato No 9.pdf", "C2"),
                f(4, "malo.pdf", "C1", url_descarga_documento={"url": "javascript:alert(1)"})]
    monkeypatch.setattr(expediente, "_consulta", consulta)
    r = secop_docs.listar({"id_contrato": "C1", "proceso_de_compra": "CO1.BDOS.1"})
    assert [(d["nombre"], d["tipo"], d["etapa"]) for d in r] == [("DGRG 2662.pdf", "otro", "contrato"), ("ESTUDIOS PREVIOS.pdf", "estudios_previos", "proceso")]
    assert pedidos == [("dmgg-8hin", "n_mero_de_contrato='C1' OR proceso='CO1.BDOS.1'")]

    class Sesion:
        veces = 0

        def get(self, *_a, **k):
            Sesion.veces += 1
            assert "Mozilla" not in k["headers"]["User-Agent"]  # no se hace pasar por un navegador
            return type("R", (), {"status_code": 403})()
    import requests
    monkeypatch.setattr(requests, "Session", Sesion)
    archivos, registro = secop_docs.buscar({"id_contrato": "C1", "proceso_de_compra": "CO1.BDOS.1"})
    assert archivos == [] and Sesion.veces == 1 and registro[-1] == secop_docs.SOLO_NAVEGADOR
