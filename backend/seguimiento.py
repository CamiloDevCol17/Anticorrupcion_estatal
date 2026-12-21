"""
seguimiento.py — Control de los casos: estado, radicados, vencimientos y notas.

Permite llevar cada caso desde «sin revisar» hasta «cerrado», descartar falsos
positivos (no vuelven a aparecer en la lista principal), registrar el número de
radicado y saber cuándo vence el plazo de respuesta (días hábiles colombianos).
Cada cambio queda en un historial.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone
from typing import Any

from casos import sumar_dias_habiles

ESTADOS: dict[str, str] = {
    "nuevo": "Sin revisar",
    "en_revision": "En revisión",
    "descartado": "Descartado (falso positivo)",
    "peticion_radicada": "Petición radicada",
    "respuesta_recibida": "Respuesta recibida",
    "escalado": "Radicado ante órgano de control",
    "cerrado": "Cerrado",
}
ESPERANDO = {"peticion_radicada", "escalado"}
EN_CURSO = {"en_revision", "peticion_radicada", "respuesta_recibida", "escalado"}
# Días hábiles para responder: documentos e información 10 (art. 14 Ley 1437, sust. Ley 1755 de 2015); peticiones generales 15.
DIAS_RESPUESTA = {"entidad": 10}
DIAS_RESPUESTA_DEFECTO = 15
CAMPOS = ("estado", "notas", "radicado_numero", "radicado_ante", "fecha_radicado", "fecha_vence")


def init_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS seguimiento (
            case_id TEXT PRIMARY KEY,
            entidad TEXT, proveedor_key TEXT, proveedor TEXT,
            estado TEXT NOT NULL DEFAULT 'nuevo',
            notas TEXT, radicado_numero TEXT, radicado_ante TEXT, fecha_radicado TEXT, fecha_vence TEXT,
            creado TEXT, actualizado TEXT
        );
        CREATE TABLE IF NOT EXISTS seguimiento_eventos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id TEXT, fecha TEXT, estado TEXT, detalle TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_seg_eventos ON seguimiento_eventos(case_id, id);
        """
    )
    # Contrato desde el que se empezó el seguimiento (para los que no forman un caso agrupado).
    if "id_contrato" not in {r[1] for r in conn.execute("PRAGMA table_info(seguimiento)")}:
        conn.execute("ALTER TABLE seguimiento ADD COLUMN id_contrato TEXT")


def _now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _parse(d: str | None) -> date | None:
    if not d:
        return None
    try:
        return datetime.strptime(d[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def calcular_vence(fecha_radicado: str | None, radicado_ante: str | None) -> str | None:
    f = _parse(fecha_radicado)
    if not f:
        return None
    return sumar_dias_habiles(f, DIAS_RESPUESTA.get(radicado_ante or "", DIAS_RESPUESTA_DEFECTO)).isoformat()


def _enriquecer(row: dict[str, Any], hoy: date | None = None) -> dict[str, Any]:
    hoy = hoy or date.today()
    row["estado_nombre"] = ESTADOS.get(row["estado"], row["estado"])
    vence = _parse(row.get("fecha_vence"))
    row["vencido"] = bool(vence and row["estado"] in ESPERANDO and vence < hoy)
    row["dias_para_vencer"] = (vence - hoy).days if vence and row["estado"] in ESPERANDO else None
    return row


def obtener(conn: sqlite3.Connection, cid: str, historial: bool = True) -> dict[str, Any] | None:
    init_tables(conn)
    r = conn.execute("SELECT * FROM seguimiento WHERE case_id = ?", (cid,)).fetchone()
    if not r:
        return None
    out = _enriquecer(dict(r))
    if historial:
        out["historial"] = [dict(e) for e in conn.execute(
            "SELECT fecha, estado, detalle FROM seguimiento_eventos WHERE case_id = ? ORDER BY id DESC LIMIT 50", (cid,))]
    return out


def todos(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    init_tables(conn)
    return {r["case_id"]: _enriquecer(dict(r)) for r in conn.execute("SELECT * FROM seguimiento")}


def guardar(conn: sqlite3.Connection, cid: str, datos: dict[str, Any], entidad: str | None = None,
            proveedor_key: str | None = None, proveedor: str | None = None, id_contrato: str | None = None) -> dict[str, Any]:
    """Crea o actualiza el seguimiento. Calcula el vencimiento si se radicó y no se indicó."""
    init_tables(conn)
    estado = datos.get("estado")
    if estado is not None and estado not in ESTADOS:
        raise ValueError(f"Estado no válido. Opciones: {', '.join(ESTADOS)}")
    actual = obtener(conn, cid, historial=False) or {"estado": "nuevo"}
    nuevo = {k: actual.get(k) for k in CAMPOS}
    for k in CAMPOS:
        if k in datos and datos[k] is not None:
            nuevo[k] = (datos[k].strip() if isinstance(datos[k], str) else datos[k]) or None
    nuevo["estado"] = nuevo.get("estado") or "nuevo"
    for k in ("fecha_radicado", "fecha_vence"):
        if nuevo.get(k) and not _parse(nuevo[k]):
            raise ValueError(f"{k} debe tener formato AAAA-MM-DD")
    radicacion_cambio = (nuevo.get("fecha_radicado") != actual.get("fecha_radicado")
                         or nuevo.get("radicado_ante") != actual.get("radicado_ante"))
    if nuevo.get("fecha_radicado") and ("fecha_vence" not in datos or not datos.get("fecha_vence")) and \
            (radicacion_cambio or not nuevo.get("fecha_vence")):
        nuevo["fecha_vence"] = calcular_vence(nuevo["fecha_radicado"], nuevo.get("radicado_ante"))

    ahora = _now()
    conn.execute(
        """INSERT INTO seguimiento (case_id, entidad, proveedor_key, proveedor, estado, notas, radicado_numero, radicado_ante,
                                    fecha_radicado, fecha_vence, creado, actualizado, id_contrato)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(case_id) DO UPDATE SET
               entidad = COALESCE(excluded.entidad, seguimiento.entidad),
               proveedor_key = COALESCE(excluded.proveedor_key, seguimiento.proveedor_key),
               proveedor = COALESCE(excluded.proveedor, seguimiento.proveedor),
               estado = excluded.estado, notas = excluded.notas, radicado_numero = excluded.radicado_numero,
               radicado_ante = excluded.radicado_ante, fecha_radicado = excluded.fecha_radicado,
               fecha_vence = excluded.fecha_vence, actualizado = excluded.actualizado,
               id_contrato = COALESCE(seguimiento.id_contrato, excluded.id_contrato)""",
        (cid, entidad, proveedor_key, proveedor, nuevo["estado"], nuevo.get("notas"), nuevo.get("radicado_numero"),
         nuevo.get("radicado_ante"), nuevo.get("fecha_radicado"), nuevo.get("fecha_vence"), ahora, ahora, id_contrato),
    )
    cambios = []
    if nuevo["estado"] != actual.get("estado"):
        cambios.append(f"Estado: {ESTADOS[nuevo['estado']]}")
    if nuevo.get("radicado_numero") != actual.get("radicado_numero") and nuevo.get("radicado_numero"):
        cambios.append(f"Radicado No. {nuevo['radicado_numero']}" + (f" ante {nuevo['radicado_ante']}" if nuevo.get("radicado_ante") else ""))
    if nuevo.get("fecha_radicado") != actual.get("fecha_radicado") and nuevo.get("fecha_radicado"):
        cambios.append(f"Radicado el {nuevo['fecha_radicado']}; vence el {nuevo.get('fecha_vence') or '—'}")
    if nuevo.get("notas") != actual.get("notas") and nuevo.get("notas"):
        cambios.append("Notas actualizadas")
    if cambios:
        conn.execute("INSERT INTO seguimiento_eventos (case_id, fecha, estado, detalle) VALUES (?,?,?,?)",
                     (cid, ahora, nuevo["estado"], ". ".join(cambios)))
    return obtener(conn, cid) or {}


def resumen(conn: sqlite3.Connection) -> dict[str, Any]:
    filas = list(todos(conn).values())
    conteo = {k: 0 for k in ESTADOS}
    for f in filas:
        conteo[f["estado"]] = conteo.get(f["estado"], 0) + 1
    vencidos = [f for f in filas if f["vencido"]]
    proximos = [f for f in filas if f["dias_para_vencer"] is not None and 0 <= f["dias_para_vencer"] <= 3]
    return {
        "por_estado": conteo,
        "en_curso": sum(conteo[k] for k in EN_CURSO),
        "vencidos": len(vencidos),
        "por_vencer": len(proximos),
        "alertas": sorted(vencidos + proximos, key=lambda f: f.get("fecha_vence") or ""),
    }
