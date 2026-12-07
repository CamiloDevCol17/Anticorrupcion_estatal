"""
importer.py — Carga masiva de contratos desde archivos locales.

Permite analizar contratos que no vienen de la API de SECOP: exportaciones
CSV de datos.gov.co (encabezados tipo "Nombre Entidad", "Valor del Contrato"),
CSV propios con separador ',' o ';', y archivos JSON / JSON Lines.

Los encabezados se normalizan (minúsculas, sin tildes, espacios -> '_') y se
traducen a los nombres de campo del dataset jbjy-vk9h.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Iterable, Iterator

import db

csv.field_size_limit(min(sys.maxsize, 2**31 - 1))

# Encabezado normalizado -> campo SECOP II (jbjy-vk9h)
HEADER_ALIASES = {
    "referencia_del_contrato": "referencia_del_contrato",
    "id_del_contrato": "id_contrato",
    "id": "id_contrato",
    "entidad": "nombre_entidad",
    "nombre_de_la_entidad": "nombre_entidad",
    "proveedor": "proveedor_adjudicado",
    "contratista": "proveedor_adjudicado",
    "valor": "valor_del_contrato",
    "valor_contrato": "valor_del_contrato",
    "fecha_firma": "fecha_de_firma",
    "modalidad": "modalidad_de_contratacion",
    "tipodocproveedor": "tipodocproveedor",
    "duracion_del_contrato": "duraci_n_del_contrato",
    "identificacion_representante_legal": "identificaci_n_representante_legal",
    "nit_del_proveedor": "documento_proveedor",
    "nit_proveedor": "documento_proveedor",
    "objeto": "objeto_del_contrato",
    "descripcion_del_proceso": "objeto_del_contrato",
    "url_proceso": "urlproceso",
    "fecha_de_inicio": "fecha_de_inicio_del_contrato",
    "fecha_inicio": "fecha_de_inicio_del_contrato",
    "fecha_de_fin": "fecha_de_fin_del_contrato",
    "fecha_fin": "fecha_de_fin_del_contrato",
    "municipio": "ciudad",
}


def normalize_header(h: str) -> str:
    h = db.strip_accents((h or "").strip().lower().lstrip("﻿"))
    h = re.sub(r"[^a-z0-9]+", "_", h).strip("_")
    return HEADER_ALIASES.get(h, h)


def _iter_csv(text: str) -> Iterator[dict[str, Any]]:
    sample = text[:20000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    headers = None
    for row in reader:
        if headers is None:
            headers = [normalize_header(h) for h in row]
            continue
        if not any(c.strip() for c in row):
            continue
        yield {h: v for h, v in zip(headers, row) if h}


def _iter_json(text: str) -> Iterator[dict[str, Any]]:
    text = text.strip()
    if text.startswith("["):
        for rec in json.loads(text):
            yield {normalize_header(k): v for k, v in rec.items()}
    else:  # JSON Lines
        for line in text.splitlines():
            if line.strip():
                rec = json.loads(line)
                yield {normalize_header(k): v for k, v in rec.items()}


def iter_records(data: bytes, filename: str) -> Iterator[dict[str, Any]]:
    for enc in ("utf-8-sig", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    name = filename.lower()
    if name.endswith((".json", ".jsonl", ".ndjson")):
        yield from _iter_json(text)
    else:
        yield from _iter_csv(text)


def import_records(conn: sqlite3.Connection, records: Iterable[dict[str, Any]], batch: int = 2000) -> dict[str, int]:
    db.init_schema(conn)
    imported = skipped = 0
    buf: list[dict[str, Any]] = []
    for rec in records:
        if not (rec.get("id_contrato") or rec.get("referencia_del_contrato")):
            skipped += 1
            continue
        buf.append(rec)
        if len(buf) >= batch:
            imported += db.upsert_records(conn, buf)
            conn.commit()
            buf.clear()
    if buf:
        imported += db.upsert_records(conn, buf)
        conn.commit()
    return {"importados": imported, "omitidos_sin_id": skipped}


def import_file(path: Path | str, db_path: Path | str | None = None) -> dict[str, int]:
    path = Path(path)
    conn = db.connect(db_path)
    try:
        return import_records(conn, iter_records(path.read_bytes(), path.name))
    finally:
        conn.close()
