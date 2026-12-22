"""
expediente.py — Expediente en vivo de un contrato desde los datos abiertos de SECOP II.

Al abrir un contrato, consulta en datos.gov.co lo que la base local no guarda y arma:

  * una LÍNEA DE TIEMPO (publicación, cierre de ofertas, adjudicación, firma, garantía,
    inicio, suspensiones, modificaciones, última entrega registrada, fin previsto), con los
    días entre cada paso;
  * SEÑALES con su base legal (legal.SENALES_EXPEDIENTE): sin supervisor, sin garantía,
    entregas con retraso, proceso que casi nadie vio, ventana corta y oferente único (si la
    base local no las tiene ya como alerta R15), sin fecha de inicio y dependencia del
    proveedor (solo contexto);
  * los ANTECEDENTES del contratista en los registros de sanciones (registros.py), si están
    descargados.

Fuentes (Socrata, datos.gov.co): jbjy-vk9h contratos, p6dx-8zbt procesos, gjp9-cutm garantías,
mfmm-jqmq ejecución, u8cx-r425 modificaciones, u99c-7mfm suspensiones.

El resultado se guarda en la tabla `expedientes` (VIGIA_EXPEDIENTE_HORAS, 12 por defecto) para
no consultar SECOP cada vez y para que la denuncia pueda usarlo sin conexión.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

import db
import registros
from legal import SENALES_EXPEDIENTE

log = logging.getLogger("vigia.expediente")

BASE = "https://www.datos.gov.co/resource"
HORAS_CACHE = float(os.environ.get("VIGIA_EXPEDIENTE_HORAS", "12"))
COMPETITIVAS = ("licitación", "licitacion", "selección abreviada", "seleccion abreviada", "concurso de méritos",
                "concurso de meritos", "subasta")
_NO_DEFINIDO = {"", "no definido", "no aplica", "n/a", "na", "ninguno", "sin definir", "none", "null"}

Abrir = Callable[[str], Any]


def init_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS expedientes (
               id_contrato TEXT PRIMARY KEY,
               datos TEXT NOT NULL,
               actualizado TEXT NOT NULL
           )"""
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Consultas a datos.gov.co
# ---------------------------------------------------------------------------

def _abrir_por_defecto(url: str) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "VigiaAnticorrupcion/2.0"})
    return urllib.request.urlopen(req, timeout=60)


def _consulta(abrir: Abrir, dataset: str, **params: Any) -> list[dict[str, Any]]:
    q = urllib.parse.urlencode({f"${k}": v for k, v in params.items()})
    with abrir(f"{BASE}/{dataset}.json?{q}") as resp:
        return json.loads(resp.read().decode("utf-8"))


def _lit(v: str) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def descargar(id_contrato: str, abrir: Abrir | None = None) -> dict[str, Any]:
    """Trae de SECOP II todo lo del contrato. Cada fuente que falle queda en «errores» sin tumbar las demás."""
    abrir = abrir or _abrir_por_defecto
    out: dict[str, Any] = {"errores": {}}
    try:
        filas = _consulta(abrir, "jbjy-vk9h", where=f"id_contrato={_lit(id_contrato)}", limit=1)
    except Exception as exc:  # noqa: BLE001
        out["errores"]["contrato"] = str(exc)
        filas = []
    c = out["contrato"] = filas[0] if filas else None
    consultas: dict[str, Callable[[], list[dict[str, Any]]]] = {
        "garantias": lambda: _consulta(abrir, "gjp9-cutm", where=f"id_contrato={_lit(id_contrato)}", limit=200),
        "ejecucion": lambda: _consulta(abrir, "mfmm-jqmq", where=f"identificadorcontrato={_lit(id_contrato)}", limit=1000),
        "modificaciones": lambda: _consulta(
            abrir, "u8cx-r425", where=f"id_contrato={_lit(id_contrato)}",
            select="fecha_de_aprobacion,dias_extendidos,estado_modificacion,proposito_modificacion", limit=500),
        "suspensiones": lambda: _consulta(abrir, "u99c-7mfm", where=f"id_contrato={_lit(id_contrato)}", limit=200),
    }
    if c and c.get("proceso_de_compra"):
        consultas["procesos"] = lambda: _consulta(
            abrir, "p6dx-8zbt", where=f"id_del_portafolio={_lit(c['proceso_de_compra'])}", limit=50)
    if c and c.get("documento_proveedor"):
        consultas["proveedor"] = lambda: _consulta(
            abrir, "jbjy-vk9h", where=f"documento_proveedor={_lit(c['documento_proveedor'])}",
            select="nombre_entidad, count(*) as n, sum(valor_del_contrato) as valor", group="nombre_entidad",
            order="valor DESC", limit=50)
    with ThreadPoolExecutor(max_workers=len(consultas)) as ex:
        futuros = {k: ex.submit(f) for k, f in consultas.items()}
        for k, fut in futuros.items():
            try:
                out[k] = fut.result()
            except Exception as exc:  # noqa: BLE001
                out[k] = None
                out["errores"][k] = str(exc)
    return out


# ---------------------------------------------------------------------------
# Análisis
# ---------------------------------------------------------------------------

def _d(v: Any) -> date | None:
    s = str(v or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _f(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _vacio(v: Any) -> bool:
    return str(v or "").strip().lower() in _NO_DEFINIDO


def _money(v: Any) -> str:
    return f"${_f(v):,.0f}".replace(",", ".")


def _proceso(procesos: list[dict[str, Any]] | None, id_contrato: str) -> dict[str, Any] | None:
    """Del portafolio, la fase que terminó en este contrato (o la adjudicada, o la última)."""
    if not procesos:
        return None
    for p in procesos:
        if p.get("id_contrato") == id_contrato:
            return p
    adjudicados = [p for p in procesos if str(p.get("adjudicado", "")).lower() in ("si", "sí")]
    return max(adjudicados or procesos, key=lambda p: str(p.get("fecha_de_publicacion_del") or ""))


def analizar(datos: dict[str, Any], id_contrato: str, hoy: date | None = None,
             alertas_locales: set[str] | None = None, antecedentes: dict[str, Any] | None = None) -> dict[str, Any]:
    hoy = hoy or date.today()
    alertas_locales = alertas_locales or set()
    c = datos.get("contrato") or {}
    p = _proceso(datos.get("procesos"), id_contrato) or {}
    # Cada fase del proceso (borrador, manifestación de interés, ofertas) es una fila: se publicó en la fecha más antigua.
    publicado = min((str(x["fecha_de_publicacion_del"]) for x in datos.get("procesos") or [] if x.get("fecha_de_publicacion_del")), default=None)
    modalidad = str(c.get("modalidad_de_contratacion") or p.get("modalidad_de_contratacion") or "")
    mod_l = modalidad.lower()
    competitiva = any(k in mod_l for k in COMPETITIVAS)
    minima = "mínima" in mod_l or "minima" in mod_l
    directa = "directa" in mod_l or "régimen especial" in mod_l or "regimen especial" in mod_l
    justificacion = str(c.get("justificacion_modalidad_de") or "").lower()
    valor = _f(c.get("valor_del_contrato"))
    estado = str(c.get("estado_contrato") or "").lower()
    vigente = estado not in ("borrador", "cancelado", "suspendido") and not estado.startswith("cancel")

    # ---- línea de tiempo ------------------------------------------------
    eventos: list[dict[str, Any]] = []

    def ev(fecha: Any, evento: str, detalle: str = "", alerta: bool = False) -> None:
        d = _d(fecha)
        if d:
            eventos.append({"fecha": d.isoformat(), "evento": evento, "detalle": detalle, "alerta": alerta})

    ev(publicado, "Proceso publicado",
       f"{p.get('visualizaciones_del')} visualizaciones" if p.get("visualizaciones_del") not in (None, "") else "")
    if competitiva or minima:
        ev(p.get("fecha_de_recepcion_de"), "Cierre de ofertas",
           f"{p.get('proveedores_unicos_con')} oferente(s)" if p.get("proveedores_unicos_con") not in (None, "") else "")
    ev(p.get("fecha_adjudicacion"), "Adjudicado")
    firma, inicio, fin = _d(c.get("fecha_de_firma")), _d(c.get("fecha_de_inicio_del_contrato")), _d(c.get("fecha_de_fin_del_contrato"))
    ev(firma, "Firma")
    garantias = datos.get("garantias") or []
    fechas_gar = sorted(d for d in (_d(g.get("fechadecreacionpoliza") or g.get("fecha_de_creacion")) for g in garantias) if d)
    if fechas_gar:
        ev(fechas_gar[0], "Garantía registrada", f"{len({g.get('numeropoliza') for g in garantias})} póliza(s)")
    ev(inicio, "Inicio", "antes de la firma" if inicio and firma and inicio < firma else "",
       alerta=bool(inicio and firma and inicio < firma))
    for s in datos.get("suspensiones") or []:
        tipo = str(s.get("tipo") or "").strip()
        reanuda = "reanud" in tipo.lower()
        ev(s.get("fecha_de_aprobacion") or s.get("fecha_de_creacion"), "Se reanudó" if reanuda else "Suspensión",
           "" if reanuda or tipo.lower().startswith("suspensi") else tipo[:80])
    mods = [m for m in datos.get("modificaciones") or [] if _d(m.get("fecha_de_aprobacion"))]
    if mods:
        ultima = max(mods, key=lambda m: m["fecha_de_aprobacion"])
        ev(ultima["fecha_de_aprobacion"], "Última modificación", f"{len(mods)} modificación(es) en total")
    entregas = datos.get("ejecucion") or []
    reales = sorted(d for d in (_d(e.get("fechadeentregareal")) for e in entregas) if d and d <= hoy)
    if reales:
        ev(reales[-1], "Última entrega o avance registrado", f"{len(reales)} registro(s) de ejecución")
    if fin:
        eventos.append({"fecha": fin.isoformat(), "evento": "Fin previsto", "detalle": "", "alerta": False})
    ev(c.get("fecha_fin_liquidacion"), "Plazo para liquidar")
    eventos.sort(key=lambda e: e["fecha"])
    anterior = None
    for e in eventos:
        d = date.fromisoformat(e["fecha"])
        e["futuro"] = d > hoy
        e["dias_desde_anterior"] = (d - anterior).days if anterior else None
        anterior = d

    # ---- señales --------------------------------------------------------
    senales: list[dict[str, Any]] = []

    def senal(clave: str, severidad: str, detalle: str) -> None:
        base = SENALES_EXPEDIENTE[clave]
        senales.append({"clave": clave, "titulo": base["titulo"], "severidad": severidad, "detalle": detalle,
                        "explicacion": base["explicacion"], "normas": base["normas"], "pregunta": base["pregunta"]})

    if c and vigente and firma and firma <= hoy:
        if _vacio(c.get("nombre_supervisor")) and _vacio(c.get("n_mero_de_documento_supervisor")):
            senal("SIN_SUPERVISOR", "media" if valor >= 100_000_000 else "baja",
                  f"El contrato por {_money(valor)} no tiene supervisor registrado en SECOP II.")
        # Recién firmado puede que la póliza aún no esté cargada: se mira después de 15 días o si ya inició.
        if datos.get("garantias") == [] and valor > 0 and ((hoy - firma).days > 15 or inicio):
            exentas = ("interadministrativ" in justificacion or "empréstito" in justificacion
                       or "credito" in justificacion or "crédito" in justificacion)
            if competitiva and not exentas:
                senal("SIN_GARANTIA", "media",
                      f"Contrato de {modalidad} por {_money(valor)} sin pólizas registradas en SECOP II, aunque en esta "
                      "modalidad la garantía de cumplimiento es obligatoria.")
            elif (directa or minima) and not exentas and valor >= 200_000_000:
                senal("SIN_GARANTIA", "baja",
                      f"Contrato de {modalidad} por {_money(valor)} sin pólizas registradas. En esta modalidad la ley no "
                      "la exige siempre, pero los estudios previos deben justificar no pedirla.")
        if not inicio and (hoy - firma).days > 30 and "cerrado" not in estado and "terminado" not in estado:
            senal("SIN_INICIO", "baja", f"Firmado el {firma.isoformat()} y sin fecha de inicio registrada {(hoy - firma).days} días después.")

    vencidas = [e for e in entregas if (_d(e.get("fechadeentregaesperada")) or hoy) < hoy]
    tarde = [e for e in vencidas if not _d(e.get("fechadeentregareal"))
             or _d(e.get("fechadeentregareal")) > _d(e.get("fechadeentregaesperada")) + timedelta(days=1)]
    if len(tarde) >= 2 and len(tarde) / max(len(vencidas), 1) >= 0.3:
        senal("ENTREGAS_RETRASADAS", "media" if len(tarde) / len(vencidas) >= 0.5 else "baja",
              f"{len(tarde)} de {len(vencidas)} entregas o avances ya vencidos se registraron tarde o no se han registrado.")

    if p and (competitiva or minima):
        vis = p.get("visualizaciones_del")
        try:
            vis_n = int(float(vis)) if vis not in (None, "") else None
        except ValueError:
            vis_n = None
        if vis_n is not None and vis_n < 10:
            senal("POCAS_VISUALIZACIONES", "baja",
                  "Nadie vio el proceso publicado en SECOP II." if vis_n == 0 else f"El proceso solo tuvo {vis_n} visualizaciones en SECOP II.")
        if "R15_VENTANA_LICITACION_CORTA" not in alertas_locales:
            dp, dc = _d(publicado), _d(p.get("fecha_de_recepcion_de"))
            if dp and dc and dc >= dp:
                dias = (dc - dp).days
                if dias < 1:
                    senal("VENTANA_CORTA", "media", "El proceso se publicó y cerró el mismo día.")
                elif dias <= 3 and not minima:
                    senal("VENTANA_CORTA", "media", f"Solo {dias} día(s) entre la primera publicación ({dp}) y el cierre de ofertas ({dc}).")
        if "R15_OFERENTE_UNICO" not in alertas_locales and str(p.get("proveedores_unicos_con")) == "1" and valor > 10_000_000:
            senal("OFERENTE_UNICO", "baja", f"Solo un proveedor presentó oferta en un proceso de {modalidad} por {_money(valor)}.")

    prov = datos.get("proveedor") or []
    contexto_proveedor = None
    if prov and c:
        total = sum(_f(x.get("valor")) for x in prov)
        n_total = sum(int(_f(x.get("n"))) for x in prov)
        aqui = next((x for x in prov if x.get("nombre_entidad") == c.get("nombre_entidad")), None)
        if total > 0 and aqui:
            share = _f(aqui.get("valor")) / total
            contexto_proveedor = {"entidades": len(prov), "contratos": n_total, "valor_total": total,
                                  "contratos_con_esta_entidad": int(_f(aqui.get("n"))), "porcentaje_de_esta_entidad": round(share * 100, 1)}
            if share >= 0.8 and int(_f(aqui.get("n"))) >= 5 and len(prov) > 1:
                senal("DEPENDENCIA_PROVEEDOR", "info",
                      f"{int(_f(aqui.get('n')))} contratos con esta entidad: de ella viene el {share:.0%} de lo que el proveedor ha "
                      f"recibido en SECOP II, donde le han contratado {len(prov)} entidades.")

    orden = {"alta": 0, "media": 1, "baja": 2, "info": 3}
    senales.sort(key=lambda s: orden.get(s["severidad"], 4))
    url = c.get("urlproceso")
    if isinstance(url, dict):
        url = url.get("url")
    return {
        "id_contrato": id_contrato,
        "encontrado": bool(c),
        "linea_tiempo": eventos,
        "senales": senales,
        "proceso": {k: p.get(k) for k in ("id_del_proceso", "visualizaciones_del", "proveedores_invitados",
                                          "proveedores_unicos_con", "respuestas_al_procedimiento", "estado_del_procedimiento")} if p else None,
        "supervisor": None if _vacio(c.get("nombre_supervisor")) else c.get("nombre_supervisor"),
        "garantias": [{k: g.get(k) for k in ("tipopoliza", "aseguradora", "valor", "estado", "fechafinpoliza")} for g in garantias][:20],
        "entregas": {"total": len(entregas), "vencidas": len(vencidas), "tarde": len(tarde)},
        "proveedor": contexto_proveedor,
        "antecedentes": antecedentes or {"siri": [], "multas": []},
        "url": url,
        "errores": datos.get("errores") or {},
        "fuentes": ["https://www.datos.gov.co/d/jbjy-vk9h", "https://www.datos.gov.co/d/p6dx-8zbt",
                    "https://www.datos.gov.co/d/gjp9-cutm", "https://www.datos.gov.co/d/mfmm-jqmq",
                    "https://www.datos.gov.co/d/u8cx-r425", "https://www.datos.gov.co/d/u99c-7mfm"],
    }


# ---------------------------------------------------------------------------
# Punto de entrada con caché
# ---------------------------------------------------------------------------

# En la versión pública la base no se puede escribir: las últimas consultas se recuerdan solo mientras el servidor está encendido.
_RECIENTES: OrderedDict[str, tuple[str, str]] = OrderedDict()
MAX_RECIENTES = 300


def guardado(conn: sqlite3.Connection, id_contrato: str) -> dict[str, Any] | None:
    if db.SOLO_LECTURA:
        r = _RECIENTES.get(id_contrato)
    else:
        init_tables(conn)
        r = conn.execute("SELECT datos, actualizado FROM expedientes WHERE id_contrato = ?", (id_contrato,)).fetchone()
    if not r:
        return None
    out = json.loads(r[0])
    out["actualizado"] = r[1]
    return out


def obtener(conn: sqlite3.Connection, id_contrato: str, refrescar: bool = False, abrir: Abrir | None = None,
            hoy: date | None = None) -> dict[str, Any]:
    previo = guardado(conn, id_contrato)
    ahora = datetime.now(timezone.utc).replace(tzinfo=None)
    if previo and not refrescar and datetime.fromisoformat(previo["actualizado"]) > ahora - timedelta(hours=HORAS_CACHE):
        previo["en_cache"] = True
        return previo
    datos = descargar(id_contrato, abrir)
    if not datos.get("contrato") and datos["errores"]:
        if previo:
            previo.update(en_cache=True, aviso="SECOP II no respondió; se muestra la última consulta guardada.")
            return previo
        raise ConnectionError("No se pudo consultar SECOP II: " + "; ".join(f"{k}: {v}" for k, v in datos["errores"].items()))
    alertas = {r[0] for r in conn.execute("SELECT rule_id FROM alertas WHERE id_contrato = ?", (id_contrato,))} \
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alertas'").fetchone() else set()
    c = datos.get("contrato") or {}
    ant = registros.antecedentes(conn, c.get("documento_proveedor"))
    rep = registros.antecedentes(conn, c.get("identificaci_n_representante_legal"))
    if rep["siri"] or rep["multas"]:
        ant = {"siri": ant["siri"] + [dict(x, de="representante legal") for x in rep["siri"]], "multas": ant["multas"]}
    res = analizar(datos, id_contrato, hoy=hoy, alertas_locales=alertas, antecedentes=ant)
    actualizado = ahora.isoformat(timespec="seconds")
    if db.SOLO_LECTURA:
        _RECIENTES[id_contrato] = (json.dumps(res, ensure_ascii=False), actualizado)
        while len(_RECIENTES) > MAX_RECIENTES:
            _RECIENTES.popitem(last=False)
    else:
        conn.execute("INSERT OR REPLACE INTO expedientes (id_contrato, datos, actualizado) VALUES (?, ?, ?)",
                     (id_contrato, json.dumps(res, ensure_ascii=False), actualizado))
        conn.commit()
    res["actualizado"] = actualizado
    res["en_cache"] = False
    return res
