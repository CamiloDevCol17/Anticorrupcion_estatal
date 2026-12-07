"""
registros.py — Registros públicos de sanciones para cruzar con los contratos.

Descarga de datos.gov.co (datos abiertos) y guarda en la base local:

  * reg_siri   — «Antecedentes de SIRI» de la Procuraduría (iaeu-rcn6): sanciones disciplinarias
                 de destitución e inhabilidad. Alimenta la regla R21 (Ley 80 de 1993, art. 8
                 num. 1 lit. d: quien fue destituido no puede contratar con el Estado por 5 años).
  * reg_multas — «Multas y Sanciones SECOP I» (4n4q-k399): multas y sanciones contractuales en
                 firme. Alimenta la regla R22 (Ley 1474 de 2011, art. 90: inhabilidad por
                 incumplimiento reiterado).

Solo se guarda lo necesario para el cruce (documento, sanción, fechas, entidad): no se guardan
nombres de las personas sancionadas. Un cruce por número de documento es un indicio que hay
que confirmar (misma persona, sanción vigente y no revocada) antes de afirmar nada.

Uso:
    python registros.py            # descarga si los datos tienen más de VIGIA_REGISTROS_DIAS días
    python registros.py --forzar   # descarga siempre
Si descarga algo, al terminar vuelve a analizar los contratos (--sin-analizar para omitirlo).
"""

from __future__ import annotations

import argparse
import calendar
import json
import logging
import os
import re
import sqlite3
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterator

import db

log = logging.getLogger("vigia.registros")

BASE = "https://www.datos.gov.co/resource"
SIRI_ID = "iaeu-rcn6"
MULTAS_ID = "4n4q-k399"
PAGINA = 50_000
DIAS_VIGENCIA = float(os.environ.get("VIGIA_REGISTROS_DIAS", "7"))


def init_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS reg_siri (
            numero_siri TEXT NOT NULL,
            documento TEXT NOT NULL,
            sancion TEXT,
            destitucion INTEGER NOT NULL DEFAULT 0,
            desde TEXT,
            hasta TEXT,
            entidad TEXT,
            cargo TEXT,
            PRIMARY KEY (numero_siri, documento)
        );
        CREATE INDEX IF NOT EXISTS idx_reg_siri_doc ON reg_siri(documento);
        CREATE TABLE IF NOT EXISTS reg_multas (
            documento TEXT NOT NULL,
            resolucion TEXT NOT NULL,
            entidad TEXT,
            fecha TEXT,
            valor REAL,
            contrato TEXT,
            url TEXT,
            PRIMARY KEY (documento, resolucion, entidad)
        );
        CREATE INDEX IF NOT EXISTS idx_reg_multas_doc ON reg_multas(documento);
        CREATE TABLE IF NOT EXISTS reg_meta (
            nombre TEXT PRIMARY KEY,
            actualizado TEXT NOT NULL,
            filas INTEGER NOT NULL
        );
        """
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Normalización
# ---------------------------------------------------------------------------

def clave_documento(doc: Any) -> str | None:
    """Solo dígitos; a los NIT de 10 dígitos (con dígito de verificación) se les quita el último."""
    d = re.sub(r"\D", "", str(doc or "").split("-")[0]).lstrip("0")
    if not d:
        return None
    if len(d) == 10 and d[0] in "89":
        d = d[:9]
    return d


def _fecha(valor: Any) -> str | None:
    s = str(valor or "").strip()
    if not s:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:26] if "T" in s else s[:10], fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _num(valor: Any) -> int:
    try:
        return int(float(str(valor).strip() or 0))
    except ValueError:
        return 0


def _sumar(desde: date, anos: int, meses: int, dias: int) -> date:
    m = desde.month - 1 + meses + 12 * anos
    y, m = desde.year + m // 12, m % 12 + 1
    return date(y, m, min(desde.day, calendar.monthrange(y, m)[1])) + timedelta(days=dias)


def fila_siri(r: dict[str, Any]) -> dict[str, Any] | None:
    doc = clave_documento(r.get("numero_identificacion"))
    if not doc or not r.get("numero_siri"):
        return None
    if "NIT" in str(r.get("nombre_tipo_identificacion") or "").upper():
        return None  # el SIRI de esta base es de personas naturales
    sancion = re.sub(r"\s+", " ", str(r.get("sanciones") or "")).strip().upper()
    desde = _fecha(r.get("fecha_efectos_juridicos"))
    hasta = None
    if desde and "INHABILIDAD" in sancion:
        a, m, d = _num(r.get("duracion_anos")), _num(r.get("duracion_mes")), _num(r.get("duracion_dias"))
        if a or m or d:
            hasta = _sumar(date.fromisoformat(desde), a, m, d).isoformat()
    return {
        "numero_siri": str(r["numero_siri"]).strip(),
        "documento": doc,
        "sancion": sancion[:200],
        "destitucion": 1 if "DESTITU" in sancion else 0,
        "desde": desde,
        "hasta": hasta,
        "entidad": str(r.get("entidad_sancionado") or "").strip()[:200],
        "cargo": str(r.get("cargo") or "").strip()[:120],
    }


def fila_multa(r: dict[str, Any]) -> dict[str, Any] | None:
    entidad = str(r.get("nombre_entidad") or "").strip()
    if "PRUEBA" in entidad.upper():
        return None  # el dataset trae registros de prueba de la plataforma
    doc = clave_documento(r.get("documento_contratista"))
    if not doc:
        return None
    try:
        valor = float(r.get("valor_sancion") or 0)
    except ValueError:
        valor = None
    url = r.get("ruta_de_proceso")
    if isinstance(url, dict):
        url = url.get("url")
    return {
        "documento": doc,
        "resolucion": str(r.get("numero_de_resolucion") or "").strip()[:120] or "sin número",
        "entidad": entidad[:200],
        "fecha": _fecha(r.get("fecha_de_firmeza")) or _fecha(r.get("fecha_de_publicacion")),
        "valor": valor,
        "contrato": str(r.get("numero_de_contrato") or "").strip()[:120],
        "url": str(url or "")[:500],
    }


# ---------------------------------------------------------------------------
# Descarga
# ---------------------------------------------------------------------------

def _descargar(dataset: str, select: str, abrir: Callable[[str], Any] | None = None) -> Iterator[dict[str, Any]]:
    abrir = abrir or (lambda url: urllib.request.urlopen(
        urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "VigiaAnticorrupcion/2.0"}), timeout=180))
    offset = 0
    while True:
        q = urllib.parse.urlencode({"$select": select, "$limit": PAGINA, "$offset": offset, "$order": ":id"})
        with abrir(f"{BASE}/{dataset}.json?{q}") as resp:
            filas = json.loads(resp.read().decode("utf-8"))
        yield from filas
        if len(filas) < PAGINA:
            return
        offset += PAGINA


def _guardar(conn: sqlite3.Connection, nombre: str, tabla: str, filas: list[dict[str, Any]]) -> int:
    if not filas:
        raise RuntimeError(f"datos.gov.co no devolvió registros de {nombre}; se conservan los anteriores")
    cols = list(filas[0])
    conn.execute(f"DELETE FROM {tabla}")
    conn.executemany(
        f"INSERT OR REPLACE INTO {tabla} ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", filas)
    n = conn.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()[0]  # sin repetidos (misma sanción en dos instancias)
    conn.execute("INSERT OR REPLACE INTO reg_meta (nombre, actualizado, filas) VALUES (?, ?, ?)",
                 (nombre, datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds"), n))
    conn.commit()
    return n


def actualizar(conn: sqlite3.Connection, forzar: bool = False, abrir: Callable[[str], Any] | None = None) -> dict[str, Any]:
    """Descarga los registros si faltan o están viejos. Devuelve cuántas filas quedaron de cada uno."""
    init_tables(conn)
    out: dict[str, Any] = {}
    for nombre, tabla, dataset, select, convertir in (
        ("siri", "reg_siri", SIRI_ID,
         "numero_siri,numero_identificacion,nombre_tipo_identificacion,sanciones,duracion_anos,duracion_mes,"
         "duracion_dias,fecha_efectos_juridicos,entidad_sancionado,cargo,providencia", fila_siri),
        ("multas", "reg_multas", MULTAS_ID,
         "nombre_entidad,documento_contratista,numero_de_resolucion,valor_sancion,fecha_de_firmeza,"
         "fecha_de_publicacion,numero_de_contrato,ruta_de_proceso", fila_multa),
    ):
        if not forzar and not desactualizado(conn, nombre):
            out[nombre] = {"filas": conn.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()[0], "descargado": False}
            continue
        crudas = list(_descargar(dataset, select, abrir))
        # En el SIRI una sanción aparece en primera y segunda instancia: queda la última.
        crudas.sort(key=lambda r: str(r.get("providencia") or "").upper() == "SEGUNDA")
        filas = [f for f in map(convertir, crudas) if f]
        out[nombre] = {"filas": _guardar(conn, nombre, tabla, filas), "descargado": True}
        log.info("Registro %s actualizado: %s filas", nombre, out[nombre]["filas"])
    return out


def desactualizado(conn: sqlite3.Connection, nombre: str) -> bool:
    init_tables(conn)
    r = conn.execute("SELECT actualizado FROM reg_meta WHERE nombre = ?", (nombre,)).fetchone()
    if not r:
        return True
    return datetime.fromisoformat(r[0]) < datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=DIAS_VIGENCIA)


def estado(conn: sqlite3.Connection) -> dict[str, Any]:
    init_tables(conn)
    meta = {r[0]: {"actualizado": r[1], "filas": r[2]} for r in conn.execute("SELECT nombre, actualizado, filas FROM reg_meta")}
    return {
        "siri": meta.get("siri"), "multas": meta.get("multas"),
        "fuentes": {
            "siri": f"https://www.datos.gov.co/d/{SIRI_ID} (Procuraduría General de la Nación)",
            "multas": f"https://www.datos.gov.co/d/{MULTAS_ID} (Colombia Compra Eficiente)",
        },
        "vigencia_dias": DIAS_VIGENCIA,
    }


def antecedentes(conn: sqlite3.Connection, documento: Any) -> dict[str, Any]:
    """Sanciones y multas registradas para un documento (para mostrar en el expediente del contrato)."""
    init_tables(conn)
    doc = clave_documento(documento)
    if not doc:
        return {"siri": [], "multas": []}
    return {
        "siri": [dict(r) for r in conn.execute(
            "SELECT numero_siri, sancion, desde, hasta, entidad, cargo FROM reg_siri WHERE documento = ? ORDER BY desde DESC", (doc,))],
        "multas": [dict(r) for r in conn.execute(
            "SELECT resolucion, entidad, fecha, valor, contrato, url FROM reg_multas WHERE documento = ? ORDER BY fecha DESC", (doc,))],
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="Descarga los registros de sanciones (SIRI y multas SECOP)")
    ap.add_argument("--forzar", action="store_true", help="Descargar aunque los datos estén al día")
    ap.add_argument("--sin-analizar", action="store_true", help="No volver a analizar los contratos al terminar")
    args = ap.parse_args()
    c = db.connect()
    try:
        resultado = actualizar(c, forzar=args.forzar)
        c.commit()
    finally:
        c.close()
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    if args.sin_analizar:
        pass
    elif any(r.get("descargado") for r in resultado.values()):
        from irregularity_engine import analizar_desde_consola
        analizar_desde_consola(None, ("R21_SANCIONADO_DESTITUCION", "R22_MULTAS_REITERADAS"))
    else:
        print("Los registros ya estaban al día: no hace falta volver a analizar (usa --forzar para descargarlos).")
