#!/usr/bin/env python3
"""
analizar.py — Análisis masivo y automático de contratos, en un solo comando.

Hace todo el ciclo sin intervención: descarga (o importa) contratos, corre las
20 reglas de riesgo y deja en una carpeta los reportes listos para revisar
en Excel, ordenados por prioridad (riesgo × valor).

EJEMPLOS
--------
    # Descargar lo nuevo de SECOP II, analizar y exportar reportes
    python analizar.py

    # Primera vez: traer los últimos 90 días de un departamento
    python analizar.py --dias 90 --departamento "Antioquia"

    # Analizar archivos propios (CSV exportados de datos.gov.co, ',' o ';', o JSON)
    python analizar.py --importar contratos_2025.csv otros/*.csv --sin-descarga

    # Solo re-analizar lo que ya está en la base
    python analizar.py --sin-descarga

    # Probar sin internet con 50.000 contratos sintéticos
    python analizar.py --demo 50000 --sin-descarga

Salida (carpeta reportes/AAAAMMDD_HHMM/ por defecto):
    contratos_prioritarios.csv   Cola de revisión: riesgo alto/crítico con hallazgos explicados
    todos_con_alertas.csv        Todos los contratos con al menos una alerta
    ranking_proveedores.csv      Proveedores con más contratos de riesgo alto
    ranking_entidades.csv        Entidades con más contratos de riesgo alto
    resumen.json / resumen.txt   Totales por nivel y por regla
"""

from __future__ import annotations

import argparse
import glob
import json
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

import db  # noqa: E402
import importer  # noqa: E402
import reports  # noqa: E402
from irregularity_engine import RULES, IrregularityEngine  # noqa: E402

log = logging.getLogger("vigia")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Análisis masivo y automático de contratos (Vigía)")
    p.add_argument("--db-path", default=None, help="Ruta de secop.db (por defecto la del proyecto)")
    p.add_argument("--dias", type=int, default=30, help="Días a descargar si la base está vacía (default 30)")
    p.add_argument("--desde", default=None, help="Forzar descarga desde esta fecha (YYYY-MM-DD)")
    p.add_argument("--departamento", default=None, help="Limitar la descarga a un departamento")
    p.add_argument("--sin-descarga", action="store_true", help="No consultar SECOP II (solo importar/analizar)")
    p.add_argument("--importar", nargs="*", default=[], help="Archivos CSV/JSON a importar (admite comodines)")
    p.add_argument("--demo", type=int, default=0, help="Cargar N contratos sintéticos de prueba")
    p.add_argument("--salida", default=None, help="Carpeta de reportes (default reportes/<fecha>)")
    p.add_argument("--top", type=int, default=2000, help="Máximo de contratos en contratos_prioritarios.csv")
    p.add_argument("--filtro-departamento", default=None, help="Limitar los reportes a un departamento")
    return p.parse_args(argv)


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
    args = parse_args(argv)
    db_path = Path(args.db_path) if args.db_path else db.resolve_db_path()
    os.environ["SECOP_DB_PATH"] = str(db_path)
    t0 = time.time()
    log.info("Base de datos: %s", db_path)

    conn = db.connect(db_path)
    db.init_schema(conn)
    conn.close()

    # 1. Datos de entrada
    if args.demo:
        import demo_data
        conn = db.connect(db_path)
        recs = demo_data.generate(n=args.demo, days=365)
        for i in range(0, len(recs), 5000):
            db.upsert_records(conn, recs[i : i + 5000])
            conn.commit()
        conn.close()
        log.info("Cargados %s contratos sintéticos de prueba", len(recs))

    files = [f for pattern in args.importar for f in (glob.glob(pattern) or [pattern])]
    for f in files:
        stats = importer.import_file(f, db_path)
        log.info("Importado %s: %s", f, stats)

    if not args.sin_descarga:
        import main as ingest
        try:
            n = ingest.run_ingest(
                dataset_id=ingest.DEFAULT_DATASET_ID,
                since=args.desde,
                departamento=args.departamento,
                key_id=os.environ.get("SECOP_KEY_ID"),
                key_secret=os.environ.get("SECOP_KEY_SECRET"),
                db_path=db_path,
                default_lookback_days=args.dias,
            )
            log.info("Descargados/actualizados desde SECOP II: %s", n)
        except Exception as exc:  # noqa: BLE001
            log.error("No se pudo descargar de SECOP II (%s). Se analiza lo que ya hay en la base.", exc)

    # 2. Análisis
    engine = IrregularityEngine(db_path)
    scan = engine.run_full_scan()
    log.info("Análisis: %s contratos, %s alertas, %s contratos con alerta en %ss",
             scan["total_scanned"], scan["total_alerts"], scan["contracts_with_alerts"], scan["time_seconds"])

    # 3. Reportes
    out = Path(args.salida) if args.salida else ROOT / "reportes" / datetime.now().strftime("%Y%m%d_%H%M")
    out.mkdir(parents=True, exist_ok=True)
    where_sql, params = ("WHERE c.departamento = ?", [args.filtro_departamento]) if args.filtro_departamento else ("", [])
    conn = db.connect(db_path)
    try:
        (out / "contratos_prioritarios.csv").write_text(
            reports.contracts_csv(conn, where_sql, params, "prioridad", args.top, "alto,critico", None), encoding="utf-8")
        (out / "todos_con_alertas.csv").write_text(
            reports.contracts_csv(conn, where_sql, params, "prioridad", 10_000_000, None, None), encoding="utf-8")
        (out / "ranking_proveedores.csv").write_text(
            reports.to_csv(reports.ranking(conn, "proveedor", where_sql, params, 1000)), encoding="utf-8")
        (out / "ranking_entidades.csv").write_text(
            reports.to_csv(reports.ranking(conn, "entidad", where_sql, params, 1000)), encoding="utf-8")
        top = reports.ranked_contracts(conn, where_sql, params, "prioridad", 10)
    finally:
        conn.close()

    summary = engine.get_summary()
    summary["tiempo_total_s"] = round(time.time() - t0, 1)
    (out / "resumen.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "VIGÍA — Resumen del análisis automático",
        f"Fecha: {datetime.now():%Y-%m-%d %H:%M}",
        f"Contratos analizados: {summary['total_scanned']:,}",
        f"Contratos con alguna alerta: {summary['contracts_with_alerts']:,}",
        "Por nivel de riesgo: " + ", ".join(f"{k}={v:,}" for k, v in sorted(summary["by_risk_level"].items())),
        f"Valor en contratos de riesgo alto/crítico: ${summary['valor_en_riesgo_alto']:,.0f}",
        "",
        "Alertas por regla:",
        *[f"  {RULES.get(k, {}).get('nombre', k):45s} {v:>8,}" for k, v in summary["by_rule"].items()],
        "",
        "Top 10 para revisar primero (riesgo × valor):",
        *[f"  {i+1:>2}. [{r['risk_level']:>7} {r['risk_score']:>5}] {r['id_contrato']} · {(r['nombre_entidad'] or '')[:40]} · "
          f"{(r['proveedor_adjudicado'] or '')[:30]} · ${r['valor_del_contrato'] or 0:,.0f}" for i, r in enumerate(top)],
        "",
        "Las alertas son patrones estadísticos que ameritan verificación humana; no constituyen acusación.",
    ]
    (out / "resumen.txt").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"\nReportes guardados en: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
