"""
vigilados.py — Lista de seguimiento permanente: entidades, contratistas, municipios o palabras que el usuario vigila.

Cada vez que Vigía descarga o analiza datos se compara lo que hay con lo que ya se conocía de cada vigilado y se
anotan las novedades: contratos nuevos, contratos que pasaron a riesgo alto o crítico, contratos a los que les cambiaron el
valor o el plazo y procesos que se abrieron.
Al empezar a vigilar algo, lo que ya está en la base queda como «conocido»: solo se avisa lo que cambie después.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

import db
from irregularity_engine import _money

TIPOS = {
    "entidad": "Entidad",
    "proveedor": "Contratista",
    "municipio": "Municipio",
    "departamento": "Departamento",
    "palabra": "Palabra en el objeto",
}
NOVEDADES = {
    "contrato": "Contrato nuevo",
    "riesgo": "Pasó a riesgo alto",
    "abierto": "Proceso abierto",
    "cambio": "Cambió el valor o el plazo",
}
MAX_VIGILADOS = 200


def init_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS vigilados (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tipo TEXT NOT NULL, clave TEXT NOT NULL, nombre TEXT NOT NULL, creado TEXT NOT NULL, UNIQUE (tipo, clave)
        );
        CREATE TABLE IF NOT EXISTS vigilados_conocidos (
            vigilado_id INTEGER NOT NULL, tipo TEXT NOT NULL, ref TEXT NOT NULL, PRIMARY KEY (vigilado_id, tipo, ref)
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS novedades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vigilado_id INTEGER NOT NULL, tipo TEXT NOT NULL, ref TEXT NOT NULL, creado TEXT NOT NULL,
            vista INTEGER NOT NULL DEFAULT 0, UNIQUE (vigilado_id, tipo, ref)
        );
        CREATE INDEX IF NOT EXISTS idx_novedades_vista ON novedades(vista, vigilado_id);
        """
    )


def _ahora() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _condicion(v: sqlite3.Row | dict[str, Any], alias: str = "c") -> tuple[str, list[Any]]:
    """Qué contratos corresponden a un vigilado."""
    clave = v["clave"]
    if v["tipo"] == "entidad":
        return f"{alias}.nombre_entidad = ?", [clave]
    if v["tipo"] == "proveedor":
        return f"{alias}.proveedor_key = ?", [clave]
    if v["tipo"] == "departamento":
        return f"{alias}.departamento = ?", [clave]
    if v["tipo"] == "municipio":  # «Municipio|Departamento»: hay municipios con el mismo nombre en varios departamentos
        muni, _, depto = clave.partition("|")
        return (f"{alias}.municipio = ? AND {alias}.departamento = ?", [muni, depto]) if depto else (f"{alias}.municipio = ?", [muni])
    sql, params = db.filtro_texto([f"{alias}.objeto_del_contrato"], clave)
    if db.SOLO_LECTURA and db.filtro_fts(clave):  # el índice descarta casi todo antes de comparar el texto
        return f"{alias}.rowid IN (SELECT rowid FROM busca_contratos WHERE busca_contratos MATCH ?) AND {sql}", [db.filtro_fts(clave), *params]
    return sql, params


def _condicion_abiertos(conn: sqlite3.Connection, v: sqlite3.Row | dict[str, Any]) -> tuple[str, list[Any]] | None:
    clave = v["clave"]
    if v["tipo"] == "entidad":
        return ("(a.entidad = ? OR a.nit_entidad IN (SELECT DISTINCT nit_entidad FROM contratos WHERE nombre_entidad = ?))", [clave, clave])
    if v["tipo"] == "departamento":
        return "a.departamento = ?", [clave]
    if v["tipo"] == "municipio":
        muni, _, depto = clave.partition("|")
        return ("a.municipio = ? AND a.departamento = ?", [muni, depto]) if depto else ("a.municipio = ?", [muni])
    if v["tipo"] == "palabra":
        return db.filtro_texto(["a.descripcion"], clave)
    return None  # un contratista todavía no figura en un proceso abierto


def _tablas(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _consultas(conn: sqlite3.Connection, v: dict[str, Any], tablas: set[str]) -> dict[str, tuple[str, list[Any]]]:
    cond, params = _condicion(v)
    q = {"contrato": (f"SELECT c.id_contrato AS ref FROM contratos c WHERE {cond}", params)}
    if "risk_scores" in tablas:
        q["riesgo"] = (f"SELECT c.id_contrato AS ref FROM contratos c JOIN risk_scores rs ON rs.id_contrato = c.id_contrato "
                       f"WHERE {cond} AND rs.risk_level IN ('alto','critico')", params)
    if "cambios_contrato" in tablas:
        q["cambio"] = (f"SELECT CAST(x.id AS TEXT) AS ref FROM cambios_contrato x JOIN contratos c ON c.id_contrato = x.id_contrato "
                       f"WHERE {cond} AND x.campo IN ('valor_del_contrato', 'fecha_fin')", params)
    abiertos = _condicion_abiertos(conn, v) if "procesos_abiertos" in tablas else None
    if abiertos:
        q["abierto"] = (f"SELECT a.id_proceso AS ref FROM procesos_abiertos a WHERE {abiertos[0]}", abiertos[1])
    return q


def agregar(conn: sqlite3.Connection, tipo: str, clave: str, nombre: str | None = None) -> dict[str, Any]:
    """Empieza a vigilar. Lo que ya está en la base queda como conocido."""
    clave = " ".join((clave or "").split())
    if tipo not in TIPOS:
        raise ValueError(f"Tipo no válido. Opciones: {', '.join(TIPOS)}")
    if len(clave) < (4 if tipo == "palabra" else 1) or len(clave) > 300:
        raise ValueError("Escribe al menos 4 letras para vigilar una palabra." if tipo == "palabra" else "Falta qué vigilar.")
    ya = conn.execute("SELECT * FROM vigilados WHERE tipo = ? AND clave = ?", (tipo, clave)).fetchone()
    if ya:
        return dict(ya, ya_existia=True)
    if conn.execute("SELECT COUNT(*) FROM vigilados").fetchone()[0] >= MAX_VIGILADOS:
        raise ValueError(f"Ya vigilas {MAX_VIGILADOS} cosas: quita alguna antes de agregar otra.")
    if not nombre and tipo == "proveedor":
        r = conn.execute("SELECT MAX(proveedor_adjudicado) FROM contratos WHERE proveedor_key = ?", (clave,)).fetchone()
        nombre = r[0]
    if tipo == "municipio" and not nombre:
        nombre = clave.replace("|", ", ")
    cur = conn.execute("INSERT INTO vigilados (tipo, clave, nombre, creado) VALUES (?,?,?,?)",
                       (tipo, clave, (nombre or clave)[:300], _ahora()))
    v = {"id": cur.lastrowid, "tipo": tipo, "clave": clave, "nombre": (nombre or clave)[:300]}
    for t, (sql, params) in _consultas(conn, v, _tablas(conn)).items():
        conn.execute(f"INSERT OR IGNORE INTO vigilados_conocidos SELECT ?, ?, ref FROM ({sql})", (v["id"], t, *params))
    conn.commit()
    return dict(v, ya_existia=False)


def quitar(conn: sqlite3.Connection, vid: int) -> bool:
    n = conn.execute("DELETE FROM vigilados WHERE id = ?", (vid,)).rowcount
    conn.execute("DELETE FROM vigilados_conocidos WHERE vigilado_id = ?", (vid,))
    conn.execute("DELETE FROM novedades WHERE vigilado_id = ?", (vid,))
    conn.commit()
    return bool(n)


def calcular(conn: sqlite3.Connection) -> int:
    """Anota lo que apareció desde la última vez. Devuelve cuántas novedades quedaron sin ver."""
    init_tables(conn)
    tablas, ahora = _tablas(conn), _ahora()
    for v in [dict(r) for r in conn.execute("SELECT * FROM vigilados")]:
        for t, (sql, params) in _consultas(conn, v, tablas).items():
            nuevas = [r[0] for r in conn.execute(
                f"SELECT q.ref FROM ({sql}) q WHERE NOT EXISTS (SELECT 1 FROM vigilados_conocidos k "
                "WHERE k.vigilado_id = ? AND k.tipo = ? AND k.ref = q.ref)", (*params, v["id"], t))]
            if not nuevas:
                continue
            conn.executemany("INSERT OR IGNORE INTO vigilados_conocidos VALUES (?,?,?)", [(v["id"], t, r) for r in nuevas])
            if t == "riesgo":  # un contrato nuevo que ya nace en riesgo se avisa una sola vez, como contrato nuevo
                recientes = {r[0] for r in conn.execute(
                    "SELECT ref FROM novedades WHERE vigilado_id = ? AND tipo = 'contrato' AND vista = 0", (v["id"],))}
                nuevas = [r for r in nuevas if r not in recientes]
            conn.executemany("INSERT OR IGNORE INTO novedades (vigilado_id, tipo, ref, creado) VALUES (?,?,?,?)",
                             [(v["id"], t, r, ahora) for r in nuevas])
    # Los procesos que ya cerraron dejan de ser novedad.
    if "procesos_abiertos" in tablas:
        conn.execute("DELETE FROM novedades WHERE tipo = 'abierto' AND ref NOT IN (SELECT id_proceso FROM procesos_abiertos)")
    conn.commit()
    return sin_ver(conn)


def sin_ver(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM novedades WHERE vista = 0").fetchone()[0]


def marcar_vistas(conn: sqlite3.Connection, vid: int | None = None) -> int:
    sql, params = "UPDATE novedades SET vista = 1 WHERE vista = 0", []
    if vid is not None:
        sql, params = sql + " AND vigilado_id = ?", [vid]
    n = conn.execute(sql, params).rowcount
    conn.commit()
    return n


def listar(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    out = []
    con_riesgo = "risk_scores" in _tablas(conn)
    for v in [dict(r) for r in conn.execute("SELECT * FROM vigilados ORDER BY id DESC")]:
        cond, params = _condicion(v)
        riesgo = "SUM(rs.risk_level IN ('alto','critico'))" if con_riesgo else "0"
        r = conn.execute(
            f"SELECT COUNT(*) n, {riesgo} altos FROM contratos c "
            + ("LEFT JOIN risk_scores rs ON rs.id_contrato = c.id_contrato " if con_riesgo else "") + f"WHERE {cond}", params).fetchone()
        nuevas = {x[0]: x[1] for x in conn.execute(
            "SELECT tipo, COUNT(*) FROM novedades WHERE vigilado_id = ? AND vista = 0 GROUP BY tipo", (v["id"],))}
        out.append(dict(v, tipo_nombre=TIPOS[v["tipo"]], contratos=r["n"], altos=r["altos"] or 0, nuevas=sum(nuevas.values()), por_tipo=nuevas))
    out.sort(key=lambda v: -v["nuevas"])
    return out


def _describir_cambio(f: sqlite3.Row) -> str | None:
    if f["tipo"] != "cambio" or not f["campo"]:
        return None
    if f["campo"] == "valor_del_contrato":
        antes, ahora = float(f["antes"] or 0), float(f["ahora"] or 0)
        pct = f" ({100 * (ahora - antes) / antes:+.0f} %)" if antes else ""
        return f"El valor pasó de {_money(antes)} a {_money(ahora)}{pct}."
    return f"La fecha de terminación pasó del {f['antes'] or '—'} al {f['ahora']}."


def novedades(conn: sqlite3.Connection, vid: int | None = None, solo_nuevas: bool = True, limite: int = 200) -> list[dict[str, Any]]:
    """Novedades con los datos para mostrarlas, primero las de más riesgo y valor."""
    cond, params = ["1 = 1"], []
    if vid is not None:
        cond.append("n.vigilado_id = ?")
        params.append(vid)
    if solo_nuevas:
        cond.append("n.vista = 0")
    tablas = _tablas(conn)
    cambios = "cambios_contrato" in tablas
    ca_sel = "x.campo, x.antes, x.ahora" if cambios else "NULL campo, NULL antes, NULL ahora"
    ca_join = "LEFT JOIN cambios_contrato x ON n.tipo = 'cambio' AND x.id = CAST(n.ref AS INTEGER)" if cambios else ""
    contrato = "CASE n.tipo WHEN 'abierto' THEN NULL WHEN 'cambio' THEN x.id_contrato ELSE n.ref END" if cambios else "n.ref"
    rs_sel, rs_join = ("rs.risk_level, rs.total_score, rs.rules", "LEFT JOIN risk_scores rs ON rs.id_contrato = c.id_contrato") \
        if "risk_scores" in tablas else ("NULL risk_level, 0 total_score, NULL rules", "")
    ab_sel, ab_join = ("a.entidad ab_entidad, a.descripcion ab_objeto, a.cuantia ab_valor, a.fecha_cierre, a.puntaje, a.url ab_url",
                       "LEFT JOIN procesos_abiertos a ON n.tipo = 'abierto' AND a.id_proceso = n.ref") \
        if "procesos_abiertos" in tablas else ("NULL ab_entidad, NULL ab_objeto, NULL ab_valor, NULL fecha_cierre, 0 puntaje, NULL ab_url", "")
    filas = conn.execute(
        f"""SELECT n.id, n.vigilado_id, v.nombre vigilado, v.tipo vigilado_tipo, n.tipo, n.ref, n.creado, n.vista,
                   c.nombre_entidad, c.proveedor_adjudicado, c.valor_del_contrato, substr(c.fecha_de_firma, 1, 10) fecha,
                   c.id_contrato, c.objeto_del_contrato, c.urlproceso, {rs_sel}, {ab_sel}, {ca_sel}
            FROM novedades n JOIN vigilados v ON v.id = n.vigilado_id
            {ca_join} LEFT JOIN contratos c ON c.id_contrato = {contrato} {rs_join} {ab_join}
            WHERE {' AND '.join(cond)}
            ORDER BY n.vista, COALESCE(total_score, 0) + COALESCE(puntaje, 0) DESC,
                     COALESCE(c.valor_del_contrato, ab_valor, 0) DESC LIMIT ?""", (*params, limite)).fetchall()
    out = []
    for f in filas:
        abierto = f["tipo"] == "abierto"
        out.append({
            "id": f["id"], "vigilado_id": f["vigilado_id"], "vigilado": f["vigilado"], "tipo": f["tipo"],
            "tipo_nombre": NOVEDADES[f["tipo"]], "ref": f["ref"] if abierto else f["id_contrato"], "cambio": _describir_cambio(f), "creado": f["creado"], "vista": bool(f["vista"]),
            "entidad": f["ab_entidad"] if abierto else f["nombre_entidad"], "proveedor": f["proveedor_adjudicado"],
            "objeto": f["ab_objeto"] if abierto else f["objeto_del_contrato"], "valor": f["ab_valor"] if abierto else f["valor_del_contrato"],
            "fecha": f["fecha_cierre"] if abierto else f["fecha"], "url": f["ab_url"] if abierto else f["urlproceso"],
            "risk_level": f["risk_level"] or "sin_alertas", "risk_score": f["total_score"] or 0, "reglas": f["rules"], "puntaje": f["puntaje"] or 0,
        })
    return out
