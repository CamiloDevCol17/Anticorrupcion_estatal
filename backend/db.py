"""
db.py — Capa de datos compartida por la ingesta, el motor de reglas y la API.

Responsabilidades:
  * Resolver la ruta de secop.db de forma única para todos los scripts.
  * Crear/migrar el esquema de la tabla `contratos`.
  * Normalizar un registro crudo de SECOP II en columnas tipadas, para que el
    motor de reglas NO tenga que parsear `raw_json` en cada regla (era el
    principal cuello de botella al analizar cientos de miles de contratos).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote

BACKEND_DIR = Path(__file__).resolve().parent
ROOT_DIR = BACKEND_DIR.parent

# Versión del esquema normalizado. Si cambia, los contratos existentes se
# re-normalizan automáticamente desde raw_json al arrancar.
SCHEMA_VERSION = 5

# Versión pública (la que se abre en internet): la base viene preparada y nadie puede cambiarla. Ver publico.py.
SOLO_LECTURA = os.environ.get("VIGIA_PUBLICO") == "1"


def resolve_db_path() -> Path:
    env_path = os.environ.get("SECOP_DB_PATH")
    if env_path:
        return Path(env_path)
    for candidate in (BACKEND_DIR / "secop.db", ROOT_DIR / "secop.db"):
        if candidate.exists():
            return candidate
    return BACKEND_DIR / "secop.db"


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    if SOLO_LECTURA:
        # immutable: SQLite no revisa bloqueos ni cambios. El archivo nunca se modifica: cuando hay datos nuevos se reemplaza entero.
        conn = sqlite3.connect(f"file:{quote(str(db_path or resolve_db_path()))}?mode=ro&immutable=1", uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA mmap_size=1073741824")
        conn.create_function("vigia_norm", 1, _sin_tildes, deterministic=True)
        return conn
    conn = sqlite3.connect(str(db_path or resolve_db_path()), timeout=60, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=60000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.create_function("vigia_norm", 1, _sin_tildes, deterministic=True)
    return conn


_TILDES = [(a, b) for a, b in zip("áéíóúüñàèìòùâêîôûäëïöãõç", "aeiouunaeiouaeiouaeioaoc")]


def _sin_tildes(texto: Any) -> str:
    """«Alimentación ESCOLAR» → «alimentacion escolar» (para buscar sin importar tildes ni mayúsculas)."""
    if texto is None:
        return ""
    s = str(texto).lower()
    if not s.isascii():
        for con, sin in _TILDES:  # varios replace() son más rápidos que recorrer letra por letra
            s = s.replace(con, sin)
    return s


def filtro_texto(campos: Iterable[str], texto: str) -> tuple[str, list[str]]:
    """Condición SQL «alguno de estos campos contiene el texto», sin importar tildes ni mayúsculas.

    SQLite no ignora las tildes. Primero filtra con un comodín donde podría ir una letra con tilde (rápido) y solo a lo que
    pasa le quita las tildes para comprobarlo.
    """
    limpio = " ".join(_sin_tildes(texto).split())
    escapado = re.sub(r"([\\%_])", r"\\\1", limpio)
    comodin = re.sub(r"[aeioun]", "_", escapado)
    conds, params = [], []
    for campo in campos:
        conds.append(f"({campo} LIKE ? ESCAPE '\\' AND vigia_norm({campo}) LIKE ? ESCAPE '\\')")
        params += [f"%{comodin}%", f"%{escapado}%"]
    return f"({' OR '.join(conds)})", params


def filtro_fts(texto: str) -> str | None:
    """«Alimentación escolar» → «"alimentacion"* AND "escolar"*» para los índices de búsqueda de la versión pública.

    Las palabras que tienen todos los contratos («de», «para»…) no se buscan, y las de una o dos letras solo valen completas."""
    palabras = [w for w in re.findall(r"[a-z0-9]+", _sin_tildes(texto)) if w not in _PALABRAS_VACIAS]
    return " AND ".join(f'"{w}"*' if len(w) > 2 else f'"{w}"' for w in palabras[:12]) or None


_PALABRAS_VACIAS = frozenset("a al con de del e el en la las lo los o para por que se sin su sus un una y".split())


# ---------------------------------------------------------------------------
# Esquema
# ---------------------------------------------------------------------------

# Columnas normalizadas (además de las originales). nombre -> tipo SQL
NORMALIZED_COLUMNS: dict[str, str] = {
    "municipio": "TEXT",
    "nit_entidad": "TEXT",
    "documento_proveedor": "TEXT",
    "proveedor_key": "TEXT",
    "tipo_doc_proveedor": "TEXT",
    "proceso_de_compra": "TEXT",
    "objeto_del_contrato": "TEXT",
    "tipo_de_contrato": "TEXT",
    "fecha_inicio": "TEXT",
    "fecha_fin": "TEXT",
    "duracion_dias": "INTEGER",
    "dias_adicionados": "INTEGER",
    "valor_pagado": "REAL",
    "pago_adelantado": "INTEGER",
    "representante_legal_id": "TEXT",
    "representante_legal_nombre": "TEXT",
    "domicilio_representante": "TEXT",
    "justificacion_modalidad": "TEXT",
    "origen_recursos": "TEXT",
    "orden_entidad": "TEXT",
    "supervisor_doc": "TEXT",
    "supervisor_nombre": "TEXT",
    "ordenador_doc": "TEXT",
    "ordenador_nombre": "TEXT",
    "liquidado": "INTEGER",
    "schema_version": "INTEGER",
}

BASE_COLUMNS = [
    "id_contrato", "nombre_entidad", "departamento", "proveedor_adjudicado",
    "valor_del_contrato", "fecha_de_firma", "modalidad_de_contratacion",
    "estado_contrato", "urlproceso",
]

INDEXES = {
    "idx_entidad": "nombre_entidad",
    "idx_proveedor": "proveedor_adjudicado",
    "idx_fecha_firma": "fecha_de_firma",
    "idx_departamento": "departamento",
    "idx_modalidad": "modalidad_de_contratacion",
    "idx_municipio": "municipio",
    "idx_doc_proveedor": "documento_proveedor",
    "idx_proceso": "proceso_de_compra",
    "idx_rep_legal": "representante_legal_id",
    "idx_prov_key": "proveedor_key",
    "idx_entidad_prov": "nombre_entidad, proveedor_key",
    "idx_entidad_rep": "nombre_entidad, representante_legal_id",
    "idx_supervisor": "supervisor_doc, nit_entidad",
}


def init_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS contratos (
            id_contrato TEXT PRIMARY KEY,
            nombre_entidad TEXT,
            departamento TEXT,
            proveedor_adjudicado TEXT,
            valor_del_contrato REAL,
            fecha_de_firma TEXT,
            modalidad_de_contratacion TEXT,
            estado_contrato TEXT,
            urlproceso TEXT,
            raw_json TEXT NOT NULL,
            ingested_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ingest_state (
            dataset_id TEXT PRIMARY KEY,
            last_cutoff TEXT NOT NULL,
            last_run_at TEXT NOT NULL,
            records_last_run INTEGER
        )
        """
    )
    existing = {r[1] for r in conn.execute("PRAGMA table_info(contratos)")}
    for col, typ in NORMALIZED_COLUMNS.items():
        if col not in existing:
            conn.execute(f"ALTER TABLE contratos ADD COLUMN {col} {typ}")
    for name, col in INDEXES.items():
        conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON contratos({col})")
    conn.commit()
    backfill_normalized(conn)


def _sql_nulos(expr: str) -> str:
    """Equivalente en SQL de clean_str() para un texto: None si está vacío o es «no definido», etc."""
    nulos = ", ".join("'" + n.replace("'", "''") + "'" for n in sorted(_NULLS))
    return f"(CASE WHEN trim({expr}) = '' OR lower(trim({expr})) IN ({nulos}) THEN NULL ELSE trim({expr}) END)"


def _sql_documento(campo: str) -> str:
    """Equivalente en SQL de clean_documento() para los signos que usa SECOP en los documentos."""
    expr = f"json_extract(raw_json, '$.{campo}')"
    limpio = _sql_nulos(expr)
    for signo in (".", "-", " ", ",", "/", "_"):
        limpio = f"replace({limpio}, '{signo}', '')"
    return f"NULLIF({limpio}, '')"


# Migraciones que solo agregan columnas que salen directo de raw_json: se hacen con un UPDATE en SQL
# (segundos) en lugar de re-normalizar cada contrato en Python (minutos con cientos de miles).
def _migraciones_sql() -> dict[int, str]:
    return {
        # 3 → 4: orden de la entidad (nacional / territorial), usado por R23.
        3: "orden_entidad = " + _sql_nulos(
            "COALESCE(NULLIF(json_extract(raw_json, '$.orden'), ''), json_extract(raw_json, '$.orden_entidad'))"),
        # 4 → 5: supervisor, ordenador del gasto y liquidación, usados por R25, R26 y las fichas.
        4: ", ".join((
            "supervisor_doc = " + _sql_documento("n_mero_de_documento_supervisor"),
            "supervisor_nombre = " + _sql_nulos("json_extract(raw_json, '$.nombre_supervisor')"),
            "ordenador_doc = " + _sql_documento("n_mero_de_documento_ordenador_del_gasto"),
            "ordenador_nombre = " + _sql_nulos("json_extract(raw_json, '$.nombre_ordenador_del_gasto')"),
            "liquidado = CASE lower(trim(json_extract(raw_json, '$.liquidaci_n'))) "
            "WHEN 'si' THEN 1 WHEN 'sí' THEN 1 WHEN 'no' THEN 0 END",
        )),
    }


def backfill_normalized(conn: sqlite3.Connection, chunk: int = 5000) -> int:
    """Re-normaliza contratos ingeridos con una versión anterior del esquema (una sola vez por versión)."""
    pendientes = conn.execute(
        "SELECT COUNT(*) FROM contratos WHERE schema_version IS NULL OR schema_version < ?", (SCHEMA_VERSION,)
    ).fetchone()[0]
    if not pendientes:
        return 0
    print(f"🔧 Actualizando la base de datos a la versión {SCHEMA_VERSION}: {pendientes:,} contratos "
          "(solo se hace una vez)…", flush=True)
    total = 0
    # Camino rápido: versiones cuya diferencia es una columna que se lee de raw_json con SQL.
    migraciones = _migraciones_sql()
    for version in range(min(migraciones), SCHEMA_VERSION):
        if version not in migraciones:
            break
        try:
            cur = conn.execute(
                f"UPDATE contratos SET {migraciones[version]}, schema_version = ? "
                "WHERE schema_version = ? AND json_valid(raw_json)", (version + 1, version))
        except sqlite3.OperationalError:  # SQLite sin funciones JSON: se usa el camino general
            break
        conn.commit()
        if version + 1 == SCHEMA_VERSION:  # las que vienen de más atrás pasan por varios pasos: se cuentan una vez
            total += cur.rowcount
    # Camino general: re-normalizar desde raw_json lo que quede.
    while True:
        rows = conn.execute(
            "SELECT rowid, raw_json FROM contratos WHERE schema_version IS NULL OR schema_version < ? LIMIT ?",
            (SCHEMA_VERSION, chunk),
        ).fetchall()
        if not rows:
            break
        records = []
        for _rowid, raw in rows:
            try:
                records.append(json.loads(raw))
            except (TypeError, json.JSONDecodeError):
                continue
        upsert_records(conn, records, keep_ingested_at=True)
        # Marcar las filas leídas aunque su raw_json esté dañado o ya no produzca el mismo id:
        # así el ciclo nunca vuelve a leer las mismas filas.
        conn.executemany("UPDATE contratos SET schema_version = ? WHERE rowid = ?",
                         [(SCHEMA_VERSION, r[0]) for r in rows])
        conn.commit()
        total += len(rows)
        print(f"   {min(total, pendientes):,} de {pendientes:,}…", flush=True)
    print("✅ Base de datos actualizada.", flush=True)
    return total


# ---------------------------------------------------------------------------
# Normalización de registros SECOP II
# ---------------------------------------------------------------------------

_NULLS = {"", "no definido", "sin descripcion", "sin descripción", "none", "null", "n/a", "na", "no aplica"}


def clean_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("url") or value.get("description") or json.dumps(value, ensure_ascii=False)
    s = str(value).strip()
    return None if s.lower() in _NULLS else s


def to_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(str(value).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def to_int(value: Any) -> int | None:
    f = to_float(value)
    return int(f) if f is not None else None


def to_date(value: Any) -> str | None:
    """Devuelve YYYY-MM-DD o None."""
    s = clean_str(value)
    if not s:
        return None
    s = s[:10]
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return s
    except ValueError:
        pass
    # Los CSV exportados de datos.gov.co usan MM/DD/YYYY
    for fmt in ("%m/%d/%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


_DUR_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*([a-záéíóú]+)?", re.IGNORECASE)


def parse_duracion(value: Any) -> int | None:
    """'30 Dia(s)' -> 30, '6 Mes(es)' -> 180, '1 Año(s)' -> 365."""
    s = clean_str(value)
    if not s:
        return None
    m = _DUR_RE.search(s)
    if not m:
        return None
    n = float(m.group(1).replace(",", "."))
    unit = strip_accents((m.group(2) or "dia").lower())
    if unit.startswith("mes"):
        n *= 30
    elif unit.startswith("an") or unit.startswith("year"):
        n *= 365
    elif unit.startswith("sem"):
        n *= 7
    elif unit.startswith("hora"):
        n /= 24
    return int(round(n))


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def normalize_text(s: str | None) -> str:
    """Texto en minúsculas, sin tildes ni signos, espacios colapsados."""
    if not s:
        return ""
    s = strip_accents(s.lower())
    s = re.sub(r"[^a-z0-9ñ ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def to_iso_datetime(value: Any) -> str | None:
    """Conserva fechas ISO (con hora) tal cual; convierte otros formatos a YYYY-MM-DD."""
    s = clean_str(value)
    if not s:
        return None
    return s if _ISO_RE.match(s) else to_date(s)


def clean_documento(value: Any) -> str | None:
    s = clean_str(value)
    if not s:
        return None
    digits = re.sub(r"[^0-9A-Za-z]", "", s)
    return digits or None


def _first(record: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        v = record.get(k)
        if v not in (None, ""):
            return v
    return None


def normalize_record(record: dict[str, Any]) -> dict[str, Any]:
    """Convierte un registro crudo de SECOP II (dataset jbjy-vk9h o un CSV
    exportado con los mismos nombres de columna) a las columnas de la BD."""
    fecha_inicio = to_date(_first(record, "fecha_de_inicio_del_contrato", "fecha_inicio"))
    fecha_fin = to_date(_first(record, "fecha_de_fin_del_contrato", "fecha_fin"))
    duracion = parse_duracion(_first(record, "duraci_n_del_contrato", "duracion_del_contrato", "duracion"))
    if duracion is None and fecha_inicio and fecha_fin:
        try:
            duracion = (datetime.fromisoformat(fecha_fin) - datetime.fromisoformat(fecha_inicio)).days
        except ValueError:
            duracion = None

    habilita = str(record.get("habilita_pago_adelantado") or "").strip().lower()
    valor_adelanto = to_float(record.get("valor_de_pago_adelantado")) or 0
    pago_adelantado = 1 if habilita in ("si", "sí", "true", "1") or valor_adelanto > 0 else 0

    documento = clean_documento(record.get("documento_proveedor"))
    proveedor = clean_str(record.get("proveedor_adjudicado"))
    return {
        "id_contrato": clean_str(_first(record, "id_contrato", "referencia_del_contrato")),
        "nombre_entidad": clean_str(record.get("nombre_entidad")),
        "departamento": clean_str(record.get("departamento")),
        "proveedor_adjudicado": proveedor,
        "valor_del_contrato": to_float(record.get("valor_del_contrato")),
        "fecha_de_firma": to_iso_datetime(record.get("fecha_de_firma")),
        "modalidad_de_contratacion": clean_str(record.get("modalidad_de_contratacion")),
        "estado_contrato": clean_str(record.get("estado_contrato")),
        "urlproceso": clean_str(record.get("urlproceso")),
        "municipio": clean_str(_first(record, "ciudad", "municipio")),
        "nit_entidad": clean_documento(record.get("nit_entidad")),
        "documento_proveedor": documento,
        # Clave estable del proveedor: el documento si existe, si no el nombre normalizado.
        "proveedor_key": documento or (normalize_text(proveedor).upper() or None),
        "tipo_doc_proveedor": clean_str(_first(record, "tipodocproveedor", "tipo_documento_proveedor")),
        "proceso_de_compra": clean_str(record.get("proceso_de_compra")),
        "objeto_del_contrato": clean_str(_first(record, "objeto_del_contrato", "descripcion_del_proceso")),
        "tipo_de_contrato": clean_str(record.get("tipo_de_contrato")),
        "fecha_inicio": fecha_inicio,
        "fecha_fin": fecha_fin,
        "duracion_dias": duracion,
        "dias_adicionados": to_int(record.get("dias_adicionados")),
        "valor_pagado": to_float(record.get("valor_pagado")),
        "pago_adelantado": pago_adelantado,
        "representante_legal_id": clean_documento(
            _first(record, "identificaci_n_representante_legal", "identificacion_representante_legal")
        ),
        "representante_legal_nombre": clean_str(record.get("nombre_representante_legal")),
        "domicilio_representante": clean_str(record.get("domicilio_representante_legal")),
        "justificacion_modalidad": clean_str(_first(record, "justificacion_modalidad_de", "justificacion_modalidad_de_contratacion")),
        "origen_recursos": clean_str(record.get("origen_de_los_recursos")),
        "orden_entidad": clean_str(_first(record, "orden", "orden_entidad")),
        "supervisor_doc": clean_documento(record.get("n_mero_de_documento_supervisor")),
        "supervisor_nombre": clean_str(record.get("nombre_supervisor")),
        "ordenador_doc": clean_documento(record.get("n_mero_de_documento_ordenador_del_gasto")),
        "ordenador_nombre": clean_str(record.get("nombre_ordenador_del_gasto")),
        "liquidado": {"si": 1, "sí": 1, "no": 0}.get(str(record.get("liquidaci_n") or "").strip().lower()),
        "schema_version": SCHEMA_VERSION,
    }


_ALL_COLS = BASE_COLUMNS + [c for c in NORMALIZED_COLUMNS]
_UPSERT_SQL = f"""
    INSERT INTO contratos ({", ".join(_ALL_COLS)}, raw_json, ingested_at)
    VALUES ({", ".join(":" + c for c in _ALL_COLS)}, :raw_json, :ingested_at)
    ON CONFLICT(id_contrato) DO UPDATE SET
        {", ".join(f"{c} = excluded.{c}" for c in _ALL_COLS if c != "id_contrato")},
        raw_json = excluded.raw_json
"""


def upsert_records(
    conn: sqlite3.Connection, records: Iterable[dict[str, Any]], keep_ingested_at: bool = False,
    crudo: Iterable[str] | None = None,
) -> int:
    """Inserta o actualiza contratos. `crudo`: si se indica, del registro original solo se guardan esos campos."""
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    rows = []
    for rec in records:
        row = normalize_record(rec)
        if not row["id_contrato"]:
            continue
        original = rec if crudo is None else {k: rec[k] for k in crudo if rec.get(k)}
        row["raw_json"] = json.dumps(original, ensure_ascii=False)
        row["ingested_at"] = now
        rows.append(row)
    if rows:
        sql = _UPSERT_SQL
        if not keep_ingested_at:
            sql = sql.rstrip() + ",\n        ingested_at = excluded.ingested_at"
        conn.executemany(sql, rows)
    return len(rows)
