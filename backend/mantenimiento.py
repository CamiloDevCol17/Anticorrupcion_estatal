"""
mantenimiento.py — Diagnóstico y respaldo de Vigía, para que se puedan hacer desde el navegador.

  * diagnostico()  Qué está funcionando, qué falta y cómo arreglarlo, en lenguaje sencillo.
  * respaldar()    ZIP con el trabajo propio (seguimiento de casos, vigilados y revisiones de documentos). Los contratos no se
                   incluyen porque se vuelven a descargar; las claves (.env) tampoco.
  * restaurar()    Recupera ese ZIP en esta o en otra base, sin borrar lo que ya haya.
"""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import db

FORMATO = "vigia-respaldo-1"
MAX_RESPALDO = 200 * 1024 * 1024
# tabla -> columnas que identifican una fila (para no duplicar al restaurar)
TABLAS: dict[str, tuple[str, ...]] = {
    "seguimiento": ("case_id",),
    "seguimiento_eventos": ("case_id", "fecha", "detalle"),
    "vigilados": ("tipo", "clave"),
    "revisiones": ("id_contrato", "creado"),
}


def _tablas(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _hace(iso: str | None, utc: bool = True) -> str:
    try:
        d = datetime.fromisoformat((iso or "")[:19])
    except ValueError:
        return "nunca"
    ahora = datetime.now(timezone.utc).replace(tzinfo=None) if utc else datetime.now()
    horas = (ahora - d).total_seconds() / 3600
    if horas < 1:
        return "hace menos de una hora"
    if horas < 48:
        return f"hace {horas:.0f} hora(s)"
    return f"hace {horas / 24:.0f} días"


def _horas(iso: str | None) -> float:
    try:
        return (datetime.now(timezone.utc).replace(tzinfo=None) - datetime.fromisoformat((iso or "")[:19])).total_seconds() / 3600
    except ValueError:
        return float("inf")


def _gb(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def diagnostico(conn: sqlite3.Connection, ruta_db: Path, ia: dict[str, Any] | None = None, ocr: dict[str, Any] | None = None) -> dict[str, Any]:
    tablas = _tablas(conn)
    items: list[dict[str, Any]] = []

    def poner(clave: str, titulo: str, estado: str, detalle: str, arreglo: str | None = None) -> None:
        items.append({"clave": clave, "titulo": titulo, "estado": estado, "detalle": detalle, "arreglo": arreglo})

    n, ultima = conn.execute("SELECT COUNT(*), MAX(substr(fecha_de_firma, 1, 10)) FROM contratos").fetchone()
    miles = lambda x: f"{x:,}".replace(",", ".")  # noqa: E731
    if n:
        poner("contratos", "Contratos", "ok", f"{miles(n)} contratos guardados. El más reciente se firmó el {ultima}.")
    else:
        poner("contratos", "Contratos", "error", "La base está vacía.", "Presiona «Actualizar datos» para descargar contratos.")

    fila = conn.execute("SELECT MAX(last_run_at) FROM ingest_state WHERE dataset_id NOT LIKE '%:%'").fetchone()
    viejo = _horas(fila[0]) > 24 * 7
    poner("descarga", "Última descarga de SECOP II", "aviso" if viejo else "ok", _hace(fila[0]).capitalize() + ".",
          "Presiona «Actualizar datos». Los datos abiertos de SECOP II llevan unos días de retraso." if viejo else None)

    if "scan_runs" in tablas:
        r = conn.execute("SELECT finished_at, total_alerts, time_seconds FROM scan_runs WHERE status = 'ok' ORDER BY id DESC LIMIT 1").fetchone()
        if r:
            poner("analisis", "Último análisis", "ok", f"{_hace(r[0]).capitalize()}: {miles(r[1] or 0)} alertas en {r[2] or 0:.0f} segundos.")
        else:
            poner("analisis", "Último análisis", "aviso", "Todavía no se han analizado los contratos.", "Presiona «Actualizar datos».")

    if "procesos" in tablas:
        p = conn.execute("SELECT COUNT(*) FROM procesos").fetchone()[0]
        poner("procesos", "Procesos de licitación", "ok" if p else "aviso", f"{miles(p)} procesos con fechas y número de oferentes.",
              None if p else "Se descargan con «Actualizar datos». Sin ellos no se detecta la falta de competencia.")
    if "reg_meta" in tablas:
        faltan = [x for x in ("siri", "multas") if not conn.execute("SELECT 1 FROM reg_meta WHERE nombre = ?", (x,)).fetchone()]
        poner("sanciones", "Registros de sanciones", "aviso" if faltan else "ok",
              "Faltan por descargar." if faltan else "Procuraduría (SIRI) y multas de SECOP al día.",
              "Se descargan con «Actualizar datos»." if faltan else None)
    if "abiertos_estado" in tablas:
        a = conn.execute("SELECT actualizado, total FROM abiertos_estado WHERE id = 1").fetchone()
        poner("abiertos", "Procesos abiertos", "ok" if a else "aviso", f"{miles(a[1])} procesos abiertos en la última consulta." if a else "Sin consultar.",
              None if a else "Entra a «Abiertos hoy»: se descargan solos.")

    if ocr is not None:
        poner("ocr", "Lector de documentos escaneados", "ok" if ocr.get("disponible") else "aviso",
              "Listo." if ocr.get("disponible") else str(ocr.get("motivo") or "No disponible."),
              None if ocr.get("disponible") else "Sin él, los documentos escaneados no se pueden leer.")
    if ia is not None:
        poner("ia", "Inteligencia artificial gratuita", "ok" if ia.get("disponible") else "aviso",
              f"Conectada: {ia.get('activo')}." if ia.get("disponible") else "Sin conectar (es opcional).",
              None if ia.get("disponible") else "Conéctala en «Revisar muchos».")

    ruta = Path(ruta_db).resolve()
    peso = sum(f.stat().st_size for f in (ruta, ruta.with_name(ruta.name + "-wal")) if f.exists())
    nube = next((x for x in ("OneDrive", "Dropbox", "Google Drive", "iCloud") if x.lower() in str(ruta).lower()), None)
    poner("base", "Archivo de la base", "aviso" if nube else "ok", f"Pesa {_gb(peso)}." + (f" Está dentro de {nube}." if nube else ""),
          f"{nube} intenta copiar la base mientras Vigía la usa: gasta internet y puede dañarla. Mueve la carpeta de Vigía fuera de {nube} "
          "(por ejemplo a C:\\Vigia) con el programa cerrado." if nube else None)
    libre = shutil.disk_usage(ruta.parent).free
    poner("disco", "Espacio en disco", "aviso" if libre < 3e9 else "ok", f"{_gb(libre)} libres.",
          "Libera espacio: Vigía necesita al menos 3 GB para trabajar tranquila." if libre < 3e9 else None)
    return {"items": items, "avisos": sum(i["estado"] != "ok" for i in items), "ruta": str(ruta), "python": sys.version.split()[0]}


# ---------------------------------------------------------------------------
# Respaldo
# ---------------------------------------------------------------------------

def respaldar(conn: sqlite3.Connection) -> bytes:
    tablas = _tablas(conn)
    datos = {"formato": FORMATO, "creado": datetime.now().isoformat(timespec="seconds"), "esquema": db.SCHEMA_VERSION,
             "tablas": {t: [dict(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in TABLAS if t in tablas}}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("respaldo.json", json.dumps(datos, ensure_ascii=False, default=str))
        z.writestr("LEEME.txt", "Respaldo de Vigía: seguimiento de casos, vigilados y revisiones de documentos.\r\n"
                                "Para recuperarlo abre Vigía, entra a «Estado y respaldo» y elige este archivo.\r\n"
                                "Contiene tus notas y números de radicado: guárdalo en un lugar privado.\r\n")
    return buf.getvalue()


def restaurar(conn: sqlite3.Connection, contenido: bytes) -> dict[str, int]:
    """Agrega lo que falte del respaldo. Si una fila ya existe, se conserva la que está en la base."""
    import vigilados
    try:
        with zipfile.ZipFile(io.BytesIO(contenido)) as z:
            if z.getinfo("respaldo.json").file_size > MAX_RESPALDO:
                raise ValueError("El respaldo es demasiado grande.")
            datos = json.loads(z.read("respaldo.json").decode("utf-8"))
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("El archivo no es un respaldo de Vigía.") from exc
    if not isinstance(datos, dict) or datos.get("formato") != FORMATO or not isinstance(datos.get("tablas"), dict):
        raise ValueError("El archivo no es un respaldo de Vigía.")
    tablas, out = _tablas(conn), {}
    for t, claves in TABLAS.items():
        filas = datos["tablas"].get(t)
        if not isinstance(filas, list) or t not in tablas:
            continue
        columnas = {r[1] for r in conn.execute(f"PRAGMA table_info({t})")} - {"id"}
        out[t] = 0
        for f in filas:
            if not isinstance(f, dict) or any(f.get(k) in (None, "") for k in claves):
                continue
            if t == "vigilados":  # se vuelve a tomar la línea base: solo avisará lo que cambie desde ahora
                try:
                    out[t] += not vigilados.agregar(conn, str(f["tipo"]), str(f["clave"]), str(f.get("nombre") or "") or None)["ya_existia"]
                except ValueError:
                    pass
                continue
            if conn.execute(f"SELECT 1 FROM {t} WHERE {' AND '.join(k + ' = ?' for k in claves)}", [f[k] for k in claves]).fetchone():
                continue
            usar = [c for c in f if c in columnas and isinstance(f[c], (str, int, float, type(None)))]
            conn.execute(f"INSERT INTO {t} ({', '.join(usar)}) VALUES ({', '.join('?' * len(usar))})", [f[c] for c in usar])
            out[t] += 1
    conn.commit()
    return out
