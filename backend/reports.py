"""
reports.py — Consultas de priorización y exportación de resultados.

Convierte la salida del motor en listas de trabajo accionables:
  * contratos ordenados por prioridad (riesgo × valor),
  * ranking de proveedores y de entidades por riesgo acumulado,
  * exportación CSV (UTF-8 con BOM, abre directo en Excel).
"""

from __future__ import annotations

import csv
import io
import sqlite3
from typing import Any, Iterable

import db
from irregularity_engine import RULES, VALOR_ORDEN, VALOR_SEGURO

# De dónde salen las listas y las sumas. La base de la versión pública trae la tabla «lista»: una fila corta por contrato, con su
# riesgo y su valor ya depurado, para que un servidor pequeño no tenga que recorrer los contratos completos.
if db.SOLO_LECTURA:
    SOLOS = CON_RIESGO = CON_ALERTAS = "lista c"
    RS, VALOR, POR_VALOR = "c", "c.valor_seguro", "c.valor_orden"
else:
    SOLOS = "contratos c"
    CON_RIESGO = "contratos c LEFT JOIN risk_scores rs ON rs.id_contrato = c.id_contrato"
    CON_ALERTAS = "risk_scores rs JOIN contratos c ON c.id_contrato = rs.id_contrato"
    RS, VALOR, POR_VALOR = "rs", VALOR_SEGURO, VALOR_ORDEN

ORDERS = {
    "prioridad": "rs.priority DESC",
    "riesgo": f"rs.total_score DESC, {VALOR_ORDEN} DESC",
    "valor": f"{VALOR_ORDEN} DESC",
    "fecha": "c.fecha_de_firma DESC",
}


def ranked_contracts(
    conn: sqlite3.Connection,
    where_sql: str,
    params: list[Any],
    order: str = "prioridad",
    limit: int = 100,
    offset: int = 0,
    nivel: str | None = None,
    regla: str | None = None,
    todos: bool = False,
) -> list[dict[str, Any]]:
    """`todos` incluye también los contratos sin alertas."""
    conds = [where_sql[len("WHERE "):]] if where_sql else []
    params = list(params)
    if nivel:
        niveles = [n.strip() for n in nivel.split(",") if n.strip()]
        conds.append(f"COALESCE(rs.risk_level,'sin_alertas') IN ({','.join('?' * len(niveles))})")
        params += niveles
    if regla:
        conds.append("(',' || rs.rules || ',') LIKE ?")
        params.append(f"%,{regla},%")
    where = f"WHERE {' AND '.join(conds)}" if conds else ""
    rows = conn.execute(
        f"""
        SELECT c.id_contrato, c.nombre_entidad, c.departamento, c.municipio, c.proveedor_adjudicado,
               c.documento_proveedor, c.valor_del_contrato, c.fecha_de_firma, c.modalidad_de_contratacion,
               c.objeto_del_contrato, c.urlproceso,
               COALESCE(rs.total_score, 0) AS risk_score, COALESCE(rs.risk_level, 'sin_alertas') AS risk_level,
               COALESCE(rs.alert_count, 0) AS alert_count, COALESCE(rs.priority, 0) AS priority, rs.rules
        FROM {'contratos c LEFT JOIN risk_scores rs' if todos else 'risk_scores rs JOIN contratos c'} ON c.id_contrato = rs.id_contrato
        {where}
        ORDER BY {ORDERS.get(order, ORDERS['prioridad'])}
        LIMIT ? OFFSET ?
        """,
        (*params, limit, offset),
    ).fetchall()
    return [dict(r) for r in rows]


def ranking(conn: sqlite3.Connection, by: str, where_sql: str, params: list[Any], limit: int = 50) -> list[dict[str, Any]]:
    """Ranking de proveedores (by='proveedor') o entidades (by='entidad')."""
    if by == "proveedor":
        key, label = "c.proveedor_key", "MAX(c.proveedor_adjudicado)"
        extra = "c.proveedor_key IS NOT NULL"
    else:
        key, label = "c.nombre_entidad", "c.nombre_entidad"
        extra = "c.nombre_entidad IS NOT NULL"
    where = f"{where_sql} AND {extra}" if where_sql else f"WHERE {extra}"
    rows = conn.execute(
        f"""
        SELECT {key} AS clave, {label} AS nombre,
               COUNT(*) AS num_contratos,
               COALESCE(SUM({VALOR}), 0) AS valor_total,
               SUM(CASE WHEN {RS}.risk_level IN ('alto','critico') THEN 1 ELSE 0 END) AS contratos_riesgo_alto,
               COALESCE(SUM(CASE WHEN {RS}.risk_level IN ('alto','critico') THEN {VALOR} END), 0) AS valor_riesgo_alto,
               ROUND(AVG(COALESCE({RS}.total_score, 0)), 1) AS riesgo_promedio,
               MAX(COALESCE({RS}.total_score, 0)) AS riesgo_maximo,
               COALESCE(SUM({RS}.alert_count), 0) AS alertas
        FROM {CON_RIESGO}
        {where}
        GROUP BY clave
        HAVING alertas > 0
        ORDER BY contratos_riesgo_alto DESC, valor_riesgo_alto DESC, riesgo_promedio DESC
        LIMIT ?
        """,
        (*params, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def alerts_for(conn: sqlite3.Connection, ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for i in range(0, len(ids), 900):
        chunk = ids[i : i + 900]
        for r in conn.execute(
            f"SELECT id_contrato, rule_id, severity, score, description FROM alertas WHERE id_contrato IN ({','.join('?'*len(chunk))}) ORDER BY score DESC",
            chunk,
        ):
            out.setdefault(r[0], []).append(dict(r))
    return out


def to_csv(rows: Iterable[dict[str, Any]], columns: list[str] | None = None) -> str:
    rows = list(rows)
    buf = io.StringIO()
    buf.write("﻿")
    if not rows:
        return buf.getvalue()
    columns = columns or list(rows[0].keys())
    w = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore", delimiter=";")
    w.writeheader()
    for r in rows:
        w.writerow({k: _excel(v) for k, v in r.items()})
    return buf.getvalue()


def _excel(v: Any) -> Any:
    """Formato amigable para Excel en español (separador ';' y coma decimal)."""
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else f"{v:.2f}".replace(".", ",")
    return sin_formula(v)


def sin_formula(v: Any) -> Any:
    """Excel ejecuta lo que empieza por «=», «+», «-» o «@». Los nombres los escribe cada contratista en SECOP II: uno con una
    fórmula podría abrir enlaces o sacar datos del computador de quien descarga. Con un apóstrofo queda como texto."""
    return "'" + v if isinstance(v, str) and v.lstrip()[:1] in ("=", "+", "-", "@") else v


def contracts_csv(conn: sqlite3.Connection, where_sql: str, params: list[Any], order: str, limit: int, nivel: str | None, regla: str | None) -> str:
    todos = "sin_alertas" in (nivel or "") or nivel == "todos"
    rows = ranked_contracts(conn, where_sql, params, order=order, limit=limit, nivel=None if nivel == "todos" else nivel, regla=regla, todos=todos)
    alerts = alerts_for(conn, [r["id_contrato"] for r in rows])
    for r in rows:
        r["reglas"] = " | ".join(RULES.get(a["rule_id"], {}).get("nombre", a["rule_id"]) for a in alerts.get(r["id_contrato"], []))
        r["hallazgos"] = " | ".join(a["description"] for a in alerts.get(r["id_contrato"], []))
    cols = [
        "priority", "risk_score", "risk_level", "alert_count", "id_contrato", "fecha_de_firma", "nombre_entidad",
        "departamento", "municipio", "proveedor_adjudicado", "documento_proveedor", "valor_del_contrato",
        "modalidad_de_contratacion", "objeto_del_contrato", "reglas", "hallazgos", "urlproceso",
    ]
    return to_csv(rows, cols)
