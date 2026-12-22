"""
ingest_procesos.py — Downloads and ingests the SECOP II Processes dataset
Source: datos.gov.co — SECOP II - Procesos de Contratación
Dataset ID: p6dx-8zbt  (Socrata Open Data API)

This dataset contains licitación window dates (publication vs. closing),
number of bidders, and process metadata that maps to our contracts via
the 'proceso_de_compra' field.

Uso:
    python ingest_procesos.py                     # Solo los procesos de los contratos de tu base (rápido)
    python ingest_procesos.py --refrescar         # Igual, pero vuelve a descargar también los que ya tienes
    python ingest_procesos.py --todo              # TODO el dataset (más de 9 millones de filas: horas)
    python ingest_procesos.py --todo --limit 5000 # Solo las primeras 5000 filas (pruebas)
    python ingest_procesos.py --todo --resume     # Reanudar una descarga completa interrumpida

Por defecto se consultan, por lotes de identificadores (id_del_portafolio) y con varias consultas
a la vez, solo los procesos con convocatoria pública de tus contratos: la contratación directa y la
de régimen especial (más del 90 % de los contratos) no tienen ventana de ofertas ni oferentes, y la
regla R15 no las mira. Si se interrumpe (Ctrl+C), al volver a ejecutarlo sigue con los que faltan.
Al terminar vuelve a analizar los contratos (--sin-analizar para omitirlo); no hace falta el servidor.
"""

import sqlite3
import json
import urllib.request
import urllib.error
import time
import argparse
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturoTimeout
from pathlib import Path
from datetime import datetime

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import resolve_db_path  # noqa: E402
from irregularity_engine import analizar_desde_consola, sin_convocatoria  # noqa: E402

DB_PATH = resolve_db_path()  # misma base que la API (respeta SECOP_DB_PATH)

# Socrata SODA API - SECOP II Processes dataset
SECOP_PROCESOS_API = "https://www.datos.gov.co/resource/p6dx-8zbt.json"
PAGE_SIZE = 5000  # Max allowed by Socrata
LOTE_IDS = 250    # identificadores por consulta (la URL queda por debajo de 8 KB)
HILOS = 4         # consultas simultáneas a datos.gov.co

FIELD_MAP = {
    # Campo de p6dx-8zbt → columna local (verificado contra /api/views/p6dx-8zbt.json, dic. 2026)
    'id_del_portafolio': 'proceso_de_compra',         # = proceso_de_compra de los contratos
    'entidad': 'nombre_entidad',
    'departamento_entidad': 'departamento',
    'ciudad_entidad': 'municipio',
    'modalidad_de_contratacion': 'modalidad',
    'estado_del_procedimiento': 'estado_proceso',
    'precio_base': 'cuantia',
    'fecha_de_publicacion_del': 'fecha_publicacion',  # publicación de esa fase; «primera_publicacion» guarda la más antigua de todas
    'fecha_de_recepcion_de': 'fecha_cierre',          # fecha límite de recepción de ofertas
    'proveedores_unicos_con': 'numero_oferentes',     # proveedores únicos con respuesta
    'visualizaciones_del': 'visualizaciones',
    'fecha_adjudicacion': 'fecha_adjudicacion',
    'adjudicado': 'adjudicado',
    'valor_total_adjudicacion': 'valor_adjudicado',   # valor inicial, para comparar con el actual (R24)
    'tipo_de_contrato': 'tipo_contrato',
    'id_del_proceso': 'codigo_proceso',
}
EXTRA_COLUMNS = {"visualizaciones": "INTEGER", "fecha_adjudicacion": "TEXT", "adjudicado": "INTEGER",
                 "valor_adjudicado": "REAL", "primera_publicacion": "TEXT"}

# ---------------------------------------------------------------------------
# DB Setup
# ---------------------------------------------------------------------------

def get_connection():
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn

def ensure_table(silencioso: bool = False):
    with get_connection() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS procesos (
            proceso_de_compra TEXT PRIMARY KEY,
            nombre_entidad TEXT,
            departamento TEXT,
            municipio TEXT,
            modalidad TEXT,
            estado_proceso TEXT,
            cuantia REAL,
            fecha_publicacion TEXT,
            fecha_cierre TEXT,
            numero_oferentes INTEGER,
            tipo_contrato TEXT,
            codigo_proceso TEXT,
            ingested_at TEXT DEFAULT (datetime('now'))
        )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_proc_compra ON procesos(proceso_de_compra)")
        existentes = {r[1] for r in conn.execute("PRAGMA table_info(procesos)")}
        for col, typ in EXTRA_COLUMNS.items():
            if col not in existentes:
                conn.execute(f"ALTER TABLE procesos ADD COLUMN {col} {typ}")
        conn.commit()
        if not silencioso:
            print("✅ Tabla 'procesos' lista.")

# ---------------------------------------------------------------------------
# Download from Socrata API
# ---------------------------------------------------------------------------

def _abrir(url: str, timeout: int = 120):
    req = urllib.request.Request(url, headers={'Accept': 'application/json',
                                               'User-Agent': 'VigiaAnticorrupcion/2.0'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def fetch_por_ids(ids: list, abrir=None) -> list:
    """Filas del dataset de procesos para una lista de id_del_portafolio (= proceso_de_compra)."""
    import urllib.parse
    if not ids:
        return []
    lista = ",".join("'" + str(i).replace("'", "''") + "'" for i in ids)
    params = urllib.parse.urlencode({
        '$where': f'id_del_portafolio in({lista})',
        '$limit': 50000,  # un portafolio tiene pocas fases; sobra para LOTE_IDS identificadores
    })
    return (abrir or _abrir)(f"{SECOP_PROCESOS_API}?{params}")


def fetch_page(offset: int, limit: int) -> list:
    """Fetch one page of records from the Socrata API."""
    import urllib.parse
    params = urllib.parse.urlencode({
        '$limit': limit,
        '$offset': offset,
        '$order': 'id_del_proceso',
    })
    url = f"{SECOP_PROCESOS_API}?{params}"
    
    req = urllib.request.Request(
        url,
        headers={
            'Accept': 'application/json',
            'User-Agent': 'VigiaAnticorrupcion/2.0',
        }
    )
    
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode('utf-8'))


def parse_record(rec: dict) -> dict | None:
    """Map a Socrata record to our DB schema."""
    try:
        row = {}
        
        # The join key: id_del_portafolio in processes = proceso_de_compra in contracts
        row['proceso_de_compra'] = rec.get('id_del_portafolio', rec.get('id_del_proceso', ''))
        if not row['proceso_de_compra']:
            return None
        
        row['nombre_entidad'] = rec.get('entidad', '')
        row['departamento'] = rec.get('departamento_entidad', '')
        row['municipio'] = rec.get('ciudad_entidad', '')
        row['modalidad'] = rec.get('modalidad_de_contratacion', '')
        row['estado_proceso'] = rec.get('estado_del_procedimiento', rec.get('estado_resumen', ''))
        
        # Cuantía
        cuantia_raw = rec.get('precio_base', rec.get('valor_total_adjudicacion', '0'))
        try:
            row['cuantia'] = float(str(cuantia_raw).replace(',', '').replace('$', '')) if cuantia_raw else None
        except:
            row['cuantia'] = None
        
        # Fechas para R15: publicación de esta fase y fecha límite de recepción de ofertas.
        # (Antes se usaba fecha_de_publicacion_fase_3, que es OTRA fecha de publicación y daba ventanas de 0 días.)
        row['fecha_publicacion'] = rec.get('fecha_de_publicacion_del', '')
        row['fecha_cierre'] = rec.get('fecha_de_recepcion_de') or rec.get('fecha_de_apertura_de_respuesta') or ''
        row['fecha_adjudicacion'] = rec.get('fecha_adjudicacion') or ''
        for df in ('fecha_publicacion', 'fecha_cierre', 'fecha_adjudicacion'):
            if row[df] and 'T' in str(row[df]):
                row[df] = str(row[df]).split('T')[0]
        row['primera_publicacion'] = row['fecha_publicacion'] or ''

        def entero(*claves):
            for k in claves:
                try:
                    if rec.get(k) not in (None, ''):
                        return int(float(str(rec[k])))
                except ValueError:
                    continue
            return None

        # Oferentes: proveedores únicos con respuesta (conteo_de_respuestas_a_ofertas suele venir en 0).
        row['numero_oferentes'] = entero('proveedores_unicos_con', 'respuestas_al_procedimiento')
        row['visualizaciones'] = entero('visualizaciones_del')
        row['adjudicado'] = 1 if str(rec.get('adjudicado', '')).strip().lower() in ('si', 'sí') else 0
        
        try:
            row['valor_adjudicado'] = float(str(rec.get('valor_total_adjudicacion') or 0).replace(',', '').replace('$', ''))
        except ValueError:
            row['valor_adjudicado'] = 0.0

        row['tipo_contrato'] = rec.get('tipo_de_contrato', '')
        row['codigo_proceso'] = rec.get('id_del_proceso', '')
        
        return row
    except Exception as e:
        return None


def ingest(limit_total=None, resume=False):
    ensure_table()
    
    with get_connection() as conn:
        existing_count = conn.execute("SELECT COUNT(*) FROM procesos").fetchone()[0]
    
    if resume and existing_count > 0:
        print(f"📊 {existing_count:,} procesos ya en BD. Continuando desde donde quedó...")
        start_offset = (existing_count // PAGE_SIZE) * PAGE_SIZE
    else:
        if not resume:
            with get_connection() as conn:
                conn.execute("DELETE FROM procesos")
                conn.commit()
            print("🗑️  Tabla 'procesos' limpiada.")
        start_offset = 0
    
    total_inserted = existing_count if resume else 0
    offset = start_offset
    
    print(f"🌐 Descargando dataset SECOP II Procesos desde datos.gov.co...")
    print(f"   API: {SECOP_PROCESOS_API}")
    
    while True:
        if limit_total and total_inserted >= limit_total:
            break
        
        page_limit = min(PAGE_SIZE, limit_total - total_inserted) if limit_total else PAGE_SIZE
        
        print(f"  📥 Página offset={offset} ({total_inserted:,} procesados)...", end='', flush=True)
        
        try:
            records = fetch_page(offset, page_limit)
        except Exception as e:
            print(f" ❌ Error: {e}")
            print("  Reintentando en 5 segundos...")
            time.sleep(5)
            try:
                records = fetch_page(offset, page_limit)
            except Exception as e2:
                print(f" ❌ Error definitivo: {e2}. Deteniendo ingesta.")
                break
        
        if not records:
            print(" ✅ Sin más registros. Ingesta completada.")
            break
        
        rows = [parse_record(r) for r in records]
        rows = [r for r in rows if r is not None]
        guardar(rows)

        total_inserted += len(records)
        offset += len(records)
        print(f" ✅ +{len(rows)} procesos ({total_inserted:,} total)")
        
        if len(records) < page_limit:
            print("✅ Ingesta completada (última página).")
            break
        
        time.sleep(0.3)  # Small pause between pages

    resumen()


def guardar(rows: list) -> None:
    """Inserta o actualiza procesos. Un portafolio tiene una fila por fase (borrador, manifestación de interés,
    ofertas): se conserva la adjudicada (o la última que llegue si ninguna lo está) y, aparte, la fecha en que se
    publicó por primera vez. Sin ella, R15 contaba solo los días de la última fase."""
    if not rows:
        return
    with get_connection() as conn:
        conn.executemany("""
            INSERT INTO procesos
                (proceso_de_compra, nombre_entidad, departamento, municipio,
                 modalidad, estado_proceso, cuantia, fecha_publicacion,
                 fecha_cierre, numero_oferentes, tipo_contrato, codigo_proceso,
                 visualizaciones, fecha_adjudicacion, adjudicado, valor_adjudicado, primera_publicacion)
            VALUES
                (:proceso_de_compra, :nombre_entidad, :departamento, :municipio,
                 :modalidad, :estado_proceso, :cuantia, :fecha_publicacion,
                 :fecha_cierre, :numero_oferentes, :tipo_contrato, :codigo_proceso,
                 :visualizaciones, :fecha_adjudicacion, :adjudicado, :valor_adjudicado, :primera_publicacion)
            ON CONFLICT(proceso_de_compra) DO UPDATE SET
                nombre_entidad=excluded.nombre_entidad, departamento=excluded.departamento,
                municipio=excluded.municipio, modalidad=excluded.modalidad,
                estado_proceso=excluded.estado_proceso, cuantia=excluded.cuantia,
                fecha_publicacion=excluded.fecha_publicacion, fecha_cierre=excluded.fecha_cierre,
                numero_oferentes=excluded.numero_oferentes, tipo_contrato=excluded.tipo_contrato,
                codigo_proceso=excluded.codigo_proceso, visualizaciones=excluded.visualizaciones,
                fecha_adjudicacion=excluded.fecha_adjudicacion, adjudicado=excluded.adjudicado,
                valor_adjudicado=excluded.valor_adjudicado
            WHERE excluded.adjudicado >= COALESCE(procesos.adjudicado, 0)
        """, rows)
        # Si la fila guardada estaba adjudicada y la nueva no, se conserva la vieja: que no quede
        # «sin dato» de valor adjudicado, o se volvería a pedir en cada actualización.
        conn.executemany("""UPDATE procesos SET valor_adjudicado = :valor_adjudicado
            WHERE proceso_de_compra = :proceso_de_compra AND valor_adjudicado IS NULL""", rows)
        conn.executemany("""UPDATE procesos SET primera_publicacion = :primera_publicacion
            WHERE proceso_de_compra = :proceso_de_compra AND (primera_publicacion IS NULL OR primera_publicacion = ''
                  OR (:primera_publicacion != '' AND primera_publicacion > :primera_publicacion))""", rows)
        conn.commit()


def pendientes(refrescar: bool = False) -> list:
    """Procesos con convocatoria pública de los contratos locales que faltan (o que se bajaron con
    una versión vieja, sin 'adjudicado', 'valor_adjudicado' o 'primera_publicacion'). Con refrescar=True, todos los de esos contratos."""
    filtro = "" if refrescar else "AND (p.proceso_de_compra IS NULL OR p.adjudicado IS NULL OR p.valor_adjudicado IS NULL OR p.primera_publicacion IS NULL)"
    ids = set()
    with get_connection() as conn:
        for proceso, modalidad in conn.execute(f"""
                SELECT DISTINCT c.proceso_de_compra, c.modalidad_de_contratacion
                FROM contratos c LEFT JOIN procesos p ON p.proceso_de_compra = c.proceso_de_compra
                WHERE c.proceso_de_compra IS NOT NULL AND c.proceso_de_compra != '' {filtro}"""):
            if not sin_convocatoria(modalidad):  # R15 no evalúa directa ni régimen especial
                ids.add(proceso)
    return sorted(ids)


def _bajar_lote(lote: list, abrir=None):
    """(filas, None) o (None, último error) tras tres intentos."""
    error = None
    for intento in range(3):
        try:
            return fetch_por_ids(lote, abrir), None
        except Exception as e:  # red, cuota o error temporal del portal
            error = e
            if intento < 2:
                time.sleep(5 * (intento + 1))
    return None, error


def _esperar(futuro):
    # Espera con tiempo límite para que Ctrl+C funcione también en Windows.
    while True:
        try:
            return futuro.result(timeout=0.5)
        except FuturoTimeout:
            continue


def ingest_contratos(refrescar: bool = False, abrir=None, hilos: int = HILOS,
                     progreso=None, silencioso: bool = False) -> dict:
    """Descarga solo los procesos (con convocatoria pública) de los contratos que ya están en la base.
    progreso(hechos, total) se llama tras cada lote (lo usa el dashboard)."""
    out = (lambda *a, **k: None) if silencioso else print
    ensure_table(silencioso)
    ids = pendientes(refrescar)
    lotes = [ids[i:i + LOTE_IDS] for i in range(0, len(ids), LOTE_IDS)]
    if progreso:
        progreso(0, len(ids))
    out(f"🌐 {len(ids):,} procesos con convocatoria pública por descargar "
          f"({len(lotes):,} consultas, {max(1, hilos)} a la vez). La contratación directa no se descarga: R15 no la usa.")
    encontrados = fallidos = hechos = 0
    ex = ThreadPoolExecutor(max_workers=max(1, hilos))
    futuros = [ex.submit(_bajar_lote, lote, abrir) for lote in lotes]
    try:
        for n, (lote, futuro) in enumerate(zip(lotes, futuros), 1):
            records, error = _esperar(futuro)
            hechos += len(lote)
            prefijo = f"  📥 Lote {n:,}/{len(lotes):,} ({hechos:,} de {len(ids):,})..."
            if records is None:
                fallidos += len(lote)
                out(f"{prefijo} ❌ {error} — se omite (vuelve a ejecutar el script para reintentarlo)")
                if progreso:
                    progreso(hechos, len(ids))
                continue
            rows = [r for r in (parse_record(x) for x in records) if r is not None]
            guardar(rows)
            hallados = len({r['proceso_de_compra'] for r in rows} & set(lote))
            encontrados += hallados
            out(f"{prefijo} ✅ {hallados} encontrados")
            if progreso:
                progreso(hechos, len(ids))
    except KeyboardInterrupt:
        print("\n⏹️  Detenido. Lo descargado quedó guardado: vuelve a ejecutar el script para seguir.")
        ex.shutdown(wait=False, cancel_futures=True)
        raise SystemExit(130)
    ex.shutdown()
    no_publicados = len(ids) - encontrados - fallidos
    if no_publicados > 0:
        out(f"ℹ️  {no_publicados:,} procesos no aparecen en el dataset de datos.gov.co.")
    if not silencioso:
        resumen()
    return {"pedidos": len(ids), "encontrados": encontrados, "fallidos": fallidos}


def resumen():
    with get_connection() as conn:
        final_count = conn.execute("SELECT COUNT(*) FROM procesos").fetchone()[0]
        with_dates = conn.execute(
            "SELECT COUNT(*) FROM procesos WHERE fecha_publicacion != '' AND fecha_cierre != ''"
        ).fetchone()[0]
        
        # How many can be joined with contratos?
        joinable = conn.execute("""
            SELECT COUNT(DISTINCT c.proceso_de_compra)
            FROM contratos c
            JOIN procesos p ON c.proceso_de_compra = p.proceso_de_compra
        """).fetchone()[0]
    
    print(f"\n✅ Resultado final:")
    print(f"   Total procesos en BD   : {final_count:,}")
    print(f"   Con fechas pub/cierre  : {with_dates:,}")
    print(f"   Joinables con contratos: {joinable:,}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Ingesta de SECOP II Procesos')
    parser.add_argument('--todo', action='store_true',
                        help='Descargar el dataset completo (más de 9 millones de filas; tarda horas)')
    parser.add_argument('--refrescar', action='store_true',
                        help='Volver a descargar también los procesos que ya están en la base')
    parser.add_argument('--hilos', type=int, default=HILOS, help=f'Consultas simultáneas (por defecto {HILOS})')
    parser.add_argument('--sin-analizar', action='store_true',
                        help='No volver a analizar los contratos al terminar')
    parser.add_argument('--limit', type=int, default=None, help='Con --todo: límite de registros a descargar')
    parser.add_argument('--resume', action='store_true', help='Con --todo: reanudar ingesta incompleta')
    args = parser.parse_args()
    if args.todo:
        ingest(limit_total=args.limit, resume=args.resume)
    else:
        ingest_contratos(refrescar=args.refrescar, hilos=args.hilos)
    if args.sin_analizar:
        print("\n💡 Para ver las alertas de R15, analiza de nuevo: pulsa «Actualizar» en el dashboard "
              "o ejecuta este script sin --sin-analizar.")
    else:
        print()
        analizar_desde_consola(DB_PATH, ("R15_VENTANA_LICITACION_CORTA", "R15_OFERENTE_UNICO",
                                         "R24_ADICION_SUPERA_TOPE", "R28_OFERENTE_UNICO_REITERADO"))
