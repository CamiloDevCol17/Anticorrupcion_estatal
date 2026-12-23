"""Reglas R24–R30, falsos positivos corregidos y coherencia entre reglas, leyes y títulos sencillos."""
import random
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import db  # noqa: E402
import demo_data  # noqa: E402
import ingest_procesos  # noqa: E402
from irregularity_engine import RULES, SIN_ERRORES_DE_VALOR, VALOR_SEGURO, IrregularityEngine  # noqa: E402
from legal import LEGAL, SENCILLO  # noqa: E402

LUNES = date(2025, 3, 3)


def contrato(cid, **over):
    azar = random.Random(f"{cid}-7")  # lo que no se indica sale siempre igual, sin importar qué otras pruebas corrieron antes
    r = demo_data._record(azar.randrange(10**6), azar, LUNES, 1)
    r.update(id_contrato=cid, nombre_entidad="ALCALDÍA DE PRUEBA", nit_entidad="800111222", departamento="Boyacá", ciudad="Tunja",
             domicilio_representante_legal="Calle 5 # 3-20", valor_del_contrato="20000000", valor_pagado="0")
    r.update(over)
    return r


def analizar(tmp_path, contratos, procesos=(), config=None):
    ruta = tmp_path / "s.db"
    conn = db.connect(ruta)
    db.init_schema(conn)
    db.upsert_records(conn, contratos)
    conn.commit()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ingest_procesos, "get_connection", lambda: db.connect(ruta))
        ingest_procesos.ensure_table(silencioso=True)
    for p in procesos:
        conn.execute(f"INSERT INTO procesos ({', '.join(p)}) VALUES ({', '.join('?' * len(p))})", list(p.values()))
    conn.commit()
    IrregularityEngine(ruta, config=config).run_full_scan()
    alertas = {}
    for r in conn.execute("SELECT id_contrato, rule_id, description, severity FROM alertas"):
        alertas.setdefault(r[0], {})[r[1]] = (r[2], r[3])
    return conn, alertas


def dia(d):
    return f"{d.isoformat()}T00:00:00.000"


def test_cada_regla_tiene_ley_y_titulo_sencillo():
    assert set(RULES) == set(LEGAL) == set(SENCILLO)
    for r, titulo in SENCILLO.items():
        assert 5 < len(titulo) <= 60, r
    for r, info in LEGAL.items():
        assert info["explicacion"] and "entidad" in info["autoridades"], r
        if info["solidez"] != "debil":  # lo que puede llegar a una denuncia siempre cita la ley y pregunta algo concreto
            assert info["normas"] and info["preguntas"], r


def test_r24_adicion_frente_al_tope_legal(tmp_path):
    lic = dict(modalidad_de_contratacion="Licitación pública", tipo_de_contrato="Obra", tipodocproveedor="NIT")
    hoy = date.today()
    firma = dia(date(hoy.year, 1, 15) if hoy.month > 1 else hoy)
    _, a = analizar(tmp_path, [
        contrato("PASA", proceso_de_compra="P1", valor_del_contrato="210000000", fecha_de_firma=firma, **lic),
        contrato("CERCA", proceso_de_compra="P2", valor_del_contrato="149000000", fecha_de_firma=firma, **lic),
        contrato("BIEN", proceso_de_compra="P3", valor_del_contrato="120000000", fecha_de_firma=firma, **lic),
        contrato("INTERV", proceso_de_compra="P4", valor_del_contrato="210000000", fecha_de_firma=firma, **{**lic, "tipo_de_contrato": "Interventoría"}),
    ], [dict(proceso_de_compra=f"P{i}", valor_adjudicado=1e8, cuantia=1e8) for i in (1, 2, 3, 4)])
    assert "R24_ADICION_SUPERA_TOPE" in a["PASA"] and "110%" in a["PASA"]["R24_ADICION_SUPERA_TOPE"][0]
    assert "R24_ADICION_CERCA_TOPE" in a["CERCA"] and "R24_ADICION_SUPERA_TOPE" not in a["CERCA"]
    assert not {"R24_ADICION_CERCA_TOPE", "R24_ADICION_SUPERA_TOPE"} & set(a.get("BIEN", {}))
    assert not {"R24_ADICION_CERCA_TOPE", "R24_ADICION_SUPERA_TOPE"} & set(a.get("INTERV", {}))  # el tope no aplica a interventorías


def test_r24_no_acusa_a_la_entidad_que_vende(tmp_path):
    """En una venta la entidad recibe la plata: que el precio final sea mayor es bueno para ella."""
    firma = dia(date(date.today().year, 1, 15) if date.today().month > 1 else date.today())
    comun = dict(tipodocproveedor="NIT", valor_del_contrato="210000000", fecha_de_firma=firma)
    _, a = analizar(tmp_path, [
        contrato("VENTA", proceso_de_compra="P1", tipo_de_contrato="Venta muebles", modalidad_de_contratacion="Selección abreviada", **comun),
        contrato("SUBASTA", proceso_de_compra="P2", tipo_de_contrato="Otro", modalidad_de_contratacion="Enajenación de bienes con subasta", **comun),
    ], [dict(proceso_de_compra=f"P{i}", valor_adjudicado=1e8, cuantia=1e8) for i in (1, 2)])
    assert not [r for alertas in a.values() for r in alertas if r.startswith("R24")]


def test_r1_no_llama_pequenos_a_los_contratos_gigantes(tmp_path):
    comun = dict(modalidad_de_contratacion="Contratación directa", justificacion_modalidad_de="Servicios profesionales", tipodocproveedor="NIT")
    grandes = [contrato(f"G{i}", documento_proveedor="900484868", codigo_proveedor="1", valor_del_contrato="25000000000",
                        fecha_de_firma=dia(LUNES + timedelta(days=i)), **comun) for i in range(5)]
    chicos = [contrato(f"C{i}", documento_proveedor="900111222", codigo_proveedor="2", valor_del_contrato="60000000",
                       fecha_de_firma=dia(LUNES + timedelta(days=i)), **comun) for i in range(5)]
    _, a = analizar(tmp_path, grandes + chicos)
    assert not [c for c in a if c.startswith("G") and "R1_FRACCIONAMIENTO" in a[c]]
    assert all("R1_FRACCIONAMIENTO" in a[f"C{i}"] for i in range(5))


def test_r25_supervisor_que_tambien_es_contratista(tmp_path):
    _, a = analizar(tmp_path, [
        contrato("PS", documento_proveedor="52111222", tipodocproveedor="Cédula de Ciudadanía", tipo_de_contrato="Prestación de servicios",
                 fecha_de_firma=dia(LUNES), fecha_de_fin_del_contrato=dia(LUNES + timedelta(days=200)), proveedor_adjudicado="ANA SUPERVISORA"),
        contrato("OBRA", n_mero_de_documento_supervisor="52111222", fecha_de_firma=dia(LUNES + timedelta(days=30))),
        contrato("DESPUES", n_mero_de_documento_supervisor="52111222", fecha_de_firma=dia(LUNES + timedelta(days=300))),
    ])
    assert "ANA SUPERVISORA" in a["OBRA"]["R25_SUPERVISOR_CONTRATISTA"][0]
    assert "R25_SUPERVISOR_CONTRATISTA" not in a.get("DESPUES", {})


def test_r26_vencido_sin_cerrar(tmp_path):
    fin = date.today() - timedelta(days=1100)
    base = dict(tipo_de_contrato="Obra", tipodocproveedor="NIT", valor_del_contrato="900000000", estado_contrato="En ejecución",
                fecha_de_firma=dia(fin - timedelta(days=200)), fecha_de_inicio_del_contrato=dia(fin - timedelta(days=190)))
    _, a = analizar(tmp_path, [
        contrato("ABIERTO", fecha_de_fin_del_contrato=dia(fin), **base),
        contrato("LIQUIDADO", fecha_de_fin_del_contrato=dia(fin), **base, liquidaci_n="Si"),
        contrato("RECIENTE", fecha_de_fin_del_contrato=dia(date.today() - timedelta(days=30)), **base),
    ])
    texto = a["ABIERTO"]["R26_VENCIDO_SIN_CERRAR"][0]
    assert "Ya pasaron los plazos legales" in texto and "obra" in texto
    assert "R26_VENCIDO_SIN_CERRAR" not in a.get("LIQUIDADO", {}) and "R26_VENCIDO_SIN_CERRAR" not in a.get("RECIENTE", {})


def test_r27_honorarios_atipicos(tmp_path):
    ps = dict(modalidad_de_contratacion="Contratación directa", tipo_de_contrato="Prestación de servicios", tipodocproveedor="Cédula de Ciudadanía",
              fecha_de_inicio_del_contrato=dia(LUNES), fecha_de_fin_del_contrato=dia(LUNES + timedelta(days=180)))
    normales = [contrato(f"N{i}", documento_proveedor=str(10_000_000 + i), valor_del_contrato=str(18_000_000 + i * 100_000), **ps) for i in range(24)]
    _, a = analizar(tmp_path, normales + [contrato("CARO", documento_proveedor="99888777", valor_del_contrato="240000000", **ps)])
    assert "veces la mediana" in a["CARO"]["R27_HONORARIOS_ATIPICOS"][0]
    assert not any("R27_HONORARIOS_ATIPICOS" in a.get(f"N{i}", {}) for i in range(24))


def test_r32_compra_partida(tmp_path):
    comun = dict(modalidad_de_contratacion="Mínima cuantía", tipo_de_contrato="Suministros", documento_proveedor="901333444", tipodocproveedor="NIT", valor_del_contrato="39000000")
    par = lambda c, a, b, dias=10, **x: [contrato(f"{c}{i}", nombre_entidad=f"ALCALDÍA {c}", proceso_de_compra=f"B-{c}{i}", objeto_del_contrato=o,  # noqa: E731
                                                  fecha_de_firma=dia(LUNES + timedelta(days=i * dias)), **{**comun, **x}) for i, o in enumerate((a, b))]
    _, a = analizar(tmp_path, [
        *par("SI", "Suministro de combustible y lubricantes para los vehículos del parque automotor", "Suministro de combustible, y lubricantes para vehículos del parque automotor municipal"),
        *par("OTRA", "Suministro de papelería para las dependencias de la administración municipal", "Suministro de muebles para las dependencias de la administración municipal"),
        *par("LEJOS", "Suministro de combustible para los vehículos del municipio", "Suministro de combustible para los vehículos del municipio", dias=45),
        *par("POCO", "Suministro de combustible para los vehículos del municipio", "Suministro de combustible para los vehículos del municipio", valor_del_contrato="15000000"),
        *par("VOTO", "Suministro de refrigerios para las elecciones, primera vuelta", "Suministro de refrigerios para las elecciones, segunda vuelta"),
    ])
    con = {c for c in a if "R32_COMPRA_PARTIDA" in a[c]}
    assert con == {"SI0", "SI1"}
    assert "2 contratos de mínima cuantía casi iguales en 10 días" in a["SI0"]["R32_COMPRA_PARTIDA"][0] and "SI1" in a["SI0"]["R32_COMPRA_PARTIDA"][0]


def test_r28_oferente_unico_reiterado(tmp_path):
    comun = dict(documento_proveedor="901222333", tipodocproveedor="NIT", proveedor_adjudicado="GANA SOLO SAS", tipo_de_contrato="Suministros",
                 modalidad_de_contratacion="Selección Abreviada de Menor Cuantía", valor_del_contrato="60000000")
    _, a = analizar(tmp_path, [contrato(f"U{i}", proceso_de_compra=f"Q{i}", fecha_de_firma=dia(LUNES + timedelta(days=60 * i)), **comun) for i in range(3)],
                    [dict(proceso_de_compra=f"Q{i}", numero_oferentes=1, cuantia=6e7) for i in range(3)])
    assert all("GANA SOLO SAS ganó 3 procesos" in a[f"U{i}"]["R28_OFERENTE_UNICO_REITERADO"][0] for i in range(3))


def test_r29_urgencia_manifiesta(tmp_path):
    _, a = analizar(tmp_path, [
        contrato("URG", justificacion_modalidad_de="Urgencia Manifiesta", valor_del_contrato="300000000", modalidad_de_contratacion="Contratación directa"),
        contrato("CHICO", justificacion_modalidad_de="Urgencia Manifiesta", valor_del_contrato="30000000", modalidad_de_contratacion="Contratación directa"),
    ])
    assert "contraloría" in a["URG"]["R29_URGENCIA_MANIFIESTA"][0] and "R29_URGENCIA_MANIFIESTA" not in a.get("CHICO", {})


@pytest.mark.parametrize("domicilio,alerta", [
    ("Calle 5 # 3-20", False),                      # no dice ciudad: antes marcaba 31.000 contratos por esto
    ("Barrio Antioquia calle 3, Tunja", False),     # es un barrio
    ("Tunja, Boyacá", False),
    ("Carrera 10 # 4-5 Riohacha, La Guajira", True),
])
def test_r13_solo_si_la_direccion_nombra_otra_region(tmp_path, domicilio, alerta):
    _, a = analizar(tmp_path, [contrato("X", domicilio_representante_legal=domicilio, valor_del_contrato="90000000")])
    assert ("R13_DESAJUSTE_GEOGRAFICO" in a.get("X", {})) is alerta


# --------------------------------------------------------------------- R30: valores mal escritos

def _entidad_pequena(n=15):
    return [contrato(f"P{i}", documento_proveedor=str(20_000_000 + i), proceso_de_compra=f"PR{i}", valor_del_contrato=str(5_000_000 + i * 1_000_000)) for i in range(n)]


def test_r30_mil_veces_lo_pagado_o_el_presupuesto(tmp_path):
    directa = dict(modalidad_de_contratacion="Contratación directa")
    conn, a = analizar(tmp_path, [
        contrato("PAGADO", proceso_de_compra="A", valor_del_contrato="2385617800000", valor_pagado="2385617800", **directa),
        contrato("PRESUP", proceso_de_compra="B", valor_del_contrato="31725000000", **directa),
        contrato("CUOTA", proceso_de_compra="C", valor_del_contrato="1000000000", valor_pagado="100000000", **directa),  # va en la primera cuota
    ], [dict(proceso_de_compra="B", cuantia=31_725_000), dict(proceso_de_compra="C", cuantia=1e9)])
    assert "1.000 veces" in a["PAGADO"]["R30_VALOR_POR_CONFIRMAR"][0] and "R30_VALOR_POR_CONFIRMAR" in a["PRESUP"]
    # Con el valor equivocado no se acusa a nadie de contratar caro
    assert "R2_VALOR_ATIPICO_DIRECTA" not in a["PAGADO"] and "R2_VALOR_ATIPICO_DIRECTA" not in a["PRESUP"]
    assert "R30_VALOR_POR_CONFIRMAR" not in a["CUOTA"] and "R2_VALOR_ATIPICO_DIRECTA" in a["CUOTA"]
    assert conn.execute(f"SELECT SUM({VALOR_SEGURO}) FROM contratos c").fetchone()[0] == 1e9
    assert conn.execute(f"SELECT COUNT(*) FROM contratos c WHERE {SIN_ERRORES_DE_VALOR}").fetchone()[0] == 1
    assert conn.execute("SELECT priority FROM risk_scores WHERE id_contrato='PAGADO'").fetchone()[0] < 100


def test_r30_salto_enorme_frente_a_lo_demas_de_la_entidad(tmp_path):
    _, a = analizar(tmp_path, _entidad_pequena() + [contrato("GIGANTE", documento_proveedor="77777777", valor_del_contrato="74400000000")])
    texto, severidad = a["GIGANTE"]["R30_VALOR_POR_CONFIRMAR"]
    assert severidad == "media" and "confírmalo en SECOP II" in texto
    assert not any("R30_VALOR_POR_CONFIRMAR" in v for k, v in a.items() if k != "GIGANTE")


def test_r30_un_contrato_grande_creible_no_se_marca(tmp_path):
    grandes = [contrato(f"G{i}", documento_proveedor=str(30_000_000 + i), valor_del_contrato=str(v)) for i, v in enumerate((900_000_000, 4_000_000_000))]
    _, a = analizar(tmp_path, _entidad_pequena() + grandes)
    assert not any("R30_VALOR_POR_CONFIRMAR" in v for v in a.values())


def test_r30_no_infla_la_concentracion(tmp_path):
    """El valor equivocado no convierte a un proveedor en «dueño» del presupuesto de la entidad."""
    pocos = [contrato(f"D{i}", documento_proveedor="88888888", proveedor_adjudicado="TRES PEQUEÑOS", valor_del_contrato="5000000") for i in range(3)]
    raro = contrato("D3", documento_proveedor="88888888", proveedor_adjudicado="TRES PEQUEÑOS", valor_del_contrato="90000000000", valor_pagado="90000000")
    _, a = analizar(tmp_path, _entidad_pequena() + pocos + [raro])
    assert "R4_CONCENTRACION_PROVEEDOR" not in a.get("D0", {})


def test_r30_se_puede_desactivar(tmp_path):
    from irregularity_engine import load_config
    cfg = {**load_config(), "rules": {"R30_VALOR_POR_CONFIRMAR": {"enabled": False}}}
    _, a = analizar(tmp_path, [contrato("X", valor_del_contrato="2385617800000", valor_pagado="2385617800")], config=cfg)
    assert "R30_VALOR_POR_CONFIRMAR" not in a.get("X", {})
