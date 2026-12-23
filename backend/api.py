#!/usr/bin/env python3
"""
api.py
------
API REST (FastAPI) de Vigía: estadísticas de contratación SECOP II, motor
automático de irregularidades, priorización y exportación.

USO
---
    uvicorn api:app --reload --port 8001      (desde la carpeta backend/)

Variables de entorno:
    SECOP_DB_PATH          Ruta de la base SQLite (por defecto backend/secop.db)
    SECOP_KEY_ID / _SECRET Credenciales de Socrata (opcionales, más cuota)
    VIGIA_AUTO_SYNC_HOURS  Cada cuántas horas descargar y analizar contratos
                           nuevos automáticamente (por defecto 6; 0 = apagado)
    VIGIA_INITIAL_DAYS     Días a descargar si la base está vacía (por defecto 30)
    VIGIA_CORS_ORIGENES    Orígenes web extra que pueden usar la API (separados por coma; * = cualquiera)
    VIGIA_RULES_CONFIG     JSON para activar/desactivar o recalibrar reglas
    ANTHROPIC_API_KEY      (Opcional) activa el análisis profundo de documentos con IA
    VIGIA_IA_MODELO        Modelo de IA (por defecto claude-opus-5-5)

Documentación interactiva: http://127.0.0.1:8001/docs
"""

from __future__ import annotations

import gzip
import ipaddress
import json
import logging
import os
import re
import sqlite3
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from contextlib import asynccontextmanager, contextmanager
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit

BACKEND_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR.parent))

import config_local  # noqa: E402

config_local.cargar()  # claves guardadas en .env (antes de leer la configuración)

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.concurrency import run_in_threadpool  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from pydantic import BaseModel  # noqa: E402

import abiertos  # noqa: E402
import al_dia  # noqa: E402
import aprendizaje  # noqa: E402
import capturas  # noqa: E402
import casos  # noqa: E402
import comparador  # noqa: E402
import cuentas  # noqa: E402
import db  # noqa: E402
import denuncia  # noqa: E402
import docgen  # noqa: E402
import escalamiento  # noqa: E402
import expediente  # noqa: E402
import fichas  # noqa: E402
import importer  # noqa: E402
import ingest_procesos  # noqa: E402
import lote as lote_mod  # noqa: E402
import mantenimiento  # noqa: E402
import registros  # noqa: E402
import reports  # noqa: E402
import revision  # noqa: E402
import ocr  # noqa: E402
import publico  # noqa: E402
import revision_gratis  # noqa: E402
import revision_ia  # noqa: E402
import ruta  # noqa: E402
import secop_docs  # noqa: E402
import seguimiento  # noqa: E402
import vigilados  # noqa: E402
from irregularity_engine import RULES, SIN_ERRORES_DE_VALOR, VALOR_SEGURO, IrregularityEngine  # noqa: E402
from legal import LEGAL, SENCILLO  # noqa: E402

log = logging.getLogger("vigia.api")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

DB_PATH = db.resolve_db_path()
irregularity_engine = IrregularityEngine(DB_PATH)

AUTO_SYNC_HOURS = float(os.environ.get("VIGIA_AUTO_SYNC_HOURS", "6"))
INITIAL_DAYS = int(os.environ.get("VIGIA_INITIAL_DAYS", "30"))

@asynccontextmanager
async def lifespan(_app: FastAPI):
    if publico.ACTIVO:  # la base viene lista y no se puede escribir
        yield
        return
    with get_db() as conn:
        db.init_schema(conn)
        revision.init_tables(conn)
        seguimiento.init_tables(conn)
        registros.init_tables(conn)
        expediente.init_tables(conn)
        abiertos.init_tables(conn)
        al_dia.init_tables(conn)
        vigilados.init_tables(conn)
    if os.environ.get("VIGIA_DISABLE_BACKGROUND") != "1":
        threading.Thread(target=_auto_sync_loop, daemon=True).start()
    yield


_SIN_DOCS = {"docs_url": None, "redoc_url": None, "openapi_url": None} if publico.ACTIVO else {}
app = FastAPI(title="SECOP Vigía API", version="0.4.0", lifespan=lifespan, **_SIN_DOCS)

# En tu computador solo pueden usar la API las páginas abiertas desde el mismo computador: así un sitio cualquiera que
# visites no puede leer tus notas ni cambiar nada. En un servidor en la nube (Render define PORT) el frontend puede estar en
# otro dominio, así que se permite cualquiera, salvo que se indiquen con VIGIA_CORS_ORIGENES.
_LOCAL = r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$"
_ORIGENES = [o.strip().rstrip("/") for o in os.environ.get("VIGIA_CORS_ORIGENES", "*" if os.environ.get("PORT") else "").split(",") if o.strip()]
if not publico.ACTIVO:  # en internet solo la usa su propia página, y de los permisos se encarga publico.Puerta
    app.add_middleware(CORSMiddleware, allow_origins=_ORIGENES, allow_origin_regex=_LOCAL, allow_methods=["*"], allow_headers=["*"])


def _direccion_ajena(host: str) -> bool:
    """Un sitio de internet puede hacer que su propio nombre apunte a tu computador y así leer Vigía como si fuera él (DNS rebinding).
    Por eso aquí solo se atiende por «localhost», por una dirección IP o por los nombres que se hayan autorizado."""
    nombre = (urlsplit("//" + host).hostname or "") if host else ""
    if "." not in nombre or nombre.endswith((".localhost", ".local")) or "*" in _ORIGENES:
        return False
    try:
        ipaddress.ip_address(nombre)
        return False
    except ValueError:
        return nombre not in {*os.environ.get("VIGIA_HOSTS_LOCALES", "").lower().split(","), *(urlsplit(o).hostname for o in _ORIGENES)}


async def solo_origenes_propios(request: Request, call_next: Callable) -> Response:
    """Rechaza cambios pedidos desde otra página web (el navegador los envía aunque CORS impida leer la respuesta)."""
    if _direccion_ajena(request.headers.get("host") or ""):
        return Response('{"detail":"Abre Vigía con la dirección http://127.0.0.1 que aparece al encenderla."}', status_code=403, media_type="application/json")
    origen = (request.headers.get("origin") or "").rstrip("/")
    if request.method in ("POST", "PUT", "DELETE", "PATCH") and origen and "*" not in _ORIGENES:
        mismo = origen.split("://", 1)[-1] == request.headers.get("host")
        if not (mismo or origen in _ORIGENES or re.match(_LOCAL, origen)):
            return Response('{"detail":"Esta acción solo se puede hacer desde la página de Vigía."}', status_code=403, media_type="application/json")
    return await call_next(request)


if not publico.ACTIVO:
    app.middleware("http")(solo_origenes_propios)


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    conn = db.connect(DB_PATH)
    visita = publico.visitante.get()  # versión pública: el seguimiento que envió el navegador de quien pregunta
    try:
        if visita:
            visita.cargar(conn)
        yield conn
        conn.commit()
        if visita:
            visita.leer(conn)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Trabajos en segundo plano (ingesta / importación + escaneo)
# ---------------------------------------------------------------------------

class JobManager:
    """Ejecuta un trabajo pesado a la vez y expone su progreso."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.current: dict[str, Any] = {"status": "idle"}
        self.history: list[dict[str, Any]] = []

    def busy(self) -> bool:
        return self.current.get("status") == "running"

    def start(self, kind: str, fn: Callable[[dict[str, Any]], dict[str, Any]], **meta: Any) -> dict[str, Any]:
        with self._lock:
            if self.busy():
                return {"status": "busy", "job": self.current}
            job = {"id": int(time.time() * 1000), "kind": kind, "status": "running", "step": "iniciando",
                   "started_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(), "meta": meta}
            self.current = job

        def runner() -> None:
            try:
                job["result"] = fn(job)
                job["status"] = "ok"
            except Exception as exc:  # noqa: BLE001
                log.error("Trabajo %s falló: %s\n%s", kind, exc, traceback.format_exc())
                job["status"] = "error"
                job["error"] = str(exc)
            finally:
                job["finished_at"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
                job["step"] = "terminado"
                self.history = ([dict(job)] + self.history)[:20]

        threading.Thread(target=runner, daemon=True).start()
        return {"status": "started", "job": job}

    def snapshot(self) -> dict[str, Any]:
        job = dict(self.current)
        if job.get("status") == "running" and job.get("step") == "analizando":
            job["scan_progress"] = irregularity_engine.progress
        return job


jobs = JobManager()


def _ingest_and_scan(lookback_days: int, departamento: str | None = None) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def work(job: dict[str, Any]) -> dict[str, Any]:
        import main  # ingesta SECOP (raíz del proyecto)

        job["step"] = "descargando"
        job["descargados"] = 0

        def progress(total: int) -> None:
            job["descargados"] = total

        downloaded = main.run_ingest(
            dataset_id=main.DEFAULT_DATASET_ID,
            since=None,
            departamento=departamento,
            key_id=os.environ.get("SECOP_KEY_ID"),
            key_secret=os.environ.get("SECOP_KEY_SECRET"),
            db_path=DB_PATH,
            default_lookback_days=lookback_days,
            progress_cb=progress,
        )
        cambios = _poner_al_dia(job)
        procesos = _actualizar_procesos(job)
        _actualizar_registros(job)
        job["step"] = "analizando"
        scan = irregularity_engine.run_full_scan()
        _actualizar_abiertos(job)
        return {"descargados": downloaded, "al_dia": cambios, "procesos": procesos, "scan": scan, "novedades": _calcular_novedades()}

    return work


def _poner_al_dia(job: dict[str, Any]) -> dict[str, Any] | None:
    """Contratos ya guardados que cambiaron (adiciones, prórrogas) y los que se publicaron tarde. Si falla, el escaneo sigue."""
    if os.environ.get("VIGIA_AL_DIA", "1") == "0":
        return None
    job["step"] = "cambios"
    job["cambios"] = {"hechos": 0, "total": 0}

    def progreso(hechos: int, total: int) -> None:
        job["cambios"] = {"hechos": hechos, "total": total}

    try:
        with get_db() as conn:
            return al_dia.poner_al_dia(conn, progreso=progreso)
    except Exception as exc:  # noqa: BLE001
        log.warning("No se pudieron revisar los contratos modificados: %s", exc)
        job["aviso_cambios"] = str(exc)
    return None


def _actualizar_abiertos(job: dict[str, Any]) -> None:
    """Procesos que se pueden vigilar antes de que se adjudiquen. Si falla, lo demás queda bien."""
    if os.environ.get("VIGIA_ABIERTOS", "1") == "0":
        return
    job["step"] = "procesos abiertos"
    try:
        with get_db() as conn:
            abiertos.actualizar(conn)
    except Exception as exc:  # noqa: BLE001
        log.warning("No se pudieron descargar los procesos abiertos: %s", exc)
        job["aviso_abiertos"] = str(exc)


def _calcular_novedades() -> int:
    """Lo nuevo de cada vigilado. Nunca interrumpe el trabajo que lo llama."""
    try:
        with get_db() as conn:
            return vigilados.calcular(conn)
    except Exception as exc:  # noqa: BLE001
        log.warning("No se pudieron calcular las novedades: %s", exc)
        return 0


def _actualizar_procesos(job: dict[str, Any]) -> dict[str, Any] | None:
    """Procesos de licitación (fechas y oferentes) de los contratos que aún no los tienen, para la
    regla R15. Solo los de convocatoria pública. Si falla, el escaneo sigue."""
    if os.environ.get("VIGIA_PROCESOS", "1") == "0":
        return None
    job["step"] = "procesos"
    job["procesos"] = {"hechos": 0, "total": 0}

    def progreso(hechos: int, total: int) -> None:
        job["procesos"] = {"hechos": hechos, "total": total}

    try:
        ingest_procesos.DB_PATH = DB_PATH  # la misma base que usa la API
        return ingest_procesos.ingest_contratos(progreso=progreso, silencioso=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("No se pudieron descargar los procesos de licitación: %s", exc)
        job["aviso_procesos"] = str(exc)
    return None


def _actualizar_registros(job: dict[str, Any], forzar: bool = False) -> dict[str, Any] | None:
    """Sanciones de la Procuraduría (SIRI) y multas SECOP para las reglas R21 y R22. Si falla, el escaneo sigue."""
    if os.environ.get("VIGIA_REGISTROS", "1") == "0":
        return None
    job["step"] = "registros de sanciones"
    try:
        with get_db() as conn:
            if forzar or registros.desactualizado(conn, "siri") or registros.desactualizado(conn, "multas"):
                return registros.actualizar(conn, forzar=forzar)
    except Exception as exc:  # noqa: BLE001
        log.warning("No se pudieron actualizar los registros de sanciones: %s", exc)
        job["aviso_registros"] = str(exc)
    return None


def _registros_y_escaneo(job: dict[str, Any]) -> dict[str, Any]:
    res = _actualizar_registros(job, forzar=True)
    if job.get("aviso_registros"):
        raise RuntimeError(job["aviso_registros"])
    job["step"] = "analizando"
    scan = irregularity_engine.run_full_scan()
    return {"registros": res, "scan": scan, "novedades": _calcular_novedades()}


def _scan_only(job: dict[str, Any]) -> dict[str, Any]:
    job["step"] = "analizando"
    scan = irregularity_engine.run_full_scan()
    return {"scan": scan, "novedades": _calcular_novedades()}


def _auto_sync_loop() -> None:
    """Sincroniza SECOP y re-analiza periódicamente, sin intervención."""
    # Primera vez: si la base está vacía, sembrarla.
    try:
        with get_db() as conn:
            count = conn.execute("SELECT COUNT(*) FROM contratos").fetchone()[0]
            scanned = conn.execute("SELECT COUNT(*) FROM scan_runs WHERE status='ok'").fetchone()[0]
            ultima = conn.execute("SELECT MAX(last_run_at) FROM ingest_state WHERE dataset_id NOT LIKE '%:%'").fetchone()[0]
        if count == 0:
            log.info("Base vacía: descargando los últimos %s días de SECOP II…", INITIAL_DAYS)
            jobs.start("sync_inicial", _ingest_and_scan(INITIAL_DAYS))
        elif scanned == 0:
            jobs.start("escaneo_inicial", _scan_only)
        elif AUTO_SYNC_HOURS > 0 and mantenimiento._horas(ultima) > AUTO_SYNC_HOURS:
            # Quien apaga el computador todos los días nunca llegaba a las 6 horas: se actualiza al abrir si hace falta.
            log.info("La última descarga fue hace más de %g horas: actualizando…", AUTO_SYNC_HOURS)
            jobs.start("sync_automatica", _ingest_and_scan(INITIAL_DAYS))
    except Exception as exc:  # noqa: BLE001
        log.warning("Sincronización inicial no ejecutada: %s", exc)

    if AUTO_SYNC_HOURS <= 0:
        return
    while True:
        time.sleep(AUTO_SYNC_HOURS * 3600)
        if not jobs.busy():
            log.info("⏱️ Sincronización automática programada")
            jobs.start("sync_automatica", _ingest_and_scan(INITIAL_DAYS))




# ---------------------------------------------------------------------------
# Filtros
# ---------------------------------------------------------------------------

def _build_where_clause(
    q: str | None = None,
    departamento: str | None = None,
    municipio: str | None = None,
    modalidad: str | None = None,
    fecha_inicio: str | None = None,
    fecha_fin: str | None = None,
    extra_conditions: list[str] | None = None,
) -> tuple[str, list[Any]]:
    """Construye el WHERE sobre la tabla `contratos` con alias `c`."""
    where: list[str] = list(extra_conditions or [])
    params: list[Any] = []
    if q:
        q = q.strip()
        if publico.ACTIVO:
            texto_sql, texto_params = publico.busqueda(q)
            where.append(texto_sql)
            params.extend(texto_params)
        else:
            texto_sql, texto_params = db.filtro_texto(["c.nombre_entidad", "c.proveedor_adjudicado", "c.objeto_del_contrato"], q)
            where.append(f"({texto_sql} OR c.documento_proveedor = ? OR c.nit_entidad = ? OR c.id_contrato = ? OR c.proveedor_key = ?)")
            params.extend([*texto_params, q, q, q, q])
    if departamento:
        where.append("c.departamento = ?")
        params.append(departamento)
    if municipio:
        where.append("c.municipio = ?")
        params.append(municipio)
    if modalidad:
        where.append("c.modalidad_de_contratacion = ?")
        params.append(modalidad)
    if fecha_inicio:
        where.append("c.fecha_de_firma >= ?")
        params.append(fecha_inicio)
    if fecha_fin:
        where.append("c.fecha_de_firma <= ?")
        params.append(f"{fecha_fin}T23:59:59")
    return (f"WHERE {' AND '.join(where)}" if where else ""), params


class Filters:
    def __init__(
        self,
        q: str | None = Query(None, description="Entidad, proveedor, NIT, id de contrato u objeto"),
        departamento: str | None = None,
        municipio: str | None = None,
        modalidad: str | None = None,
        fecha_inicio: str | None = Query(None, description="YYYY-MM-DD"),
        fecha_fin: str | None = Query(None, description="YYYY-MM-DD"),
    ) -> None:
        self.args = (q, departamento, municipio, modalidad, fecha_inicio, fecha_fin)

    def where(self, extra: list[str] | None = None) -> tuple[str, list[Any]]:
        return _build_where_clause(*self.args, extra_conditions=extra)

# ---------------------------------------------------------------------------
# Estadísticas
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health() -> dict[str, Any]:
    exists = DB_PATH.exists()
    return {"status": "ok" if exists else "db_not_found", "db_path": str(DB_PATH.resolve()), "job": jobs.current.get("status")}


@app.get("/api/stats/summary")
def stats_summary(f: Filters = Depends()) -> dict[str, Any]:
    where_sql, params = f.where()
    with get_db() as conn:
        row = conn.execute(
            f"""
            SELECT COUNT(*) AS total_contratos,
                   COALESCE(SUM({reports.VALOR}), 0) AS valor_total,
                   COUNT(DISTINCT c.nombre_entidad) AS num_entidades,
                   COUNT(DISTINCT c.proveedor_adjudicado) AS num_proveedores,
                   MIN(c.fecha_de_firma) AS fecha_min,
                   MAX(c.fecha_de_firma) AS fecha_max
            FROM {reports.SOLOS} {where_sql}
            """,
            params,
        ).fetchone()
        return dict(row)


def _top(field: str, f: Filters, limit: int) -> list[dict[str, Any]]:
    where_sql, params = f.where([f"c.{field} IS NOT NULL"])
    with get_db() as conn:
        rows = conn.execute(
            f"""
            SELECT c.{field} AS nombre, COUNT(*) AS num_contratos, COALESCE(SUM({reports.VALOR}), 0) AS valor_total
            FROM {reports.SOLOS} {where_sql}
            GROUP BY c.{field} ORDER BY num_contratos DESC LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
        return [dict(r) for r in rows]


@app.get("/api/stats/top-entidades")
def top_entidades(f: Filters = Depends(), limit: int = Query(10, ge=1, le=100)) -> list[dict[str, Any]]:
    return _top("nombre_entidad", f, limit)


@app.get("/api/stats/top-proveedores")
def top_proveedores(f: Filters = Depends(), limit: int = Query(10, ge=1, le=100)) -> list[dict[str, Any]]:
    return _top("proveedor_adjudicado", f, limit)


@app.get("/api/stats/modalidades")
def stats_modalidades(f: Filters = Depends()) -> list[dict[str, Any]]:
    where_sql, params = f.where()
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT COALESCE(c.modalidad_de_contratacion, 'Sin dato') AS modalidad, COUNT(*) AS num_contratos
                FROM {reports.SOLOS} {where_sql} GROUP BY modalidad ORDER BY num_contratos DESC""",
            params,
        ).fetchall()
        return [dict(r) for r in rows]


@app.get("/api/stats/timeline")
def stats_timeline(f: Filters = Depends(), group_by: str = Query("day", pattern="^(day|month)$")) -> list[dict[str, Any]]:
    fmt = "%Y-%m-%d" if group_by == "day" else "%Y-%m"
    where_sql, params = f.where(["c.fecha_de_firma IS NOT NULL"])
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT strftime('{fmt}', substr(c.fecha_de_firma,1,10)) AS periodo, COUNT(*) AS num_contratos,
                       COALESCE(SUM({reports.VALOR}), 0) AS valor_total
                FROM {reports.SOLOS} {where_sql} GROUP BY periodo ORDER BY periodo ASC""",
            params,
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Contratos
# ---------------------------------------------------------------------------

@app.get("/api/contratos")
def list_contratos(
    f: Filters = Depends(),
    nivel: str | None = Query(None, description="Niveles de riesgo separados por coma: bajo,medio,alto,critico"),
    regla: str | None = Query(None, description="Solo contratos con esta regla, ej. R1_FRACCIONAMIENTO"),
    orden: str = Query("fecha", pattern="^(fecha|riesgo|prioridad|valor)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
) -> dict[str, Any]:
    extra: list[str] = []
    extra_params: list[Any] = []
    if nivel:
        niveles = [n.strip() for n in nivel.split(",") if n.strip()]
        extra.append(f"COALESCE(rs.risk_level,'sin_alertas') IN ({','.join('?'*len(niveles))})")
        extra_params += niveles
    if regla:
        extra.append("(',' || rs.rules || ',') LIKE ?")
        extra_params.append(f"%,{regla},%")
    where_sql, params = f.where(extra)
    params = extra_params + params
    if publico.ACTIVO:
        with get_db() as conn:
            return publico.listar(conn, where_sql.replace("rs.", "c."), params, orden, page, page_size)
    order_sql = {
        "fecha": "c.fecha_de_firma DESC",
        "riesgo": f"COALESCE(rs.total_score,0) DESC, {reports.POR_VALOR} DESC",
        "prioridad": "COALESCE(rs.priority,0) DESC",
        "valor": f"{reports.POR_VALOR} DESC",
    }[orden]

    with get_db() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM contratos c LEFT JOIN risk_scores rs ON c.id_contrato = rs.id_contrato {where_sql}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT c.id_contrato, c.nombre_entidad, c.departamento, c.municipio, c.proveedor_adjudicado,
                   c.valor_del_contrato, c.fecha_de_firma, c.modalidad_de_contratacion,
                   c.estado_contrato, c.urlproceso, c.objeto_del_contrato, c.proveedor_key,
                   COALESCE(rs.total_score, 0) AS risk_score,
                   COALESCE(rs.risk_level, 'sin_alertas') AS risk_level,
                   COALESCE(rs.alert_count, 0) AS alert_count,
                   COALESCE(rs.priority, 0) AS priority,
                   rs.rules
            FROM contratos c LEFT JOIN risk_scores rs ON c.id_contrato = rs.id_contrato
            {where_sql}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?
            """,
            (*params, page_size, (page - 1) * page_size),
        ).fetchall()

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, -(-total // page_size)),
        "results": [dict(r) for r in rows],
    }


@app.get("/api/contratos/{id_contrato}")
def get_contrato(id_contrato: str) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM contratos WHERE id_contrato = ?", (id_contrato,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Contrato no encontrado")
    result = dict(row)
    try:
        result["raw"] = json.loads(result.pop("raw_json") or "{}")
    except json.JSONDecodeError:
        result["raw"] = None
    return result


@app.get("/api/contratos/{id_contrato}/alertas")
def get_contract_alerts(id_contrato: str) -> dict[str, Any]:
    result = irregularity_engine.get_contract_alerts(id_contrato)
    with get_db() as conn:
        row = conn.execute(
            """SELECT nombre_entidad, proveedor_adjudicado, documento_proveedor, valor_del_contrato, valor_pagado,
                      fecha_de_firma, fecha_inicio, fecha_fin, modalidad_de_contratacion, objeto_del_contrato,
                      proceso_de_compra, urlproceso, departamento, municipio, proveedor_key, estado_contrato,
                      supervisor_nombre, ordenador_nombre
               FROM contratos WHERE id_contrato = ?""",
            (id_contrato,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Contrato no encontrado")
        contrato_info = dict(row)
        rues_info = None
        if contrato_info.get("documento_proveedor") and irregularity_engine._table_exists(conn, "proveedores_enriquecidos"):
            r = conn.execute(
                "SELECT fecha_matricula, municipio_matricula, tipo_empresa, estado_matricula FROM proveedores_enriquecidos WHERE documento_proveedor = ?",
                (contrato_info["documento_proveedor"],),
            ).fetchone()
            rues_info = dict(r) if r else None
        # Contexto del proveedor: cuántos contratos y con cuántas entidades
        prov_ctx = None
        if contrato_info.get("documento_proveedor"):
            r = conn.execute(
                f"""SELECT COUNT(*) AS contratos, COUNT(DISTINCT c.nombre_entidad) AS entidades,
                          COALESCE(SUM({VALOR_SEGURO}),0) AS valor_total
                   FROM contratos c WHERE c.documento_proveedor = ?""",
                (contrato_info["documento_proveedor"],),
            ).fetchone()
            prov_ctx = dict(r)

    for a in result["alerts"]:
        info = LEGAL.get(a["rule_id"], {})
        a["norma"] = (info.get("normas") or [None])[0]
        a["titulo"] = SENCILLO.get(a["rule_id"]) or a.get("rule_name") or a["rule_id"]
        a["explicacion"], a["solidez"] = info.get("explicacion"), info.get("solidez")
    with get_db() as conn:
        cambios = al_dia.cambios_de(conn, id_contrato)
        vigilado = conn.execute("SELECT id FROM vigilados WHERE tipo = 'entidad' AND clave = ?", (contrato_info["nombre_entidad"],)).fetchone()
    rs = result["risk_score"]
    return {
        "id_contrato": id_contrato,
        "cambios": cambios,
        "entidad_vigilada": bool(vigilado),
        "contrato": contrato_info,
        "risk_score": rs["total_score"] if rs else 0,
        "risk_level": rs["risk_level"] if rs else "sin_alertas",
        "priority": rs.get("priority") if rs else 0,
        "alertas": result["alerts"],
        "rues": rues_info,
        "proveedor": prov_ctx,
    }


@app.get("/api/contratos/{id_contrato}/expediente")
def expediente_contrato(id_contrato: str, refrescar: bool = Query(False, description="Consultar SECOP II aunque haya una copia reciente")) -> dict[str, Any]:
    """Línea de tiempo y señales del contrato consultadas en vivo en SECOP II (procesos, garantías, ejecución, modificaciones)."""
    with get_db() as conn:
        try:
            return expediente.obtener(conn, id_contrato, refrescar=refrescar)
        except ConnectionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc


_NUMERO_PERSONAL = re.compile(r"(?<![\d.])(?:\d{1,3}(?:\.\d{3}){2,3}|\d{7,11})(?!\d)|[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


@app.get("/api/contratos/{id_contrato}/documentos")
def documentos_contrato(id_contrato: str) -> dict[str, Any]:
    """Archivos que la entidad publicó en SECOP II sobre el contrato, con el enlace para abrir cada uno."""
    with get_db() as conn:
        r = conn.execute("SELECT id_contrato, proceso_de_compra FROM contratos WHERE id_contrato = ?", (id_contrato,)).fetchone()
    if not r:
        raise HTTPException(status_code=404, detail="Contrato no encontrado")
    try:
        lista = secop_docs.listar(dict(r))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail="datos.gov.co no respondió; inténtalo en un momento") from exc
    if db.SOLO_LECTURA:  # algunos archivos llevan en el nombre la cédula de alguien; el número del contrato sí se deja
        propios = set(re.findall(r"\d{7,}", f"{r['id_contrato']} {r['proceso_de_compra']}"))
        for d in lista:
            d["nombre"] = _NUMERO_PERSONAL.sub(lambda m: m[0] if m[0] in propios else "[número oculto]", d["nombre"])
    return {"id_contrato": id_contrato, "total": len(lista), "documentos": lista, "tipos": revision.TIPO_NOMBRE}


@app.get("/api/registros")
def estado_registros() -> dict[str, Any]:
    """Estado de los registros de sanciones (SIRI de la Procuraduría y multas SECOP) usados por R21 y R22."""
    with get_db() as conn:
        return registros.estado(conn)


@app.post("/api/registros/actualizar")
def actualizar_registros() -> dict[str, Any]:
    """Descarga de nuevo los registros de sanciones y vuelve a analizar los contratos (en segundo plano)."""
    return jobs.start("registros", _registros_y_escaneo)


@app.get("/api/departamentos")
def list_departamentos() -> list[str]:
    with get_db() as conn:
        return [r[0] for r in conn.execute("SELECT DISTINCT departamento FROM contratos WHERE departamento IS NOT NULL ORDER BY departamento")]


@app.get("/api/municipios")
def list_municipios(departamento: str | None = None) -> list[str]:
    with get_db() as conn:
        if departamento:
            rows = conn.execute(
                "SELECT DISTINCT municipio FROM contratos WHERE municipio IS NOT NULL AND departamento = ? ORDER BY municipio",
                (departamento,),
            )
        else:
            rows = conn.execute("SELECT DISTINCT municipio FROM contratos WHERE municipio IS NOT NULL ORDER BY municipio")
        return [r[0] for r in rows]


# ---------------------------------------------------------------------------
# Motor de irregularidades, priorización y exportación
# ---------------------------------------------------------------------------

@app.get("/api/reglas")
def list_reglas() -> list[dict[str, Any]]:
    with get_db() as conn:
        counts = {r[0]: r[1] for r in conn.execute("SELECT rule_id, COUNT(*) FROM alertas GROUP BY rule_id")}
    return [
        {"id": rid, **meta, "sencillo": SENCILLO.get(rid, meta["nombre"]), "solidez": LEGAL.get(rid, {}).get("solidez"), "activa": irregularity_engine._rule_enabled(rid), "alertas": counts.get(rid, 0)}
        for rid, meta in RULES.items()
    ]


@app.get("/api/modelos")
def list_modelos() -> list[dict[str, Any]]:
    """Qué aprendió Vigía de los contratos, con cuántos y cuánto acierta en los que no había visto."""
    with get_db() as conn:
        return aprendizaje.fichas(conn)


@app.post("/api/scan/run")
def run_scan(background: bool = Query(False, description="Ejecutar en segundo plano y consultar /api/jobs/actual")) -> dict[str, Any]:
    if background:
        return jobs.start("escaneo", _scan_only)
    if jobs.busy():
        raise HTTPException(status_code=409, detail="Hay un trabajo en curso; consulta /api/jobs/actual")
    return irregularity_engine.run_full_scan()


@app.post("/api/ingest/run")
def trigger_ingest(
    lookback_days: int = Query(30, ge=1, le=365),
    departamento: str | None = Query(None),
) -> dict[str, Any]:
    """Descarga contratos nuevos de SECOP II y re-analiza todo, en segundo plano."""
    res = jobs.start("sync_manual", _ingest_and_scan(lookback_days, departamento), lookback_days=lookback_days)
    res["message"] = (
        "Ya hay un trabajo en curso." if res["status"] == "busy"
        else f"Sincronización iniciada (ventana inicial {lookback_days} días). Consulta /api/jobs/actual."
    )
    return res


@app.post("/api/import")
async def import_file(file: UploadFile = File(...), analizar: bool = Query(True)) -> dict[str, Any]:
    """Carga masiva de contratos desde un CSV (exportación de datos.gov.co o propio, ',' o ';') o JSON."""
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Archivo vacío")
    try:
        with get_db() as conn:
            stats = importer.import_records(conn, importer.iter_records(data, file.filename or "datos.csv"))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"No se pudo leer el archivo: {exc}") from exc
    if stats["importados"] == 0:
        raise HTTPException(
            status_code=400,
            detail="No se encontró ningún contrato con identificador (columna 'id_contrato' o 'referencia_del_contrato').",
        )
    result: dict[str, Any] = {"archivo": file.filename, **stats}
    if analizar:
        result["analisis"] = jobs.start("escaneo_importacion", _scan_only)["status"]
    return result


@app.get("/api/jobs/actual")
def current_job() -> dict[str, Any]:
    return {"job": jobs.snapshot(), "historial": jobs.history[:5], "auto_sync_horas": AUTO_SYNC_HOURS}


@app.get("/api/stats/irregularidades")
def stats_irregularidades(f: Filters = Depends()) -> dict[str, Any]:
    where_sql, params = f.where()
    if not where_sql:
        return irregularity_engine.get_summary()
    if publico.ACTIVO:
        with get_db() as conn:
            return publico.irregularidades(conn, where_sql, params)
    with get_db() as conn:
        row = conn.execute(
            f"SELECT COUNT(a.id), COUNT(DISTINCT a.id_contrato) FROM alertas a JOIN contratos c ON a.id_contrato = c.id_contrato {where_sql}",
            params,
        ).fetchone()
        by_level = {r[0]: r[1] for r in conn.execute(
            f"SELECT rs.risk_level, COUNT(*) FROM risk_scores rs JOIN contratos c ON rs.id_contrato = c.id_contrato {where_sql} GROUP BY rs.risk_level",
            params,
        )}
        by_rule = {r[0]: r[1] for r in conn.execute(
            f"SELECT a.rule_id, COUNT(*) FROM alertas a JOIN contratos c ON a.id_contrato = c.id_contrato {where_sql} GROUP BY a.rule_id ORDER BY 2 DESC",
            params,
        )}
        valor = conn.execute(
            f"SELECT COALESCE(SUM(c.valor_del_contrato),0) FROM risk_scores rs JOIN contratos c ON rs.id_contrato = c.id_contrato {where_sql} AND rs.risk_level IN ('alto','critico') AND {SIN_ERRORES_DE_VALOR}",
            params,
        ).fetchone()[0]
    return {
        "total_alerts": row[0],
        "contracts_with_alerts": row[1],
        "by_risk_level": by_level,
        "by_rule": by_rule,
        "valor_en_riesgo_alto": valor,
    }


@app.get("/api/riesgo/contratos")
def riesgo_contratos(
    f: Filters = Depends(),
    nivel: str | None = Query(None),
    regla: str | None = Query(None),
    orden: str = Query("prioridad", pattern="^(prioridad|riesgo|valor|fecha)$"),
    limit: int = Query(50, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    incluir_alertas: bool = Query(True),
) -> list[dict[str, Any]]:
    """Cola de revisión: contratos con alertas ordenados por prioridad (riesgo × valor)."""
    where_sql, params = f.where()
    with get_db() as conn:
        rows = reports.ranked_contracts(conn, where_sql, params, order=orden, limit=limit, offset=offset, nivel=nivel, regla=regla)
        if incluir_alertas:
            alerts = reports.alerts_for(conn, [r["id_contrato"] for r in rows])
            for r in rows:
                r["alertas"] = alerts.get(r["id_contrato"], [])
    return rows


@app.get("/api/riesgo/proveedores")
def riesgo_proveedores(f: Filters = Depends(), limit: int = Query(50, ge=1, le=1000)) -> list[dict[str, Any]]:
    where_sql, params = f.where()
    with get_db() as conn:
        return reports.ranking(conn, "proveedor", where_sql, params, limit)


@app.get("/api/riesgo/entidades")
def riesgo_entidades(f: Filters = Depends(), limit: int = Query(50, ge=1, le=1000)) -> list[dict[str, Any]]:
    where_sql, params = f.where()
    with get_db() as conn:
        return reports.ranking(conn, "entidad", where_sql, params, limit)


def _csv_response(content: str, name: str) -> Response:
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="vigia_{name}_{stamp}.csv"'},
    )


@app.get("/api/export/contratos.csv")
def export_contratos(
    f: Filters = Depends(),
    nivel: str | None = Query("alto,critico", description="Niveles separados por coma, o «todos» para incluir también los contratos sin alertas"),
    regla: str | None = Query(None),
    orden: str = Query("prioridad", pattern="^(prioridad|riesgo|valor|fecha)$"),
    limit: int = Query(5000, ge=1, le=100000),
) -> Response:
    where_sql, params = f.where()
    with get_db() as conn:
        content = reports.contracts_csv(conn, where_sql, params, orden, limit, nivel or None, regla)
    return _csv_response(content, "contratos_riesgo")


@app.get("/api/export/{tipo}.csv")
def export_ranking(tipo: str, f: Filters = Depends(), limit: int = Query(1000, ge=1, le=100000)) -> Response:
    if tipo not in ("proveedores", "entidades"):
        raise HTTPException(status_code=404, detail="Exportación no disponible")
    where_sql, params = f.where()
    with get_db() as conn:
        rows = reports.ranking(conn, "proveedor" if tipo == "proveedores" else "entidad", where_sql, params, limit)
    return _csv_response(reports.to_csv(rows), f"ranking_{tipo}")


# ---------------------------------------------------------------------------
# Casos listos para radicar y generación de documentos
# ---------------------------------------------------------------------------

class Peticionario(BaseModel):
    nombre: str | None = None
    cedula: str | None = None
    ciudad: str | None = None
    correo: str | None = None
    direccion: str | None = None
    telefono: str | None = None


class DocumentoRequest(BaseModel):
    tipo: str = "peticion_entidad"
    peticionario: Peticionario | None = None


class PaqueteRequest(BaseModel):
    limit: int = 20
    solidez_min: str | None = None
    peticionario: Peticionario | None = None


DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TIPOS_DOCUMENTO = {"peticion_entidad", "solicitud_contraloria", "solicitud_procuraduria", "solicitud_sic", "solicitud_fiscalia", "solicitud_transparencia"}
# Lo que se puede pedir de cualquier contrato. Denunciar o demandar exige que haya al menos un hallazgo.
SIN_HALLAZGOS = ruta.SIN_HALLAZGOS


def _attachment(content: bytes, media: str, filename: str) -> Response:
    return Response(content=content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


ESTADOS_FILTRO = "^(activos|todos|nuevo|en_curso|vencidos|descartado|cerrado|en_revision|peticion_radicada|respuesta_recibida|escalado)$"


@app.get("/api/casos")
def list_casos(
    f: Filters = Depends(),
    limit: int = Query(30, ge=1, le=500),
    solidez_min: str | None = Query(None, pattern="^(debil|media|fuerte)$"),
    estado: str = Query("activos", pattern=ESTADOS_FILTRO,
                        description="activos (oculta descartados y cerrados), todos, nuevo, en_curso, vencidos o un estado concreto"),
) -> list[dict[str, Any]]:
    """Casos (entidad + proveedor) con evidencia agrupada, ordenados por solidez y prioridad, con su seguimiento."""
    where_sql, params = f.where()
    with get_db() as conn:
        seg = seguimiento.todos(conn)
        q, departamento, municipio, modalidad, desde, hasta = f.args
        if publico.ACTIVO and estado in ("activos", "todos", "nuevo") and not (q or modalidad or desde or hasta):
            cases = casos.publicos(conn, departamento, municipio, limit + len(seg), solidez_min)
        elif estado in ("activos", "todos", "nuevo"):
            cases = casos.list_cases(conn, where_sql, params, 5000 if estado != "todos" else limit, solidez_min)
        else:
            def incluye(s: dict[str, Any]) -> bool:
                if estado == "en_curso":
                    return s["estado"] in seguimiento.EN_CURSO
                if estado == "vencidos":
                    return s["vencido"]
                return s["estado"] == estado
            elegidos = [s for s in seg.values() if incluye(s)]
            elegidos.sort(key=lambda s: (not s["vencido"], s.get("fecha_vence") or "9999", s.get("actualizado") or ""))
            cases = casos.summaries_for(conn, [(s["entidad"], s["proveedor_key"], s.get("id_contrato")) for s in elegidos])
    for c in cases:
        c["seguimiento"] = seg.get(c["id"])
    if estado == "activos":
        cases = [c for c in cases if not c["seguimiento"] or c["seguimiento"]["estado"] not in ("descartado", "cerrado")]
    elif estado == "nuevo":
        cases = [c for c in cases if not c["seguimiento"] or c["seguimiento"]["estado"] == "nuevo"]
    return cases[:limit]


def _buscar_caso(conn: sqlite3.Connection, case_id: str, seg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """El caso agrupado o, si el seguimiento empezó en un contrato suelto, ese contrato."""
    seg = seg or seguimiento.obtener(conn, case_id, historial=False)
    case = casos.get_case(conn, case_id, seg["entidad"] if seg else None, seg["proveedor_key"] if seg else None)
    if not case and seg and seg.get("id_contrato"):
        case = casos.caso_de_contrato(conn, seg["id_contrato"])
    return case


@app.get("/api/casos/{case_id}")
def get_caso(case_id: str) -> dict[str, Any]:
    with get_db() as conn:
        seg = seguimiento.obtener(conn, case_id)
        case = _buscar_caso(conn, case_id, seg)
    if not case:
        raise HTTPException(status_code=404, detail="Caso no encontrado (¿se volvió a ejecutar el análisis?)")
    case["seguimiento"] = seg
    return case


# ---------------------------------------------------------------------------
# Seguimiento de casos (estado, radicados, vencimientos)
# ---------------------------------------------------------------------------

class SeguimientoIn(BaseModel):
    estado: str | None = None
    notas: str | None = None
    radicado_numero: str | None = None
    radicado_ante: str | None = None
    fecha_radicado: str | None = None
    fecha_vence: str | None = None


@app.get("/api/seguimiento")
def resumen_seguimiento() -> dict[str, Any]:
    """Conteo por estado, casos con plazo vencido o por vencer y la lista de estados posibles."""
    with get_db() as conn:
        res = seguimiento.resumen(conn)
    res["estados"] = seguimiento.ESTADOS
    return res


@app.get("/api/casos/{case_id}/seguimiento")
def get_seguimiento(case_id: str) -> dict[str, Any]:
    with get_db() as conn:
        return seguimiento.obtener(conn, case_id) or {"case_id": case_id, "estado": "nuevo", "historial": []}


@app.put("/api/casos/{case_id}/seguimiento")
def put_seguimiento(case_id: str, datos: SeguimientoIn) -> dict[str, Any]:
    """Actualiza estado, notas o radicado. Si se indica fecha de radicado, calcula el vencimiento en días hábiles."""
    with get_db() as conn:
        actual = seguimiento.obtener(conn, case_id, historial=False)
        info: dict[str, Any] = {}
        if not actual or not actual.get("proveedor_key"):
            case = casos.get_case(conn, case_id)
            if not case:
                raise HTTPException(status_code=404, detail="Caso no encontrado")
            info = {"entidad": case["entidad"], "proveedor_key": case["proveedor_key"], "proveedor": case["proveedor"]}
        try:
            return seguimiento.guardar(conn, case_id, datos.model_dump(exclude_unset=True), **info)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/seguimiento.csv")
def export_seguimiento() -> Response:
    with get_db() as conn:
        rows = [{
            "caso": s["case_id"], "estado": s["estado_nombre"], "entidad": s["entidad"], "proveedor": s["proveedor"],
            "radicado_ante": s["radicado_ante"], "numero_radicado": s["radicado_numero"], "fecha_radicado": s["fecha_radicado"],
            "vence": s["fecha_vence"], "vencido": "SI" if s["vencido"] else "", "notas": s["notas"], "actualizado": s["actualizado"],
        } for s in seguimiento.todos(conn).values()]
    return _csv_response(reports.to_csv(rows), "seguimiento_casos")


@app.get("/api/seguimiento.ics")
def calendario_seguimiento() -> Response:
    """Calendario con las fechas en que vencen las respuestas, para importarlo en Google Calendar, Outlook o el celular."""
    with get_db() as conn:
        filas = list(seguimiento.todos(conn).values())
    return _attachment(escalamiento.calendario(filas).encode("utf-8"), "text/calendar; charset=utf-8", "vigia_plazos.ics")


# ---------------------------------------------------------------------------
# Revisión automática de documentos del contrato
# ---------------------------------------------------------------------------

_IA_EN_CURSO: set[int] = set()
_IA_PROGRESO: dict[int, str] = {}
_IA_LOCK = threading.Lock()
MOTORES = ("auto", "gratis", "claude")


def _contrato(conn: sqlite3.Connection, id_contrato: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM contratos WHERE id_contrato = ?", (id_contrato,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Contrato no encontrado")
    c = dict(row)
    c.pop("raw_json", None)
    return c


def _elegir_motor(pedido: str = "auto") -> tuple[str | None, str | None]:
    """Qué IA usar: primero la gratuita; la API de pago de Claude solo si se pide o si es la única. (motor, motivo si ninguna)."""
    if pedido not in MOTORES:
        raise HTTPException(status_code=400, detail=f"Motor no válido. Opciones: {', '.join(MOTORES)}")
    gratis, claude = revision_gratis.estado(), revision_ia.estado()
    if pedido == "gratis":
        return ("gratis", None) if gratis["disponible"] else (None, gratis["motivo"])
    if pedido == "claude":
        return ("claude", None) if claude["disponible"] else (None, claude["motivo"])
    if gratis["disponible"]:
        return "gratis", None
    if claude["disponible"]:
        return "claude", None
    return None, gratis["motivo"]


def analizar_con_ia(motor: str, contrato: dict[str, Any], docs: list[dict[str, Any]], pistas: list[dict[str, Any]],
                    avisar: Callable[[str], None] | None = None) -> dict[str, Any]:
    if motor == "gratis":
        data = revision_gratis.revisar(contrato, docs, pistas, avisar=avisar)
    else:
        data = revision_ia.revisar(contrato, docs, pistas)
    return revision_ia.verificar_citas(data, docs)


lote = lote_mod.Lote(get_db, analizar_con_ia)


def _lanzar_ia(rid: int, contrato: dict[str, Any], docs: list[dict[str, Any]], pistas: list[dict[str, Any]],
               motor: str = "claude") -> None:
    with _IA_LOCK:
        if rid in _IA_EN_CURSO:
            return
        _IA_EN_CURSO.add(rid)

    def avisar(msg: str) -> None:
        _IA_PROGRESO[rid] = msg

    def run() -> None:
        try:
            data = analizar_con_ia(motor, contrato, docs, pistas, avisar)
            uso = data.get("_uso", {})
            with get_db() as conn:
                revision.actualizar_ia(conn, rid, "listo", data, None, uso.get("modelo"), uso.get("costo_usd"))
        except revision_ia.RevisionIAError as exc:
            with get_db() as conn:
                revision.actualizar_ia(conn, rid, "error", error=str(exc))
        except Exception as exc:  # noqa: BLE001
            log.error("Revisión con IA %s falló: %s\n%s", rid, exc, traceback.format_exc())
            with get_db() as conn:
                revision.actualizar_ia(conn, rid, "error", error=f"Error inesperado: {exc}")
        finally:
            with _IA_LOCK:
                _IA_EN_CURSO.discard(rid)
                _IA_PROGRESO.pop(rid, None)

    threading.Thread(target=run, daemon=True, name=f"ia-{rid}").start()


def _es_local(request: Request) -> bool:
    """Petición hecha desde el mismo computador donde corre Vigía (y no desde otra página web)."""
    host = (request.client.host if request.client else "") or ""
    origen = request.headers.get("origin") or ""
    origen_ok = not origen or bool(re.match(r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$", origen))
    locales = {"127.0.0.1", "::1", "localhost", *filter(None, os.environ.get("VIGIA_HOSTS_LOCALES", "").split(","))}
    return host in locales and origen_ok and request.headers.get("sec-fetch-site") != "cross-site"


@app.get("/api/ia/estado")
def ia_estado(request: Request) -> dict[str, Any]:
    """Qué IA está disponible: la gratuita (Gemini, Mistral…), la API de pago de Claude y el lector de escaneos (OCR)."""
    return {**revision_ia.estado(), "gratis": revision_gratis.estado(), "ocr": ocr.estado(),
            "puede_guardar_claves": _es_local(request)}


@app.get("/api/ia/instrucciones")
def instrucciones_ia() -> dict[str, Any]:
    """Versión de internet: con qué instrucciones analiza Gemini, que llama el navegador de cada persona con su propia clave."""
    return revision_ia.para_navegador()


class ClaveIn(BaseModel):
    proveedor: str
    clave: str = ""


@app.post("/api/ia/clave")
def guardar_clave(req: ClaveIn, request: Request) -> dict[str, Any]:
    """Guarda en el archivo .env de este computador la clave gratuita de un servicio de IA (o la borra si va vacía)."""
    if not _es_local(request):
        raise HTTPException(status_code=403, detail="Las claves solo se pueden guardar desde el computador donde corre Vigía.")
    provs = {x["id"]: x for x in revision_gratis.estado()["proveedores"]}
    if req.proveedor not in provs or not provs[req.proveedor]["variable"]:
        raise HTTPException(status_code=400, detail="Servicio no válido.")
    try:
        config_local.guardar(provs[req.proveedor]["variable"], req.clave)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return revision_gratis.estado()


@app.post("/api/contratos/{id_contrato}/revision")
def revisar_documentos(
    id_contrato: str,
    archivos: list[UploadFile] = File(default=[]),
    secop: bool = Query(False, description="Intentar traer los documentos de SECOP II automáticamente"),
    ia: bool = Query(False, description="Además, análisis profundo con IA (gratuita si está conectada)"),
    motor: str = Query("auto", description="auto (primero la gratuita) | gratis | claude (API de pago)"),
) -> dict[str, Any]:
    """Lee los documentos del contrato (subidos y/o de SECOP II), busca irregularidades y guarda la revisión."""
    with get_db() as conn:
        contrato = _contrato(conn, id_contrato)
    entradas: list[tuple[str, bytes]] = []
    for f in archivos[: revision.MAX_FILES]:
        data = f.file.read(revision.MAX_FILE_BYTES + 1)
        entradas.append((f.filename or "documento", data))
    fuentes: list[str] = []
    if archivos:
        fuentes.append(f"{len(entradas)} archivo(s) subidos por ti.")
    if secop:
        bajados, registro = secop_docs.buscar(contrato)
        entradas.extend(bajados)
        fuentes.extend(registro)
    if not entradas:
        raise HTTPException(status_code=400, detail=" ".join(fuentes) if fuentes else
                            "Sube los documentos del contrato (PDF, Word, Excel o ZIP) o activa la búsqueda en SECOP II.")
    docs: list[dict[str, Any]] = []
    for nombre, data in entradas:
        docs.extend(revision.extract(nombre, data))
    docs = docs[: revision.MAX_FILES]
    resultado = revision.analizar(contrato, docs)
    elegido, motivo = _elegir_motor(motor) if ia else (None, None)
    ia_estado = "no_solicitada"
    if ia:
        ia_estado = "procesando" if elegido else "no_disponible"
    with get_db() as conn:
        rid = revision.guardar(conn, id_contrato, resultado, docs, fuentes, ia_estado)
        if ia and not elegido:
            revision.actualizar_ia(conn, rid, "no_disponible", error=motivo)
    if elegido:
        _lanzar_ia(rid, contrato, docs, resultado["hallazgos"], elegido)
    with get_db() as conn:
        out = revision.obtener(conn, rid)
    out["ia_estimacion"] = revision_ia.estimar(docs) if elegido == "claude" else None
    out["ia_motor"] = elegido
    return out


@app.post("/api/revisiones/{rid}/ia")
def revision_con_ia(rid: int, motor: str = Query("auto", description="auto | gratis | claude")) -> dict[str, Any]:
    """Lanza (o repite) el análisis con IA sobre los documentos ya guardados de una revisión."""
    elegido, motivo = _elegir_motor(motor)
    if not elegido:
        raise HTTPException(status_code=400, detail=motivo)
    if rid in _IA_EN_CURSO:
        raise HTTPException(status_code=409, detail="Ya hay un análisis con IA en curso para esta revisión.")
    with get_db() as conn:
        rev = revision.obtener(conn, rid)
        if not rev:
            raise HTTPException(status_code=404, detail="Revisión no encontrada")
        contrato = _contrato(conn, rev["id_contrato"])
        docs = revision.cargar_documentos(conn, rid)
        est = revision_ia.estimar(docs) if elegido == "claude" else None
        if est and est["excede_tope"]:
            raise HTTPException(status_code=400, detail=f"Expediente demasiado grande (~{est['tokens_aprox']:,} tokens).")
        revision.actualizar_ia(conn, rid, "procesando")
    _lanzar_ia(rid, contrato, docs, rev["hallazgos"], elegido)
    with get_db() as conn:
        out = revision.obtener(conn, rid)
    out["ia_estimacion"] = est
    out["ia_motor"] = elegido
    return out


@app.get("/api/revisiones/{rid}")
def get_revision(rid: int) -> dict[str, Any]:
    with get_db() as conn:
        rev = revision.obtener(conn, rid)
    if not rev:
        raise HTTPException(status_code=404, detail="Revisión no encontrada")
    if rev["ia_estado"] == "procesando" and rid not in _IA_EN_CURSO and not lote.en_cola(rid):
        rev["ia_estado"] = "error"
        rev["ia_error"] = "El análisis se interrumpió (¿se reinició el servidor?). Vuelve a lanzarlo."
    rev["ia_progreso"] = _IA_PROGRESO.get(rid) or lote.progreso_ia(rid)
    return rev


class RespuestaManualIn(BaseModel):
    texto: str


@app.get("/api/revisiones/{rid}/paquete.md")
def paquete_revision(rid: int) -> Response:
    """Expediente listo para subirlo a claude.ai y analizarlo con el plan de Claude del usuario (sin la API de pago)."""
    with get_db() as conn:
        rev = revision.obtener(conn, rid)
        if not rev:
            raise HTTPException(status_code=404, detail="Revisión no encontrada")
        contrato = _contrato(conn, rev["id_contrato"])
        docs = revision.cargar_documentos(conn, rid)
    texto = revision_ia.paquete_manual(contrato, docs, rev["hallazgos"])
    return _attachment(texto.encode("utf-8"), "text/markdown; charset=utf-8",
                       f"expediente_{docgen._slug(rev['id_contrato'], 40)}_{rid}.md")


@app.get("/api/revisiones/{rid}/archivos/{indice}")
def archivo_revision(rid: int, indice: int) -> Response:
    """Documento escaneado o imagen original, para adjuntarlo junto con el expediente en claude.ai."""
    with get_db() as conn:
        r = revision.archivo(conn, rid, indice)
    if not r:
        raise HTTPException(status_code=404, detail="Archivo no disponible")
    nombre, media, data = r
    seguro = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(nombre.replace("\\", "/")).name).strip("_")[:120] or f"documento_{indice}"
    return _attachment(data, media or "application/octet-stream", seguro)


@app.post("/api/revisiones/{rid}/ia-manual")
def revision_ia_manual(rid: int, req: RespuestaManualIn) -> dict[str, Any]:
    """Guarda el análisis hecho en claude.ai: valida el JSON pegado y comprueba cada cita contra los documentos."""
    if len(req.texto) > 3_000_000:
        raise HTTPException(status_code=400, detail="El texto pegado es demasiado largo.")
    if rid in _IA_EN_CURSO:
        raise HTTPException(status_code=409, detail="Hay un análisis con IA en curso para esta revisión; espera a que termine.")
    try:
        data = revision_ia.leer_respuesta(req.texto)
    except revision_ia.RevisionIAError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with get_db() as conn:
        if not revision.obtener(conn, rid):
            raise HTTPException(status_code=404, detail="Revisión no encontrada")
        revision_ia.verificar_citas(data, revision.cargar_documentos(conn, rid))
        revision.actualizar_ia(conn, rid, "listo", data, None, revision_ia.MODELO_MANUAL, 0.0)
        return revision.obtener(conn, rid)


# ---------------------------------------------------------------------------
# Denuncia anónima por contrato
# ---------------------------------------------------------------------------

def _contexto_denuncia(id_contrato: str, rid: int | None = None) -> dict[str, Any]:
    with get_db() as conn:
        contrato = _contrato(conn, id_contrato)
        if rid:
            rev = revision.obtener(conn, rid)
        else:
            revs = revision.listar(conn, id_contrato)
            rev = revs[0] if revs else None
        docs = revision.cargar_documentos(conn, rev["id"]) if rev else None
        exp = expediente.guardado(conn, id_contrato)  # solo la copia guardada: la denuncia no depende de la red
    try:
        alertas = irregularity_engine.get_contract_alerts(id_contrato)["alerts"]
    except sqlite3.Error:
        alertas = []
    return denuncia.contexto(contrato, alertas, rev, docs, expediente=exp)


@app.get("/api/contratos/{id_contrato}/denuncia")
def denuncia_contrato(id_contrato: str) -> dict[str, Any]:
    """A quién denunciar este contrato (anónimamente), con qué correo, asunto y texto, y las preguntas para la entidad."""
    return denuncia.resumen_json(_contexto_denuncia(id_contrato))


@app.get("/api/contratos/{id_contrato}/denuncia.pdf")
def denuncia_pdf(id_contrato: str, para: str = Query(..., description="Clave del destinatario (procuraduria, contraloria…)")) -> Response:
    """PDF anónimo de la denuncia, con hechos, citas comprobadas, normas, solicitud y preguntas."""
    ctx = _contexto_denuncia(id_contrato)
    if not ctx["hallazgos"]:
        raise HTTPException(status_code=404, detail="Este contrato no tiene hallazgos para denunciar. Revisa sus documentos primero.")
    try:
        contenido = denuncia.pdf(ctx, para)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return _attachment(contenido, "application/pdf", denuncia.nombre_archivo(ctx, para))


# ---------------------------------------------------------------------------
# Revisión en lote
# ---------------------------------------------------------------------------

@app.post("/api/lote")
def iniciar_lote(
    f: Filters = Depends(),
    limit: int = Query(20, ge=1, le=500, description="Cuántos contratos revisar"),
    nivel: str | None = Query(None, description="Solo estos niveles de riesgo, p. ej. alto,critico"),
    solo_nuevos: bool = Query(True, description="Saltar contratos que ya tienen una revisión"),
    ia: bool = Query(True, description="Hacer el análisis con IA (gratuita si está conectada)"),
    motor: str = Query("auto"),
    ids: str | None = Query(None, description="En vez de los de mayor riesgo, estos contratos (separados por coma)"),
) -> dict[str, Any]:
    """Revisa muchos contratos seguidos: descarga de SECOP II, OCR, verificaciones, IA y quedan listos para denunciar."""
    if lote.corriendo():
        raise HTTPException(status_code=409, detail="Ya hay un lote en curso; espera a que termine o detenlo.")
    where_sql, params = f.where()
    with get_db() as conn:
        if ids:
            contratos = [_contrato(conn, i.strip()) for i in ids.split(",") if i.strip()][:limit]
        else:
            candidatos = reports.ranked_contracts(conn, where_sql, params, order="prioridad",
                                                  limit=min(limit * 5, 2000) if solo_nuevos else limit, nivel=nivel)
            if solo_nuevos:
                ya = revision.ultimas(conn, [r["id_contrato"] for r in candidatos])
                candidatos = [r for r in candidatos if r["id_contrato"] not in ya]
            contratos = [_contrato(conn, r["id_contrato"]) for r in candidatos[:limit]]
    if not contratos:
        raise HTTPException(status_code=404, detail="No hay contratos para revisar con estos filtros (¿ya se ejecutó el análisis "
                                                    "de riesgo o ya están todos revisados?).")
    elegido, motivo = _elegir_motor(motor) if ia else (None, "no solicitado")
    return lote.iniciar(contratos, elegido, motivo)


@app.get("/api/lote")
def estado_lote() -> dict[str, Any]:
    return lote.estado()


@app.post("/api/lote/detener")
def detener_lote() -> dict[str, Any]:
    lote.detener()
    return lote.estado()


@app.get("/api/lote/denuncias.zip")
def denuncias_lote(ids: str | None = Query(None, description="Contratos (separados por coma); por defecto, los del último lote")) -> Response:
    """ZIP con las denuncias anónimas en PDF de los contratos del lote, un índice (a quién y con qué asunto) y una guía."""
    if ids:
        contextos = [_contexto_denuncia(i.strip()) for i in ids.split(",") if i.strip()][:300]
    else:
        with get_db() as conn:
            revs = [r for r in (revision.obtener(conn, rid) for rid in lote.ids_revisados()) if r]
        contextos = [_contexto_denuncia(r["id_contrato"], r["id"]) for r in revs]
    contextos = [c for c in contextos if c["hallazgos"]]
    if not contextos:
        raise HTTPException(status_code=404, detail="Todavía no hay contratos con hallazgos para denunciar.")
    try:
        contenido = denuncia.zip_lote(contextos)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return _attachment(contenido, "application/zip", f"denuncias_anonimas_{datetime.now():%Y%m%d_%H%M}.zip")


@app.get("/api/contratos/{id_contrato}/revisiones")
def list_revisiones(id_contrato: str) -> list[dict[str, Any]]:
    with get_db() as conn:
        return revision.listar(conn, id_contrato)


@app.get("/api/revisiones/{rid}/captura")
def captura_cita(rid: int, documento: str = Query(..., max_length=300), cita: str = Query(..., max_length=2000),
                 pagina: str | None = Query(None, max_length=20)) -> Response:
    """Pantallazo de la página del documento original donde aparece la cita, con el texto resaltado (JPEG)."""
    with get_db() as conn:
        if not revision.obtener(conn, rid):
            raise HTTPException(status_code=404, detail="Revisión no encontrada")
        docs = revision.originales(conn, rid)
    res = capturas.para_evidencia(docs, documento, pagina, cita)
    if not res:
        raise HTTPException(status_code=404, detail="No hay pantallazo para esta cita (documento Word/Excel, revisión anterior "
                                                    "a esta función o la cita no se encontró en la página).")
    return Response(res["imagen"], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600",
                                                                     "X-Pagina": str(res["pagina"])})


@app.get("/api/revisiones/{rid}/informe.docx")
def informe_revision(rid: int) -> Response:
    """Informe en Word de la revisión documental, para adjuntar a la petición o denuncia."""
    with get_db() as conn:
        rev = revision.obtener(conn, rid)
        if not rev:
            raise HTTPException(status_code=404, detail="Revisión no encontrada")
        contrato = _contrato(conn, rev["id_contrato"])
    content = docgen.informe_revision(contrato, rev)
    return _attachment(content, DOCX_MIME, f"revision_documental_{docgen._slug(rev['id_contrato'], 40)}_{rid}.docx")


@app.post("/api/casos/{case_id}/documento")
def documento_caso(case_id: str, req: DocumentoRequest) -> Response:
    """Genera el Word para radicar: petición a la entidad o solicitud ante un órgano de control."""
    with get_db() as conn:
        seg = seguimiento.obtener(conn, case_id, historial=False)
        case = _buscar_caso(conn, case_id, seg)
    if not case:
        raise HTTPException(status_code=404, detail="Caso no encontrado")
    return _documento(case, seg, req, case_id)


def _documento(case: dict[str, Any], seg: dict[str, Any] | None, req: DocumentoRequest, sufijo: str) -> Response:
    pet = req.peticionario.model_dump() if req.peticionario else None
    if req.tipo in escalamiento.DOCUMENTOS:
        content = escalamiento.documento(req.tipo, case, seg, pet) if ruta.hay_hechos(case) or req.tipo in SIN_HALLAZGOS else None
    elif req.tipo in TIPOS_DOCUMENTO:
        content = docgen.documento(case, req.tipo, pet) if ruta.hay_hechos(case) or req.tipo in SIN_HALLAZGOS else None
    else:
        raise HTTPException(status_code=400, detail=f"Tipo no válido. Opciones: {sorted(TIPOS_DOCUMENTO | set(escalamiento.DOCUMENTOS))}")
    if content is None:
        raise HTTPException(status_code=400, detail="Este contrato no tiene hallazgos: primero pide explicaciones a la entidad o revisa sus documentos.")
    return _attachment(content, DOCX_MIME, f"{req.tipo}_{docgen._slug(case['entidad'], 30)}_{docgen._slug(sufijo, 30)}.docx")


# ---------------------------------------------------------------------------
# Ruta para actuar sobre un contrato (a quién pedir explicaciones, a quién denunciar, cómo demandar)
# ---------------------------------------------------------------------------

@app.get("/api/contratos/{id_contrato}/ruta")
def ruta_contrato(id_contrato: str) -> dict[str, Any]:
    """Los pasos para este contrato, en lenguaje sencillo, con lo que ya se hizo y lo que toca ahora."""
    with get_db() as conn:
        r = ruta.construir(conn, id_contrato)
    if not r:
        raise HTTPException(status_code=404, detail="Contrato no encontrado")
    return r


@app.post("/api/contratos/{id_contrato}/documento")
def documento_contrato(id_contrato: str, req: DocumentoRequest) -> Response:
    """Word listo para firmar sobre un solo contrato: petición, denuncia, tutela, acción popular…"""
    with get_db() as conn:
        case = casos.caso_de_contrato(conn, id_contrato)
        if not case:
            raise HTTPException(status_code=404, detail="Contrato no encontrado")
        seg = seguimiento.obtener(conn, case["id"], historial=False)
    return _documento(case, seg, req, id_contrato)


@app.put("/api/contratos/{id_contrato}/seguimiento")
def seguimiento_contrato(id_contrato: str, datos: SeguimientoIn) -> dict[str, Any]:
    """Anota que ya se radicó (o en qué va) desde el contrato. Comparte el seguimiento con el caso de la entidad y el contratista."""
    with get_db() as conn:
        case = casos.caso_de_contrato(conn, id_contrato)
        if not case:
            raise HTTPException(status_code=404, detail="Contrato no encontrado")
        try:
            return seguimiento.guardar(conn, case["id"], datos.model_dump(exclude_unset=True), entidad=case["entidad"],
                                       proveedor_key=case["proveedor_key"], proveedor=case["proveedor"], id_contrato=id_contrato)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/contratos/{id_contrato}/comparar")
def comparar_contrato(id_contrato: str) -> dict[str, Any]:
    """Cuánto cuestan los contratos más parecidos de la base."""
    with get_db() as conn:
        r = comparador.comparar(conn, id_contrato)
    if r is None:
        raise HTTPException(status_code=404, detail="Contrato no encontrado")
    return r


# ---------------------------------------------------------------------------
# Procesos abiertos: todavía se pueden corregir
# ---------------------------------------------------------------------------

@app.get("/api/abiertos")
def listar_abiertos(
    q: str | None = Query(None, max_length=200), departamento: str | None = None, municipio: str | None = None, modalidad: str | None = None,
    solo_senales: bool = False, orden: str = Query("senales", pattern="^(senales|cierre|valor|nuevos)$"),
    limit: int = Query(30, ge=1, le=200), offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    with get_db() as conn:
        return abiertos.listar(conn, q, departamento, municipio, modalidad, solo_senales, orden, limit, offset)


@app.post("/api/abiertos/actualizar")
def actualizar_abiertos() -> dict[str, Any]:
    """Descarga los procesos abiertos (unos segundos) y calcula las novedades de lo que se vigila."""
    if jobs.busy():
        raise HTTPException(status_code=409, detail="Vigía está actualizando los contratos; al terminar también actualiza los procesos abiertos.")
    with get_db() as conn:
        try:
            r = abiertos.actualizar(conn)
        except ConnectionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {**r, "novedades": _calcular_novedades()}


@app.get("/api/abiertos/{id_proceso}")
def detalle_abierto(id_proceso: str) -> dict[str, Any]:
    with get_db() as conn:
        p = abiertos.obtener(conn, id_proceso)
    if not p:
        raise HTTPException(status_code=404, detail="Este proceso ya no está abierto.")
    return p


class ObservacionRequest(BaseModel):
    peticionario: Peticionario | None = None


@app.post("/api/abiertos/{id_proceso}/observacion")
def observacion_abierto(id_proceso: str, req: ObservacionRequest, formato: str = Query("texto", pattern="^(texto|docx)$")) -> Any:
    """La observación ciudadana al proceso, en texto para copiar o en Word."""
    pet = req.peticionario.model_dump() if req.peticionario else None
    with get_db() as conn:
        p = abiertos.obtener(conn, id_proceso)
    if not p:
        raise HTTPException(status_code=404, detail="Este proceso ya no está abierto.")
    if formato == "docx":
        return _attachment(abiertos.observacion_docx(p, pet), DOCX_MIME, f"observacion_{docgen._slug(p['referencia'] or id_proceso, 40)}.docx")
    return abiertos.observacion(p, pet)


# ---------------------------------------------------------------------------
# Vigilados y novedades
# ---------------------------------------------------------------------------

class VigiladoIn(BaseModel):
    tipo: str
    clave: str
    nombre: str | None = None


@app.get("/api/vigilados")
def listar_vigilados() -> dict[str, Any]:
    with get_db() as conn:
        return {"vigilados": vigilados.listar(conn), "sin_ver": vigilados.sin_ver(conn), "tipos": vigilados.TIPOS}


@app.post("/api/vigilados")
def agregar_vigilado(v: VigiladoIn) -> dict[str, Any]:
    with get_db() as conn:
        try:
            return vigilados.agregar(conn, v.tipo, v.clave, v.nombre)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/vigilados/{vid}")
def quitar_vigilado(vid: int) -> dict[str, Any]:
    with get_db() as conn:
        if not vigilados.quitar(conn, vid):
            raise HTTPException(status_code=404, detail="No estaba en tu lista.")
    return {"ok": True}


@app.get("/api/novedades")
def listar_novedades(vigilado: int | None = None, todas: bool = False, limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    with get_db() as conn:
        return {"sin_ver": vigilados.sin_ver(conn), "novedades": vigilados.novedades(conn, vigilado, not todas, limit)}


@app.post("/api/novedades/vistas")
def marcar_novedades(vigilado: int | None = None) -> dict[str, Any]:
    with get_db() as conn:
        return {"marcadas": vigilados.marcar_vistas(conn, vigilado), "sin_ver": vigilados.sin_ver(conn)}


class VigilanciaIn(BaseModel):
    vigilados: list[dict[str, Any]] = []


@app.post("/api/vigilancia")
def novedades_de_mi_lista(req: VigilanciaIn) -> dict[str, Any]:
    """Versión pública: qué hay de nuevo en la lista que guarda el navegador de quien pregunta."""
    if not publico.ACTIVO:
        raise HTTPException(status_code=404, detail="Solo existe en la versión de internet.")
    with get_db() as conn:
        return publico.vigilancia(conn, req.vigilados)


# ---------------------------------------------------------------------------
# Fichas de entidad, contratista, municipio o departamento
# ---------------------------------------------------------------------------

def _ficha(tipo: str, clave: str) -> dict[str, Any]:
    with get_db() as conn:
        if publico.ACTIVO and tipo != "proveedor":  # calculada con todos los contratos del lugar o la entidad, no solo con los publicados
            lista = publico.guardada(conn, publico.canonica(f"/api/ficha/{tipo}", {"clave": clave}))
            if lista:
                return json.loads(gzip.decompress(lista))
            raise HTTPException(status_code=404, detail="Vigía no tiene contratos de eso.")
        try:
            f = fichas.ficha(conn, tipo, clave)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not f:
        raise HTTPException(status_code=404, detail="Vigía no tiene contratos de eso.")
    return f


@app.get("/api/buscar")
def buscar_todo(q: str = Query(..., min_length=1, max_length=120)) -> dict[str, Any]:
    """Buscador general: contratos por número, entidades, municipios y contratistas por nombre o documento."""
    q = q.strip()
    with get_db() as conn:
        contratos = [dict(r) for r in conn.execute(
            "SELECT id_contrato, nombre_entidad, proveedor_adjudicado, valor_del_contrato FROM contratos WHERE id_contrato = ? LIMIT 1", (q.upper(),))]
        return {"contratos": contratos, "resultados": fichas.buscar(conn, q)}


@app.get("/api/ficha/{tipo}")
def ver_ficha(tipo: str, clave: str = Query(..., max_length=400)) -> dict[str, Any]:
    return _ficha(tipo, clave)


@app.get("/api/ficha/{tipo}/informe.pdf")
def informe_ficha(tipo: str, clave: str = Query(..., max_length=400)) -> Response:
    """Informe ciudadano en PDF, para compartir con la comunidad, una veeduría o un periodista."""
    f = _ficha(tipo, clave)
    try:
        contenido = fichas.pdf(f)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return _attachment(contenido, "application/pdf", f"informe_{tipo}_{docgen._slug(f['nombre'], 40)}.pdf")


# ---------------------------------------------------------------------------
# Estado de Vigía y respaldo
# ---------------------------------------------------------------------------

@app.get("/api/diagnostico")
def diagnostico_vigia() -> dict[str, Any]:
    with get_db() as conn:
        d = mantenimiento.diagnostico(conn, DB_PATH, revision_gratis.estado(), ocr.estado())
    d["auto_sync_horas"] = AUTO_SYNC_HOURS
    return d


@app.get("/api/respaldo.zip")
def descargar_respaldo(request: Request) -> Response:
    """Seguimiento, vigilados y revisiones, en un ZIP. Solo desde el computador donde corre Vigía."""
    if not _es_local(request):
        raise HTTPException(status_code=403, detail="El respaldo solo se puede descargar desde el computador donde corre Vigía.")
    with get_db() as conn:
        contenido = mantenimiento.respaldar(conn)
    return _attachment(contenido, "application/zip", f"vigia_respaldo_{datetime.now():%Y%m%d_%H%M}.zip")


@app.post("/api/respaldo/restaurar")
async def restaurar_respaldo(request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
    if not _es_local(request):
        raise HTTPException(status_code=403, detail="El respaldo solo se puede restaurar desde el computador donde corre Vigía.")
    contenido = await file.read(mantenimiento.MAX_RESPALDO + 1)
    if len(contenido) > mantenimiento.MAX_RESPALDO:
        raise HTTPException(status_code=400, detail="El archivo es demasiado grande para ser un respaldo de Vigía.")
    with get_db() as conn:
        try:
            return {"restaurado": mantenimiento.restaurar(conn, contenido)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/casos/paquete")
def paquete_casos(req: PaqueteRequest, f: Filters = Depends()) -> Response:
    """ZIP con guía de radicación, documentos por caso y archivo de seguimiento."""
    where_sql, params = f.where()
    with get_db() as conn:
        cases = casos.full_cases(conn, where_sql, params, max(1, min(req.limit, 200)), req.solidez_min)
    if not cases:
        raise HTTPException(status_code=404, detail="No hay casos con estos filtros. ¿Ya se ejecutó el análisis?")
    content = docgen.paquete(cases, req.peticionario.model_dump() if req.peticionario else None)
    return _attachment(content, "application/zip", f"vigia_casos_{datetime.now():%Y%m%d_%H%M}.zip")


@app.get("/api/enriquecimiento/status")
def enrichment_status() -> dict[str, Any]:
    status: dict[str, Any] = {}
    with get_db() as conn:
        total_providers = conn.execute("SELECT COUNT(DISTINCT documento_proveedor) FROM contratos").fetchone()[0]
        if irregularity_engine._table_exists(conn, "proveedores_enriquecidos"):
            status["rues"] = {
                "enriched": conn.execute("SELECT COUNT(*) FROM proveedores_enriquecidos").fetchone()[0],
                "found": conn.execute(
                    "SELECT COUNT(*) FROM proveedores_enriquecidos WHERE fecha_matricula NOT IN ('No encontrado', '')"
                ).fetchone()[0],
                "total_providers": total_providers,
            }
        else:
            status["rues"] = {"enriched": 0, "found": 0, "total_providers": total_providers}
        if irregularity_engine._table_exists(conn, "procesos"):
            status["procesos"] = {
                "ingested": conn.execute("SELECT COUNT(*) FROM procesos").fetchone()[0],
                "with_dates": conn.execute(
                    "SELECT COUNT(*) FROM procesos WHERE fecha_publicacion != '' AND fecha_cierre != ''"
                ).fetchone()[0],
                "joinable_with_contracts": conn.execute(
                    "SELECT COUNT(DISTINCT c.proceso_de_compra) FROM contratos c JOIN procesos p ON c.proceso_de_compra = p.proceso_de_compra"
                ).fetchone()[0],
            }
        else:
            status["procesos"] = {"ingested": 0, "with_dates": 0, "joinable_with_contracts": 0}
    return status


# ---------------------------------------------------------------------------
# Ingreso, administración y personas en línea (en internet lo atiende publico.Puerta con las mismas reglas)
# ---------------------------------------------------------------------------

if not publico.ACTIVO:
    equipo = cuentas.abrir(DB_PATH, publico=False)

    async def _de_cuentas(request: Request) -> Response:
        crudo = await request.body()
        try:
            if len(crudo) > cuentas.MAX_CUERPO:
                raise cuentas.Error(413, "Lo que enviaste es demasiado grande.")
            pedido = cuentas.Pedido(cuentas.leer_cuerpo(crudo), cuentas.leer_galleta(request.headers.get("cookie", "")), request.client.host if request.client else "",
                                    request.url.scheme == "https", request.headers.get("user-agent", ""), local=_es_local(request))
        except cuentas.Error as exc:
            return JSONResponse({"detail": str(exc)}, status_code=exc.codigo)
        if request.url.path == "/api/presencia":
            await run_in_threadpool(equipo.senal, pedido)
            return JSONResponse({})
        codigo, datos, galleta = await run_in_threadpool(equipo.atender, request.method, request.url.path, pedido)
        return JSONResponse(datos, status_code=codigo, headers={"Cache-Control": "no-store", **({"Set-Cookie": galleta} if galleta else {})})

    app.add_api_route("/api/presencia", _de_cuentas, methods=["POST"], include_in_schema=False)
    app.add_api_route("/api/cuenta", _de_cuentas, methods=["GET"], include_in_schema=False)
    for _raiz in ("/api/cuenta/{resto:path}", "/api/admin/{resto:path}"):
        app.add_api_route(_raiz, _de_cuentas, methods=["GET", "POST", "PUT", "DELETE"], include_in_schema=False)


# ---------------------------------------------------------------------------
# Frontend estático — se monta al final para no interceptar rutas /api/*
# ---------------------------------------------------------------------------
FRONTEND_DIR = BACKEND_DIR.parent / "frontend"

# El navegador debe revalidar siempre el HTML/JS/CSS: así una actualización del
# código nunca deja la página a medias (p. ej. «Cargando casos…» con JS viejo).
NO_CACHE = {"Cache-Control": "no-cache, must-revalidate"}

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static-files")

    @app.get("/")
    def serve_index() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "index.html", headers=NO_CACHE)

    @app.get("/{full_path:path}")
    def serve_frontend_files(full_path: str) -> FileResponse:
        file_path = (FRONTEND_DIR / full_path).resolve()
        # Evita path traversal (../../etc/passwd)
        if FRONTEND_DIR.resolve() in file_path.parents and file_path.is_file():
            return FileResponse(file_path, headers=NO_CACHE)
        return FileResponse(FRONTEND_DIR / "index.html", headers=NO_CACHE)


# ---------------------------------------------------------------------------
# Versión pública (VIGIA_PUBLICO=1): todo pasa primero por la puerta de publico.py
# ---------------------------------------------------------------------------
if publico.ACTIVO:
    app = publico.Puerta(app, DB_PATH, FRONTEND_DIR)  # type: ignore[assignment]
