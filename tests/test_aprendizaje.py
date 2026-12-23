"""Los modelos que aprenden de los contratos: aprenden lo que deben, se examinan con contratos nuevos y se callan si no aprueban."""
import json
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

pytest.importorskip("sklearn")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import abiertos  # noqa: E402
import aprendizaje  # noqa: E402
import db  # noqa: E402
from irregularity_engine import IrregularityEngine  # noqa: E402

LUGARES = ["Tunja", "Neiva", "Pasto", "Yopal", "Mocoa", "Leticia", "Quibdó", "Sincelejo", "Riohacha", "Florencia"]
OBRAS = ["Construcción de {} en {}", "Mejoramiento y pavimentación de {} de {}", "Obras de adecuación de {} en el municipio de {}"]
COSAS_OBRA = ["la placa huella", "el puente peatonal", "la cubierta del coliseo", "las aulas del colegio", "el acueducto veredal"]
COMPRAS = ["Suministro de {} para la alcaldía de {}", "Adquisición de {} con destino al municipio de {}", "Compraventa de {} para {}"]
COSAS_COMPRA = ["combustible", "papelería y tóner", "uniformes escolares", "equipos de cómputo", "kits de aseo"]
SERVICIOS = ["Prestación de servicios de {} en {}", "Prestar los servicios de {} a la entidad en {}"]
COSAS_SERVICIO = ["vigilancia privada", "capacitación docente", "aseo y cafetería", "transporte escolar", "salud ocupacional"]
TRABAJOS = {"abogado para apoyar la oficina jurídica": 5e6, "auxiliar de enfermería en el hospital local": 2.5e6, "médico especialista en anestesiología": 22e6,
            "conductor de la secretaría de gobierno": 2e6, "ingeniero civil para apoyar la supervisión": 6e6}
SERVICIOS_PROFESIONALES = "Servicios profesionales y apoyo a la gestión"
INICIO = date(2025, 1, 1)


def fila(cid, n, **over):
    r = {"id_contrato": cid, "nombre_entidad": f"ALCALDÍA DE {LUGARES[n % 10].upper()}", "nit_entidad": f"80011{n % 10}", "departamento": "Boyacá",
         "fecha_de_firma": (INICIO + timedelta(days=n % 400)).isoformat(), "modalidad_de_contratacion": "Selección Abreviada de Menor Cuantía",
         "tipo_doc_proveedor": "NIT", "valor_del_contrato": 60e6, "proveedor_key": f"P{n}", "proveedor_adjudicado": f"EMPRESA {n} SAS", "raw_json": "{}", "ingested_at": "2025-01-01"}
    return {**r, **over}


def guardar(conn, filas):
    for f in filas:
        conn.execute(f"INSERT INTO contratos ({', '.join(f)}) VALUES ({', '.join('?' * len(f))})", list(f.values()))
    conn.commit()


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    azar = random.Random(5)
    ruta = tmp_path_factory.mktemp("aprende") / "s.db"
    conn = db.connect(ruta)
    db.init_schema(conn)
    filas = []
    for n in range(1500):
        for clase, frases, cosas in (("Obra", OBRAS, COSAS_OBRA), ("Suministros", COMPRAS, COSAS_COMPRA), ("Prestación de servicios", SERVICIOS, COSAS_SERVICIO)):
            filas.append(fila(f"{clase[0]}{n}", n, tipo_de_contrato=clase, objeto_del_contrato=azar.choice(frases).format(azar.choice(cosas), azar.choice(LUGARES))))
    persona = dict(tipo_de_contrato="Prestación de servicios", tipo_doc_proveedor="Cédula de Ciudadanía", modalidad_de_contratacion="Contratación directa",
                   justificacion_modalidad=SERVICIOS_PROFESIONALES)
    for n in range(4000):
        trabajo, pago = azar.choice(list(TRABAJOS.items()))
        ini = INICIO + timedelta(days=n % 300)
        filas.append(fila(f"H{n}", n, objeto_del_contrato=f"Prestación de servicios como {trabajo} de {azar.choice(LUGARES)}", fecha_inicio=ini.isoformat(),
                          fecha_fin=(ini + timedelta(days=182)).isoformat(), valor_del_contrato=6 * pago * azar.uniform(0.85, 1.15), proveedor_key=f"C{n}", **persona))
    pago = lambda objeto, mensual: dict(objeto_del_contrato=objeto, fecha_inicio="2025-03-01", fecha_fin="2025-08-30", valor_del_contrato=6 * mensual, **persona)  # noqa: E731
    directa = dict(modalidad_de_contratacion="Contratación directa", justificacion_modalidad=SERVICIOS_PROFESIONALES, tipo_de_contrato="Prestación de servicios")
    filas += [
        fila("CARO", 3, **pago("Prestación de servicios como abogado para apoyar la oficina jurídica de Yopal", 24e6)),
        fila("MEDICO", 3, **pago("Prestación de servicios como médico especialista en anestesiología de Yopal", 23e6)),
        fila("OBRA-MAL", 3, objeto_del_contrato="Construcción de el puente peatonal en Mocoa, según documento 52.111.222", valor_del_contrato=180e6, **directa),
        fila("COMPRA-MAL", 3, objeto_del_contrato="Suministro de combustible para la alcaldía de Pasto", **directa),
        fila("ASESORA", 3, objeto_del_contrato="Asesoría para la construcción de el puente peatonal en Mocoa", **directa),
        fila("AYUDANTE", 3, **{**pago("Construcción de el puente peatonal en Mocoa como ayudante de obra", 3e6)}),
    ]
    guardar(conn, filas)
    IrregularityEngine(ruta).run_full_scan()
    yield conn
    conn.close()


def _alertas(conn, regla):
    return {r[0]: r[1] for r in conn.execute("SELECT id_contrato, description FROM alertas WHERE rule_id = ?", (regla,))}


def test_reconoce_obras_y_compras_firmadas_como_servicios(base):
    a = _alertas(base, "R31_CAUSAL_NO_CORRESPONDE")
    assert set(a) == {"OBRA-MAL", "COMPRA-MAL"}
    assert "describe una obra" in a["OBRA-MAL"] and "describe una compra" in a["COMPRA-MAL"]
    assert "52.111.222" in a["OBRA-MAL"]  # el objeto va sin tocar: así publicar.py reconoce y oculta los documentos de identidad


def test_honorarios_compara_con_el_mismo_trabajo(base):
    a = _alertas(base, "R27_HONORARIOS_ATIPICOS")
    assert set(a) == {"CARO"}  # el médico cobra casi lo mismo, pero eso es lo normal para su trabajo
    assert "contratos de otras personas con un objeto muy parecido" in a["CARO"]


def test_cada_modelo_cuenta_cuanto_acierta(base):
    f = {x["clave"]: x for x in aprendizaje.fichas(base)}
    assert set(f) == {"objetos", "honorarios"}
    assert f["objetos"]["usado"] and f["objetos"]["acierto"] >= 0.93 and 0 < f["objetos"]["examen"] < f["objetos"]["aprendio"]
    assert f["honorarios"]["usado"] and f["honorarios"]["dentro_de_dos"] >= 0.9 and f["honorarios"]["normales"] >= 1
    assert aprendizaje.fichas(sqlite3.connect(":memory:")) == []  # una base de antes


def test_si_no_aprueba_el_examen_no_se_usa(base, monkeypatch):
    monkeypatch.setattr(aprendizaje, "EXIGIDO_OBJETOS", 1.01)
    lista, ficha = aprendizaje.objetos_que_no_corresponden(base)
    assert lista == [] and not ficha["usado"] and ficha["motivo"] == "no_llego"


def test_con_pocos_contratos_no_inventa(tmp_path):
    ruta = tmp_path / "s.db"
    conn = db.connect(ruta)
    db.init_schema(conn)
    guardar(conn, [fila("X", 1, tipo_de_contrato="Prestación de servicios", modalidad_de_contratacion="Contratación directa", justificacion_modalidad=SERVICIOS_PROFESIONALES,
                        objeto_del_contrato="Suministro de combustible para la alcaldía de Pasto")])
    IrregularityEngine(ruta).run_full_scan()
    assert not _alertas(conn, "R31_CAUSAL_NO_CORRESPONDE")
    assert {x["motivo"] for x in aprendizaje.fichas(conn)} == {"pocos_datos"}
    assert aprendizaje.un_oferente(conn, [])[1]["motivo"] == "pocos_datos"


def test_si_un_modelo_falla_el_analisis_sigue(tmp_path, monkeypatch):
    def roto(_conn):
        raise MemoryError("sin memoria")
    monkeypatch.setattr(aprendizaje, "honorarios", roto)
    ruta = tmp_path / "s.db"
    conn = db.connect(ruta)
    db.init_schema(conn)
    guardar(conn, [fila("X", 1, tipo_de_contrato="Obra", objeto_del_contrato="Construcción de la placa huella en Pasto")])
    assert IrregularityEngine(ruta).run_full_scan()["status"] == "ok"


@pytest.fixture(scope="module")
def procesos(tmp_path_factory):
    """En Mocoa casi siempre llega una sola oferta; en Tunja, casi nunca."""
    import ingest_procesos
    azar = random.Random(9)
    ruta = tmp_path_factory.mktemp("procesos") / "s.db"
    conn = db.connect(ruta)
    db.init_schema(conn)
    antes, ingest_procesos.get_connection = ingest_procesos.get_connection, lambda: db.connect(ruta)
    ingest_procesos.ensure_table(silencioso=True)
    ingest_procesos.get_connection = antes
    for n in range(4000):
        solo = n % 2 == 0
        p = {"proceso_de_compra": f"B{n}", "nombre_entidad": "ALCALDÍA DE MOCOA" if solo else "ALCALDÍA DE TUNJA", "departamento": "Putumayo" if solo else "Boyacá",
             "modalidad": "Mínima cuantía", "tipo_contrato": "Suministros", "cuantia": 40e6, "fecha_publicacion": (INICIO + timedelta(hours=2 * n)).isoformat(),
             "numero_oferentes": 1 if (azar.random() < 0.95) == solo else 4}
        conn.execute(f"INSERT INTO procesos ({', '.join(p)}) VALUES ({', '.join('?' * len(p))})", list(p.values()))
        conn.execute("INSERT INTO contratos (id_contrato, proceso_de_compra, objeto_del_contrato, raw_json, ingested_at) VALUES (?, ?, 'Suministro de papelería', '{}', '2025-01-01')", (f"K{n}", f"B{n}"))
    conn.commit()
    yield conn
    conn.close()


def test_preve_donde_llegara_una_sola_oferta(procesos):
    abierto = lambda i, ent, dep: {"id_proceso": i, "entidad": ent, "departamento": dep, "modalidad": "Mínima cuantía", "tipo_contrato": "Suministros",  # noqa: E731
                                   "cuantia": 40e6, "descripcion": "Suministro de papelería"}
    prob, ficha = aprendizaje.un_oferente(procesos, [abierto("M", "ALCALDÍA DE MOCOA", "Putumayo"), abierto("T", "Alcaldía de Tunja", "Boyacá")])
    assert set(prob) == {"M"} and prob["M"] >= ficha["umbral"]
    assert ficha["usado"] and ficha["acierto"] >= 0.88 and 0.4 < ficha["sin_modelo"] < 0.6
    json.dumps(ficha)


def test_el_pronostico_no_repite_otra_senal():
    ficha = {"acierto": 0.908}
    entidad = abiertos._s("ENTIDAD_SIN_COMPETENCIA", 10, "A esta entidad casi siempre le llega una sola oferta", "En 9 de 10 procesos hubo un solo oferente.", "¿?", "seleccion")
    r = abiertos._agregar_pronostico([entidad], 0.93, ficha)
    assert [s["codigo"] for s in r] == ["PRONOSTICO_UNA_OFERTA"]
    assert "93 %" in r[0]["detalle"] and "91 de cada 100" in r[0]["detalle"] and "En 9 de 10" in r[0]["detalle"]
    mismo = abiertos._s("SIEMPRE_EL_MISMO", 25, "t", "d", "¿?", "seleccion")
    assert abiertos._agregar_pronostico([mismo], 0.93, ficha) == [mismo]
