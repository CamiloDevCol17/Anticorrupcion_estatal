"""
comparador.py — ¿Cuánto pagaron otros por algo parecido?

Busca en la base local contratos con el mismo tipo y un objeto parecido (las primeras palabras con contenido,
que son las que dicen qué se contrata) y compara el valor total y el valor por mes. Es una orientación para preguntar, no una
prueba de sobrecosto: cantidades, calidades y lugares cambian de un contrato a otro.
"""

from __future__ import annotations

import sqlite3
from typing import Any

import db
from irregularity_engine import _PALABRAS_GENERICAS, _d, _median, _money

# Además de las genéricas del motor, palabras que no ayudan a encontrar contratos parecidos.
_RELLENO = _PALABRAS_GENERICAS | set("""
adquisicion compra compraventa suministro suministrar aunar esfuerzos tecnicos administrativos financieros
financiera recursos marco cada uno una este esta estos estas dentro entre asi mismo tambien vigencia ano anos
mediante atraves traves conformidad acuerdo especificaciones condiciones diferente diversas varios varias
realizacion colombia colombiano nacional regional publica publico ejecutadas numero proyecto denominado
adecuada adecuado forma oportuna garantizar contribuir lograr apoyos sobre sin hasta desde
""".split())
CANDIDATOS = 4000
MINIMO_SIMILAR = 0.5
PALABRAS_CLAVE = 7  # el objeto dice primero qué se contrata; lo demás son detalles de cada caso


def _palabras(texto: str | None) -> list[str]:
    vistas = dict.fromkeys(w for w in db.normalize_text(texto).split() if len(w) > 3 and not w.isdigit() and w not in _RELLENO)
    return list(vistas)


def _meses(r: sqlite3.Row | dict[str, Any]) -> float | None:
    a, b = _d(r["fecha_inicio"]), _d(r["fecha_fin"])
    if not a or not b or b < a:
        return None
    dias = (b - a).days + 1
    return dias / 30.4 if dias >= 28 else None


def comparar(conn: sqlite3.Connection, id_contrato: str, limite: int = 25) -> dict[str, Any] | None:
    base = conn.execute("SELECT * FROM contratos WHERE id_contrato = ?", (id_contrato,)).fetchone()
    if base is None:
        return None
    propias = _palabras(base["objeto_del_contrato"])[:PALABRAS_CLAVE]
    salida: dict[str, Any] = {
        "id_contrato": id_contrato, "valor": base["valor_del_contrato"], "objeto": base["objeto_del_contrato"],
        "similares": [], "total_similares": 0, "mensaje": None,
    }
    if len(propias) < 2 or not (base["valor_del_contrato"] or 0) > 0:
        salida["mensaje"] = "El objeto del contrato es muy corto o genérico: no alcanza para buscar otros parecidos."
        return salida

    if db.SOLO_LECTURA and base["tipo_de_contrato"] == "Prestación de servicios":
        salida["mensaje"] = ("En la página de internet solo está una parte de los contratos de prestación de servicios, y comparar con una parte "
                             "podría engañar. Esta comparación sí funciona en la versión de Vigía para tu computador.")
        return salida

    # LIKE no distingue mayúsculas pero sí tildes: las vocales (y la n, por la ñ) se cambian por «_».
    patrones = ["%" + "".join("_" if c in "aeioun" else c for c in w) + "%" for w in propias]
    suma = " + ".join("(objeto_del_contrato LIKE ?)" for _ in patrones)
    # En la versión pública un índice de palabras encuentra los candidatos sin leer todos los contratos.
    indice = "rowid IN (SELECT rowid FROM busca_contratos WHERE busca_contratos MATCH ?) AND" if db.SOLO_LECTURA else ""
    por_indice = [" OR ".join(f'"{db.strip_accents(w)}"' for w in propias)] if indice else []
    filas = conn.execute(
        f"""SELECT id_contrato, nombre_entidad, proveedor_adjudicado, departamento, municipio, valor_del_contrato,
                   substr(fecha_de_firma,1,10) fecha, fecha_inicio, fecha_fin, objeto_del_contrato, urlproceso,
                   ({suma}) AS coincide
            FROM contratos
            WHERE {indice} tipo_de_contrato IS ? AND valor_del_contrato > 0 AND id_contrato != ? AND coincide >= ?
            ORDER BY coincide DESC LIMIT ?""",
        (*patrones, *por_indice, base["tipo_de_contrato"], id_contrato, max(2, len(propias) // 2) if len(propias) > 2 else 1, CANDIDATOS),
    ).fetchall()

    # Cada palabra pesa según su posición: «vigilancia» (primera) dice más que «dependencias» (séptima).
    peso = {w: 1 / (1 + 0.25 * i) for i, w in enumerate(propias)}
    total = sum(peso.values())
    puntuados = []
    for f in filas:
        # El otro contrato también debe decirlo al comienzo de su objeto, no de paso.
        otras = set(_palabras(f["objeto_del_contrato"])[:PALABRAS_CLAVE + 5])
        parecido = sum(p for w, p in peso.items() if w in otras) / total
        if parecido >= MINIMO_SIMILAR:
            puntuados.append((parecido, f))
    puntuados.sort(key=lambda x: -x[0])
    # No más de tres del mismo contratista con la misma entidad: el contrato repetido no es una referencia de mercado.
    elegidos, vistos = [], {}
    for parecido, f in puntuados:
        k = (f["nombre_entidad"], f["proveedor_adjudicado"])
        vistos[k] = vistos.get(k, 0) + 1
        if vistos[k] <= 3:
            elegidos.append((parecido, f))
        if len(elegidos) >= limite:
            break

    mes_base = _meses(base)
    mensual = base["valor_del_contrato"] / mes_base if mes_base else None
    similares = []
    for parecido, f in elegidos:
        m = _meses(f)
        similares.append({
            "id_contrato": f["id_contrato"], "entidad": f["nombre_entidad"], "proveedor": f["proveedor_adjudicado"],
            "lugar": f["municipio"] or f["departamento"], "fecha": f["fecha"], "valor": f["valor_del_contrato"],
            "valor_mensual": f["valor_del_contrato"] / m if m else None, "meses": round(m, 1) if m else None,
            "objeto": f["objeto_del_contrato"], "parecido": round(parecido, 2), "urlproceso": f["urlproceso"],
        })
    salida.update(similares=similares, total_similares=len(puntuados), valor_mensual=mensual,
                  meses=round(mes_base, 1) if mes_base else None)
    if len(similares) < 5:
        salida["mensaje"] = "Vigía tiene menos de 5 contratos parecidos: no alcanza para comparar precios."
        return salida

    # Con plazo comparable se compara el valor por mes; si no, el valor total.
    mensuales = sorted(s["valor_mensual"] for s in similares if s["valor_mensual"])
    por_mes = mensual is not None and len(mensuales) >= 5
    referencia = mensuales if por_mes else sorted(s["valor"] for s in similares)
    mediana = _median(referencia)
    propio = mensual if por_mes else base["valor_del_contrato"]
    veces = propio / mediana if mediana else None
    menores = sum(1 for x in referencia if x < propio)
    unidad = "al mes" if por_mes else "en total"
    salida.update(
        base_comparacion="mensual" if por_mes else "total", mediana=mediana, minimo=referencia[0], maximo=referencia[-1],
        veces_mediana=round(veces, 2) if veces else None, percentil=round(100 * menores / len(referencia)),
        lectura=(
            f"Este contrato cuesta {_money(propio)} {unidad}. La mitad de los {len(referencia)} contratos más parecidos que tiene Vigía "
            f"cuesta menos de {_money(mediana)} {unidad}: este vale {veces:.1f} veces eso.".replace(".0 veces", " veces")
            if veces and veces >= 1.05 else
            f"Este contrato cuesta {_money(propio)} {unidad}, por debajo o cerca del valor central ({_money(mediana)}) de los "
            f"{len(referencia)} contratos más parecidos que tiene Vigía."),
        aviso="Es una comparación por el texto del objeto. Antes de hablar de sobrecosto revisa cantidades, calidad, plazo y lugar.",
    )
    return salida


