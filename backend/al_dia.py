"""
al_dia.py — Mantiene al día los contratos que ya están en la base.

La descarga normal trae los contratos firmados después del último que se conoce. Con eso se escapan dos cosas:

  * los contratos que CAMBIAN después de firmados (adiciones de valor, prórrogas, suspensiones, pagos, liquidación), y
  * los que la entidad publica TARDE, con una fecha de firma anterior a la última descarga.

Aquí se consultan solo los identificadores (rápido), se comparan con la base y se descarga únicamente lo que falta o cambió.
Los cambios de valor, plazo y estado quedan anotados en `cambios_contrato`, para mostrarlos y avisarlos.
"""

from __future__ import annotations

import logging
import sqlite3
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator

import db

log = logging.getLogger("vigia.al_dia")

API = "https://www.datos.gov.co/resource/jbjy-vk9h.json"
ESTADO = "jbjy-vk9h:cambios"  # fila propia en ingest_state
PAGINA_IDS = 50_000
LOTE = 150
HILOS = 4
DIAS_TARDIOS = 30
COBERTURA_MINIMA = 0.5  # un departamento con menos de la mitad de sus contratos en la base no se está siguiendo completo
Abrir = Callable[[str], list]


def init_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS cambios_contrato (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            id_contrato TEXT NOT NULL, detectado TEXT NOT NULL, campo TEXT NOT NULL, antes TEXT, ahora TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_cambios_contrato ON cambios_contrato(id_contrato, id);
        """
    )


def _ahora() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _abrir_por_defecto(url: str) -> list:
    import time

    from ingest_procesos import _abrir
    for intento in range(3):
        try:
            return _abrir(url)
        except Exception:  # noqa: BLE001
            if intento == 2:
                raise
            time.sleep(1.5 * (intento + 1))
    return []


def _paginas(abrir: Abrir, select: str, where: str) -> Iterator[dict[str, Any]]:
    desde = 0
    while True:
        filas = abrir(f"{API}?" + urllib.parse.urlencode(
            {"$select": select, "$where": where, "$order": "id_contrato", "$limit": PAGINA_IDS, "$offset": desde}))
        yield from filas
        if len(filas) < PAGINA_IDS:
            return
        desde += PAGINA_IDS


def _por_ids(abrir: Abrir, ids: list[str]) -> list[dict[str, Any]]:
    lista = ",".join("'" + i.replace("'", "''") + "'" for i in ids)
    return abrir(f"{API}?" + urllib.parse.urlencode({"$where": f"id_contrato in({lista})", "$limit": 5000}))


_CAMPOS = {"valor_del_contrato": "valor", "fecha_fin": "fecha de terminación", "estado_contrato": "estado", "liquidado": "liquidación"}


def _anotar_cambios(conn: sqlite3.Connection, antes: dict[str, sqlite3.Row], ids: list[str], ahora: str) -> int:
    filas = []
    for r in conn.execute(f"SELECT id_contrato, {', '.join(_CAMPOS)} FROM contratos WHERE id_contrato IN ({','.join('?' * len(ids))})", ids):
        a = antes.get(r["id_contrato"])
        if not a:
            continue
        for campo in _CAMPOS:
            v0, v1 = a[campo], r[campo]
            if campo == "fecha_fin":
                v0, v1 = (v0 or "")[:10] or None, (v1 or "")[:10] or None
            if v0 != v1 and v1 is not None and not (campo == "valor_del_contrato" and abs((v0 or 0) - v1) < 1):
                filas.append((r["id_contrato"], ahora, campo, None if v0 is None else str(v0), str(v1)))
    conn.executemany("INSERT INTO cambios_contrato (id_contrato, detectado, campo, antes, ahora) VALUES (?,?,?,?,?)", filas)
    return len(filas)


def poner_al_dia(conn: sqlite3.Connection, abrir: Abrir | None = None,
                 progreso: Callable[[int, int], None] | None = None) -> dict[str, Any]:
    """Descarga los contratos conocidos que cambiaron y los publicados tarde. Devuelve cuántos fueron."""
    abrir = abrir or _abrir_por_defecto
    init_tables(conn)
    fila = conn.execute("SELECT last_cutoff FROM ingest_state WHERE dataset_id = ?", (ESTADO,)).fetchone()
    rango = conn.execute("SELECT MIN(substr(ingested_at, 1, 10)), MAX(substr(fecha_de_firma, 1, 10)), COUNT(*) FROM contratos").fetchone()
    if not rango[2]:
        return {"modificados": 0, "tardios": 0, "cambios": 0}
    hoy = datetime.now(timezone.utc).date()
    # La primera vez se revisa desde la descarga más antigua (con unos días de margen: los datos abiertos van atrasados).
    desde = fila[0] if fila else max((datetime.fromisoformat(rango[0]) - timedelta(days=15)).date(), hoy - timedelta(days=400)).isoformat() + "T00:00:00"
    conocidos = {r[0]: r[1] for r in conn.execute(
        "SELECT id_contrato, CASE WHEN json_valid(raw_json) THEN json_extract(raw_json, '$.ultima_actualizacion') END FROM contratos")}

    cambiaron: list[str] = []
    corte = desde
    for r in _paginas(abrir, "id_contrato,ultima_actualizacion", f"ultima_actualizacion > '{desde}'"):
        cuando, i = r.get("ultima_actualizacion") or "", r.get("id_contrato")
        corte = max(corte, cuando)
        if i in conocidos and (conocidos[i] or "") < cuando:
            cambiaron.append(i)

    # Publicados tarde: solo en los departamentos que la base sigue casi completos (si no, traería medio país).
    ultima = min(datetime.fromisoformat(rango[1] or hoy.isoformat()).date(), hoy)
    ventana = (ultima - timedelta(days=DIAS_TARDIOS)).isoformat()
    por_depto: dict[str, list[tuple[str, bool]]] = {}
    for r in _paginas(abrir, "id_contrato,departamento", f"fecha_de_firma >= '{ventana}T00:00:00' AND fecha_de_firma <= '{ultima.isoformat()}T23:59:59'"):
        if r.get("id_contrato"):
            por_depto.setdefault(r.get("departamento") or "", []).append((r["id_contrato"], r["id_contrato"] in conocidos))
    tardios = [i for lista in por_depto.values() if sum(si for _, si in lista) >= COBERTURA_MINIMA * len(lista) for i, si in lista if not si]

    pedir = list(dict.fromkeys(cambiaron + tardios))
    if progreso:
        progreso(0, len(pedir))
    lotes = [pedir[i:i + LOTE] for i in range(0, len(pedir), LOTE)]
    ahora, hechos, cambios, fallidos = _ahora(), 0, 0, 0
    with ThreadPoolExecutor(max_workers=HILOS) as ex:
        futuros = [ex.submit(_por_ids, abrir, lote) for lote in lotes]
        for lote, futuro in zip(lotes, futuros):
            try:
                registros = futuro.result()
            except Exception as exc:  # noqa: BLE001
                log.warning("Un lote de contratos modificados no se pudo descargar: %s", exc)
                fallidos += len(lote)
                registros = []
            if registros:
                antes = {r["id_contrato"]: r for r in conn.execute(
                    f"SELECT id_contrato, {', '.join(_CAMPOS)} FROM contratos WHERE id_contrato IN ({','.join('?' * len(lote))})", lote)}
                db.upsert_records(conn, registros)
                cambios += _anotar_cambios(conn, antes, lote, ahora)
                conn.commit()
            hechos += len(lote)
            if progreso:
                progreso(hechos, len(pedir))
    if not fallidos:  # si algo falló, la próxima vez se vuelve a mirar desde el mismo punto
        conn.execute("INSERT OR REPLACE INTO ingest_state (dataset_id, last_cutoff, last_run_at, records_last_run) VALUES (?,?,?,?)",
                     (ESTADO, corte, ahora, len(pedir)))
        conn.commit()
    return {"modificados": len(set(cambiaron)), "tardios": len(tardios), "cambios": cambios, "fallidos": fallidos}


def cambios_de(conn: sqlite3.Connection, id_contrato: str) -> list[dict[str, Any]]:
    """Cambios detectados en un contrato desde que está en la base, del más reciente al más antiguo."""
    return [dict(r, nombre=_CAMPOS.get(r["campo"], r["campo"])) for r in conn.execute(
        "SELECT detectado, campo, antes, ahora FROM cambios_contrato WHERE id_contrato = ? ORDER BY id DESC LIMIT 30", (id_contrato,))]
