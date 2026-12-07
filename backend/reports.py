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

from irregularity_engine import RULES

ORDERS = {
    "prioridad": "rs.priority DESC",
    "riesgo": "rs.total_score DESC, c.valor_del_contrato DESC",
    "valor": "c.valor_del_contrato DESC",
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
) -> list[dict[str, Any]]:
    conds = [where_sql[len("WHERE "):]] if where_sql else []
    params = list(params)
    if nivel:
        niveles = [n.strip() for n in nivel.split(",") if n.strip()]
        conds.append(f"rs.risk_level IN ({','.join('?' * len(niveles))})")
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
               rs.total_score AS risk_score, rs.risk_level, rs.alert_count, rs.priority, rs.rules
        FROM risk_scores rs JOIN contratos c ON c.id_contrato = rs.id_contrato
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
               COALESCE(SUM(c.valor_del_contrato), 0) AS valor_total,
               SUM(CASE WHEN rs.risk_level IN ('alto','critico') THEN 1 ELSE 0 END) AS contratos_riesgo_alto,
               COALESCE(SUM(CASE WHEN rs.risk_level IN ('alto','critico') THEN c.valor_del_contrato END), 0) AS valor_riesgo_alto,
               ROUND(AVG(COALESCE(rs.total_score, 0)), 1) AS riesgo_promedio,
               MAX(COALESCE(rs.total_score, 0)) AS riesgo_maximo,
               COALESCE(SUM(rs.alert_count), 0) AS alertas
        FROM contratos c LEFT JOIN risk_scores rs ON rs.id_contrato = c.id_contrato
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
    return v


def contracts_csv(conn: sqlite3.Connection, where_sql: str, params: list[Any], order: str, limit: int, nivel: str | None, regla: str | None) -> str:
    rows = ranked_contracts(conn, where_sql, params, order=order, limit=limit, nivel=nivel, regla=regla)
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
