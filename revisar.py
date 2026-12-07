#!/usr/bin/env python3
"""
revisar.py — Revisión automática de documentos de contratos, en lote.

Lee los documentos de cada contrato (PDF, Word, Excel, ZIP), busca
irregularidades y deja un informe en Word por contrato. Los resultados quedan
guardados en la base, así que aparecen en el panel y entran solos en las
peticiones y denuncias de cada caso.

EJEMPLOS
--------
    # Un contrato: los archivos que descargaste de SECOP II
    python revisar.py CO1.PCCNTR.123456 descargas/*.pdf

    # Muchos contratos: una subcarpeta por contrato, con el ID como nombre
    #   expedientes/CO1.PCCNTR.123456/...   expedientes/CO1.PCCNTR.789012/...
    python revisar.py --carpeta expedientes

    # Intentar traer los documentos de SECOP II (experimental) y analizar con IA
    python revisar.py CO1.PCCNTR.123456 --secop --ia

Informes en reportes/revisiones/ (o --salida).
"""

from __future__ import annotations

import argparse
import glob
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

import db  # noqa: E402
import docgen  # noqa: E402
import revision  # noqa: E402
import revision_ia  # noqa: E402
import secop_docs  # noqa: E402

log = logging.getLogger("vigia")


def revisar_contrato(conn, id_contrato: str, rutas: list[Path], secop: bool, ia: bool, salida: Path) -> dict | None:
    row = conn.execute("SELECT * FROM contratos WHERE id_contrato = ?", (id_contrato,)).fetchone()
    if row is None:
        log.error("%s: no está en la base (descárgalo o impórtalo primero con analizar.py).", id_contrato)
        return None
    contrato = dict(row)
    contrato.pop("raw_json", None)
    entradas = [(p.name, p.read_bytes()) for p in rutas if p.is_file()]
    fuentes = [f"{len(entradas)} archivo(s) locales."] if entradas else []
    if secop:
        bajados, registro = secop_docs.buscar(contrato)
        entradas += bajados
        fuentes += registro
        for linea in registro:
            log.info("%s: %s", id_contrato, linea)
    if not entradas:
        log.warning("%s: sin documentos para revisar.", id_contrato)
        return None
    docs = [d for nombre, data in entradas for d in revision.extract(nombre, data)][: revision.MAX_FILES]
    res = revision.analizar(contrato, docs)
    rid = revision.guardar(conn, id_contrato, res, docs, fuentes, "procesando" if ia else "no_solicitada")
    conn.commit()
    if ia:
        est = revision_ia.estimar(docs)
        log.info("%s: análisis con IA (~%s tokens, ≈ US$%s)…", id_contrato, f"{est['tokens_aprox']:,}", est["costo_aprox_usd"])
        try:
            data = revision_ia.revisar(contrato, docs, res["hallazgos"])
            uso = data["_uso"]
            revision.actualizar_ia(conn, rid, "listo", data, None, uso["modelo"], uso["costo_usd"])
            log.info("%s: IA lista (costo US$%.2f).", id_contrato, uso["costo_usd"])
        except revision_ia.RevisionIAError as exc:
            revision.actualizar_ia(conn, rid, "error", error=str(exc))
            log.error("%s: %s", id_contrato, exc)
        conn.commit()
    rev = revision.obtener(conn, rid)
    salida.mkdir(parents=True, exist_ok=True)
    (salida / f"revision_{docgen._slug(id_contrato, 60)}.docx").write_bytes(docgen.informe_revision(contrato, rev))
    return rev


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    p = argparse.ArgumentParser(description="Revisión automática de documentos de contratos (Vigía)")
    p.add_argument("contrato", nargs="?", help="ID del contrato (id_contrato de SECOP II)")
    p.add_argument("archivos", nargs="*", help="Archivos del contrato (admite comodines)")
    p.add_argument("--carpeta", help="Carpeta con una subcarpeta por contrato (el nombre de la subcarpeta es el ID)")
    p.add_argument("--secop", action="store_true", help="Intentar descargar los documentos de SECOP II (experimental)")
    p.add_argument("--ia", action="store_true", help="Además, análisis profundo con IA (requiere ANTHROPIC_API_KEY)")
    p.add_argument("--db-path", default=None)
    p.add_argument("--salida", default=str(ROOT / "reportes" / "revisiones"))
    args = p.parse_args(argv)

    if args.ia:
        estado = revision_ia.estado()
        if not estado["disponible"]:
            log.error("IA no disponible: %s", estado["motivo"])
            return 2
    trabajos: list[tuple[str, list[Path]]] = []
    if args.carpeta:
        for sub in sorted(Path(args.carpeta).iterdir()):
            if sub.is_dir():
                trabajos.append((sub.name, sorted(f for f in sub.rglob("*") if f.is_file())))
    elif args.contrato:
        rutas = [Path(f) for pattern in args.archivos for f in (glob.glob(pattern) or [pattern])]
        trabajos.append((args.contrato, rutas))
    else:
        p.error("indica un contrato o --carpeta")

    db_path = Path(args.db_path) if args.db_path else db.resolve_db_path()
    os.environ["SECOP_DB_PATH"] = str(db_path)
    conn = db.connect(db_path)
    db.init_schema(conn)
    revision.init_tables(conn)
    salida = Path(args.salida)
    resumen = []
    try:
        for idc, rutas in trabajos:
            rev = revisar_contrato(conn, idc, rutas, args.secop, args.ia, salida)
            if rev:
                altos = [h["titulo"] for h in revision.hallazgos_finales(rev) if h["severidad"] == "alta"]
                resumen.append((idc, rev["nivel"], len(rev["hallazgos"]), altos))
    finally:
        conn.close()

    print("\nRESULTADOS (de mayor a menor preocupación)")
    orden = {"alto": 0, "medio": 1, "bajo": 2}
    for idc, nivel, n, altos in sorted(resumen, key=lambda r: orden.get(r[1], 3)):
        print(f"  [{nivel:>5}] {idc}: {n} hallazgo(s)" + (f" — {'; '.join(altos[:3])}" if altos else ""))
    print(f"\nInformes en Word: {salida}")
    print("Los hallazgos ya quedaron en la base: aparecen en el panel y en las peticiones de cada caso.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
