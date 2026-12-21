"""
fichas.py — Ficha completa de una entidad, un contratista, un municipio o un departamento.

Reúne en una sola consulta lo que está repartido por la base: cuánto contrata y cómo, con quién, qué hallazgos tiene,
quiénes están conectados (mismo representante legal) y qué procesos tiene abiertos. También la entrega como informe
ciudadano en PDF, con las fuentes y la aclaración de que son indicios por verificar.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

import db
import vigilados
from irregularity_engine import R_VALOR_DUDOSO, RULES, _money
from legal import LEGAL

TIPOS = ("entidad", "proveedor", "municipio", "departamento")
# Contratos cuyo valor es casi seguro un error de digitación en SECOP: no se suman (los deja _preparar en una tabla temporal).
_VALOR = "CASE WHEN c.id_contrato NOT IN (SELECT id FROM temp._errores) THEN c.valor_del_contrato END"
_DIRECTA = "lower(c.modalidad_de_contratacion) LIKE 'contrataci%directa%'"


def _pct(parte: float | None, total: float | None) -> float:
    return round(100 * (parte or 0) / total, 1) if total else 0.0


def _miles(n: float | None) -> str:
    return f"{n or 0:,.0f}".replace(",", ".")


def _preparar(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS _errores (id TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM temp._errores")
    conn.execute("INSERT OR IGNORE INTO temp._errores SELECT id_contrato FROM alertas WHERE rule_id = ?", (R_VALOR_DUDOSO,))


def _tablas(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _contrapartes(conn: sqlite3.Connection, por: str, cond: str, params: list[Any], limite: int = 10) -> list[dict[str, Any]]:
    clave, nombre = ("c.proveedor_key", "MAX(c.proveedor_adjudicado)") if por == "proveedor" else ("c.nombre_entidad", "c.nombre_entidad")
    return [dict(r) for r in conn.execute(
        f"""SELECT {clave} clave, {nombre} nombre, COUNT(*) contratos,
                   COALESCE(SUM({_VALOR}), 0) valor,
                   SUM(rs.risk_level IN ('alto','critico')) altos,
                   ROUND(100.0 * SUM({_DIRECTA}) / COUNT(*), 0) directa
            FROM contratos c LEFT JOIN risk_scores rs ON rs.id_contrato = c.id_contrato
            WHERE {cond} AND {clave} IS NOT NULL GROUP BY {clave} ORDER BY valor DESC LIMIT ?""", (*params, limite))]


def _competencia(conn: sqlite3.Connection, cond: str, params: list[Any]) -> dict[str, Any] | None:
    r = conn.execute(
        f"""SELECT COUNT(DISTINCT c.proceso_de_compra) n,
                   COUNT(DISTINCT CASE WHEN p.numero_oferentes = 1 THEN c.proceso_de_compra END) u
            FROM contratos c JOIN procesos p ON p.proceso_de_compra = c.proceso_de_compra
            WHERE {cond} AND p.numero_oferentes >= 1 AND lower(c.modalidad_de_contratacion) NOT LIKE 'contrataci%'""", params).fetchone()
    return {"procesos": r["n"], "un_oferente": r["u"], "porcentaje": _pct(r["u"], r["n"])} if r["n"] else None


def _empresas_conectadas(conn: sqlite3.Connection, clave: str) -> list[dict[str, Any]]:
    """Otros contratistas (empresas) que registran el mismo representante legal."""
    reps = [r[0] for r in conn.execute(
        "SELECT DISTINCT representante_legal_id FROM contratos WHERE proveedor_key = ? AND representante_legal_id IS NOT NULL", (clave,))][:20]
    if not reps:
        return []
    return [dict(r) for r in conn.execute(
        f"""SELECT c.proveedor_key clave, MAX(c.proveedor_adjudicado) nombre, MAX(c.representante_legal_nombre) representante,
                   COUNT(*) contratos, COALESCE(SUM(c.valor_del_contrato), 0) valor, COUNT(DISTINCT c.nombre_entidad) entidades
            FROM contratos c WHERE c.representante_legal_id IN ({','.join('?' * len(reps))}) AND c.proveedor_key != ?
            GROUP BY c.proveedor_key ORDER BY valor DESC LIMIT 8""", (*reps, clave))]


def _red(conn: sqlite3.Connection, tipo: str, clave: str, nombre: str, contrapartes: list[dict[str, Any]],
         conectadas: list[dict[str, Any]]) -> dict[str, Any]:
    """Nodos y enlaces para dibujar con quién contrata y quiénes comparten representante legal."""
    nodos = [{"id": f"{tipo[0]}:{clave}", "tipo": tipo, "clave": clave, "nombre": nombre, "centro": True}]
    enlaces: list[dict[str, Any]] = []
    otro = "entidad" if tipo == "proveedor" else "proveedor"
    for c in contrapartes[:9]:
        nid = f"{otro[0]}:{c['clave']}"
        nodos.append({"id": nid, "tipo": otro, "clave": c["clave"], "nombre": c["nombre"], "altos": c["altos"] or 0, "valor": c["valor"],
                      "contratos": c["contratos"]})
        enlaces.append({"a": nodos[0]["id"], "b": nid, "tipo": "contratos", "n": c["contratos"], "valor": c["valor"]})
    if tipo == "proveedor":
        for e in conectadas[:6]:
            nid = f"p:{e['clave']}"
            nodos.append({"id": nid, "tipo": "conectada", "clave": e["clave"], "nombre": e["nombre"], "valor": e["valor"], "contratos": e["contratos"]})
            enlaces.append({"a": nodos[0]["id"], "b": nid, "tipo": "representante", "nombre": e["representante"]})
            for r in conn.execute("SELECT nombre_entidad e, COUNT(*) n FROM contratos WHERE proveedor_key = ? GROUP BY 1", (e["clave"],)):
                if any(n["id"] == f"e:{r['e']}" for n in nodos):  # las dos empresas contratan con la misma entidad
                    enlaces.append({"a": nid, "b": f"e:{r['e']}", "tipo": "contratos", "n": r["n"]})
    else:
        claves = [c["clave"] for c in contrapartes[:9]]
        reps: dict[str, set[str]] = {}
        if claves:
            for r in conn.execute(
                f"""SELECT DISTINCT representante_legal_id r, proveedor_key k FROM contratos
                    WHERE representante_legal_id IS NOT NULL AND proveedor_key IN ({','.join('?' * len(claves))})""", claves):
                reps.setdefault(r["r"], set()).add(r["k"])
        for ks in reps.values():
            orden = sorted(ks)
            enlaces += [{"a": f"p:{orden[0]}", "b": f"p:{k}", "tipo": "representante"} for k in orden[1:]]
    return {"nodos": nodos, "enlaces": enlaces}


def _llama_la_atencion(f: dict[str, Any], general: dict[str, float]) -> list[str]:
    """Frases cortas con lo más notable. Solo hechos contados en la base."""
    out: list[str] = []
    t = f["totales"]
    if t["altos"]:
        out.append(f"{_miles(t['altos'])} de {_miles(t['contratos'])} contratos tienen riesgo alto o crítico, por {_money(t['valor_altos'])}.")
    if f["tipo"] != "proveedor" and f["proveedores"] and t["contratos"] >= 20 and t["valor"]:
        tres = sum(p["valor"] for p in f["proveedores"][:3])
        if tres / t["valor"] >= 0.4:
            out.append(f"Tres contratistas concentran el {100 * tres / t['valor']:.0f} % del valor contratado.")
    if f["tipo"] == "proveedor" and f["entidades"] and t["contratos"] >= 5 and t["valor"]:
        una = f["entidades"][0]
        if una["valor"] / t["valor"] >= 0.8:
            out.append(f"El {100 * una['valor'] / t['valor']:.0f} % de lo que ha contratado viene de una sola entidad: {una['nombre']}.")
    if t["contratos"] >= 20 and general["directa"] and t["directa_valor"] >= 60 and t["directa_valor"] >= general["directa"] + 15:
        out.append(f"El {t['directa_valor']:.0f} % del valor se contrató de forma directa, sin convocatoria (en todos los contratos que revisó Vigía es el {general['directa']:.0f} %).")
    c = f["competencia"]
    if c and c["procesos"] >= 8 and c["porcentaje"] >= 60:
        out.append(f"En {c['un_oferente']} de {c['procesos']} procesos con convocatoria hubo un solo oferente ({c['porcentaje']:.0f} %).")
    if f["conectadas"]:
        out.append(f"{len(f['conectadas'])} empresa(s) más registran el mismo representante legal: {', '.join(e['nombre'] for e in f['conectadas'][:3])}.")
    ant = f.get("antecedentes") or {}
    if ant.get("siri"):
        out.append(f"Registra {len(ant['siri'])} sanción(es) en el SIRI de la Procuraduría (confirma identidad y vigencia).")
    if ant.get("multas"):
        out.append(f"Registra {len(ant['multas'])} multa(s) o sanción(es) contractuales publicadas en SECOP.")
    if f["adiciones"]:
        out.append(f"{f['adiciones']} contrato(s) crecieron cerca del 50 % o más sobre el valor adjudicado.")
    return out


def directa_general(conn: sqlite3.Connection) -> float:
    """Qué porcentaje del valor se contrató sin convocatoria en toda la base."""
    if db.SOLO_LECTURA:
        return float(conn.execute("SELECT valor FROM datos_publicos WHERE clave = 'directa_general'").fetchone()[0])
    _preparar(conn)
    g = conn.execute(f"SELECT SUM(c.valor_del_contrato) v, SUM(CASE WHEN {_DIRECTA} THEN c.valor_del_contrato END) d FROM contratos c "
                     "WHERE c.id_contrato NOT IN (SELECT id FROM temp._errores)").fetchone()
    return _pct(g["d"], g["v"])


def ficha(conn: sqlite3.Connection, tipo: str, clave: str, general: float | None = None) -> dict[str, Any] | None:
    """`general`: el promedio de toda la base, si ya se calculó."""
    if tipo not in TIPOS:
        raise ValueError(f"Tipo no válido. Opciones: {', '.join(TIPOS)}")
    cond, params = vigilados._condicion({"tipo": tipo, "clave": clave})
    tablas = _tablas(conn)
    _preparar(conn)
    t = dict(conn.execute(
        f"""SELECT COUNT(*) contratos, COUNT(DISTINCT c.nombre_entidad) entidades, COUNT(DISTINCT c.proveedor_key) proveedores,
                   COALESCE(SUM({_VALOR}), 0) valor,
                   COALESCE(SUM(CASE WHEN {_DIRECTA} THEN {_VALOR} END), 0) directa,
                   COALESCE(SUM(rs.risk_level IN ('alto','critico')), 0) altos,
                   COALESCE(SUM(CASE WHEN rs.risk_level IN ('alto','critico') THEN {_VALOR} END), 0) valor_altos,
                   SUM(c.id_contrato IN (SELECT id FROM temp._errores)) errores, MIN(substr(c.fecha_de_firma,1,10)) desde, MAX(substr(c.fecha_de_firma,1,10)) hasta,
                   MAX(c.proveedor_adjudicado) prov, MAX(c.documento_proveedor) doc, MAX(c.nit_entidad) nit,
                   MAX(c.municipio) municipio, MAX(c.departamento) departamento, MAX(c.orden_entidad) orden
            FROM contratos c LEFT JOIN risk_scores rs ON rs.id_contrato = c.id_contrato
            WHERE {cond}""", params).fetchone())
    if not t["contratos"]:
        return None
    t["directa_valor"] = _pct(t.pop("directa"), t["valor"])
    nombre = t["prov"] if tipo == "proveedor" else clave.replace("|", ", ")
    info = {"documento": t.pop("doc") if tipo == "proveedor" else None, "nit": t.pop("nit", None) if tipo == "entidad" else None,
            "municipio": t.pop("municipio") if tipo == "entidad" else None, "departamento": t.pop("departamento") if tipo == "entidad" else None,
            "orden": t.pop("orden") if tipo == "entidad" else None}
    for k in ("prov", "doc", "nit", "municipio", "departamento", "orden"):
        t.pop(k, None)

    f: dict[str, Any] = {"tipo": tipo, "clave": clave, "nombre": nombre, "info": info, "totales": t}
    f["por_anio"] = [dict(r) for r in conn.execute(
        f"""SELECT substr(c.fecha_de_firma,1,4) anio, COUNT(*) contratos,
                   COALESCE(SUM({_VALOR}), 0) valor
            FROM contratos c
            WHERE {cond} AND c.fecha_de_firma IS NOT NULL GROUP BY 1 ORDER BY 1""", params)][-10:]
    f["modalidades"] = [dict(r) for r in conn.execute(
        f"""SELECT COALESCE(c.modalidad_de_contratacion, 'Sin dato') modalidad, COUNT(*) contratos,
                   COALESCE(SUM({_VALOR}), 0) valor
            FROM contratos c
            WHERE {cond} GROUP BY 1 ORDER BY valor DESC LIMIT 7""", params)]
    f["proveedores"] = _contrapartes(conn, "proveedor", cond, params) if tipo != "proveedor" else []
    f["entidades"] = _contrapartes(conn, "entidad", cond, params) if tipo != "entidad" else []
    f["reglas"] = [{"id": r["rule_id"], "nombre": RULES.get(r["rule_id"], {}).get("nombre", r["rule_id"]), "n": r["n"],
                    "solidez": LEGAL.get(r["rule_id"], {}).get("solidez", "debil")} for r in conn.execute(
        f"""SELECT a.rule_id, COUNT(DISTINCT a.id_contrato) n FROM contratos c JOIN alertas a ON a.id_contrato = c.id_contrato
            WHERE {cond} GROUP BY a.rule_id ORDER BY n DESC""", params)]
    f["adiciones"] = sum(r["n"] for r in f["reglas"] if r["id"].startswith("R24_"))
    f["revisar"] = [dict(r) for r in conn.execute(
        f"""SELECT c.id_contrato, c.nombre_entidad entidad, c.proveedor_adjudicado proveedor, c.valor_del_contrato valor,
                   substr(c.fecha_de_firma,1,10) fecha, c.objeto_del_contrato objeto, c.urlproceso url, rs.risk_level, rs.total_score,
                   (SELECT description FROM alertas a WHERE a.id_contrato = c.id_contrato ORDER BY score DESC LIMIT 1) hallazgo
            FROM contratos c JOIN risk_scores rs ON rs.id_contrato = c.id_contrato WHERE {cond} AND rs.alert_count > 0
            ORDER BY rs.risk_level IN ('alto','critico') DESC, rs.priority DESC LIMIT 12""", params)]
    f["competencia"] = _competencia(conn, cond, params) if "procesos" in tablas else None
    f["conectadas"] = _empresas_conectadas(conn, clave) if tipo == "proveedor" else []
    if tipo == "proveedor":
        import registros
        f["antecedentes"] = registros.antecedentes(conn, info["documento"])
    if "procesos_abiertos" in tablas:
        ab = vigilados._condicion_abiertos(conn, {"tipo": tipo, "clave": clave})
        f["abiertos"] = conn.execute(f"SELECT COUNT(*) FROM procesos_abiertos a WHERE {ab[0]}", ab[1]).fetchone()[0] if ab else 0
    else:
        f["abiertos"] = 0
    f["red"] = _red(conn, tipo, clave, nombre, f["entidades"] if tipo == "proveedor" else f["proveedores"], f["conectadas"]) \
        if tipo in ("entidad", "proveedor") else None
    f["llama_la_atencion"] = _llama_la_atencion(f, {"directa": directa_general(conn) if general is None else general})
    vig = conn.execute("SELECT id FROM vigilados WHERE tipo = ? AND clave = ?", (tipo, clave)).fetchone() if "vigilados" in tablas else None
    f["vigilado_id"] = vig[0] if vig else None
    f["aviso"] = ("Datos de SECOP II que tiene Vigía: puede que falten contratos. Son indicios para revisar, "
                  "no acusaciones; pueden deberse a errores de registro.")
    return f


def buscar(conn: sqlite3.Connection, texto: str, limite: int = 8) -> list[dict[str, Any]]:
    """Entidades, contratistas y municipios cuyo nombre (o documento) contiene el texto."""
    texto = " ".join(texto.split())
    if len(texto) < 3:
        return []
    if db.SOLO_LECTURA:
        return _buscar_publico(conn, texto, limite)
    out: list[dict[str, Any]] = []
    cond, params = db.filtro_texto(["nombre_entidad"], texto)
    out += [{"tipo": "entidad", "clave": r["n"], "nombre": r["n"], "lugar": r["m"], "contratos": r["c"]} for r in conn.execute(
        f"SELECT nombre_entidad n, MAX(municipio) m, COUNT(*) c FROM contratos WHERE {cond} OR nit_entidad = ? GROUP BY 1 ORDER BY c DESC LIMIT ?", (*params, texto, limite))]
    cond, params = db.filtro_texto(["municipio"], texto)
    out += [{"tipo": "municipio", "clave": f"{r['m']}|{r['d']}" if r["d"] else r["m"], "nombre": ", ".join(x for x in (r["m"], r["d"]) if x),
             "contratos": r["c"]} for r in conn.execute(
        f"SELECT municipio m, departamento d, COUNT(*) c FROM contratos WHERE {cond} GROUP BY 1, 2 ORDER BY c DESC LIMIT ?", (*params, 4))]
    cond, params = db.filtro_texto(["proveedor_adjudicado"], texto)
    out += [{"tipo": "proveedor", "clave": r["k"], "nombre": r["n"], "contratos": r["c"]} for r in conn.execute(
        f"""SELECT proveedor_key k, MAX(proveedor_adjudicado) n, COUNT(*) c FROM contratos
            WHERE ({cond} OR documento_proveedor = ?) AND proveedor_key IS NOT NULL GROUP BY 1 ORDER BY c DESC LIMIT ?""", (*params, texto, limite))]
    return out


def _buscar_publico(conn: sqlite3.Connection, texto: str, limite: int) -> list[dict[str, Any]]:
    """Lo mismo con el índice de nombres de la versión pública, que responde de inmediato con todo el país."""
    if texto.replace(".", "").replace("-", "").isdigit():
        n = texto.replace(".", "").replace("-", "")[:10]
        nits = [x for x in (n, n[:9]) if len(x) >= 6]
        marcas = ",".join("?" * len(nits)) or "NULL"
        claves = [r[0] for r in conn.execute(f"SELECT DISTINCT nombre_entidad FROM contratos WHERE nit_entidad IN ({marcas})", nits)]
        claves += [r[0] for r in conn.execute(f"SELECT DISTINCT proveedor_key FROM contratos WHERE documento_proveedor IN ({marcas})", nits)]
        filas = [r for k in claves[:limite] for r in conn.execute("SELECT b.* FROM nombres b WHERE b.clave = ?", (k,))]
    else:
        fts = db.filtro_fts(texto)
        filas = [r for tipo, n in (("entidad", limite), ("municipio", 4), ("departamento", 2), ("proveedor", limite)) for r in conn.execute(
            "SELECT b.* FROM busca_nombres f JOIN nombres b ON b.id = f.rowid WHERE busca_nombres MATCH ? AND b.tipo = ? ORDER BY b.contratos DESC LIMIT ?",
            (fts, tipo, n))] if fts else []
    return [{"tipo": r["tipo"], "clave": r["clave"], "nombre": r["nombre"], "lugar": r["lugar"], "contratos": r["contratos"]} for r in filas]


# ---------------------------------------------------------------------------
# Informe ciudadano (PDF)
# ---------------------------------------------------------------------------

_TITULO = {"entidad": "Informe ciudadano de una entidad", "proveedor": "Informe ciudadano de un contratista",
           "municipio": "Informe ciudadano de contratación en el municipio", "departamento": "Informe ciudadano de contratación en el departamento"}


def _tabla(d: Any, encabezado: list[str], filas: list[list[str]], anchos: list[int]) -> None:
    from denuncia import _t
    from fpdf.fonts import FontFace
    d.pdf.set_font("Helvetica", "", 8.5)
    alineacion = ["LEFT"] + ["RIGHT"] * (len(encabezado) - 1)
    with d.pdf.table(col_widths=anchos, text_align=alineacion, line_height=4.6, borders_layout="HORIZONTAL_LINES",
                     headings_style=FontFace(emphasis="BOLD")) as tabla:
        for fila in [encabezado, *filas]:
            tabla.row([_t(x) for x in fila])
    d.pdf.ln(3)


def pdf(f: dict[str, Any]) -> bytes:
    from denuncia import _PDF
    from docgen import fecha_larga
    d = _PDF(f"{_TITULO[f['tipo']]}: {f['nombre']}")
    n = _miles
    d.p(_TITULO[f["tipo"]], 10, despues=0.5, align="L")
    d.p(f["nombre"], 16, "B", alto=7, despues=1, align="L")
    t = f["totales"]
    ident = " · ".join(x for x in (f"NIT {f['info']['nit']}" if f["info"]["nit"] else "", f"Documento {f['info']['documento']}" if f["info"]["documento"] else "",
                                   ", ".join(x for x in (f["info"]["municipio"], f["info"]["departamento"]) if x)) if x)
    d.p(f"{ident + '. ' if ident else ''}Contratos firmados entre {t['desde'] or '—'} y {t['hasta'] or '—'}. Informe del {fecha_larga(date.today())}.", 9.5, align="L")
    d.titulo("En cifras")
    d.p(f"{n(t['contratos'])} contratos por {_money(t['valor'])}. " +
        (f"{n(t['proveedores'])} contratistas distintos. " if f["tipo"] != "proveedor" else f"{n(t['entidades'])} entidades distintas. ") +
        f"El {t['directa_valor']:.0f} % del valor se contrató de forma directa. {n(t['altos'])} contratos tienen riesgo alto o crítico según las reglas de Vigía."
        + (f" No se suman {n(t['errores'])} contrato(s) cuyo valor parece un error de digitación en SECOP II." if t["errores"] else ""))
    if f["llama_la_atencion"]:
        d.titulo("Lo que llama la atención")
        for x in f["llama_la_atencion"]:
            d.p(f"- {x}", sangria=3, despues=1)
    if f["proveedores"]:
        d.titulo("Contratistas con más valor")
        _tabla(d, ["Contratista", "Contratos", "Valor", "Directa", "En riesgo"],
               [[p["nombre"] or "Sin nombre", n(p["contratos"]), _money(p["valor"]), f"{p['directa'] or 0:.0f} %", n(p["altos"] or 0)] for p in f["proveedores"]],
               [46, 13, 21, 10, 10])
    if f["entidades"]:
        d.titulo("Entidades con más valor")
        _tabla(d, ["Entidad", "Contratos", "Valor", "Directa", "En riesgo"],
               [[p["nombre"], n(p["contratos"]), _money(p["valor"]), f"{p['directa'] or 0:.0f} %", n(p["altos"] or 0)] for p in f["entidades"]],
               [46, 13, 21, 10, 10])
    if f["reglas"]:
        d.titulo("Hallazgos automáticos")
        _tabla(d, ["Hallazgo", "Contratos", "Evidencia"], [[r["nombre"], n(r["n"]), {"debil": "débil"}.get(r["solidez"], r["solidez"])] for r in f["reglas"][:14]],
               [70, 15, 15])
    if f["revisar"]:
        d.titulo("Contratos para revisar primero")
        for c in f["revisar"]:
            quien = c["proveedor"] if f["tipo"] != "proveedor" else c["entidad"]
            d.p(f"{c['id_contrato']} · {quien} · {_money(c['valor'])} · {c['fecha'] or 's. f.'}", 9.5, "B", alto=4.8, despues=0.5, align="L")
            d.p(" ".join(((c["objeto"] or "")[:260]).split()), 9, alto=4.5, despues=0.5)
            d.p(f"Hallazgo: {c['hallazgo']}", 9, "I", alto=4.5, despues=3)
    d.titulo("Fuentes y alcance")
    d.p("Datos abiertos de SECOP II (Colombia Compra Eficiente, datos.gov.co) procesados con Vigía. Incluye los contratos firmados en las "
        "fechas que se indican arriba. Los hallazgos son patrones estadísticos o posibles inconsistencias que deben verificarse en el expediente: "
        "no son acusaciones contra ninguna persona ni entidad, y pueden deberse a errores de registro.", 9, alto=4.5)
    return d.salida()
