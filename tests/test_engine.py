"""Pruebas del motor: cada anomalía plantada en demo_data debe detectarse."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import db  # noqa: E402
import demo_data  # noqa: E402
import importer  # noqa: E402
from irregularity_engine import IrregularityEngine, combine_scores, risk_level  # noqa: E402


@pytest.fixture(scope="module")
def scanned(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "secop.db"
    conn = db.connect(path)
    db.init_schema(conn)
    db.upsert_records(conn, demo_data.generate(n=1500))
    conn.commit()
    conn.close()
    engine = IrregularityEngine(path)
    result = engine.run_full_scan()
    conn = db.connect(path)
    alerts = {}
    for r in conn.execute("SELECT id_contrato, rule_id FROM alertas"):
        alerts.setdefault(r[0], set()).add(r[1])
    yield engine, result, alerts, conn
    conn.close()


@pytest.mark.parametrize(
    "contrato,regla",
    [
        ("ANOM-R1-0", "R1_FRACCIONAMIENTO"),
        ("ANOM-R1-4", "R1_FRACCIONAMIENTO"),
        ("ANOM-R2-0", "R2_VALOR_ATIPICO_DIRECTA"),
        ("ANOM-R2-0", "R7_VALOR_ATIPICO_ESTADISTICO"),
        ("ANOM-R3-0", "R3_FIRMA_FIN_SEMANA"),
        ("ANOM-R5-0", "R5_ANOMALIA_FECHAS"),
        ("ANOM-R8-0", "R8_ADICION_TIEMPO"),
        ("ANOM-R10-0", "R10_OBJETO_GENERICO"),
        ("ANOM-R12-0", "R12_EJECUCION_CORTA_VALOR_ALTO"),
        ("ANOM-R13-0", "R13_DESAJUSTE_GEOGRAFICO"),
        ("ANOM-R16-0", "R16_PAGO_EXCEDE_VALOR"),
        ("ANOM-R17-0", "R17_REPRESENTANTE_COMPARTIDO"),
        ("ANOM-R17-1", "R17_REPRESENTANTE_COMPARTIDO"),
        ("ANOM-R18-0", "R18_CONTRATOS_SIMULTANEOS"),
        ("ANOM-R19-0", "R19_LEY_GARANTIAS"),
        ("ANOM-R20-0", "R20_OBJETO_REPETIDO"),
    ],
)
def test_anomalias_plantadas_detectadas(scanned, contrato, regla):
    _, _, alerts, _ = scanned
    assert regla in alerts.get(contrato, set()), f"{contrato} debería tener {regla}; tiene {alerts.get(contrato)}"


def test_tasa_de_alertas_razonable(scanned):
    """Con datos 'normales' la mayoría de contratos no debe quedar en riesgo alto."""
    _, result, _, conn = scanned
    altos = conn.execute("SELECT COUNT(*) FROM risk_scores WHERE risk_level IN ('alto','critico')").fetchone()[0]
    assert altos / result["total_scanned"] < 0.10


def test_puntaje_combinado_acotado():
    assert combine_scores([]) == 0
    assert combine_scores([100, 100]) == 100
    assert combine_scores([5] * 10) < combine_scores([30, 30])
    assert risk_level(70) == "critico" and risk_level(5) == "bajo"


def test_resultados_y_prioridad(scanned):
    _, result, _, conn = scanned
    assert result["status"] == "ok" and result["contracts_with_alerts"] > 0
    row = conn.execute("SELECT priority, total_score FROM risk_scores ORDER BY priority DESC LIMIT 1").fetchone()
    assert row[0] > 0 and 0 < row[1] <= 100


def test_reglas_configurables(tmp_path):
    path = tmp_path / "s.db"
    conn = db.connect(path)
    db.init_schema(conn)
    db.upsert_records(conn, demo_data.generate(n=200))
    conn.commit()
    conn.close()
    cfg = {"rules": {"R3_FIRMA_FIN_SEMANA": {"enabled": False}}, "ley_garantias": []}
    res = IrregularityEngine(path, config=cfg).run_full_scan()
    assert "R3_FIRMA_FIN_SEMANA" not in res["by_rule"]
    assert "R19_LEY_GARANTIAS" in res["by_rule"] and res["by_rule"]["R19_LEY_GARANTIAS"] == 0


def test_normalizacion():
    r = db.normalize_record({"id_contrato": "X", "duraci_n_del_contrato": "6 Mes(es)", "valor_del_contrato": "$1,500,000",
                             "fecha_de_firma": "01/15/2026", "documento_proveedor": "900.123.456-7",
                             "habilita_pago_adelantado": "Si", "urlproceso": {"url": "http://x"}})
    assert r["duracion_dias"] == 180
    assert r["valor_del_contrato"] == 1_500_000
    assert r["fecha_de_firma"] == "2026-01-15"
    assert r["documento_proveedor"] == "9001234567"
    assert r["pago_adelantado"] == 1 and r["urlproceso"] == "http://x"


def test_importar_csv_con_encabezados_secop(tmp_path):
    csv_text = (
        "ID Contrato;Nombre Entidad;Departamento;Proveedor Adjudicado;Documento Proveedor;Valor del Contrato;"
        "Fecha de Firma;Modalidad de Contratacion;Duración del contrato\n"
        "C-1;ALCALDIA X;Antioquia;ACME SAS;900123;$250,000,000;03/01/2026;Contratación directa;5 Dia(s)\n"
        ";SIN ID;Antioquia;ACME SAS;900123;1;03/01/2026;Contratación directa;5 Dia(s)\n"
    )
    f = tmp_path / "export.csv"
    f.write_text(csv_text, encoding="utf-8")
    path = tmp_path / "i.db"
    stats = importer.import_file(f, path)
    assert stats == {"importados": 1, "omitidos_sin_id": 1}
    conn = db.connect(path)
    row = conn.execute("SELECT valor_del_contrato, duracion_dias, fecha_de_firma, documento_proveedor FROM contratos").fetchone()
    assert tuple(row) == (250_000_000, 5, "2026-03-01", "900123")
    conn.close()
    res = IrregularityEngine(path).run_full_scan()
    assert res["by_rule"]["R12_EJECUCION_CORTA_VALOR_ALTO"] == 1


def test_migracion_base_antigua(tmp_path):
    """Una secop.db creada con el esquema anterior se migra sin perder datos."""
    import json, sqlite3
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE contratos (id_contrato TEXT PRIMARY KEY, nombre_entidad TEXT, departamento TEXT,
        proveedor_adjudicado TEXT, valor_del_contrato REAL, fecha_de_firma TEXT, modalidad_de_contratacion TEXT,
        estado_contrato TEXT, urlproceso TEXT, raw_json TEXT NOT NULL, ingested_at TEXT NOT NULL)""")
    rec = demo_data.generate(n=1)[0]
    conn.execute("INSERT INTO contratos VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (rec["id_contrato"], rec["nombre_entidad"], rec["departamento"], rec["proveedor_adjudicado"],
                  float(rec["valor_del_contrato"]), rec["fecha_de_firma"], rec["modalidad_de_contratacion"],
                  rec["estado_contrato"], None, json.dumps(rec), "2025-01-01"))
    conn.commit()
    conn.close()
    IrregularityEngine(path)
    conn = db.connect(path)
    row = conn.execute("SELECT municipio, documento_proveedor, schema_version FROM contratos").fetchone()
    assert row["municipio"] == rec["ciudad"] and row["documento_proveedor"] == rec["documento_proveedor"]
    assert row["schema_version"] == db.SCHEMA_VERSION
    conn.close()
