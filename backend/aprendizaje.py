"""
aprendizaje.py — Lo que Vigía aprende de lo registrado en todos los contratos (aprendizaje automático, sin servicios externos ni claves).

En los datos abiertos nadie marca qué contrato es corrupto, así que ningún modelo puede aprender a «detectar corrupción» sin
inventar. Aquí cada modelo aprende algo que sí se puede comprobar con los propios contratos:

  * objetos      — lee el objeto y dice si habla de una obra, una compra o un servicio (regla R31);
  * honorarios   — calcula cuánto se le paga al mes a una persona por un trabajo descrito así (regla R27);
  * un_oferente  — calcula si a un proceso abierto le va a llegar una sola oferta («Abiertos hoy»).

Tres cuidados que comparten:

  1. Se examinan con contratos más recientes que los que usaron para aprender: el porcentaje de aciertos que publica la página
     sale de casos que el modelo no había visto. El umbral se escoge con otros contratos, distintos de los del examen.
  2. Si en ese examen no llegan al mínimo exigido, no se usan ese día (y la página lo dice).
  3. No ven el nombre, la cédula ni el género de nadie.

Necesitan scikit-learn (requirements.txt). Si no está instalado o hay pocos contratos, las demás reglas siguen igual.
"""

from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import sqlite3
import time
from collections import defaultdict
from datetime import date, datetime
from typing import Any, Iterator

import db

log = logging.getLogger("vigia.aprendizaje")

MINIMO_EJEMPLOS = 3_000  # con menos no se puede medir con seriedad cuánto acierta
HILOS = 4


# Con el procesador ocupado, los hilos que esperan girando en vacío lo frenan todo. Se lee al cargar scikit-learn.
os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")


def disponible() -> bool:
    try:
        import sklearn  # noqa: F401
        return True
    except ImportError:
        return False


# ---------------------------------------------------------------------------
# Ficha de cada modelo: qué aprendió, con cuántos contratos y cuánto acierta
# ---------------------------------------------------------------------------

def init_tables(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS modelos (clave TEXT PRIMARY KEY, ficha TEXT NOT NULL, actualizado TEXT NOT NULL)")


def guardar_ficha(conn: sqlite3.Connection, clave: str, ficha: dict[str, Any]) -> None:
    init_tables(conn)
    conn.execute("INSERT OR REPLACE INTO modelos VALUES (?, ?, ?)",
                 (clave, json.dumps(ficha, ensure_ascii=False), datetime.now().isoformat(timespec="seconds")))
    log.info("Modelo %s: %s", clave, ficha)


ORDEN = ("objetos", "honorarios", "un_oferente")


def fichas(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        filas = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT clave, ficha, actualizado FROM modelos")}
    except sqlite3.OperationalError:  # base de antes de que Vigía aprendiera
        return []
    return [{"clave": k, **json.loads(filas[k][0]), "actualizado": filas[k][1]} for k in ORDEN if k in filas]


def _ficha(usado: bool, **datos: Any) -> dict[str, Any]:
    return {"usado": usado, **datos}


# ---------------------------------------------------------------------------
# Piezas comunes
# ---------------------------------------------------------------------------

_NO_LETRAS = re.compile(r"[^a-z0-9ñ]+")


def texto(objeto: str | None, largo: int = 600) -> str:
    return _NO_LETRAS.sub(" ", db.normalize_text((objeto or "")[:largo])).strip()


# Lo que casi todos los objetos dicen y no aclara qué se contrata.
_VACIAS = frozenset("el la los las de del a al y o en para por con un una e su sus objeto contrato contratar contratista obliga se "
                    "compromete municipio entidad que consiste es presente realizar".split())


def inicio(objeto: str | None, palabras: int) -> list[str]:
    """Las primeras palabras con contenido: dicen qué se contrata; lo demás, para qué."""
    return [p for p in texto(objeto).split() if p not in _VACIAS][:palabras]


_ACCIONES = frozenset("suministro suministros suministrar adquisicion adquirir compra compraventa prestacion prestar servicio servicios apoyo logistico "
                      "continuo adecuacion mejoramiento mantenimiento reparacion construccion dotacion entrega recursos apoyar".split())


def que_se_compra(objeto: str | None) -> str | None:
    """La cosa que sigue al verbo: «papeleria» en «Suministro de papelería para las dependencias…»."""
    return next((p for p in inicio(objeto, 12) if p not in _ACCIONES), None)


def _cortes(n: int) -> tuple[int, int]:
    """Del más antiguo al más reciente: 70 % para aprender, 15 % para escoger el umbral y 15 % para el examen."""
    return int(n * 0.70), int(n * 0.85)


def _umbral(prob: Any, acierto: Any, exigido: float, minimo: int, opciones: tuple[float, ...]) -> float | None:
    """La probabilidad más baja desde la cual acierta lo exigido, con un mínimo de casos."""
    for u in opciones:
        s = prob >= u
        if s.sum() >= minimo and acierto[s].mean() >= exigido:
            return u
    return None


# ---------------------------------------------------------------------------
# 1. ¿El objeto habla de una obra, una compra o un servicio?
# ---------------------------------------------------------------------------

CLASES = {"Obra": "obra", "Suministros": "compra", "Compraventa": "compra", "Interventoría": "otro", "Consultoría": "otro",
          "Arrendamiento de inmuebles": "otro", "Seguros": "otro", "Prestación de servicios": "servicio"}
CAUSAL_SERVICIOS = "servicios profesionales"  # «Servicios profesionales y apoyo a la gestión»
EXIGIDO_OBJETOS = 0.93
# Lo que se parece a una obra o a una compra pero sí cabe en esa causal, o se rige por otra norma.
_NO_ES = re.compile(
    r"\b(aunar|convenio|interadministrativ\w*|juntas? de accion|jac|cooperacion|mandato|administracion delegada|asociacion entre"
    r"|asesor\w*|apoy\w*|acompa\w*|supervis\w*|interventor\w*|seguimiento|gestionar|gerencia\w*|estructura\w*|formula\w*|estudios?|disenos?"
    r"|consultoria|profesional\w*|ayudante|oficial de|desempen\w*|conductor|operari\w*|auxiliar|operador de|operacion y conduccion|conduccion de"
    r"|gestion de (?:los )?proyectos?|monumento|escultura|mural|predios?|licencia\w*|licenciamiento|software|suscripcion\w*|plataforma|modulo|aplicativo|bolsa mercantil|logistic\w*|atencion integral|tiquetes?)\b")
# El objeto tiene que empezar por la acción: «suministro de…», «construcción de…». Así no basta con que la mencione de paso.
_ACCION = {
    "compra": re.compile(r"\b(suministr\w*|adquisicion|adquirir|compra\w*|compraventa|dotacion|entrega de|provision de)\b"),
    "obra": re.compile(r"\b(obras?|construccion|construir|adecuacion\w*|mejoramiento|rehabilitacion|remodelacion|demolicion|pavimentacion"
                       r"|reparacion\w*|ampliacion|mantenimiento de (?:la |las )?vias?)\b"),
}


def _comienzo(t: str) -> str:
    return " ".join(t.split()[:14])


def _con_inicio(t: str) -> str:
    """El comienzo se repite marcado, para que el modelo distinga qué se contrata de para qué."""
    primeras = inicio(t, 7)
    return " ".join([t, *(f"i_{p}" for p in primeras), *(f"j_{p}" for p in primeras[:2]), "k_" + "_".join(primeras[:2])])


def _muestra_objetos(conn: sqlite3.Connection, azar: random.Random) -> list[tuple[str, str, str]]:
    """(fecha, clase, objeto) de contratos en los que el tipo registrado es de fiar: ninguno usó la causal que se va a revisar."""
    ids: dict[str, list[int]] = defaultdict(list)
    for rid, tipo, doc, causal in conn.execute(
            f"""SELECT rowid, tipo_de_contrato, tipo_doc_proveedor, justificacion_modalidad FROM contratos
                WHERE tipo_de_contrato IN ({','.join('?' * len(CLASES))}) AND length(objeto_del_contrato) > 25 AND fecha_de_firma IS NOT NULL""",
            tuple(CLASES)):
        if CAUSAL_SERVICIOS in db.normalize_text(causal):
            continue
        clase = CLASES[tipo]
        ids[clase if clase != "servicio" else "servicio_empresa" if doc == "NIT" else "servicio_persona"].append(rid)
    topes = {"obra": 40_000, "compra": 40_000, "otro": 40_000, "servicio_empresa": 50_000, "servicio_persona": 30_000}
    elegidos = [r for k, v in ids.items() for r in (azar.sample(v, topes[k]) if len(v) > topes[k] else v)]
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS _muestra (rid INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM _muestra")
    conn.executemany("INSERT INTO _muestra VALUES (?)", ((r,) for r in elegidos))
    filas = [(f, CLASES[t], _con_inicio(texto(o))) for f, t, o in conn.execute(
        "SELECT c.fecha_de_firma, c.tipo_de_contrato, c.objeto_del_contrato FROM _muestra m JOIN contratos c ON c.rowid = m.rid")]
    conn.execute("DROP TABLE _muestra")
    filas.sort(key=lambda x: x[0])
    return filas


def objetos_que_no_corresponden(conn: sqlite3.Connection, valor_minimo: float = 20_000_000,
                                valor_minimo_persona: float = 49_000_000) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Contratos directos firmados con la causal de «servicios profesionales y de apoyo a la gestión» cuyo objeto es una obra o una compra."""
    muestra = _muestra_objetos(conn, random.Random(1))
    if len(muestra) < MINIMO_EJEMPLOS or min(sum(c == g for _, c, _ in muestra) for g in ("obra", "compra", "servicio")) < 200:
        return [], _ficha(False, motivo="pocos_datos", aprendio=len(muestra))
    import numpy as np
    from sklearn.feature_extraction.text import HashingVectorizer, TfidfTransformer
    from sklearn.linear_model import SGDClassifier

    y = np.array([c for _, c, _ in muestra])
    contar = HashingVectorizer(ngram_range=(1, 2), n_features=2**20, alternate_sign=False, norm=None, dtype=np.float32)
    peso = TfidfTransformer(sublinear_tf=True)
    a, b = _cortes(len(muestra))
    cuentas = contar.transform([t for _, _, t in muestra])
    peso.fit(cuentas[:a])
    X = peso.transform(cuentas)

    def aprender(hasta: int) -> Any:
        orden = np.random.RandomState(1).permutation(hasta)
        return SGDClassifier(loss="log_loss", alpha=2e-6, max_iter=14, tol=None, class_weight="balanced", n_jobs=HILOS, random_state=1).fit(X[orden], y[orden])

    m = aprender(a)
    col = {c: i for i, c in enumerate(m.classes_)}
    p_val, p_ex = m.predict_proba(X[a:b]), m.predict_proba(X[b:])
    umbrales, acierto, casos = {}, {}, 0
    aciertos = 0
    for g in ("obra", "compra"):
        umbrales[g] = _umbral(p_val[:, col[g]], y[a:b] == g, EXIGIDO_OBJETOS, 50, (0.8, 0.85, 0.9, 0.95))
        if umbrales[g] is None:
            continue
        s = p_ex[:, col[g]] >= umbrales[g]
        acierto[g] = round(float((y[b:][s] == g).mean()), 3) if s.any() else 0.0
        if acierto[g] < EXIGIDO_OBJETOS - 0.03:
            umbrales[g] = None
            continue
        casos += int(s.sum())
        aciertos += int((y[b:][s] == g).sum())
    ficha = dict(aprendio=len(muestra), examen=len(muestra) - b, casos=casos, acierto=round(aciertos / casos, 3) if casos else None,
                 desde=muestra[b][0][:10], detalle=acierto)
    if not casos:
        return [], _ficha(False, motivo="no_llego", **ficha)

    m = aprender(len(muestra))
    out = []
    lote: list[sqlite3.Row] = []

    def revisar() -> None:
        ts = [texto(r["objeto_del_contrato"]) for r in lote]
        prob = m.predict_proba(peso.transform(contar.transform([_con_inicio(t) for t in ts])))
        for r, t, p in zip(lote, ts, prob):
            g = max(("obra", "compra"), key=lambda k: p[col[k]])
            q = float(p[col[g]])
            if umbrales[g] is not None and q >= umbrales[g] and _ACCION[g].search(_comienzo(t)):
                # El objeto va tal como está en SECOP: publicar.py reconoce así los documentos de identidad que haya que ocultar.
                out.append({"id_contrato": r["id_contrato"], "clase": g, "prob": q, "valor": r["valor_del_contrato"],
                            "objeto": " ".join(r["objeto_del_contrato"].split())})
        lote.clear()

    for r in conn.execute(
            """SELECT id_contrato, objeto_del_contrato, valor_del_contrato, tipo_doc_proveedor, justificacion_modalidad, tipo_de_contrato FROM contratos
               WHERE valor_del_contrato >= ? AND length(objeto_del_contrato) > 25 AND justificacion_modalidad IS NOT NULL
                 AND lower(modalidad_de_contratacion) IN ('contratación directa', 'contratacion directa')""", (valor_minimo,)):
        if CAUSAL_SERVICIOS not in db.normalize_text(r["justificacion_modalidad"]):
            continue
        if r["tipo_doc_proveedor"] != "NIT" and r["valor_del_contrato"] < valor_minimo_persona:
            continue  # una persona contratada como ayudante de obra o conductor sí es un servicio
        t = texto(r["objeto_del_contrato"])
        if _NO_ES.search(t[:260]) or not any(p.search(_comienzo(t)) for p in _ACCION.values()):
            continue
        lote.append(r)
        if len(lote) >= 5_000:
            revisar()
    if lote:
        revisar()
    return out, _ficha(True, senales=len(out), **ficha)


# ---------------------------------------------------------------------------
# 2. ¿Cuánto se le paga al mes a una persona por un trabajo así?
# ---------------------------------------------------------------------------

DIAS_MES = 30.4
PARECIDO_MINIMO = 0.35
VECES_ESPERADO = 2.5
# Trabajos en los que el pago varía mucho sin que nada esté mal (medicina por turnos o por evento) o que incluyen más que el trabajo de la
# persona (repuestos, transporte, comida, logística). Con estos no basta con que otros parecidos cobren menos.
PAGO_VARIABLE = re.compile(
    r"\b(medic\w*|especialista\w*|especializad\w*|cirugia|cirujan\w*|quirurgic\w*|\w+logi[ao]s?|\w+log[oa]s?|ortoped\w*|pediatr\w*|psiquiatr\w*|fisiatr\w*"
    r"|imagen\w*|diagnostic\w*|doppler|laboratorio|evento\w*|logistic\w*|operador|mantenimiento|repuestos|transport\w*|aliment\w*|suministr\w*"
    r"|materiales|insumos|medios|maquinaria|vehiculos?|alquiler|arriendo|arrendamiento|obras?|construccion|estudios y disenos|avaluos?|funerari\w*)\b")


def _personas(conn: sqlite3.Connection) -> Iterator[tuple[Any, ...]]:
    for r in conn.execute(
            """SELECT id_contrato, nombre_entidad, departamento, valor_del_contrato, fecha_inicio, fecha_fin, objeto_del_contrato, proveedor_key, fecha_de_firma
               FROM contratos WHERE valor_del_contrato >= 1000000 AND fecha_inicio IS NOT NULL AND fecha_fin > fecha_inicio AND fecha_de_firma IS NOT NULL
                 AND length(objeto_del_contrato) > 25 AND lower(tipo_de_contrato) LIKE 'prestaci%n de servicios'
                 AND (lower(tipo_doc_proveedor) LIKE 'c%dula%' OR tipo_doc_proveedor = 'CC')"""):
        try:
            dias = (date.fromisoformat(r[5][:10]) - date.fromisoformat(r[4][:10])).days + 1
        except ValueError:
            continue
        if 28 <= dias <= 400:
            yield r[8], r[0], r[1] or "", r[2] or "", r[3] / (dias / DIAS_MES), dias / DIAS_MES, r[6], r[7]


def honorarios(conn: sqlite3.Connection, minimo_mensual: float = 10_000_000) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Pago mensual esperado de cada contrato de una persona que cobra más del mínimo indicado, con los contratos parecidos que lo sustentan.

    Cada contrato se calcula con un modelo que no lo vio (ni a él ni a los demás del mismo contratista)."""
    todos = list(_personas(conn))
    if len(todos) < MINIMO_EJEMPLOS:
        return {}, _ficha(False, motivo="pocos_datos", aprendio=len(todos))
    import numpy as np
    import scipy.sparse as sp
    from sklearn.feature_extraction.text import HashingVectorizer, TfidfTransformer
    from sklearn.linear_model import Ridge

    azar = random.Random(2)
    revisar = [f for f in todos if f[4] >= minimo_mensual]
    if len(revisar) > 40_000:
        revisar = sorted(revisar, key=lambda f: -f[4])[:40_000]
    filas = azar.sample(todos, 160_000) if len(todos) > 160_000 else todos
    aprendio = len(todos)
    ya = {f[1] for f in filas}
    filas = sorted(filas + [f for f in revisar if f[1] not in ya], key=lambda f: f[0])
    del todos
    y = np.log10([f[4] for f in filas])
    contar = HashingVectorizer(ngram_range=(1, 2), n_features=2**19, alternate_sign=False, norm=None, dtype=np.float32)
    cuentas = contar.transform([texto(f[6], 500) for f in filas])
    a, b = _cortes(len(filas))
    peso = TfidfTransformer(sublinear_tf=True).fit(cuentas[:a])
    T = peso.transform(cuentas).tocsr()
    del cuentas
    # Además del texto: la entidad, el departamento y si es un contrato corto. Nunca quién es la persona.
    otros = HashingVectorizer(n_features=2**15, alternate_sign=False, norm=None, dtype=np.float32, analyzer=lambda f: (
        f"e|{f[2]}", f"d|{f[3]}", f"m|{min(12, math.ceil(f[5]))}")).transform(filas)
    X = sp.hstack([T, otros * 0.5]).tocsr()

    def aprender(donde: Any) -> Any:
        return Ridge(alpha=2.0, solver="lsqr", tol=1e-3).fit(X[donde], y[donde])

    examen = np.array([i for i in range(b, len(filas)) if filas[i][1] in ya])
    error = np.abs(aprender(np.arange(b)).predict(X[examen]) - y[examen])
    margen = float(10 ** np.median(error)) - 1
    ficha = dict(aprendio=aprendio, examen=len(examen), margen=round(margen, 3), dentro_de_dos=round(float((error <= math.log10(2)).mean()), 3),
                 desde=filas[b][0][:10])
    if margen > 0.30 or ficha["dentro_de_dos"] < 0.90:
        return {}, _ficha(False, motivo="no_llego", **ficha)

    # Dos mitades por contratista: cada una se calcula con lo aprendido en la otra.
    mitad = np.array([hash_estable(f[7] or f[1]) % 2 for f in filas])
    altos = np.array([f[4] >= minimo_mensual for f in filas])
    esperado: dict[str, dict[str, Any]] = {}
    for lado in (0, 1):
        otra, mios = np.flatnonzero(mitad != lado), np.flatnonzero((mitad == lado) & altos)
        if not len(mios) or len(otra) < 1_000:
            continue
        p = aprender(otra).predict(X[mios])
        for i, e in zip(mios, p):
            esperado[filas[i][1]] = {"mensual": filas[i][4], "esperado": float(10 ** e), "parecidos": 0, "mediana": None, "alto": None}
        # Los contratos parecidos solo se buscan para los que se salen de lo esperado: es la parte lenta.
        lejos = mios[y[mios] - p >= math.log10(VECES_ESPERADO)]
        S = (T[lejos] @ T[otra].T).tocsr() if len(lejos) else None
        for j, i in enumerate(lejos):
            fila = S.getrow(j)
            vistos: set[str] = set()
            pagos: list[float] = []
            for k in np.argsort(-fila.data)[:80]:
                if fila.data[k] < PARECIDO_MINIMO or len(pagos) >= 25:
                    break
                o = filas[otra[fila.indices[k]]]
                quien = o[7] or o[1]
                if quien not in vistos:  # uno por persona: que alguien tenga diez contratos no lo vuelve lo normal
                    vistos.add(quien)
                    pagos.append(o[4])
            if pagos:
                pagos.sort()
                esperado[filas[i][1]].update(parecidos=len(pagos), mediana=pagos[len(pagos) // 2], alto=pagos[int(len(pagos) * 0.9)])
    return esperado, _ficha(True, revisados=len(esperado), **ficha)


def hash_estable(s: str) -> int:
    import zlib
    return zlib.crc32(s.encode("utf-8"))


# ---------------------------------------------------------------------------
# 3. ¿A este proceso le va a llegar una sola oferta?
# ---------------------------------------------------------------------------

EXIGIDO_OFERENTE = 0.88


class _Historia:
    """Con qué frecuencia hubo un solo oferente, hasta ese momento, en la entidad, en esa entidad y modalidad, y en ese departamento."""

    def __init__(self) -> None:
        self.h: dict[Any, list[int]] = defaultdict(lambda: [0, 0])

    @staticmethod
    def claves(p: dict[str, Any]) -> tuple[Any, ...]:
        return ("e", p["entidad"]), ("m", p["entidad"], p["modalidad"]), ("d", p["departamento"], p["modalidad"])

    def ver(self, p: dict[str, Any]) -> list[float]:
        e, m, d = (self.h[k] if k in self.h else (0, 0) for k in self.claves(p))
        tasa = lambda x: (x[1] + 4) / (x[0] + 8)  # noqa: E731
        return [e[0], tasa(e), m[0], tasa(m), tasa(d)]

    def anotar(self, p: dict[str, Any], solo: bool) -> None:
        for k in self.claves(p):
            self.h[k][0] += 1
            self.h[k][1] += solo


def _modalidad(m: str | None) -> str:
    """El mismo nombre para «Mínima cuantía», «Selección Abreviada de Menor Cuantía (Presentación de oferta)»…"""
    return db.normalize_text(re.sub(r"\(.*?\)", "", m or "")).strip()


def un_oferente(conn: sqlite3.Connection, abiertos: list[dict[str, Any]]) -> tuple[dict[str, float], dict[str, Any]]:
    """Probabilidad de que cada proceso abierto reciba una sola oferta. Solo devuelve las que pasan el umbral que acierta lo exigido."""
    try:
        filas = conn.execute(
            """SELECT p.nombre_entidad, p.departamento, p.modalidad, p.tipo_contrato, p.cuantia, p.fecha_publicacion, p.numero_oferentes,
                      (SELECT c.objeto_del_contrato FROM contratos c WHERE c.proceso_de_compra = p.proceso_de_compra LIMIT 1)
               FROM procesos p WHERE p.numero_oferentes >= 1 AND p.fecha_publicacion IS NOT NULL AND lower(p.modalidad) NOT LIKE 'contrataci%'
               ORDER BY p.fecha_publicacion""").fetchall()
    except sqlite3.OperationalError:  # aún no se han descargado los procesos
        filas = []
    if len(filas) < MINIMO_EJEMPLOS:
        return {}, _ficha(False, motivo="pocos_datos", aprendio=len(filas))
    import numpy as np
    from sklearn.decomposition import TruncatedSVD
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.feature_extraction.text import TfidfVectorizer

    # No se usa el plazo para ofertar: en un proceso abierto la fecha de cierre puede ser la del borrador.
    def proceso(ent: Any, dep: Any, mod: Any, tipo: Any, cuantia: Any, objeto: Any) -> dict[str, Any]:
        return {"entidad": db.normalize_text(ent), "departamento": db.normalize_text(dep), "modalidad": _modalidad(mod), "tipo": db.normalize_text(tipo),
                "cuantia": math.log10(cuantia) if cuantia and cuantia > 0 else math.nan, "texto": texto(objeto, 500)}

    cat: dict[str, dict[str, int]] = {"modalidad": {}, "departamento": {}, "tipo": {}}

    def numeros(p: dict[str, Any], h: _Historia, nuevo: bool) -> list[float]:
        c = []
        for k, d in cat.items():
            if nuevo and p[k] not in d and len(d) < 200:
                d[p[k]] = len(d)
            c.append(d.get(p[k], math.nan))
        return [*c, p["cuantia"], *h.ver(p)]

    h = _Historia()
    P, N = [], []
    y = np.array([r[6] == 1 for r in filas])
    for r, solo in zip(filas, y):
        p = proceso(*r[:5], r[7])
        P.append(p)
        N.append(numeros(p, h, True))
        h.anotar(p, bool(solo))
    a, b = _cortes(len(P))
    vec = TfidfVectorizer(min_df=5, max_features=60_000, sublinear_tf=True, dtype=np.float32).fit(p["texto"] for p in P[:a])
    M = vec.transform(p["texto"] for p in P)
    svd = TruncatedSVD(max(1, min(60, M.shape[1] - 1)), random_state=1, n_iter=3).fit(M[:a])
    X = np.hstack([np.array(N, float), svd.transform(M)])

    def aprender(hasta: int) -> Any:
        return HistGradientBoostingClassifier(max_iter=220, learning_rate=0.06, max_leaf_nodes=48, min_samples_leaf=40, max_features=0.5,
                                              categorical_features=[0, 1, 2], random_state=1).fit(X[:hasta], y[:hasta])

    m = aprender(a)
    u = _umbral(m.predict_proba(X[a:b])[:, 1], y[a:b], EXIGIDO_OFERENTE, 60, (0.75, 0.8, 0.85, 0.9, 0.95))
    s = m.predict_proba(X[b:])[:, 1] >= (u or 2)
    acierto = float(y[b:][s].mean()) if s.any() else 0.0
    ficha = dict(aprendio=len(P), examen=len(P) - b, casos=int(s.sum()), acierto=round(acierto, 3), sin_modelo=round(float(y[b:].mean()), 3),
                 desde=filas[b][5][:10], umbral=u)
    if u is None or acierto < EXIGIDO_OFERENTE - 0.04:
        return {}, _ficha(False, motivo="no_llego", **ficha)
    if not abiertos:
        return {}, _ficha(True, senales=0, **ficha)
    m = aprender(len(P))
    A = [proceso(f["entidad"], f["departamento"], f["modalidad"], f["tipo_contrato"], f["cuantia"], f["descripcion"])
         for f in abiertos]
    q = m.predict_proba(np.hstack([np.array([numeros(p, h, False) for p in A], float), svd.transform(vec.transform(p["texto"] for p in A))]))[:, 1]
    conocidas = cat["modalidad"]
    out = {f["id_proceso"]: float(x) for f, p, x in zip(abiertos, A, q) if x >= u and p["modalidad"] in conocidas}
    return out, _ficha(True, senales=len(out), **ficha)


if __name__ == "__main__":  # python backend/aprendizaje.py: cuánto acierta cada modelo con la base local
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    con = db.connect(db.resolve_db_path())
    for nombre, fn in (("objetos", objetos_que_no_corresponden), ("honorarios", honorarios), ("un_oferente", lambda c: un_oferente(c, []))):
        t0 = time.time()
        print(nombre, json.dumps(fn(con)[1], ensure_ascii=False), f"{time.time() - t0:.0f} s")
