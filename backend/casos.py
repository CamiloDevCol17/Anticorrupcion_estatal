"""
casos.py — Convierte alertas sueltas en CASOS listos para actuar.

Un caso agrupa todos los contratos con hallazgos entre una misma entidad y un
mismo proveedor. Para cada caso se calcula:
  * qué se encontró, explicado en lenguaje ciudadano;
  * qué tan sólida es la evidencia (fuerte / media / débil);
  * contexto (cuánto del gasto de la entidad se lleva el proveedor, con cuántas
    entidades más contrata);
  * la ruta recomendada: a quién pedir información primero y a qué órgano de
    control acudir después;
  * los documentos y preguntas concretas para el derecho de petición.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import OrderedDict, defaultdict
from datetime import date, timedelta
from typing import Any

import db
from irregularity_engine import R_VALOR_DUDOSO, RULES, VALOR_SEGURO
from legal import AUTORIDADES, DOCUMENTOS_BASE, LEGAL, SOLIDEZ_ORDEN, contraloria_sugerida

STRONG_RULES = [r for r, v in LEGAL.items() if v["solidez"] == "fuerte"]
# Reglas que abren un caso aunque su evidencia sea «media»: señalan una prohibición legal concreta que
# amerita un derecho de petición (fraccionamiento, posible colusión, sanciones del contratista, Ley de Garantías,
# supervisión ejercida por un contratista, oferente único reiterado).
CASE_RULES = STRONG_RULES + ["R1_FRACCIONAMIENTO", "R17_REPRESENTANTE_COMPARTIDO", "R21_SANCIONADO_DESTITUCION",
                             "R22_MULTAS_REITERADAS", "R23_CONVENIO_PERIODO_ELECTORAL", "R25_SUPERVISOR_CONTRATISTA",
                             "R28_OFERENTE_UNICO_REITERADO", "R31_CAUSAL_NO_CORRESPONDE", "R32_COMPRA_PARTIDA"]
AUTORIDAD_ORDEN = ["entidad", "contraloria", "procuraduria", "sic", "fiscalia"]
# id de caso -> (entidad, proveedor_key), para abrir un caso sin recalcular todos
_KEYS: dict[str, tuple[str | None, str]] = {}


def case_id(entidad: str | None, proveedor_key: str | None) -> str:
    return hashlib.sha1(f"{entidad}|{proveedor_key}".encode("utf-8")).hexdigest()[:10]


def _money(v: float | None) -> str:
    return f"${(v or 0):,.0f}".replace(",", ".")


# ---------------------------------------------------------------------------
# Días hábiles en Colombia (para calcular cuándo vence la respuesta)
# ---------------------------------------------------------------------------

def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _next_monday(d: date) -> date:
    return d + timedelta(days=(7 - d.weekday()) % 7)


def festivos_colombia(year: int) -> set[date]:
    """Festivos nacionales (Ley 51 de 1983, «Ley Emiliani»)."""
    fijos = {date(year, 1, 1), date(year, 5, 1), date(year, 7, 20), date(year, 8, 7), date(year, 12, 8), date(year, 12, 25)}
    trasladables = {_next_monday(date(year, m, d)) for m, d in ((1, 6), (3, 19), (6, 29), (8, 15), (10, 12), (11, 1), (11, 11))}
    e = _easter(year)
    pascua = {e - timedelta(days=3), e - timedelta(days=2), e + timedelta(days=43), e + timedelta(days=64), e + timedelta(days=71)}
    return fijos | trasladables | pascua


def sumar_dias_habiles(inicio: date, dias: int) -> date:
    fest = festivos_colombia(inicio.year) | festivos_colombia(inicio.year + 1)
    d, n = inicio, 0
    while n < dias:
        d += timedelta(days=1)
        if d.weekday() < 5 and d not in fest:
            n += 1
    return d


# ---------------------------------------------------------------------------
# Construcción de casos
# ---------------------------------------------------------------------------

_CONTRACT_COLS = """c.id_contrato, c.nombre_entidad, c.nit_entidad, c.departamento, c.municipio,
    c.proveedor_adjudicado, c.documento_proveedor, c.proveedor_key, c.valor_del_contrato, c.valor_pagado,
    c.fecha_de_firma, c.fecha_inicio, c.fecha_fin, c.modalidad_de_contratacion, c.objeto_del_contrato,
    c.urlproceso, c.proceso_de_compra, c.representante_legal_id, c.representante_legal_nombre, rs.total_score, rs.risk_level, rs.priority, rs.rules"""


def _candidate_rows(conn: sqlite3.Connection, where_sql: str, params: list[Any], extra: str | None = None, extra_params: tuple = ()) -> list[sqlite3.Row]:
    strong = " OR ".join("(',' || rs.rules || ',') LIKE ?" for _ in CASE_RULES)
    cond = f"(rs.risk_level IN ('alto','critico') OR {strong})"
    conds = [where_sql[len("WHERE "):]] if where_sql else []
    conds.append(cond)
    if extra:
        conds.append(extra)
    all_params = list(params) + [f"%,{r},%" for r in CASE_RULES] + list(extra_params)
    return conn.execute(
        f"""SELECT {_CONTRACT_COLS}
            FROM risk_scores rs JOIN contratos c ON c.id_contrato = rs.id_contrato
            WHERE {' AND '.join(conds)}
            ORDER BY rs.priority DESC
            LIMIT 50000""",
        all_params,
    ).fetchall()


def _group(rows: list[sqlite3.Row]) -> "OrderedDict[str, dict[str, Any]]":
    groups: OrderedDict[str, dict[str, Any]] = OrderedDict()
    for r in rows:
        key = _case_key(r)
        cid = case_id(r["nombre_entidad"], key)
        g = groups.get(cid)
        if g is None:
            g = groups[cid] = {
                "id": cid,
                "entidad": r["nombre_entidad"],
                "nit_entidad": r["nit_entidad"],
                "departamento": r["departamento"],
                "municipio": r["municipio"],
                "proveedor": r["proveedor_adjudicado"],
                "documento_proveedor": r["documento_proveedor"],
                "proveedor_key": key,
                "contratos": [],
            }
        g["contratos"].append(dict(r))
    for g in groups.values():
        if g["proveedor_key"].startswith("REP-"):
            nombres = list(OrderedDict.fromkeys(c["proveedor_adjudicado"] for c in g["contratos"] if c["proveedor_adjudicado"]))
            docs = list(OrderedDict.fromkeys(c["documento_proveedor"] for c in g["contratos"] if c["documento_proveedor"]))
            rep = g["contratos"][0].get("representante_legal_nombre") or "un mismo representante legal"
            g["proveedor"] = " y ".join([", ".join(nombres[:-1]), nombres[-1]] if len(nombres) > 1 else nombres)
            g["proveedor"] += f" (representante legal compartido: {rep})"
            g["documento_proveedor"] = ", ".join(docs)
            g["red"] = True
        g["num_contratos"] = len(g["contratos"])
        g["valor_total"] = sum(c["valor_del_contrato"] or 0 for c in g["contratos"] if R_VALOR_DUDOSO not in (c["rules"] or ""))
        g["riesgo_max"] = max(c["total_score"] or 0 for c in g["contratos"])
        g["prioridad"] = round(sum(c["priority"] or 0 for c in g["contratos"][:20]), 1)
        rules = {r for c in g["contratos"] for r in (c["rules"] or "").split(",") if r}
        g["reglas"] = sorted(rules, key=lambda r: (-SOLIDEZ_ORDEN[LEGAL[r]["solidez"]], r))
        g["solidez"] = _solidez(rules)
    return groups


def _case_key(r: sqlite3.Row | dict[str, Any]) -> str:
    """Los proveedores con representante legal compartido forman un solo caso (red de empresas)."""
    if r["representante_legal_id"] and "R17_REPRESENTANTE_COMPARTIDO" in (r["rules"] or ""):
        return f"REP-{r['representante_legal_id']}"
    return r["proveedor_key"] or r["proveedor_adjudicado"] or r["id_contrato"]


def _key_condition(key: str) -> tuple[str, list[str]]:
    if key.startswith("REP-"):
        return "c.representante_legal_id = ?", [key[4:]]
    # Escrita así puede usar el índice de proveedor_key; con COALESCE sobre las tres columnas recorría todos los contratos.
    return "(c.proveedor_key = ? OR (c.proveedor_key IS NULL AND COALESCE(c.proveedor_adjudicado, c.id_contrato) = ?))", [key, key]


def _solidez(rules: set[str]) -> str:
    niveles = [LEGAL[r]["solidez"] for r in rules if r in LEGAL]
    if "fuerte" in niveles or niveles.count("media") >= 3:
        return "fuerte"
    if "media" in niveles:
        return "media"
    return "debil"


def _autoridades(rules: list[str], solidez: str) -> list[str]:
    found = {a for r in rules for a in LEGAL[r]["autoridades"]}
    found.add("entidad")
    # A la Fiscalía solo se sugiere ir con evidencia fuerte; antes, petición y control fiscal/disciplinario.
    if solidez != "fuerte":
        found.discard("fiscalia")
    return [a for a in AUTORIDAD_ORDEN if a in found]


def full_cases(conn: sqlite3.Connection, where_sql: str = "", params: list[Any] | None = None,
               limit: int = 20, solidez_min: str | None = None) -> list[dict[str, Any]]:
    """Lista de casos con todo el detalle (para generar paquetes de documentos)."""
    out = []
    for c in list_cases(conn, where_sql, params, limit, solidez_min):
        full = get_case(conn, c["id"], c["entidad"], c["proveedor_key"])
        if full:
            out.append(full)
    return out


def list_cases(conn: sqlite3.Connection, where_sql: str = "", params: list[Any] | None = None,
               limit: int = 50, solidez_min: str | None = None) -> list[dict[str, Any]]:
    groups = _group(_candidate_rows(conn, where_sql, params or []))
    cases = list(groups.values())
    if solidez_min:
        cases = [c for c in cases if SOLIDEZ_ORDEN[c["solidez"]] >= SOLIDEZ_ORDEN[solidez_min]]
    cases.sort(key=lambda c: (SOLIDEZ_ORDEN[c["solidez"]], c["prioridad"]), reverse=True)
    for c in cases:
        _KEYS[c["id"]] = (c["entidad"], c["proveedor_key"])
    return [_summary(c) for c in cases[:limit]]


def guardar_publicos(conn: sqlite3.Connection) -> int:
    """Deja calculada la lista de casos de la versión pública (la llama publicar.py): agruparlos en cada visita sería muy lento."""
    conn.execute("CREATE TABLE casos_publicos (id TEXT PRIMARY KEY, entidad TEXT, proveedor_key TEXT, departamento TEXT, municipio TEXT, "
                 "solidez INTEGER, prioridad REAL, resumen TEXT) WITHOUT ROWID")
    n = 0
    for c in _group(_candidate_rows(conn, "", [])).values():
        conn.execute("INSERT INTO casos_publicos VALUES (?,?,?,?,?,?,?,?)", (c["id"], c["entidad"], c["proveedor_key"], c["departamento"], c["municipio"],
                     SOLIDEZ_ORDEN[c["solidez"]], c["prioridad"], json.dumps(_summary(c), ensure_ascii=False)))
        n += 1
    conn.execute("CREATE INDEX idx_casos_orden ON casos_publicos(solidez DESC, prioridad DESC)")
    conn.execute("CREATE INDEX idx_casos_lugar ON casos_publicos(departamento, municipio)")
    conn.commit()
    return n


def publicos(conn: sqlite3.Connection, departamento: str | None, municipio: str | None, limit: int, solidez_min: str | None = None) -> list[dict[str, Any]]:
    conds, params = ["solidez >= ?"], [SOLIDEZ_ORDEN[solidez_min] if solidez_min else 0]
    for campo, valor in (("departamento", departamento), ("municipio", municipio)):
        if valor:
            conds.append(f"{campo} = ?")
            params.append(valor)
    return [json.loads(r[0]) for r in conn.execute(
        f"SELECT resumen FROM casos_publicos WHERE {' AND '.join(conds)} ORDER BY solidez DESC, prioridad DESC LIMIT ?", (*params, limit))]


def _summary(c: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": c["id"], "entidad": c["entidad"], "proveedor_key": c["proveedor_key"], "departamento": c["departamento"], "municipio": c["municipio"],
        "proveedor": c["proveedor"], "documento_proveedor": c["documento_proveedor"],
        "num_contratos": c["num_contratos"], "valor_total": c["valor_total"], "riesgo_max": c["riesgo_max"],
        "prioridad": c["prioridad"], "solidez": c["solidez"],
        "reglas": [{"id": r, "nombre": RULES[r]["nombre"], "solidez": LEGAL[r]["solidez"]} for r in c["reglas"]],
        "resumen": _titular(c),
        "autoridades": _autoridades(c["reglas"], c["solidez"]),
        "contratos_ids": [x["id_contrato"] for x in c["contratos"][:50]],
    }


def summaries_for(conn: sqlite3.Connection, pares: list[tuple[str | None, str, str | None]]) -> list[dict[str, Any]]:
    """Resumen de casos concretos (los que el usuario está siguiendo), sin importar los filtros.

    Cada par lleva también el contrato desde el que se empezó: si no hay un caso agrupado, se muestra ese contrato."""
    out = []
    for entidad, key, id_contrato in pares:
        if not key:
            continue
        cond, clave = _key_condition(key)
        groups = _group(_candidate_rows(conn, "", [], f"c.nombre_entidad IS ? AND {cond}", (entidad, *clave)))
        if groups:
            out.extend(_summary(c) for c in groups.values())
        elif id_contrato:
            caso = caso_de_contrato(conn, id_contrato)
            if caso:
                out.append(_summary(caso))
    return out


def _titular(c: dict[str, Any]) -> str:
    relevantes = [r for r in c["reglas"] if LEGAL[r]["solidez"] != "debil"] or c["reglas"]
    principales = [LEGAL[r]["explicacion"].split(".")[0] for r in relevantes[:2]]
    base = (f"{c['entidad']} tiene {c['num_contratos']} contrato(s) con hallazgos con {c['proveedor']} "
            f"por {_money(c['valor_total'])}.")
    return base + (" " + ". ".join(principales) + "." if principales else "")


def get_case(conn: sqlite3.Connection, cid: str, entidad: str | None = None,
             proveedor_key: str | None = None) -> dict[str, Any] | None:
    """Detalle completo del caso, con alertas, contexto y ruta de denuncia."""
    if not proveedor_key and cid in _KEYS:
        entidad, proveedor_key = _KEYS[cid]
    if not proveedor_key and db.SOLO_LECTURA:
        r = conn.execute("SELECT entidad, proveedor_key FROM casos_publicos WHERE id = ?", (cid,)).fetchone()
        if not r:
            return None
        entidad, proveedor_key = r
    if proveedor_key and case_id(entidad, proveedor_key) == cid:
        cond, clave = _key_condition(proveedor_key)
        groups = _group(_candidate_rows(conn, "", [], f"c.nombre_entidad IS ? AND {cond}", (entidad, *clave)))
    else:
        groups = _group(_candidate_rows(conn, "", []))
    case = groups.get(cid)
    if not case:
        return None
    _completar(conn, case)
    _KEYS[cid] = (case["entidad"], case["proveedor_key"])
    return case


def caso_de_contrato(conn: sqlite3.Connection, id_contrato: str) -> dict[str, Any] | None:
    """Un caso con un solo contrato, tenga o no hallazgos (para pedir explicaciones o denunciar cualquiera).

    Conserva el id del caso «entidad + contratista»: así el seguimiento es el mismo en la lista de casos y en el contrato."""
    fila = conn.execute(f"SELECT {_CONTRACT_COLS} FROM contratos c LEFT JOIN risk_scores rs ON rs.id_contrato = c.id_contrato "
                        "WHERE c.id_contrato = ?", (id_contrato,)).fetchone()
    if not fila:
        return None
    case = next(iter(_group([fila]).values()))
    _completar(conn, case)
    case["un_contrato"] = True
    return case


def _completar(conn: sqlite3.Connection, case: dict[str, Any]) -> None:
    """Agrega al caso hallazgos, contexto, documentos y preguntas para pedir, autoridades y ruta."""
    ids = [c["id_contrato"] for c in case["contratos"]]
    alerts_by_rule: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for i in range(0, len(ids), 900):
        chunk = ids[i:i + 900]
        for a in conn.execute(
            f"SELECT id_contrato, rule_id, severity, score, description FROM alertas WHERE id_contrato IN ({','.join('?' * len(chunk))}) ORDER BY score DESC",
            chunk,
        ):
            alerts_by_rule[a["rule_id"]].append(dict(a))

    hallazgos = []
    for r in case["reglas"]:
        items = alerts_by_rule.get(r, [])
        descs = list(OrderedDict.fromkeys(a["description"] for a in items))
        hallazgos.append({
            "regla": r,
            "nombre": RULES[r]["nombre"],
            "solidez": LEGAL[r]["solidez"],
            "explicacion": LEGAL[r]["explicacion"],
            "evidencia": descs[:6],
            "contratos_afectados": len({a["id_contrato"] for a in items}),
            "normas": LEGAL[r]["normas"],
        })

    # Contexto: peso del proveedor en la entidad y alcance del proveedor
    # En la versión pública la base no trae todos los contratos de la entidad, pero sí sus totales.
    ent = conn.execute("SELECT contratos n, valor v FROM totales WHERE tipo = 'entidad' AND clave = ?", (case["entidad"],)).fetchone() if db.SOLO_LECTURA else None
    ent = ent or conn.execute(
        f"SELECT COUNT(*) n, COALESCE(SUM({VALOR_SEGURO}),0) v FROM contratos c WHERE c.nombre_entidad IS ?", (case["entidad"],)
    ).fetchone()
    cond, clave = _key_condition(case["proveedor_key"])
    prov = conn.execute(
        f"""SELECT COUNT(*) n, COALESCE(SUM({VALOR_SEGURO}),0) v, COUNT(DISTINCT nombre_entidad) e
            FROM contratos c WHERE {cond}""",
        clave,
    ).fetchone()
    pair_all = conn.execute(
        f"""SELECT COUNT(*) n, COALESCE(SUM({VALOR_SEGURO}),0) v FROM contratos c
            WHERE c.nombre_entidad IS ? AND {cond}""",
        (case["entidad"], *clave),
    ).fetchone()
    contexto = {
        "contratos_entidad": ent["n"], "valor_entidad": ent["v"],
        "contratos_proveedor_total": prov["n"], "valor_proveedor_total": prov["v"], "entidades_proveedor": prov["e"],
        "contratos_par": pair_all["n"], "valor_par": pair_all["v"],
        "participacion": (pair_all["v"] / ent["v"]) if ent["v"] else 0,
    }

    documentos = list(OrderedDict.fromkeys(DOCUMENTOS_BASE + [d for r in case["reglas"] for d in LEGAL[r]["documentos"]]))
    preguntas = list(OrderedDict.fromkeys(q for r in case["reglas"] for q in LEGAL[r]["preguntas"]))
    autoridades = _autoridades(case["reglas"], case["solidez"])

    # Revisión documental de los contratos del caso (si el usuario la hizo)
    revision_documental = []
    try:
        import revision
        for idc, rev in revision.ultimas(conn, ids).items():
            hs = revision.hallazgos_finales(rev)
            ia = rev.get("ia") or {}
            revision_documental.append({
                "id_contrato": idc, "revision_id": rev["id"], "fecha": rev["creado"], "nivel": rev["nivel"],
                "con_ia": rev.get("ia_estado") == "listo", "hallazgos": hs,
                "faltantes": list(dict.fromkeys(rev.get("faltantes", []) + ia.get("documentos_faltantes", []))),
                "preguntas": list(dict.fromkeys([h["pregunta"] for h in hs if h.get("pregunta")] + ia.get("preguntas_peticion", []))),
            })
    except sqlite3.Error:
        revision_documental = []
    for rd in revision_documental:
        documentos += [f for f in rd["faltantes"] if f not in documentos]
        preguntas += [q for q in rd["preguntas"] if q not in preguntas]

    hoy = date.today()
    vence = sumar_dias_habiles(hoy, 10)
    ruta = [
        {"paso": 1, "autoridad": "entidad", "accion": "Radicar el derecho de petición a la entidad pidiendo los documentos del contrato.",
         "cuando": "Ahora", "documento": "peticion_entidad",
         "detalle": AUTORIDADES["entidad"]["canal"]},
        {"paso": 2, "autoridad": "entidad", "accion": f"Esperar la respuesta: vence el {vence.isoformat()} si radicas hoy (10 días hábiles). "
         "Si no responden a tiempo, puedes presentar una acción de tutela por violación del derecho de petición.",
         "cuando": vence.isoformat(), "documento": None, "detalle": AUTORIDADES["entidad"]["plazo"]},
    ]
    paso = 3
    for a in autoridades:
        if a == "entidad":
            continue
        cuando = ("En paralelo con la petición (la evidencia en SECOP es directa)"
                  if case["solidez"] == "fuerte" and a in ("contraloria", "procuraduria")
                  else "Si la respuesta no aclara los hechos o no responden")
        canal = contraloria_sugerida(case["entidad"], case["departamento"]) if a == "contraloria" else AUTORIDADES[a]["canal"]
        ruta.append({"paso": paso, "autoridad": a, "accion": f"Radicar la solicitud ante: {AUTORIDADES[a]['nombre']}.",
                     "cuando": cuando, "documento": f"solicitud_{a}", "detalle": canal,
                     "para_que": AUTORIDADES[a]["para_que"]})
        paso += 1

    case.update({
        "hallazgos": hallazgos,
        "contexto": contexto,
        "documentos_a_pedir": documentos,
        "preguntas": preguntas,
        "autoridades": autoridades,
        "ruta": ruta,
        "resumen": _narrativa(case, hallazgos, contexto),
        "resumen_corto": _narrativa(case, [], contexto),
        "vence_respuesta": vence.isoformat(),
        "contraloria_sugerida": contraloria_sugerida(case["entidad"], case["departamento"]),
        "revision_documental": revision_documental,
    })


def _narrativa(case: dict[str, Any], hallazgos: list[dict[str, Any]], ctx: dict[str, Any]) -> str:
    fechas = sorted(c["fecha_de_firma"][:10] for c in case["contratos"] if c["fecha_de_firma"])
    periodo = f" entre el {fechas[0]} y el {fechas[-1]}" if len(fechas) > 1 else (f" el {fechas[0]}" if fechas else "")
    partes = [
        f"Según SECOP II, {case['entidad']} celebró {case['num_contratos']} contrato(s){' con hallazgos' if case['reglas'] else ''} con "
        f"{case['proveedor']}{' (documento ' + case['documento_proveedor'] + ')' if case['documento_proveedor'] else ''}"
        f"{periodo}, por un valor total de {_money(case['valor_total'])}."
    ]
    if ctx["participacion"] >= 0.05:
        partes.append(f"En total este proveedor tiene {ctx['contratos_par']} contrato(s) con la entidad, equivalentes al "
                      f"{ctx['participacion']:.0%} del valor de los contratos de la entidad que se revisaron.")
    if ctx["entidades_proveedor"] > 1:
        partes.append(f"El proveedor contrata además con {ctx['entidades_proveedor'] - 1} entidad(es) más, "
                      f"por {_money(ctx['valor_proveedor_total'])} en total.")
    relevantes = [h for h in hallazgos if h["solidez"] != "debil"] or hallazgos
    for h in relevantes:
        partes.append(f"{h['nombre']}: {h['explicacion']}")
    return " ".join(partes)
