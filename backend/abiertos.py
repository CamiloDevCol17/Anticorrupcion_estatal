"""
abiertos.py — Alertas tempranas: procesos de contratación que todavía se pueden corregir.

Las demás partes de Vigía miran contratos ya firmados. Aquí se descargan los procesos que siguen abiertos
(datos.gov.co, «SECOP II – Procesos», p6dx-8zbt) y se marcan señales ANTES de la adjudicación, cuando la ley
le da a cualquier persona el derecho de pedir explicaciones y correcciones:

  * los proyectos de pliegos se publican para que el público haga observaciones, y la entidad debe publicar
    por qué las acoge o las rechaza (art. 8 de la Ley 1150 de 2007);
  * el término para observar el proyecto de pliego es de 10 días hábiles en licitación y 5 en selección
    abreviada y concurso de méritos (art. 2.2.1.1.2.1.4 del Decreto 1082 de 2015);
  * las adendas solo caben hasta el día hábil anterior al cierre, o 3 días antes en licitación (art.
    2.2.1.1.2.2.1 del Decreto 1082 de 2015).

Las señales combinan el proceso con la historia de esa entidad en la base local. Ninguna es una acusación.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

import aprendizaje
import db
from casos import festivos_colombia, sumar_dias_habiles
from comparador import _palabras
from docgen import Doc, _firma, _pet, fecha_larga
from irregularity_engine import _d, _money, objeto_vago, sin_convocatoria

log = logging.getLogger("vigia.abiertos")

API = "https://www.datos.gov.co/resource/p6dx-8zbt.json"
HORAS_VIGENCIA = 12
PUNTOS_ALERTA = 8  # desde aquí un proceso cuenta como «con señales»
# Estados en los que el proceso sigue vivo (se excluyen cancelados, suspendidos, seleccionados y en evaluación).
ESTADOS_VIVOS = ("publicado", "abierto", "borrador", "en aprobacion", "aprobado")
FASE_BORRADOR = "presentacion de observaciones"
COLOMBIA = timezone(timedelta(hours=-5))

NORMAS = {
    "observaciones": "Los proyectos de pliegos y los estudios previos se publican para que el público formule observaciones; la "
                     "entidad debe publicar las razones por las que las acoge o las rechaza (art. 8 de la Ley 1150 de 2007).",
    "ciudadania": "Todo contrato estatal está sujeto a la vigilancia y el control ciudadano, y las autoridades deben suministrar la "
                  "información que se les solicite (art. 66 de la Ley 80 de 1993).",
    "seleccion": "Los requisitos habilitantes deben ser adecuados y proporcionales, y la escogencia objetiva (art. 5 de la Ley 1150 de 2007).",
    "pliegos": "Los pliegos deben contener reglas objetivas, justas, claras y completas que permitan ofrecimientos de la misma índole "
               "(art. 24 numeral 5 de la Ley 80 de 1993).",
    "planeacion": "La conveniencia del contrato, los estudios y los diseños se analizan antes de abrir el proceso (art. 25 numerales 7 y 12 "
                  "de la Ley 80 de 1993).",
    "valor": "Los estudios previos deben justificar el valor estimado del contrato y el análisis del sector (arts. 2.2.1.1.1.6.1 y "
             "2.2.1.1.2.1.1 numeral 4 del Decreto 1082 de 2015).",
    "colusion": "Están prohibidos los acuerdos entre proponentes (art. 47 numeral 9 del Decreto 2153 de 1992).",
}


def init_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS procesos_abiertos (
            id_proceso TEXT PRIMARY KEY,
            entidad TEXT, nit_entidad TEXT, departamento TEXT, municipio TEXT, orden TEXT,
            referencia TEXT, nombre TEXT, descripcion TEXT, fase TEXT, estado TEXT,
            modalidad TEXT, tipo_contrato TEXT, cuantia REAL, duracion_meses REAL,
            fecha_publicacion TEXT, fecha_cierre TEXT, visualizaciones INTEGER, url TEXT,
            puntaje INTEGER, senales TEXT, anterior TEXT, primera_vez TEXT, actualizado TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_abiertos_cierre ON procesos_abiertos(fecha_cierre);
        CREATE TABLE IF NOT EXISTS abiertos_estado (id INTEGER PRIMARY KEY CHECK (id = 1), actualizado TEXT, total INTEGER, ultima_publicacion TEXT);
        """
    )


def ahora_colombia() -> datetime:
    return datetime.now(COLOMBIA).replace(tzinfo=None)


def _es_habil(d: date) -> bool:
    return d.weekday() < 5 and d not in festivos_colombia(d.year)


def dias_habiles_entre(a: date, b: date) -> int:
    """Días hábiles posteriores a `a`, hasta `b` inclusive."""
    n, d = 0, a
    while d < b and n < 400:
        d += timedelta(days=1)
        n += _es_habil(d)
    return n


def restar_dias_habiles(d: date, dias: int) -> date:
    n = 0
    while n < dias:
        d -= timedelta(days=1)
        n += _es_habil(d)
    return d


def _meses(duracion: Any, unidad: Any) -> float | None:
    n = db.to_float(duracion)
    if not n or n <= 0:
        return None
    u = db.normalize_text(str(unidad or ""))
    return n if u.startswith("mes") else n * 12 if u.startswith("ano") else n / 30.4 if u.startswith("dia") else None


# ---------------------------------------------------------------------------
# Descarga
# ---------------------------------------------------------------------------

def descargar(abrir: Callable[[str], list] | None = None) -> list[dict[str, Any]]:
    if abrir is None:
        from ingest_procesos import _abrir as abrir  # misma cabecera y tiempo límite
    params = urllib.parse.urlencode({
        "$where": f"fecha_de_recepcion_de > '{ahora_colombia().strftime('%Y-%m-%dT%H:%M:%S')}' AND adjudicado = 'No'",
        "$order": "fecha_de_recepcion_de", "$limit": 20000,
    })
    return abrir(f"{API}?{params}")


def _fila(r: dict[str, Any]) -> dict[str, Any] | None:
    modalidad = db.clean_str(r.get("modalidad_de_contratacion")) or ""
    estado = db.clean_str(r.get("estado_del_procedimiento")) or ""
    if db.normalize_text(estado) not in ESTADOS_VIVOS or not r.get("id_del_proceso"):
        return None
    if db.normalize_text(modalidad).startswith("solicitud de informacion"):
        return None  # consulta al mercado: todavía no es un proceso para contratar
    nombre = db.clean_str(r.get("nombre_del_procedimiento")) or ""
    # SECOP agrega la fase al final del nombre: «… (Presentación de oferta)».
    corto = nombre.rsplit(" (", 1)[0] if nombre.endswith(")") and " (" in nombre and len(nombre.rsplit(" (", 1)[1]) < 45 else nombre
    return {
        "id_proceso": r["id_del_proceso"], "entidad": db.clean_str(r.get("entidad")), "nit_entidad": db.clean_documento(r.get("nit_entidad")),
        "departamento": db.clean_str(r.get("departamento_entidad")), "municipio": db.clean_str(r.get("ciudad_entidad")),
        "orden": db.clean_str(r.get("ordenentidad")), "referencia": db.clean_str(r.get("referencia_del_proceso")),
        "nombre": corto, "descripcion": db.clean_str(r.get("descripci_n_del_procedimiento")) or corto,
        "fase": db.clean_str(r.get("fase")), "estado": estado, "modalidad": modalidad or None,
        "tipo_contrato": db.clean_str(r.get("tipo_de_contrato")), "cuantia": db.to_float(r.get("precio_base")),
        "duracion_meses": _meses(r.get("duracion"), r.get("unidad_de_duracion")),
        "fecha_publicacion": db.to_date(r.get("fecha_de_publicacion_del")), "fecha_cierre": str(r.get("fecha_de_recepcion_de"))[:16],
        "visualizaciones": db.to_int(r.get("visualizaciones_del")), "url": db.clean_str(r.get("urlproceso")),
    }


# ---------------------------------------------------------------------------
# Historia local de cada entidad
# ---------------------------------------------------------------------------

def _historia(conn: sqlite3.Connection, nits: set[str]) -> dict[str, dict[str, Any]]:
    """Lo que la base local ya sabe de las entidades con procesos abiertos."""
    if not nits:
        return {}
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS _nits (nit TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM _nits")
    conn.executemany("INSERT OR IGNORE INTO _nits VALUES (?)", [(n,) for n in nits])
    h: dict[str, dict[str, Any]] = {}
    tablas = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con_riesgo = "risk_scores" in tablas
    for r in conn.execute(
        f"""SELECT c.nit_entidad nit, COUNT(*) n{", SUM(rs.risk_level IN ('alto','critico')) altos, SUM((',' || rs.rules || ',') LIKE '%,R24_ADICION%') adiciones" if con_riesgo else ", 0 altos, 0 adiciones"}
            FROM _nits JOIN contratos c ON c.nit_entidad = _nits.nit {"LEFT JOIN risk_scores rs ON rs.id_contrato = c.id_contrato" if con_riesgo else ""}
            GROUP BY c.nit_entidad"""):
        h[r["nit"]] = {"contratos": r["n"], "altos": r["altos"] or 0, "adiciones": r["adiciones"] or 0,
                       "competidos": 0, "unicos": 0, "previos": []}
    if "procesos" in tablas:
        for r in conn.execute(
            """SELECT c.nit_entidad nit, COUNT(DISTINCT c.proceso_de_compra) n,
                      COUNT(DISTINCT CASE WHEN p.numero_oferentes = 1 THEN c.proceso_de_compra END) u
               FROM _nits JOIN contratos c ON c.nit_entidad = _nits.nit JOIN procesos p ON p.proceso_de_compra = c.proceso_de_compra
               WHERE p.numero_oferentes >= 1 AND lower(c.modalidad_de_contratacion) NOT LIKE 'contrataci%' GROUP BY c.nit_entidad"""):
            h[r["nit"]].update(competidos=r["n"], unicos=r["u"])
    # Contratos anteriores con convocatoria, para encontrar el más parecido a cada proceso.
    oferentes = "(SELECT p.numero_oferentes FROM procesos p WHERE p.proceso_de_compra = c.proceso_de_compra)" if "procesos" in tablas else "NULL"
    for r in conn.execute(
        f"""SELECT c.nit_entidad nit, c.id_contrato, c.proveedor_adjudicado prov, c.proveedor_key k, c.valor_del_contrato v,
                   substr(c.fecha_de_firma,1,10) f, c.fecha_inicio i, c.fecha_fin fin, c.objeto_del_contrato o, c.tipo_de_contrato t,
                   c.modalidad_de_contratacion m, {oferentes} ofe
            FROM _nits JOIN contratos c ON c.nit_entidad = _nits.nit
            WHERE c.valor_del_contrato > 0 AND c.objeto_del_contrato IS NOT NULL
              AND lower(c.modalidad_de_contratacion) NOT IN ('contratación directa', 'contratacion directa')"""):
        h[r["nit"]]["previos"].append(dict(r, palabras=None))
    conn.execute("DROP TABLE _nits")
    return h


def _parecidos(proceso: dict[str, Any], previos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    mias = _palabras(proceso["descripcion"])[:8]
    if len(mias) < 3:
        return []
    peso = {w: 1 / (1 + 0.25 * i) for i, w in enumerate(mias)}
    total = sum(peso.values())
    out = []
    for c in previos:
        if c["palabras"] is None:
            c["palabras"] = set(_palabras(c["o"])[:14])
        parecido = sum(p for w, p in peso.items() if w in c["palabras"]) / total
        if parecido >= 0.6:
            out.append(dict(c, parecido=parecido))
    out.sort(key=lambda c: c["f"] or "", reverse=True)
    return out


def _s(codigo: str, puntos: int, titulo: str, detalle: str, pregunta: str, norma: str) -> dict[str, Any]:
    return {"codigo": codigo, "puntos": puntos, "titulo": titulo, "detalle": detalle, "pregunta": pregunta, "norma": NORMAS[norma]}


def senales(p: dict[str, Any], h: dict[str, Any] | None) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """(señales, contrato anterior parecido) de un proceso abierto."""
    out: list[dict[str, Any]] = []
    cuantia = p["cuantia"] or 0
    modalidad = db.normalize_text(p["modalidad"])
    pub, cierre = _d(p.get("primera_publicacion") or p["fecha_publicacion"]), _d(p["fecha_cierre"])
    borrador = db.normalize_text(p["fase"]) == FASE_BORRADOR
    minima = modalidad.startswith("minima")

    if pub and cierre and not borrador and not sin_convocatoria(p["modalidad"]):
        habiles = dias_habiles_entre(pub, cierre)
        corto = habiles <= 1 if minima else habiles <= 8 if modalidad.startswith("licitacion") else habiles <= 3
        if corto:
            out.append(_s("PLAZO_CORTO", 20, "Muy poco tiempo para ofertar",
                          f"Entre la primera publicación ({pub.isoformat()}) y el cierre ({cierre.isoformat()}) hay {habiles} día(s) hábil(es).",
                          "¿Por qué se fijó un plazo tan corto para presentar ofertas y qué estudio muestra que alcanza para competir?", "pliegos"))
    if cierre and not _es_habil(cierre):
        out.append(_s("CIERRE_NO_HABIL", 12, "Cierra en un día no hábil",
                      f"El cierre registrado cae en fin de semana o festivo ({cierre.isoformat()}).",
                      "¿Por qué el cierre se programó en un día no hábil? Se solicita moverlo mediante adenda.", "pliegos"))
    elif cierre and ((cierre.month, cierre.day) >= (12, 24) or (cierre.month, cierre.day) <= (1, 3)):
        out.append(_s("CIERRE_VACACIONES", 4, "Cierra en vacaciones de fin de año",
                      f"El cierre registrado es el {cierre.isoformat()}, entre Navidad y Año Nuevo, cuando menos gente puede participar.",
                      "¿Por qué el proceso cierra en plena temporada de fin de año y qué se hizo para asegurar la participación?", "pliegos"))

    texto = p["descripcion"] or ""
    if cuantia >= 100_000_000 and (len(texto.strip()) < 30 or objeto_vago(texto)):
        out.append(_s("OBJETO_VAGO", 15, "No dice qué se va a contratar",
                      f"El objeto publicado es «{texto[:140]}», por {_money(cuantia)}.",
                      "¿Qué bienes, obras o servicios concretos se van a contratar, en qué cantidades y dónde?", "pliegos"))

    anterior = None
    if h:
        parecidos = _parecidos(p, h["previos"])
        solos = [c for c in parecidos if c["ofe"] == 1]
        if solos:
            conteo: dict[str, list[dict[str, Any]]] = {}
            for c in solos:
                conteo.setdefault(c["k"] or c["prov"], []).append(c)
            ganador = max(conteo.values(), key=len)
            if len(ganador) >= 2 and len(ganador) / len(parecidos) >= 0.5:
                out.append(_s("SIEMPRE_EL_MISMO", 25 if len(ganador) >= 3 else 15, "Lo parecido lo gana siempre el mismo, sin competencia",
                              f"{ganador[0]['prov']} ganó {len(ganador)} de los {len(parecidos)} procesos parecidos de esta entidad como único oferente.",
                              "¿Qué cambió en los requisitos de este proceso para que participen más proponentes que en los anteriores?", "seleccion"))
        if h["competidos"] >= 8 and h["unicos"] / h["competidos"] >= 0.6:
            out.append(_s("ENTIDAD_SIN_COMPETENCIA", 10, "A esta entidad casi siempre le llega una sola oferta",
                          f"En {h['unicos']} de {h['competidos']} procesos con convocatoria que revisó Vigía hubo un solo oferente.",
                          "¿Qué medidas tomó la entidad para atraer más oferentes y qué requisitos revisó?", "seleccion"))
        if h["adiciones"] >= 3:
            out.append(_s("ENTIDAD_ADICIONA", 8, "Suele aumentar el valor después de adjudicar",
                          f"{h['adiciones']} contratos de esta entidad crecieron cerca del 50 % o más sobre lo adjudicado.",
                          "¿Cómo se calcularon las cantidades y el presupuesto para no tener que adicionar el contrato después?", "planeacion"))
        if h["altos"] >= 10 and h["altos"] / h["contratos"] >= 0.05:
            out.append(_s("ENTIDAD_EN_RIESGO", 6, "Entidad con varios contratos en riesgo alto",
                          f"{h['altos']} de sus {h['contratos']:,} contratos en Vigía tienen riesgo alto o crítico.".replace(",", "."),
                          "", "ciudadania"))
        if parecidos:
            c = parecidos[0]
            servicio = db.normalize_text(p["tipo_contrato"]).startswith("prestacion de servicios")
            a, b = _d(c["i"]), _d(c["fin"])
            meses = ((b - a).days + 1) / 30.4 if a and b and b > a else None
            anterior = {"id_contrato": c["id_contrato"], "proveedor": c["prov"], "valor": c["v"], "fecha": c["f"],
                        "oferentes": c["ofe"], "objeto": c["o"], "meses": round(meses, 1) if meses else None, "parecidos": len(parecidos)}
            # Solo servicios y objetos casi iguales: dos obras o dos compras distintas no se comparan por mes.
            if servicio and c["parecido"] >= 0.75 and cuantia >= 50_000_000 and meses and meses >= 0.9 and (p["duracion_meses"] or 0) >= 0.9:
                antes, ahora = c["v"] / meses, cuantia / p["duracion_meses"]
                anios = max(0, ((cierre or date.today()) - (_d(c["f"]) or date.today())).days / 365)
                if ahora > antes * 1.5 * 1.1 ** anios and cuantia > c["v"] * 1.2:
                    out.append(_s("PRECIO_SUBE", 15, "Cuesta mucho más que la vez anterior",
                                  f"El presupuesto equivale a {_money(ahora)} al mes. El contrato parecido más reciente ({c['id_contrato']}, "
                                  f"{c['f']}) costó {_money(antes)} al mes.",
                                  "¿Qué explica el aumento frente al contrato anterior (cantidades, alcance, precios) y dónde está el estudio de mercado?", "valor"))
    out.sort(key=lambda s: -s["puntos"])
    return out, anterior


# ---------------------------------------------------------------------------
# Actualización y consulta
# ---------------------------------------------------------------------------

def _primeras_publicaciones(crudos: list[dict[str, Any]], filas: list[dict[str, Any]], abrir: Callable[[str], list] | None) -> None:
    """Anota en cada proceso cuándo se publicó por primera vez. SECOP II tiene una fila por fase y las fases ya cerradas no
    vienen en la descarga de los abiertos: se piden solo las de los procesos que parecen haber dado poco tiempo."""
    from ingest_procesos import LOTE_IDS, fetch_por_ids
    portafolio = {r.get("id_del_proceso"): r.get("id_del_portafolio") for r in crudos}
    primera: dict[str, str] = {}

    def anotar(registros: list[dict[str, Any]]) -> None:
        for r in registros:
            k, f = r.get("id_del_portafolio"), db.to_date(r.get("fecha_de_publicacion_del"))
            if k and f:
                primera[k] = min(primera.get(k, f), f)

    def poner() -> None:
        for f in filas:
            f["primera_publicacion"] = primera.get(portafolio.get(f["id_proceso"]) or "") or f["fecha_publicacion"]

    anotar(crudos)
    poner()
    dudosos = sorted({portafolio[f["id_proceso"]] for f in filas if portafolio.get(f["id_proceso"])
                      and any(s["codigo"] == "PLAZO_CORTO" for s in senales(f, None)[0])})
    for i in range(0, len(dudosos), LOTE_IDS):
        anotar(fetch_por_ids(dudosos[i:i + LOTE_IDS], abrir))
    poner()


def _pronosticar(conn: sqlite3.Connection, filas: list[dict[str, Any]]) -> tuple[dict[str, float], dict[str, Any]]:
    """Procesos a los que probablemente les llegará una sola oferta (aprendizaje.un_oferente). Si no se puede calcular, ninguno."""
    if not aprendizaje.disponible():
        return {}, {}
    try:
        prob, ficha = aprendizaje.un_oferente(conn, filas)
        aprendizaje.guardar_ficha(conn, "un_oferente", ficha)
        return prob, ficha
    except Exception as exc:  # noqa: BLE001
        log.warning("No se pudo calcular a qué procesos les llegará una sola oferta: %s", exc)
        return {}, {}


def _agregar_pronostico(lista: list[dict[str, Any]], prob: float, ficha: dict[str, Any]) -> list[dict[str, Any]]:
    """Una sola señal sobre la falta de competencia: si ya se sabe que siempre gana el mismo, basta con esa."""
    if any(s["codigo"] == "SIEMPRE_EL_MISMO" for s in lista):
        return lista
    entidad = next((s for s in lista if s["codigo"] == "ENTIDAD_SIN_COMPETENCIA"), None)
    detalle = (f"Por su objeto, su valor, el lugar y la historia de la entidad, hay {round(prob * 100)} % de probabilidad de que participe un solo "
               f"proponente. Cuando Vigía avisa esto, acierta {round(ficha['acierto'] * 100)} de cada 100 veces.")
    s = _s("PRONOSTICO_UNA_OFERTA", 12, "Es probable que llegue una sola oferta", f"{detalle} {entidad['detalle']}" if entidad else detalle,
           "¿Qué hará la entidad para que participen más proponentes y qué requisitos de este proceso podrían estar limitándolos?", "seleccion")
    return sorted([x for x in lista if x is not entidad] + [s], key=lambda x: -x["puntos"])


def recalcular(conn: sqlite3.Connection, filas: list[dict[str, Any]], sin_plazo: bool = False) -> None:
    historia = _historia(conn, {f["nit_entidad"] for f in filas if f["nit_entidad"]})
    prob, ficha = _pronosticar(conn, filas)
    for f in filas:
        lista, anterior = senales(f, historia.get(f["nit_entidad"] or ""))
        if f["id_proceso"] in prob:
            lista = _agregar_pronostico(lista, prob[f["id_proceso"]], ficha)
        if sin_plazo:  # sin la fecha de la primera publicación no se puede afirmar que dieron poco tiempo
            lista = [s for s in lista if s["codigo"] != "PLAZO_CORTO"]
        f["puntaje"] = min(100, sum(s["puntos"] for s in lista))
        f["senales"] = json.dumps(lista, ensure_ascii=False)
        f["anterior"] = json.dumps(anterior, ensure_ascii=False) if anterior else None


def actualizar(conn: sqlite3.Connection, abrir: Callable[[str], list] | None = None) -> dict[str, Any]:
    """Descarga los procesos abiertos, recalcula las señales y reemplaza los guardados."""
    try:
        crudos = descargar(abrir)
    except Exception as exc:  # noqa: BLE001
        raise ConnectionError(f"No se pudo consultar datos.gov.co: {exc}") from exc
    # Un mismo proceso aparece con una fila por fase (borrador, manifestación de interés, ofertas): queda la más reciente.
    filas: dict[tuple, dict[str, Any]] = {}
    for f in (_fila(r) for r in crudos):
        if not f:
            continue
        clave = (f["nit_entidad"], db.normalize_text(f["referencia"])) if f["nit_entidad"] and f["referencia"] else (f["id_proceso"],)
        otra = filas.get(clave)
        if otra is None or (f["fecha_publicacion"] or "", f["id_proceso"]) > (otra["fecha_publicacion"] or "", otra["id_proceso"]):
            filas[clave] = f
    lista = list({f["id_proceso"]: f for f in filas.values()}.values())
    try:
        _primeras_publicaciones(crudos, lista, abrir)
        sin_primera = False
    except Exception as exc:  # noqa: BLE001
        log.warning("No se pudo saber cuándo se publicaron por primera vez los procesos abiertos: %s", exc)
        sin_primera = True
    recalcular(conn, lista, sin_plazo=sin_primera)
    for f in lista:
        f.pop("primera_publicacion", None)
    ahora = ahora_colombia().isoformat(timespec="seconds")
    antes = {r[0]: r[1] for r in conn.execute("SELECT id_proceso, primera_vez FROM procesos_abiertos")}
    nuevos = 0
    for f in lista:
        f["actualizado"] = ahora
        f["primera_vez"] = antes.get(f["id_proceso"]) or ahora
        nuevos += f["id_proceso"] not in antes
    if lista or not crudos:
        conn.execute("DELETE FROM procesos_abiertos")
    if lista:
        cols = list(lista[0])
        conn.executemany(f"INSERT INTO procesos_abiertos ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", lista)
    ultima = max((f["fecha_publicacion"] or "" for f in lista), default=None)
    conn.execute("INSERT OR REPLACE INTO abiertos_estado (id, actualizado, total, ultima_publicacion) VALUES (1, ?, ?, ?)", (ahora, len(lista), ultima))
    conn.commit()
    return {"total": len(lista), "nuevos": nuevos, "actualizado": ahora}


def estado(conn: sqlite3.Connection) -> dict[str, Any]:
    r = conn.execute("SELECT * FROM abiertos_estado WHERE id = 1").fetchone()
    e = dict(r) if r else {"actualizado": None, "total": 0, "ultima_publicacion": None}
    e.pop("id", None)
    try:
        viejo = not e["actualizado"] or (ahora_colombia() - datetime.fromisoformat(e["actualizado"])).total_seconds() > HORAS_VIGENCIA * 3600
    except ValueError:
        viejo = True
    e["desactualizado"] = viejo
    return e


def plazos(p: dict[str, Any], hoy: date | None = None) -> dict[str, Any]:
    """Hasta cuándo se puede actuar y qué se puede pedir en la fase en que va el proceso."""
    ahora = ahora_colombia()
    hoy = hoy or ahora.date()
    pub, cierre = _d(p["fecha_publicacion"]), _d(p["fecha_cierre"])
    modalidad = db.normalize_text(p["modalidad"])
    licitacion = modalidad.startswith("licitacion")
    minima = modalidad.startswith("minima")
    borrador = db.normalize_text(p["fase"]) == FASE_BORRADOR
    dias = (cierre - hoy).days if cierre else None
    limite, texto = None, ""
    if borrador and pub:
        termino = 10 if licitacion else 5
        limite = sumar_dias_habiles(pub, termino)
        if limite >= hoy:
            texto = (f"Es un borrador: puedes enviar observaciones al proyecto de pliego hasta cerca del {limite.isoformat()} "
                     f"({termino} días hábiles desde la publicación). La entidad debe publicar por qué las acoge o las rechaza.")
        else:
            limite = None
            texto = ("El término para observar el borrador ya debió pasar. Todavía puedes pedir información y observar el pliego "
                     "definitivo cuando lo publiquen.")
    elif cierre:
        limite = restar_dias_habiles(cierre, 1 if not licitacion else 3)
        if limite < hoy:
            limite = None
            texto = "Ya casi no hay tiempo para que la entidad corrija con una adenda. Igual puedes dejar constancia escrita y vigilar la adjudicación."
        else:
            texto = (f"La entidad solo puede corregir el pliego con adendas hasta el {limite.isoformat()}: envía tu observación antes de ese día."
                     + (" En mínima cuantía las observaciones se responden antes de abrir las ofertas." if minima else ""))
    return {"dias_restantes": dias, "limite_accion": limite.isoformat() if limite else None, "que_hacer": texto, "borrador": borrador}


def _salida(r: sqlite3.Row) -> dict[str, Any]:
    p = dict(r)
    p["senales"] = json.loads(p["senales"] or "[]")
    p["anterior"] = json.loads(p["anterior"]) if p["anterior"] else None
    p.update(plazos(p))
    return p


def listar(conn: sqlite3.Connection, q: str | None = None, departamento: str | None = None, municipio: str | None = None,
           modalidad: str | None = None, solo_senales: bool = False, orden: str = "senales", limite: int = 50, desde: int = 0) -> dict[str, Any]:
    cond, params = ["fecha_cierre > ?"], [ahora_colombia().strftime("%Y-%m-%dT%H:%M")]
    if q:
        texto_sql, texto_params = db.filtro_texto(["entidad", "descripcion", "nombre", "referencia"], q)
        cond.append(f"({texto_sql} OR nit_entidad = ? OR id_proceso = ?)")
        params += [*texto_params, q.strip(), q.strip()]
    for campo, valor in (("departamento", departamento), ("municipio", municipio), ("modalidad", modalidad)):
        if valor:
            cond.append(f"{campo} = ?")
            params.append(valor)
    if solo_senales:
        cond.append(f"puntaje >= {PUNTOS_ALERTA}")
    where = " AND ".join(cond)
    orden_sql = {"senales": "puntaje DESC, cuantia DESC", "cierre": "fecha_cierre", "valor": "cuantia DESC", "nuevos": "primera_vez DESC, fecha_publicacion DESC"}[orden]
    total, valor, con = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM(cuantia), 0), COALESCE(SUM(puntaje >= {PUNTOS_ALERTA}), 0) FROM procesos_abiertos WHERE {where}", params).fetchone()
    filas = conn.execute(f"SELECT * FROM procesos_abiertos WHERE {where} ORDER BY {orden_sql} LIMIT ? OFFSET ?", (*params, limite, desde)).fetchall()
    return {"total": total, "valor_total": valor, "con_senales": con, "resultados": [_salida(r) for r in filas],
            "estado": estado(conn)}


def obtener(conn: sqlite3.Connection, id_proceso: str) -> dict[str, Any] | None:
    r = conn.execute("SELECT * FROM procesos_abiertos WHERE id_proceso = ?", (id_proceso,)).fetchone()
    return _salida(r) if r else None


# ---------------------------------------------------------------------------
# Observación ciudadana (texto para pegar en SECOP o enviar por correo, y Word)
# ---------------------------------------------------------------------------

def observacion(p: dict[str, Any], peticionario: dict[str, Any] | None = None) -> dict[str, Any]:
    """Partes de la observación, en primera persona. `texto` sirve para copiar y pegar."""
    pet = _pet(peticionario)
    ref = p["referencia"] or p["id_proceso"]
    objeto = " ".join((p["descripcion"] or "").split())
    asunto = f"Observaciones ciudadanas al proceso {ref} ({p['id_proceso']})"
    entrada = (f"Yo, {pet['nombre']}, en ejercicio de la vigilancia ciudadana de la contratación pública (arts. 23 y 270 de la Constitución "
               f"Política y art. 66 de la Ley 80 de 1993), presento observaciones al proceso {ref}, publicado en SECOP II por "
               f"{p['entidad']} con el objeto «{objeto[:300]}», por {_money(p['cuantia'])}.")
    puntos = [f"{s['detalle']} {s['pregunta']}".replace("que revisó Vigía", "publicados en SECOP II que consulté")
              for s in p["senales"] if s["pregunta"]]
    if not puntos:
        puntos = ["¿Cuál es el análisis del sector y el estudio de mercado que sustentan el presupuesto oficial?",
                  "¿Cómo se verificó que los requisitos habilitantes son proporcionales y permiten competir a varios proponentes?"]
    solicitudes = ["Que se responda por escrito y se publique en SECOP II la respuesta a cada observación, con las razones por las que se acoge o se rechaza."]
    codigos = {s["codigo"] for s in p["senales"]}
    if codigos & {"PLAZO_CORTO", "CIERRE_NO_HABIL", "CIERRE_VACACIONES"}:
        solicitudes.append("Que se amplíe mediante adenda el plazo para presentar ofertas, de modo que puedan participar más proponentes.")
    if codigos & {"SIEMPRE_EL_MISMO", "ENTIDAD_SIN_COMPETENCIA"}:
        solicitudes.append("Que se revisen los requisitos habilitantes y los criterios de calificación, y se eliminen los que no sean necesarios y proporcionales al objeto.")
    if "OBJETO_VAGO" in codigos:
        solicitudes.append("Que se precise el objeto, con cantidades, lugares y especificaciones verificables.")
    if codigos & {"PRECIO_SUBE", "ENTIDAD_ADICIONA"} or not codigos:
        solicitudes.append("Que se publiquen el análisis del sector, el estudio de mercado y la memoria de cálculo del presupuesto oficial.")
    normas = list(dict.fromkeys([NORMAS["observaciones"], NORMAS["ciudadania"]] + [s["norma"] for s in p["senales"]]))
    cierre = ("Estas observaciones se basan en datos públicos de SECOP II, buscan mejorar el proceso y no acusan a ninguna persona.")
    texto = "\n".join([
        f"Asunto: {asunto}", "", f"Señores {p['entidad']}:", "", entrada, "", "OBSERVACIONES", *[f"{i}. {x}" for i, x in enumerate(puntos, 1)], "",
        "SOLICITUDES", *[f"{i}. {x}" for i, x in enumerate(solicitudes, 1)], "", "FUNDAMENTO", *[f"- {n}" for n in normas], "", cierre, "",
        pet["nombre"], f"Correo: {pet['correo']}"])
    return {"asunto": asunto, "entrada": entrada, "puntos": puntos, "solicitudes": solicitudes, "normas": normas, "cierre": cierre, "texto": texto}


def observacion_docx(p: dict[str, Any], peticionario: dict[str, Any] | None = None) -> bytes:
    pet, o = _pet(peticionario), observacion(p, peticionario)
    d = Doc()
    d.p(f"{pet['ciudad']}, {fecha_larga(ahora_colombia().date())}", align="left", after=360)
    d.p("Señores", align="left", after=0)
    d.p(p["entidad"] or "[ENTIDAD]", bold=True, align="left", after=0)
    d.p(", ".join(x for x in (p["municipio"], p["departamento"]) if x), align="left", after=360)
    d.mixed([("Asunto: ", True), (o["asunto"] + ".", False)], after=240)
    d.p(o["entrada"])
    d.p("I. OBSERVACIONES", bold=True)
    d.items(o["puntos"])
    d.p("II. SOLICITUDES", bold=True)
    d.items(o["solicitudes"])
    d.p("III. FUNDAMENTO", bold=True)
    d.items(o["normas"], numbered=False)
    d.p(o["cierre"])
    d.p(f"Recibiré respuesta en el correo electrónico {pet['correo']}.")
    if p.get("url"):
        d.p(f"Proceso en SECOP II: {p['url']}", size=18, align="left")
    _firma(d, pet)
    return d.to_bytes()
