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
    VIGIA_RULES_CONFIG     JSON para activar/desactivar o recalibrar reglas

Documentación interactiva: http://127.0.0.1:8001/docs
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from contextlib import asynccontextmanager, contextmanager
from typing import Any, Callable, Iterator

BACKEND_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR.parent))

from fastapi import Depends, FastAPI, File, HTTPException, Query, UploadFile  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from pydantic import BaseModel  # noqa: E402

import casos  # noqa: E402
import db  # noqa: E402
import docgen  # noqa: E402
import importer  # noqa: E402
import reports  # noqa: E402
from irregularity_engine import RULES, IrregularityEngine  # noqa: E402

log = logging.getLogger("vigia.api")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

DB_PATH = db.resolve_db_path()
irregularity_engine = IrregularityEngine(DB_PATH)

AUTO_SYNC_HOURS = float(os.environ.get("VIGIA_AUTO_SYNC_HOURS", "6"))
INITIAL_DAYS = int(os.environ.get("VIGIA_INITIAL_DAYS", "30"))

@asynccontextmanager
async def lifespan(_app: FastAPI):
    with get_db() as conn:
        db.init_schema(conn)
    if os.environ.get("VIGIA_DISABLE_BACKGROUND") != "1":
        threading.Thread(target=_auto_sync_loop, daemon=True).start()
    yield


app = FastAPI(title="SECOP Vigía API", version="0.2.0", lifespan=lifespan)

# CORS abierto para desarrollo local. Si despliegas esto públicamente,
# restringe allow_origins a los dominios reales del frontend.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    conn = db.connect(DB_PATH)
    try:
        yield conn
        conn.commit()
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
        job["step"] = "analizando"
        scan = irregularity_engine.run_full_scan()
        return {"descargados": downloaded, "scan": scan}

    return work


def _scan_only(job: dict[str, Any]) -> dict[str, Any]:
    job["step"] = "analizando"
    return {"scan": irregularity_engine.run_full_scan()}


def _auto_sync_loop() -> None:
    """Sincroniza SECOP y re-analiza periódicamente, sin intervención."""
    # Primera vez: si la base está vacía, sembrarla.
    try:
        with get_db() as conn:
            count = conn.execute("SELECT COUNT(*) FROM contratos").fetchone()[0]
            scanned = conn.execute("SELECT COUNT(*) FROM scan_runs WHERE status='ok'").fetchone()[0]
        if count == 0:
            log.info("Base vacía: descargando los últimos %s días de SECOP II…", INITIAL_DAYS)
            jobs.start("sync_inicial", _ingest_and_scan(INITIAL_DAYS))
        elif scanned == 0:
            jobs.start("escaneo_inicial", _scan_only)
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
        where.append("(c.nombre_entidad LIKE ? OR c.proveedor_adjudicado LIKE ? OR c.documento_proveedor = ? OR c.id_contrato = ? OR c.objeto_del_contrato LIKE ?)")
        like = f"%{q}%"
        params.extend([like, like, q, q, like])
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
                   COALESCE(SUM(c.valor_del_contrato), 0) AS valor_total,
                   COUNT(DISTINCT c.nombre_entidad) AS num_entidades,
                   COUNT(DISTINCT c.proveedor_adjudicado) AS num_proveedores,
                   MIN(c.fecha_de_firma) AS fecha_min,
                   MAX(c.fecha_de_firma) AS fecha_max
            FROM contratos c {where_sql}
            """,
            params,
        ).fetchone()
        return dict(row)


def _top(field: str, f: Filters, limit: int) -> list[dict[str, Any]]:
    where_sql, params = f.where([f"c.{field} IS NOT NULL"])
    with get_db() as conn:
        rows = conn.execute(
            f"""
            SELECT c.{field} AS nombre, COUNT(*) AS num_contratos, COALESCE(SUM(c.valor_del_contrato), 0) AS valor_total
            FROM contratos c {where_sql}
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
                FROM contratos c {where_sql} GROUP BY modalidad ORDER BY num_contratos DESC""",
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
                       COALESCE(SUM(c.valor_del_contrato), 0) AS valor_total
                FROM contratos c {where_sql} GROUP BY periodo ORDER BY periodo ASC""",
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
    order_sql = {
        "fecha": "c.fecha_de_firma DESC",
        "riesgo": "COALESCE(rs.total_score,0) DESC, c.valor_del_contrato DESC",
        "prioridad": "COALESCE(rs.priority,0) DESC",
        "valor": "c.valor_del_contrato DESC",
    }[orden]

    with get_db() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM contratos c LEFT JOIN risk_scores rs ON c.id_contrato = rs.id_contrato {where_sql}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT c.id_contrato, c.nombre_entidad, c.departamento, c.municipio, c.proveedor_adjudicado,
                   c.valor_del_contrato, c.fecha_de_firma, c.modalidad_de_contratacion,
                   c.estado_contrato, c.urlproceso,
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
                      proceso_de_compra, urlproceso, departamento, municipio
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
                """SELECT COUNT(*) AS contratos, COUNT(DISTINCT nombre_entidad) AS entidades,
                          COALESCE(SUM(valor_del_contrato),0) AS valor_total
                   FROM contratos WHERE documento_proveedor = ?""",
                (contrato_info["documento_proveedor"],),
            ).fetchone()
            prov_ctx = dict(r)

    rs = result["risk_score"]
    return {
        "id_contrato": id_contrato,
        "contrato": contrato_info,
        "risk_score": rs["total_score"] if rs else 0,
        "risk_level": rs["risk_level"] if rs else "sin_alertas",
        "priority": rs.get("priority") if rs else 0,
        "alertas": result["alerts"],
        "rues": rues_info,
        "proveedor": prov_ctx,
    }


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
        {"id": rid, **meta, "activa": irregularity_engine._rule_enabled(rid), "alertas": counts.get(rid, 0)}
        for rid, meta in RULES.items()
    ]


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
            f"SELECT COALESCE(SUM(c.valor_del_contrato),0) FROM risk_scores rs JOIN contratos c ON rs.id_contrato = c.id_contrato {where_sql} {'AND' if where_sql else 'WHERE'} rs.risk_level IN ('alto','critico')",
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
    nivel: str | None = Query("alto,critico"),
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
TIPOS_DOCUMENTO = {"peticion_entidad", "solicitud_contraloria", "solicitud_procuraduria", "solicitud_fiscalia", "solicitud_transparencia"}


def _attachment(content: bytes, media: str, filename: str) -> Response:
    return Response(content=content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/casos")
def list_casos(
    f: Filters = Depends(),
    limit: int = Query(30, ge=1, le=500),
    solidez_min: str | None = Query(None, pattern="^(debil|media|fuerte)$"),
) -> list[dict[str, Any]]:
    """Casos (entidad + proveedor) con evidencia agrupada, ordenados por solidez y prioridad."""
    where_sql, params = f.where()
    with get_db() as conn:
        return casos.list_cases(conn, where_sql, params, limit, solidez_min)


@app.get("/api/casos/{case_id}")
def get_caso(case_id: str) -> dict[str, Any]:
    with get_db() as conn:
        case = casos.get_case(conn, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Caso no encontrado (¿se volvió a ejecutar el análisis?)")
    return case


@app.post("/api/casos/{case_id}/documento")
def documento_caso(case_id: str, req: DocumentoRequest) -> Response:
    """Genera el Word para radicar: petición a la entidad o solicitud ante un órgano de control."""
    if req.tipo not in TIPOS_DOCUMENTO:
        raise HTTPException(status_code=400, detail=f"Tipo no válido. Opciones: {sorted(TIPOS_DOCUMENTO)}")
    with get_db() as conn:
        case = casos.get_case(conn, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Caso no encontrado")
    content = docgen.documento(case, req.tipo, req.peticionario.model_dump() if req.peticionario else None)
    name = f"{req.tipo}_{docgen._slug(case['entidad'], 30)}_{case_id}.docx"
    return _attachment(content, DOCX_MIME, name)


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
# Frontend estático — se monta al final para no interceptar rutas /api/*
# ---------------------------------------------------------------------------
FRONTEND_DIR = BACKEND_DIR.parent / "frontend"

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static-files")

    @app.get("/")
    def serve_index() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "index.html")

    @app.get("/{full_path:path}")
    def serve_frontend_files(full_path: str) -> FileResponse:
        file_path = (FRONTEND_DIR / full_path).resolve()
        # Evita path traversal (../../etc/passwd)
        if FRONTEND_DIR.resolve() in file_path.parents and file_path.is_file():
            return FileResponse(file_path)
        return FileResponse(FRONTEND_DIR / "index.html")
