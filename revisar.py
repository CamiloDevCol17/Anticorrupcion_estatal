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

    # Traer los documentos de SECOP II y analizar con IA (gratuita si conectaste Gemini/Mistral; si no, la API de pago)
    python revisar.py CO1.PCCNTR.123456 --secop --ia

    # EN LOTE, sin intervención: los 50 contratos de mayor riesgo de Antioquia, con IA gratis y denuncias anónimas en PDF
    python revisar.py --lote 50 --departamento Antioquia --ia --denuncias

    # Preparar cada expediente para analizarlo GRATIS con tu plan de Claude (Pro, Max…) en claude.ai
    python revisar.py --carpeta expedientes --paquete

Informes en reportes/revisiones/ (o --salida). Con --paquete también queda un expediente_<ID>.md por contrato
(y los escaneados en expediente_<ID>_escaneados/): súbelos a claude.ai, copia la respuesta y pégala en el
panel, en «Revisar documentos» del contrato.
"""

from __future__ import annotations

import argparse
import glob
import logging
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

import config_local  # noqa: E402

config_local.cargar()  # claves gratuitas guardadas en .env

import db  # noqa: E402
import denuncia  # noqa: E402
import lote as lote_mod  # noqa: E402
import docgen  # noqa: E402
import reports  # noqa: E402
import revision  # noqa: E402
import revision_gratis  # noqa: E402
import revision_ia  # noqa: E402
import secop_docs  # noqa: E402

log = logging.getLogger("vigia")


def escribir_paquete(contrato: dict, docs: list[dict], pistas: list[dict], salida: Path) -> Path:
    """Expediente para claude.ai (+ escaneados aparte), para analizarlo con el plan de Claude del usuario."""
    slug = docgen._slug(contrato["id_contrato"], 60)
    destino = salida / f"expediente_{slug}.md"
    destino.write_text(revision_ia.paquete_manual(contrato, docs, pistas), encoding="utf-8")
    escaneados = [d for d in docs if d.get("binario")]
    if escaneados:
        carpeta = salida / f"expediente_{slug}_escaneados"
        carpeta.mkdir(exist_ok=True)
        for d in escaneados:
            (carpeta / Path(d["nombre"].replace("\\", "/")).name).write_bytes(d["binario"])
    return destino


def elegir_motor(pedido: str = "auto") -> tuple[str | None, str | None]:
    """Primero la IA gratuita; la API de pago de Claude solo si se pide o si es la única disponible."""
    gratis, claude = revision_gratis.estado(), revision_ia.estado()
    if pedido in ("auto", "gratis") and gratis["disponible"]:
        return "gratis", None
    if pedido in ("auto", "claude") and claude["disponible"]:
        return "claude", None
    return None, (claude["motivo"] if pedido == "claude" else gratis["motivo"])


def revisar_contrato(conn, id_contrato: str, rutas: list[Path], secop: bool, ia: bool | str, salida: Path,
                     paquete: bool = False) -> dict | None:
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
        motor = ia if isinstance(ia, str) else "claude"
        if motor == "claude":
            est = revision_ia.estimar(docs)
            log.info("%s: análisis con IA (~%s tokens, ≈ US$%s)…", id_contrato, f"{est['tokens_aprox']:,}", est["costo_aprox_usd"])
        else:
            log.info("%s: análisis con IA gratuita…", id_contrato)
        try:
            bruto = (revision_gratis.revisar(contrato, docs, res["hallazgos"], avisar=lambda m: log.info("%s: %s", id_contrato, m))
                     if motor == "gratis" else revision_ia.revisar(contrato, docs, res["hallazgos"]))
            data = revision_ia.verificar_citas(bruto, docs)
            uso = data["_uso"]
            revision.actualizar_ia(conn, rid, "listo", data, None, uso["modelo"], uso["costo_usd"])
            log.info("%s: IA lista (%s, costo US$%.2f).", id_contrato, uso["modelo"], uso["costo_usd"])
        except revision_ia.RevisionIAError as exc:
            revision.actualizar_ia(conn, rid, "error", error=str(exc))
            log.error("%s: %s", id_contrato, exc)
        conn.commit()
    rev = revision.obtener(conn, rid)
    salida.mkdir(parents=True, exist_ok=True)
    (salida / f"revision_{docgen._slug(id_contrato, 60)}.docx").write_bytes(docgen.informe_revision(contrato, rev))
    if paquete:
        log.info("%s: expediente para claude.ai en %s", id_contrato, escribir_paquete(contrato, docs, res["hallazgos"], salida))
    return rev


def seleccionar_lote(db_path: Path, args: argparse.Namespace) -> list[str]:
    """IDs de los contratos de mayor prioridad (riesgo × valor) que cumplen los filtros."""
    conn = db.connect(db_path)
    try:
        conds, params = [], []
        for col, val in (("departamento", args.departamento), ("municipio", args.municipio)):
            if val:
                conds.append(f"LOWER(c.{col}) = LOWER(?)")
                params.append(val)
        where = ("WHERE " + " AND ".join(conds)) if conds else ""
        filas = reports.ranked_contracts(conn, where, params, order="prioridad", limit=args.lote * (1 if args.todos else 5),
                                         nivel=args.nivel or None)
        ids = [r["id_contrato"] for r in filas]
        if not args.todos:
            revision.init_tables(conn)
            ya = revision.ultimas(conn, ids)
            ids = [i for i in ids if i not in ya]
        return ids[: args.lote]
    finally:
        conn.close()


def contexto_denuncia(conn, id_contrato: str, rev: dict) -> dict:
    from irregularity_engine import RULES

    row = conn.execute("SELECT * FROM contratos WHERE id_contrato = ?", (id_contrato,)).fetchone()
    contrato = dict(row)
    contrato.pop("raw_json", None)
    try:
        alertas = [dict(a) for a in conn.execute("SELECT * FROM alertas WHERE id_contrato = ? ORDER BY score DESC", (id_contrato,))]
    except Exception:  # noqa: BLE001 - base sin análisis de riesgo
        alertas = []
    for a in alertas:
        a["rule_name"] = RULES.get(a["rule_id"], {}).get("nombre", a["rule_id"])
    return denuncia.contexto(contrato, alertas, rev, revision.cargar_documentos(conn, rev["id"]))


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    p = argparse.ArgumentParser(description="Revisión automática de documentos de contratos (Vigía)")
    p.add_argument("contrato", nargs="?", help="ID del contrato (id_contrato de SECOP II)")
    p.add_argument("archivos", nargs="*", help="Archivos del contrato (admite comodines)")
    p.add_argument("--carpeta", help="Carpeta con una subcarpeta por contrato (el nombre de la subcarpeta es el ID)")
    p.add_argument("--secop", action="store_true", help="Intentar descargar los documentos de SECOP II (experimental)")
    p.add_argument("--ia", action="store_true",
                   help="Además, análisis profundo con IA: la gratuita (Gemini, Mistral…) si está conectada; si no, la API de pago")
    p.add_argument("--motor", default="auto", choices=["auto", "gratis", "claude"], help="Qué IA usar con --ia (por defecto auto)")
    p.add_argument("--lote", type=int, metavar="N", help="Revisar los N contratos de mayor riesgo, trayendo sus documentos de SECOP II")
    p.add_argument("--departamento", help="Con --lote: solo este departamento")
    p.add_argument("--municipio", help="Con --lote: solo este municipio")
    p.add_argument("--nivel", default="critico,alto", help="Con --lote: niveles de riesgo (por defecto critico,alto)")
    p.add_argument("--todos", action="store_true", help="Con --lote: incluir contratos que ya tienen revisión")
    p.add_argument("--denuncias", action="store_true", help="Generar las denuncias anónimas en PDF (y un .zip) de los contratos con hallazgos")
    p.add_argument("--paquete", action="store_true",
                   help="Dejar cada expediente listo para analizarlo gratis con tu plan de Claude en claude.ai")
    p.add_argument("--db-path", default=None)
    p.add_argument("--salida", default=str(ROOT / "reportes" / "revisiones"))
    args = p.parse_args(argv)

    motor = None
    if args.ia:
        motor, motivo = elegir_motor(args.motor)
        if not motor:
            log.error("IA no disponible: %s", motivo)
            return 2
        log.info("IA: %s", "gratuita (" + (revision_gratis.estado()["activo"] or "") + ")" if motor == "gratis" else "API de Anthropic (de pago)")
    db_path = Path(args.db_path) if args.db_path else db.resolve_db_path()
    trabajos: list[tuple[str, list[Path]]] = []
    if args.lote:
        trabajos = [(idc, []) for idc in seleccionar_lote(db_path, args)]
        if not trabajos:
            log.error("No hay contratos nuevos para revisar con esos filtros: o ya están revisados (usa --todos o amplía "
                      "--nivel critico,alto,medio) o falta correr el análisis de riesgo con analizar.py.")
            return 1
        log.info("Lote: %d contrato(s) de mayor riesgo.", len(trabajos))
        args.secop = True
    elif args.carpeta:
        for sub in sorted(Path(args.carpeta).iterdir()):
            if sub.is_dir():
                trabajos.append((sub.name, sorted(f for f in sub.rglob("*") if f.is_file())))
    elif args.contrato:
        rutas = [Path(f) for pattern in args.archivos for f in (glob.glob(pattern) or [pattern])]
        trabajos.append((args.contrato, rutas))
    else:
        p.error("indica un contrato, --carpeta o --lote N")

    os.environ["SECOP_DB_PATH"] = str(db_path)
    conn = db.connect(db_path)
    db.init_schema(conn)
    revision.init_tables(conn)
    salida = Path(args.salida)
    resumen = []
    contextos = []
    fallos_ia = 0
    try:
        for n, (idc, rutas) in enumerate(trabajos):
            if args.lote and n:
                time.sleep(lote_mod.PAUSA)  # no saturar SECOP II
            try:
                rev = revisar_contrato(conn, idc, rutas, args.secop, motor or False, salida, args.paquete)
            except Exception as exc:  # noqa: BLE001 - en lote, un contrato con problemas no detiene los demás
                if not args.lote:
                    raise
                log.error("%s: no se pudo revisar (%s); sigo con el siguiente.", idc, exc)
                conn.rollback()
                continue
            if rev and motor:
                fallos_ia = fallos_ia + 1 if rev["ia_estado"] == "error" else 0
                if fallos_ia >= lote_mod.MAX_FALLOS_IA:
                    log.warning("La IA falló %d veces seguidas (¿cuota gratuita agotada?): el resto sigue solo con las "
                                "verificaciones automáticas. Repite la IA más tarde desde el panel.", fallos_ia)
                    motor = None
            if rev:
                altos = [h["titulo"] for h in revision.hallazgos_finales(rev) if h["severidad"] == "alta"]
                nivel = ((rev.get("ia") or {}).get("nivel_preocupacion") if rev["ia_estado"] == "listo" else None) or rev["nivel"]
                resumen.append((idc, nivel, len(revision.hallazgos_finales(rev)), altos))
                if args.denuncias:
                    contextos.append(contexto_denuncia(conn, idc, rev))
            conn.commit()
    finally:
        conn.close()
    contextos = [c for c in contextos if c["hallazgos"]]
    if args.denuncias and contextos:
        salida.mkdir(parents=True, exist_ok=True)
        zip_path = salida / "denuncias_anonimas.zip"
        zip_path.write_bytes(denuncia.zip_lote(contextos))
        log.info("Denuncias anónimas de %d contrato(s): %s (con índice de a quién enviarlas)", len(contextos), zip_path)

    print("\nRESULTADOS (de mayor a menor preocupación)")
    orden = {"critico": 0, "alto": 0, "medio": 1, "bajo": 2}
    for idc, nivel, n, altos in sorted(resumen, key=lambda r: orden.get(r[1], 3)):
        print(f"  [{nivel:>5}] {idc}: {n} hallazgo(s)" + (f" — {'; '.join(altos[:3])}" if altos else ""))
    print(f"\nInformes en Word: {salida}")
    if args.paquete:
        print("Expedientes para claude.ai: súbelos (con sus escaneados) a https://claude.ai, copia la respuesta y pégala en el")
        print("panel, en «Revisar documentos» del contrato. Así el análisis profundo no tiene costo adicional.")
    print("Los hallazgos ya quedaron en la base: aparecen en el panel y en las peticiones de cada caso.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
