#!/usr/bin/env python3
"""
publicar.py — Prepara los datos de la versión pública de Vigía (la que cualquiera abre en internet).

Lo ejecuta GitHub cada día (.github/workflows/datos.yml), no tu computador ni el servidor:

  1. Descarga los contratos firmados en los últimos doce meses en todo el país.
  2. Los analiza con las mismas reglas que usa Vigía en tu computador.
  3. Deja una base pequeña y de solo lectura, sin datos personales que no hacen falta para el control ciudadano:
     nada de cédulas, cuentas bancarias, ni direcciones de las personas.
  4. La comprime para publicarla.

    python backend/publicar.py --salida datos                 todo el proceso
    python backend/publicar.py --bajar https://…/version.json  lo usa el servidor para traer la base ya preparada
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))

import abiertos  # noqa: E402
import al_dia  # noqa: E402
import casos  # noqa: E402
import db  # noqa: E402
import expediente  # noqa: E402
import fichas  # noqa: E402
import ingest_procesos  # noqa: E402
import publico  # noqa: E402
import registros  # noqa: E402
import revision  # noqa: E402
import seguimiento  # noqa: E402
import vigilados  # noqa: E402
from irregularity_engine import R_VALOR_DUDOSO, IrregularityEngine  # noqa: E402

log = logging.getLogger("vigia.publicar")
CONTRATOS = "https://www.datos.gov.co/resource/jbjy-vk9h.json"
MESES = 12
PAGINA = 25_000
HILOS = 6

# Solo los campos que usa db.normalize_record. Los datos bancarios del contratista ni siquiera se descargan.
CAMPOS = """id_contrato nombre_entidad departamento ciudad nit_entidad orden proveedor_adjudicado documento_proveedor tipodocproveedor
valor_del_contrato valor_pagado fecha_de_firma fecha_de_inicio_del_contrato fecha_de_fin_del_contrato duraci_n_del_contrato dias_adicionados
modalidad_de_contratacion justificacion_modalidad_de tipo_de_contrato estado_contrato urlproceso proceso_de_compra objeto_del_contrato
descripcion_del_proceso habilita_pago_adelantado valor_de_pago_adelantado identificaci_n_representante_legal nombre_representante_legal
codigo_proveedor domicilio_representante_legal origen_de_los_recursos n_mero_de_documento_supervisor nombre_supervisor
n_mero_de_documento_ordenador_del_gasto nombre_ordenador_del_gasto liquidaci_n es_grupo referencia_del_contrato""".split()

Abrir = Callable[[str], list[dict[str, Any]]]


def _abrir_por_defecto(url: str) -> list[dict[str, Any]]:
    cabeceras = {"Accept": "application/json", "User-Agent": "VigiaAnticorrupcion/2.0"}
    if os.environ.get("SOCRATA_APP_TOKEN"):
        cabeceras["X-App-Token"] = os.environ["SOCRATA_APP_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request(url, headers=cabeceras), timeout=300) as r:
        return json.loads(r.read().decode("utf-8"))


def _pagina(abrir: Abrir, desde: str, hasta: str, offset: int) -> list[dict[str, Any]]:
    q = urllib.parse.urlencode({
        "$select": ",".join(CAMPOS), "$where": f"fecha_de_firma >= '{desde}T00:00:00' AND fecha_de_firma < '{hasta}T00:00:00'",
        "$order": ":id", "$limit": PAGINA, "$offset": offset})
    error: Exception | None = None
    for intento in range(5):
        try:
            return abrir(f"{CONTRATOS}?{q}")
        except Exception as exc:  # noqa: BLE001 — red, cuota o demora del portal
            error = exc
            log.warning("%s a %s (desde %s): %s; intento %s de 5", desde, hasta, offset, exc, intento + 1)
            time.sleep(min(60, 5 * 2 ** intento) if abrir is _abrir_por_defecto else 0)
    raise ConnectionError(f"datos.gov.co no entregó los contratos de {desde} a {hasta}: {error}")


def _tramos(desde: date, hasta: date, dias: int = 4) -> Iterator[tuple[str, str]]:
    a = desde
    while a < hasta:
        b = min(a + timedelta(days=dias), hasta)
        yield a.isoformat(), b.isoformat()
        a = b


def descargar(conn: sqlite3.Connection, desde: date, hasta: date, abrir: Abrir | None = None, hilos: int = HILOS) -> int:
    """Todos los contratos firmados entre dos fechas (la segunda no se incluye). Falla si falta algún tramo: mejor no publicar que publicar a medias."""
    abrir = abrir or _abrir_por_defecto

    def tramo(a: str, b: str, offset: int) -> tuple[str, str, int, list[dict[str, Any]]]:
        return a, b, offset, _pagina(abrir, a, b, offset)

    total, inicio = 0, time.monotonic()
    cola = [(a, b, 0) for a, b in _tramos(desde, hasta)]
    with ThreadPoolExecutor(max_workers=hilos) as ex:
        en_curso = set()
        while cola or en_curso:
            while cola and len(en_curso) < hilos * 2:  # no más: cada respuesta ocupa memoria hasta que se guarda
                en_curso.add(ex.submit(tramo, *cola.pop(0)))
            listos, en_curso = wait(en_curso, return_when=FIRST_COMPLETED)
            for f in listos:
                a, b, offset, filas = f.result()
                if len(filas) == PAGINA:
                    cola.insert(0, (a, b, offset + PAGINA))
                antes = total
                total += db.upsert_records(conn, filas, crudo=("es_grupo", "codigo_proveedor"))
                conn.commit()
                if total // 100_000 != antes // 100_000:
                    log.info("%s contratos descargados (%.0f por segundo)", f"{total:,}", total / (time.monotonic() - inicio))
    return total


# ---------------------------------------------------------------------------
# Datos personales: qué se quita antes de publicar
# ---------------------------------------------------------------------------
# Los contratos son públicos por ley y el nombre del contratista también, pero la cédula, la cuenta bancaria o la dirección de una
# persona no hacen falta para vigilar un contrato y sirven para suplantarla. Las empresas conservan su NIT.

SIN_NOMBRE = "Persona natural (SECOP II no muestra el nombre)"
_SOCIETARIO = re.compile(r"\b(S\.? ?A\.? ?S?|LTDA|E\.? ?U|E\.? ?S\.? ?[EP]|S ?EN ?C|FUNDACI|CORPORACI|ASOCIACI|COOPERATIV|CONSORCIO|UNI[OÓ]N TEMPORAL|UT|MUNICIPIO|"
                         r"UNIVERSIDAD|HOSPITAL|EMPRESA|SOCIEDAD|COMPA[NÑ]|GRUPO|INVERSIONES|CONSTRUC|INGENIER|COMERCIALIZADORA|SERVICIOS|JUNTA|RESGUARDO|CABILDO|"
                         r"CAJA|BANCO|SEGUROS|COLOMBIA|INSTITUTO|CENTRO|CLUB|IPS|EPS|LIGA|PARROQUIA|DIOCESIS|CLINICA|LABORATORIO)", re.I)
_CEDULA = re.compile(r"\b(c\.\s?c\.?|cc|c[eé]dula(?:s)?(?!\s+catastral)(?:\s+de\s+(?:ciudadan[ií]a|extranjer[ií]a))?|documento\s+de\s+identidad|pasaporte)"
                     r"(\W{0,4}(?:n[uú]mero|nro|num|no|n)?[\s.:°º#-]{0,5})\d[\d.,' ]{4,14}\d", re.I)
_CORREO = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
SOLO_CORREO = "Contratista sin nombre en SECOP II (solo puso un correo)"
_DIEZ_DIGITOS = re.compile(r"(?<![\d.-])1[0-3]\d{8}(?![\d-])")  # las cédulas nuevas: 1.000.000.000 en adelante


def _digito_verificacion(nit: str) -> str:
    s = sum(int(d) * p for d, p in zip(reversed(nit), (3, 7, 13, 17, 19, 23, 29, 37, 41, 43, 47, 53, 59, 67, 71))) % 11
    return str(s if s < 2 else 11 - s)


def es_empresa(documento: str | None, tipo: str | None, nombre: str | None) -> bool:
    """Solo si el documento es, sin duda, el NIT de una empresa o entidad. Una persona también puede tener NIT: es su cédula."""
    if tipo != "NIT" or not documento or not documento.isdigit() or len(documento) not in (9, 10) or documento[0] not in "89":
        return False
    # «80123456» + dígito de verificación parece un NIT de empresa: si además el nombre no es de empresa, se trata como persona.
    return not (len(documento) == 9 and documento[-1] == _digito_verificacion(documento[:-1]) and not _SOCIETARIO.search(nombre or ""))


def limpiar_texto(texto: str | None, documento: str | None = None) -> str | None:
    if texto and "@" in texto:
        texto = _CORREO.sub("[correo oculto]", texto)
    if not texto or not any(c.isdigit() for c in texto):
        return texto
    if documento and len(documento) >= 6:
        texto = texto.replace(documento, "[documento oculto]")
    texto = _CEDULA.sub(lambda m: f"{m[1]} [documento oculto]", texto)
    return _DIEZ_DIGITOS.sub("[documento oculto]", texto)


def limpiar_nombre(nombre: str | None, documento: str | None = None) -> str | None:
    if not nombre:
        return nombre
    limpio = nombre.replace(documento, "") if documento and len(documento) >= 6 else nombre
    if _CORREO.search(limpio):  # «Empresa SAS (cotizaciones en: ventas@empresa.example)»
        limpio = _CORREO.sub("", re.sub(rf"\([^()]*?{_CORREO.pattern}[^()]*\)?", "", limpio))
        if not re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{2}", limpio):
            return SOLO_CORREO
    limpio = re.sub(r"\b\d{6,11}(?:-\d)?\b", "", limpio).strip(" -–.,/")
    return " ".join(limpio.split()) if re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{2}", limpio) else SIN_NOMBRE


def _huella(*partes: Any) -> str:
    return hashlib.sha1("|".join(str(p or "") for p in partes).encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# La base pública
# ---------------------------------------------------------------------------

UMBRAL = 100_000_000  # desde este valor se publica cualquier contrato, tenga o no señales
# Un contrato pequeño de una persona solo se publica si la señal habla de ella o de cuántos contratos tiene: que lo hayan firmado un
# sábado o que le dieran más plazo no justifica poner su nombre en una lista.
SENALES_PERSONAS = ("R11_CARRUSEL_CONTRATACION", "R18_CONTRATOS_SIMULTANEOS", "R20_OBJETO_REPETIDO", "R27_HONORARIOS_ATIPICOS")
_EN = lambda reglas: "SELECT 1 FROM alertas a WHERE a.id_contrato = c.id_contrato AND a.rule_id IN (" + ", ".join(f"'{r}'" for r in reglas) + ")"  # noqa: E731
_ELEGIR = f"""
    SELECT c.id_contrato FROM contratos c LEFT JOIN risk_scores rs ON rs.id_contrato = c.id_contrato
    WHERE rs.risk_level IN ('alto', 'critico') OR c.valor_del_contrato >= ? OR COALESCE(c.tipo_de_contrato, '') != 'Prestación de servicios'
       OR (rs.risk_level = 'medio' AND (c.documento_proveedor IS NOT NULL OR EXISTS ({_EN(SENALES_PERSONAS)})))
       OR EXISTS ({_EN(casos.CASE_RULES)})
"""
_COLUMNAS = {c: "TEXT" for c in db.BASE_COLUMNS} | {"valor_del_contrato": "REAL"} | db.NORMALIZED_COLUMNS
_TABLAS = f"""
    CREATE TABLE contratos (id_contrato TEXT PRIMARY KEY, {', '.join(f'{c} {t}' for c, t in _COLUMNAS.items() if c != 'id_contrato')}, raw_json TEXT, ingested_at TEXT);
    CREATE TABLE alertas (id INTEGER PRIMARY KEY, id_contrato TEXT NOT NULL, rule_id TEXT NOT NULL, severity TEXT NOT NULL, score INTEGER NOT NULL,
                          description TEXT NOT NULL, created_at TEXT);
    CREATE TABLE risk_scores (id_contrato TEXT PRIMARY KEY, total_score REAL NOT NULL, risk_level TEXT NOT NULL, alert_count INTEGER NOT NULL,
                              updated_at TEXT, priority REAL DEFAULT 0, rules TEXT);
"""
_INDICES = {
    "idx_entidad_prov": "contratos(nombre_entidad, proveedor_key)", "idx_prov_key": "contratos(proveedor_key)",
    "idx_rep_legal": "contratos(representante_legal_id) WHERE representante_legal_id IS NOT NULL",
    "idx_lugar": "contratos(departamento, municipio)", "idx_municipio": "contratos(municipio)", "idx_fecha_firma": "contratos(fecha_de_firma)",
    "idx_nit": "contratos(nit_entidad)", "idx_doc_proveedor": "contratos(documento_proveedor) WHERE documento_proveedor IS NOT NULL",
    "idx_proceso": "contratos(proceso_de_compra)", "idx_alertas_id_contrato": "alertas(id_contrato)", "idx_alertas_rule": "alertas(rule_id, id_contrato)",
    "idx_risk_priority": "risk_scores(priority DESC)", "idx_risk_level": "risk_scores(risk_level)",
}
_INDICES_LISTA = {"idx_l_prioridad": "lista(priority)", "idx_l_valor": "lista(valor_orden)", "idx_l_fecha": "lista(fecha_de_firma)",
                  "idx_l_lugar": "lista(departamento, municipio)", "idx_l_municipio": "lista(municipio)"}


def _abrir_nueva(ruta: Path) -> sqlite3.Connection:
    ruta.unlink(missing_ok=True)
    d = sqlite3.connect(ruta)
    d.executescript("PRAGMA page_size=8192; PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;" + _TABLAS)
    return d


def _indexar(d: sqlite3.Connection) -> None:
    for nombre, donde in {**_INDICES, **(_INDICES_LISTA if _hay(d, "lista") else {})}.items():
        d.execute(f"CREATE INDEX {nombre} ON {donde}")
    d.execute("ANALYZE")


def _copiar(o: sqlite3.Connection, d: sqlite3.Connection, tabla: str, donde: str = "") -> None:
    creada = o.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (tabla,)).fetchone()
    if not creada:
        return
    d.execute(creada[0])
    cur = o.execute(f"SELECT * FROM {tabla} {donde}")
    d.executemany(f"INSERT INTO {tabla} VALUES ({','.join('?' * len(cur.description))})", (tuple(r) for r in cur))


def _filas_limpias(conn: sqlite3.Connection) -> Iterator[tuple[dict[str, Any], list[str]]]:
    """Todos los contratos, ya sin datos personales. Junto a cada uno van los documentos que se quitaron, para borrarlos también de los textos."""
    # Una empresa se identifica por su NIT; una persona, por el código de proveedor de SECOP II, que es público y no es su cédula.
    # El representante legal es una huella de la empresa y su nombre: sirve para ver qué empresas lo comparten, no para saber su cédula.
    empresa_de = dict(conn.execute(
        "SELECT representante_legal_id, MIN(documento_proveedor) FROM contratos WHERE representante_legal_id IS NOT NULL "
        "AND tipo_doc_proveedor = 'NIT' AND representante_legal_id != COALESCE(documento_proveedor, '') GROUP BY 1").fetchall())
    columnas = [c for c in _COLUMNAS if c != "schema_version"]
    # En orden por lugar: lo que se consulta junto queda junto en el disco.
    for r in conn.execute(f"SELECT {', '.join(columnas)}, json_extract(raw_json, '$.codigo_proveedor') AS codigo FROM contratos "
                          "ORDER BY departamento, municipio, nombre_entidad, fecha_de_firma"):
        f = dict(r)
        doc, rep, codigo = f["documento_proveedor"], f["representante_legal_id"], f.pop("codigo")
        empresa = es_empresa(doc, f["tipo_doc_proveedor"], f["proveedor_adjudicado"])
        oculto = None if empresa else doc
        f["proveedor_adjudicado"] = limpiar_nombre(f["proveedor_adjudicado"], oculto)
        if not empresa:
            f["documento_proveedor"] = None
            f["proveedor_key"] = f"SECOP-{codigo}" if codigo else f"CONTRATO-{f['id_contrato']}"
        if rep and rep != doc and rep in empresa_de:
            f["representante_legal_id"] = _huella(empresa_de[rep], db.normalize_text(f["representante_legal_nombre"]))
            f["representante_legal_nombre"] = limpiar_nombre(f["representante_legal_nombre"], rep)
        else:
            f["representante_legal_id"] = f["representante_legal_nombre"] = None
        quitados = [oculto] if oculto and len(oculto) >= 5 else []
        for campo in ("supervisor_nombre", "ordenador_nombre"):  # a veces escriben la cédula donde va el nombre
            quitados += re.findall(r"\d{6,11}", f[campo] or "")
            f[campo] = limpiar_nombre(f[campo])
        f["domicilio_representante"] = f["supervisor_doc"] = f["ordenador_doc"] = None
        f["objeto_del_contrato"] = limpiar_texto(f["objeto_del_contrato"], oculto)
        f["schema_version"] = db.SCHEMA_VERSION
        yield f, quitados


def _cedulas(o: sqlite3.Connection) -> set[str]:
    """Documentos de personas que trae la base completa. De 8 dígitos o más: los más cortos coinciden por casualidad con valores, códigos y fechas."""
    r: set[str] = set()
    empresas = {x[0] for x in o.execute("SELECT DISTINCT nit_entidad FROM contratos")}
    for doc, tipo, nombre, *otros in o.execute(
            "SELECT documento_proveedor, tipo_doc_proveedor, proveedor_adjudicado, representante_legal_id, supervisor_doc, ordenador_doc FROM contratos"):
        if doc and not es_empresa(doc, tipo, nombre):
            r.add(doc)
        elif doc and tipo == "NIT":
            empresas.add(doc)
        r.update(x for x in otros if x)
    return {c for c in r - empresas if c.isdigit() and 8 <= len(c) <= 11}


_NUMERO_SUELTO = re.compile(r"(?<![\d.$])\d{8,11}(?!\.?\d)")


def limpiar(origen: Path, destino: Path) -> None:
    """Copia la base completa sin datos personales. Todo lo que se publica sale de esta copia, nunca de la original."""
    o, d = db.connect(origen), _abrir_nueva(destino)
    cedulas = _cedulas(o)
    ocultos: dict[str, list[str]] = {}

    def contratos() -> Iterator[dict[str, Any]]:
        for f, quitados in _filas_limpias(o):
            if quitados:
                ocultos[f["id_contrato"]] = quitados
            yield f

    d.executemany(f"INSERT INTO contratos ({', '.join(_COLUMNAS)}) VALUES ({', '.join(':' + c for c in _COLUMNAS)})", contratos())

    def alertas() -> Iterator[tuple[Any, ...]]:
        for a in o.execute("SELECT id_contrato, rule_id, severity, score, description FROM alertas"):
            texto = a["description"]
            if a["rule_id"] == "R13_DESAJUSTE_GEOGRAFICO":  # cita la dirección del representante legal
                texto = re.sub(r" \('.*'\)", "", texto)
            if a["id_contrato"] in ocultos:
                for doc in ocultos[a["id_contrato"]]:
                    texto = re.sub(rf"(?<![\d.$]){re.escape(doc)}(?!\d)", SIN_NOMBRE, texto)
            # Una señal puede citar el nombre que otro contrato trae en el lugar equivocado: ninguna cédula conocida queda en el texto.
            texto = _NUMERO_SUELTO.sub(lambda m: SIN_NOMBRE if m[0] in cedulas else m[0], texto)
            yield (a["id_contrato"], a["rule_id"], a["severity"], a["score"], limpiar_texto(texto))

    d.executemany("INSERT INTO alertas (id_contrato, rule_id, severity, score, description) VALUES (?,?,?,?,?)", alertas())
    d.executemany("INSERT INTO risk_scores (id_contrato, total_score, risk_level, alert_count, priority, rules) VALUES (?,?,?,?,?,?)",
                  (tuple(r) for r in o.execute("SELECT id_contrato, total_score, risk_level, alert_count, priority, rules FROM risk_scores")))
    for tabla, donde in (("procesos", ""), ("procesos_abiertos", ""), ("abiertos_estado", ""), ("scan_runs", "WHERE status = 'ok'"),
                         ("modelos", ""), ("reg_meta", "WHERE nombre = 'multas'"),
                         ("reg_multas", "")):
        _copiar(o, d, tabla, donde)
    # Las sanciones de personas no se publican por cédula: la señal ya aparece en cada contrato.
    if _hay(d, "reg_multas"):
        d.execute("DELETE FROM reg_multas WHERE documento NOT IN (SELECT documento_proveedor FROM contratos WHERE documento_proveedor IS NOT NULL)")
    procesos = d.execute("SELECT id_proceso, nombre, descripcion, senales, anterior FROM procesos_abiertos").fetchall() if _hay(d, "procesos_abiertos") else []
    for idp, nombre, descripcion, senales, anterior in procesos:
        ant = json.loads(anterior) if anterior else None
        if ant:
            docs = ocultos.get(ant["id_contrato"], [])
            ant["proveedor"] = limpiar_nombre(ant["proveedor"], docs[0] if docs else None)
            ant["objeto"] = limpiar_texto(ant["objeto"], docs[0] if docs else None)
        d.execute("UPDATE procesos_abiertos SET nombre = ?, descripcion = ?, senales = ?, anterior = ? WHERE id_proceso = ?",
                  (limpiar_texto(nombre), limpiar_texto(descripcion), limpiar_texto(senales), json.dumps(ant, ensure_ascii=False) if ant else None, idp))
    _indexar(d)
    d.commit()
    d.close()
    o.close()


def _hay(conn: sqlite3.Connection, tabla: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (tabla,)).fetchone() is not None


def _tablas_vacias(conn: sqlite3.Connection) -> None:
    """Las demás tablas que usa Vigía (seguimiento, vigilados, revisiones…): en la base pública existen, pero siempre vacías."""
    for modulo in (abiertos, al_dia, expediente, registros, revision, seguimiento, vigilados):
        modulo.init_tables(conn)
    conn.commit()


def elegir(conn: sqlite3.Connection) -> int:
    """Qué contratos se publican: con alerta media o más, de más de 100 millones y todos los que no son de prestación de servicios.

    De cada contratista publicado se incluyen todos sus contratos: así su ficha cuenta la historia completa."""
    conn.execute("DROP TABLE IF EXISTS temp.elegidos")
    conn.execute("CREATE TEMP TABLE elegidos (id_contrato TEXT PRIMARY KEY) WITHOUT ROWID")
    conn.execute(f"INSERT INTO elegidos {_ELEGIR}", (UMBRAL,))
    if _hay(conn, "citados"):  # los que nombran las fichas ya calculadas: al tocarlos tienen que abrir
        conn.execute("INSERT OR IGNORE INTO elegidos SELECT id_contrato FROM contratos WHERE id_contrato IN (SELECT clave FROM citados WHERE tipo = 'contrato')")
        conn.execute("INSERT OR IGNORE INTO elegidos SELECT id_contrato FROM contratos WHERE proveedor_key IN (SELECT clave FROM citados WHERE tipo = 'proveedor')")
    if _hay(conn, "procesos_abiertos"):  # los contratos anteriores que se citan en los procesos abiertos
        conn.execute("INSERT OR IGNORE INTO elegidos SELECT c.id_contrato FROM procesos_abiertos a JOIN contratos c ON c.id_contrato = json_extract(a.anterior, '$.id_contrato')")
    for campo in ("representante_legal_id", "proveedor_key"):
        conn.execute(f"""INSERT OR IGNORE INTO elegidos SELECT id_contrato FROM contratos WHERE {campo} IN
                         (SELECT c.{campo} FROM contratos c JOIN elegidos e ON e.id_contrato = c.id_contrato WHERE c.{campo} IS NOT NULL)""")
    return conn.execute("SELECT COUNT(*) FROM elegidos").fetchone()[0]


def exportar(limpia: Path, destino: Path) -> int:
    """Escribe la base pública con los contratos elegidos, los totales de todo lo revisado y los índices de búsqueda."""
    d = _abrir_nueva(destino)
    d.execute("ATTACH ? AS l", (str(limpia),))
    o = sqlite3.connect(limpia)
    n = elegir(o)
    d.execute("CREATE TEMP TABLE elegidos (id_contrato TEXT PRIMARY KEY) WITHOUT ROWID")
    d.executemany("INSERT INTO elegidos VALUES (?)", o.execute("SELECT id_contrato FROM elegidos"))
    o.close()
    for tabla in ("contratos", "alertas", "risk_scores"):
        d.execute(f"INSERT INTO main.{tabla} SELECT t.* FROM l.{tabla} t WHERE t.id_contrato IN (SELECT id_contrato FROM elegidos) ORDER BY t.rowid")
    for tabla in ("procesos", "procesos_abiertos", "abiertos_estado", "scan_runs", "modelos", "reg_meta", "reg_multas", "respuestas", "datos_publicos"):
        creada = d.execute("SELECT sql FROM l.sqlite_master WHERE type = 'table' AND name = ?", (tabla,)).fetchone()
        if creada:
            d.execute(creada[0])
            donde = "WHERE proceso_de_compra IN (SELECT proceso_de_compra FROM main.contratos)" if tabla == "procesos" else ""
            d.execute(f"INSERT INTO main.{tabla} SELECT * FROM l.{tabla} {donde}")
    # Una fila corta por contrato con lo que se necesita para filtrar, ordenar y sumar (reports.py y publico.py la usan).
    dudoso = f"c.id_contrato IN (SELECT id_contrato FROM main.alertas WHERE rule_id = '{R_VALOR_DUDOSO}')"
    d.execute(f"""CREATE TABLE lista (id INTEGER PRIMARY KEY, departamento TEXT, municipio TEXT, nombre_entidad TEXT, proveedor_adjudicado TEXT, proveedor_key TEXT,
                  modalidad_de_contratacion TEXT, fecha_de_firma TEXT, valor_seguro REAL, valor_orden REAL, risk_level TEXT, total_score INTEGER, alert_count INTEGER,
                  priority REAL, rules TEXT)""")
    d.execute(f"""INSERT INTO lista SELECT c.rowid, c.departamento, c.municipio, c.nombre_entidad, c.proveedor_adjudicado, c.proveedor_key, c.modalidad_de_contratacion,
                  c.fecha_de_firma, CASE WHEN NOT {dudoso} THEN c.valor_del_contrato END, CASE WHEN {dudoso} THEN c.valor_del_contrato / 1000 ELSE c.valor_del_contrato END,
                  COALESCE(rs.risk_level, 'sin_alertas'), COALESCE(rs.total_score, 0), COALESCE(rs.alert_count, 0), COALESCE(rs.priority, 0), rs.rules
                  FROM main.contratos c LEFT JOIN main.risk_scores rs ON rs.id_contrato = c.id_contrato ORDER BY c.rowid""")
    # Totales de todo lo revisado (no solo de lo publicado) para no decir medias verdades sobre una entidad.
    d.executescript("""
        CREATE TABLE totales (tipo TEXT, clave TEXT, contratos INTEGER, valor REAL, altos INTEGER, PRIMARY KEY (tipo, clave)) WITHOUT ROWID;
        CREATE TABLE nombres (id INTEGER PRIMARY KEY, tipo TEXT, clave TEXT, nombre TEXT, lugar TEXT, contratos INTEGER);
        CREATE VIRTUAL TABLE busca_contratos USING fts5(texto, content='', detail='none', tokenize='unicode61 remove_diacritics 2');
        CREATE VIRTUAL TABLE busca_nombres USING fts5(nombre, content='', detail='none', prefix='3 4', tokenize='unicode61 remove_diacritics 2');
    """)
    seguro = f"CASE WHEN c.id_contrato NOT IN (SELECT id_contrato FROM l.alertas WHERE rule_id = '{R_VALOR_DUDOSO}') THEN c.valor_del_contrato END"
    for tipo, clave in (("entidad", "c.nombre_entidad"), ("municipio", "c.municipio || '|' || c.departamento"), ("departamento", "c.departamento")):
        d.execute(f"""INSERT INTO totales SELECT '{tipo}', {clave} AS k, COUNT(*), COALESCE(SUM({seguro}), 0), COALESCE(SUM(rs.risk_level IN ('alto', 'critico')), 0)
                      FROM l.contratos c LEFT JOIN l.risk_scores rs ON rs.id_contrato = c.id_contrato WHERE {clave} IS NOT NULL GROUP BY k""")
    d.execute("INSERT INTO busca_contratos (rowid, texto) SELECT rowid, COALESCE(objeto_del_contrato,'') || ' ' || COALESCE(nombre_entidad,'') || ' ' || "
              "COALESCE(proveedor_adjudicado,'') FROM main.contratos")
    lugar = "(SELECT MAX(c.municipio) FROM l.contratos c WHERE c.nombre_entidad = t.clave)"
    d.execute(f"""INSERT INTO nombres (tipo, clave, nombre, lugar, contratos)
                  SELECT tipo, clave, replace(clave, '|', ', '), CASE tipo WHEN 'entidad' THEN {lugar} END, contratos FROM totales t""")
    d.execute("""INSERT INTO nombres (tipo, clave, nombre, contratos) SELECT 'proveedor', proveedor_key, MAX(proveedor_adjudicado) n, COUNT(*)
                 FROM main.contratos WHERE proveedor_key IS NOT NULL GROUP BY proveedor_key HAVING n != ?""", (SIN_NOMBRE,))
    d.execute("INSERT INTO busca_nombres (rowid, nombre) SELECT id, nombre FROM nombres")
    d.execute("CREATE INDEX idx_nombres_clave ON nombres(clave)")
    d.commit()
    d.execute("DETACH l")
    _tablas_vacias(d)
    d.row_factory = sqlite3.Row
    casos.guardar_publicos(d)
    d.commit()
    d.close()
    return n


# ---------------------------------------------------------------------------
# Qué cambió desde la publicación anterior (para avisarle a quien vigila algo)
# ---------------------------------------------------------------------------

def heredar(destino: Path, anterior: Path | None, version: str) -> dict[str, int]:
    """Marca desde qué publicación se conoce cada contrato y desde cuándo es de riesgo alto, y anota cambios de valor o de plazo.

    Todas las marcas son la versión de los datos: el navegador guarda la versión que ya vio y pide lo posterior."""
    d = sqlite3.connect(destino)
    nuevos = cambios = 0
    if anterior is None:  # la primera vez todo es conocido: no hay novedades
        d.execute("UPDATE contratos SET ingested_at = ?", (version,))
        d.execute("UPDATE procesos_abiertos SET primera_vez = ?", (version,))
    else:
        d.execute("ATTACH ? AS a", (str(anterior),))
        d.execute("UPDATE contratos SET ingested_at = COALESCE((SELECT v.ingested_at FROM a.contratos v WHERE v.id_contrato = contratos.id_contrato), ?)", (version,))
        d.execute("UPDATE procesos_abiertos SET primera_vez = COALESCE((SELECT v.primera_vez FROM a.procesos_abiertos v WHERE v.id_proceso = procesos_abiertos.id_proceso), ?)", (version,))
        d.execute("""UPDATE risk_scores SET updated_at = CASE
                         WHEN EXISTS (SELECT 1 FROM a.risk_scores v WHERE v.id_contrato = risk_scores.id_contrato AND v.risk_level IN ('alto', 'critico'))
                         THEN (SELECT v.updated_at FROM a.risk_scores v WHERE v.id_contrato = risk_scores.id_contrato)
                         WHEN EXISTS (SELECT 1 FROM a.contratos v WHERE v.id_contrato = risk_scores.id_contrato) THEN ? END
                     WHERE risk_level IN ('alto', 'critico')""", (version,))
        d.execute("""INSERT INTO cambios_contrato (id_contrato, detectado, campo, antes, ahora)
                     SELECT x.id_contrato, x.detectado, x.campo, x.antes, x.ahora FROM a.cambios_contrato x JOIN contratos c ON c.id_contrato = x.id_contrato ORDER BY x.id""")
        cambios += d.execute("""INSERT INTO cambios_contrato (id_contrato, detectado, campo, antes, ahora)
                     SELECT c.id_contrato, ?, 'valor_del_contrato', CAST(v.valor_del_contrato AS TEXT), CAST(c.valor_del_contrato AS TEXT)
                     FROM contratos c JOIN a.contratos v ON v.id_contrato = c.id_contrato
                     WHERE c.valor_del_contrato IS NOT NULL AND ABS(COALESCE(v.valor_del_contrato, 0) - c.valor_del_contrato) >= 1""", (version,)).rowcount
        cambios += d.execute("""INSERT INTO cambios_contrato (id_contrato, detectado, campo, antes, ahora)
                     SELECT c.id_contrato, ?, 'fecha_fin', substr(v.fecha_fin, 1, 10), substr(c.fecha_fin, 1, 10)
                     FROM contratos c JOIN a.contratos v ON v.id_contrato = c.id_contrato
                     WHERE c.fecha_fin IS NOT NULL AND substr(c.fecha_fin, 1, 10) IS NOT substr(v.fecha_fin, 1, 10)""", (version,)).rowcount
        nuevos = d.execute("SELECT COUNT(*) FROM contratos WHERE ingested_at = ?", (version,)).fetchone()[0]
        d.commit()
        d.execute("DETACH a")
    d.commit()
    d.close()
    return {"nuevos": nuevos, "cambios": cambios}


# ---------------------------------------------------------------------------
# Respuestas ya calculadas con todos los contratos del país
# ---------------------------------------------------------------------------

def precalcular(limpia: Path, hilos: int = 4) -> int:
    """Estadísticas de cada lugar y fichas de cada entidad, con las mismas funciones que usa la API. Así salen de todos los contratos
    revisados aunque no todos se publiquen, y el servidor las entrega sin calcular nada. Quedan en la base limpia; exportar() las copia."""
    os.environ["VIGIA_DISABLE_BACKGROUND"] = "1"
    import api

    def base(ruta: Path) -> None:
        api.DB_PATH = api.irregularity_engine.db_path = ruta

    antes = api.DB_PATH
    base(limpia)
    c = db.connect(limpia)
    _tablas_vacias(c)
    general = fichas.directa_general(c)
    deptos = [r[0] for r in c.execute("SELECT DISTINCT departamento FROM contratos WHERE departamento IS NOT NULL")]
    pares = c.execute("SELECT DISTINCT municipio, departamento FROM contratos WHERE municipio IS NOT NULL AND departamento IS NOT NULL").fetchall()
    munis: dict[str, list[str]] = {}
    for m, dep in pares:
        munis.setdefault(m, []).append(dep)
    entidades = [r[0] for r in c.execute("SELECT DISTINCT nombre_entidad FROM contratos WHERE nombre_entidad IS NOT NULL")]
    c.close()

    consultas: list[tuple[str, dict[str, Any], Callable[[Any], Any]]] = [
        ("/api/stats/summary", {}, api.stats_summary),
        ("/api/stats/irregularidades", {}, api.stats_irregularidades),
        ("/api/stats/modalidades", {}, api.stats_modalidades),
        ("/api/stats/timeline", {"group_by": "month"}, lambda f: api.stats_timeline(f, "month")),
        ("/api/stats/top-entidades", {"limit": 8}, lambda f: api.top_entidades(f, 8)),
        ("/api/stats/top-proveedores", {"limit": 8}, lambda f: api.top_proveedores(f, 8)),
        ("/api/riesgo/proveedores", {"limit": 8}, lambda f: api.riesgo_proveedores(f, 8)),
        ("/api/riesgo/entidades", {"limit": 8}, lambda f: api.riesgo_entidades(f, 8)),
    ]

    def filtro(lugar: dict[str, str]) -> Any:
        return api.Filters(None, lugar.get("departamento"), lugar.get("municipio"), None, None, None)

    trabajos: list[tuple[list[str], Callable[[], Any]]] = []
    # Un municipio cuyo nombre no se repite da lo mismo con o sin su departamento: se calcula una vez y se guarda con las dos direcciones.
    lugares: list[list[dict[str, str]]] = [[{}]] + [[{"departamento": dep}] for dep in deptos]
    for m, deps in munis.items():
        solo = {"municipio": m}
        if len(deps) == 1:
            lugares.append([{"departamento": deps[0], "municipio": m}, solo])
        else:
            lugares += [[{"departamento": dep, "municipio": m}] for dep in deps] + [[solo]]
    for formas in lugares:
        for ruta, extra, fn in consultas:
            trabajos.append(([publico.canonica(ruta, {**extra, **lugar}) for lugar in formas], lambda fn=fn, lugar=formas[0]: fn(filtro(lugar))))
    trabajos.append((["/api/departamentos"], api.list_departamentos))
    trabajos.append((["/api/reglas"], api.list_reglas))
    trabajos.append((["/api/municipios"], lambda: api.list_municipios(None)))
    for dep in deptos:
        trabajos.append(([publico.canonica("/api/municipios", {"departamento": dep})], lambda dep=dep: api.list_municipios(dep)))

    def ficha(tipo: str, clave: str) -> Any:
        with api.get_db() as conn:
            return fichas.ficha(conn, tipo, clave, general)

    for tipo, claves in (("entidad", entidades), ("departamento", deptos), ("municipio", [f"{m}|{dep}" for m, dep in pares] + list(munis))):
        for clave in claves:
            trabajos.append(([publico.canonica(f"/api/ficha/{tipo}", {"clave": clave})], lambda tipo=tipo, clave=clave: ficha(tipo, clave)))

    def hacer(t: tuple[list[str], Callable[[], Any]]) -> tuple[list[str], bytes, set[tuple[str, str]]]:
        r = t[1]()
        citados: set[tuple[str, str]] = set()
        if t[0][0].startswith("/api/ficha/"):
            citados = {("proveedor", x["clave"]) for x in r["proveedores"]} | {("contrato", x["id_contrato"]) for x in r["revisar"]}
        elif t[0][0].startswith("/api/riesgo/proveedores"):
            citados = {("proveedor", x["clave"]) for x in r}
        return t[0], gzip.compress(json.dumps(r, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9, mtime=0), citados

    # Se escriben aparte y se guardan al final: mientras tanto la base limpia se está leyendo.
    respuestas: list[tuple[str, bytes]] = []
    citados: set[tuple[str, str]] = set()
    d = sqlite3.connect(limpia)
    n = 0
    try:
        with ThreadPoolExecutor(max_workers=hilos) as ex:
            for rutas, cuerpo, suyos in ex.map(hacer, trabajos):
                respuestas += [(r, cuerpo) for r in rutas]
                citados |= suyos
        n = len(respuestas)
        d.executescript("""
            CREATE TABLE datos_publicos (clave TEXT PRIMARY KEY, valor TEXT) WITHOUT ROWID;
            CREATE TABLE respuestas (ruta TEXT PRIMARY KEY, cuerpo BLOB NOT NULL) WITHOUT ROWID;
            CREATE TABLE citados (tipo TEXT, clave TEXT, PRIMARY KEY (tipo, clave)) WITHOUT ROWID;
        """)
        d.executemany("INSERT OR REPLACE INTO respuestas VALUES (?, ?)", respuestas)
        d.executemany("INSERT INTO citados VALUES (?, ?)", citados)
        d.execute("INSERT OR REPLACE INTO datos_publicos VALUES ('directa_general', ?)", (str(general),))
        d.commit()
    finally:
        d.close()
        base(antes)
    return n


# ---------------------------------------------------------------------------
# Última revisión: que no se escape nada personal
# ---------------------------------------------------------------------------

def revisar_privacidad(completa: Path, destino: Path) -> None:
    """Busca en la base pública las cédulas que había en la completa. Si encuentra alguna, no se publica."""
    o = db.connect(completa)
    cedulas = _cedulas(o)
    o.close()
    d = sqlite3.connect(destino)
    faltas = []
    for tabla, columnas in {
        "contratos": ["proveedor_adjudicado", "documento_proveedor", "proveedor_key", "representante_legal_id", "representante_legal_nombre",
                      "domicilio_representante", "supervisor_doc", "supervisor_nombre", "ordenador_doc", "ordenador_nombre", "raw_json"],
        "nombres": ["clave", "nombre"], "reg_multas": ["documento"], "casos_publicos": ["proveedor_key"],
    }.items():
        for r in d.execute(f"SELECT {', '.join(columnas)} FROM {tabla}"):
            for campo, v in zip(columnas, r):
                if v and any(x in cedulas for x in re.findall(r"\d+", str(v))) and not str(v).startswith("SECOP-"):
                    faltas.append(f"{tabla}.{campo}")
    for (texto,) in d.execute("SELECT description FROM alertas"):
        if any(x in cedulas for x in _NUMERO_SUELTO.findall(texto)):
            faltas.append("alertas.description")
    d.close()
    if faltas:
        raise RuntimeError(f"La base pública todavía tiene {len(faltas)} documento(s) personales en {sorted(set(faltas))}: no se publica.")


# ---------------------------------------------------------------------------
# Todo el proceso
# ---------------------------------------------------------------------------

def _huella_archivo(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        while parte := f.read(1 << 20):
            h.update(parte)
    return h.hexdigest()


def empacar(completa: Path, salida: Path, anterior: Path | None = None, version: str | None = None) -> dict[str, Any]:
    """De la base completa ya analizada a los archivos que se publican."""
    version = version or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    salida.mkdir(parents=True, exist_ok=True)
    limpia, publica = salida / "limpia.db", salida / "publica.db"

    def paso(texto: str, fn: Callable[[], Any]) -> Any:
        t = time.monotonic()
        r = fn()
        log.info("%s: %s (%.0f s)", texto, r if r is not None else "listo", time.monotonic() - t)
        return r

    paso("Quitar datos personales", lambda: limpiar(completa, limpia))
    paso("Respuestas ya calculadas", lambda: precalcular(limpia))
    publicados = paso("Elegir y exportar", lambda: exportar(limpia, publica))
    cambios = paso("Novedades", lambda: heredar(publica, anterior, version))
    o = sqlite3.connect(completa)
    revisados, hasta = o.execute("SELECT COUNT(*), MAX(substr(fecha_de_firma, 1, 10)) FROM contratos").fetchone()
    desde = o.execute("SELECT MIN(substr(fecha_de_firma, 1, 10)) FROM contratos").fetchone()[0]
    o.close()
    d = sqlite3.connect(publica)
    datos = {"version": version, "esquema": publico.ESQUEMA, "revisados": revisados, "publicados": publicados, "desde": desde, "hasta": hasta,
             "novedades_desde": version if anterior is None else sqlite3.connect(anterior).execute(
                 "SELECT valor FROM datos_publicos WHERE clave = 'novedades_desde'").fetchone()[0]}
    d.executemany("INSERT OR REPLACE INTO datos_publicos VALUES (?, ?)", [(k, str(v)) for k, v in datos.items()])
    d.commit()
    _indexar(d)
    d.commit()
    d.execute("VACUUM")
    # Los índices de búsqueda y la lista señalan cada contrato por su posición: tiene que seguir siendo la misma.
    if d.execute("SELECT COUNT(*) FROM contratos c JOIN lista l ON l.id = c.rowid WHERE l.nombre_entidad IS NOT c.nombre_entidad OR l.fecha_de_firma IS NOT c.fecha_de_firma").fetchone()[0]:
        raise RuntimeError("Los índices no coinciden con los contratos: no se publica.")
    d.close()
    paso("Revisión de privacidad", lambda: revisar_privacidad(completa, publica))
    archivo = salida / f"vigia-{re.sub('[^0-9]', '', version)}.db.gz"
    with publica.open("rb") as f, archivo.open("wb") as g, gzip.GzipFile(fileobj=g, mode="wb", compresslevel=6, mtime=0, filename="") as z:
        shutil.copyfileobj(f, z, 1 << 20)
    info = {**datos, "archivo": archivo.name, "sha256": _huella_archivo(archivo), "bytes": archivo.stat().st_size, "bytes_abierta": publica.stat().st_size, **cambios}
    (salida / "version.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    limpia.unlink()
    return info


def analizar(completa: Path, desde: date, hasta: date, abrir: Abrir | None = None) -> dict[str, Any]:
    """Descarga y analiza. Los contratos y el escaneo son indispensables; si falla lo demás, se publica sin esas señales."""
    with db.connect(completa) as conn:
        db.init_schema(conn)
        _tablas_vacias(conn)
        n = descargar(conn, desde, hasta, abrir)
    log.info("Descarga terminada: %s contratos", f"{n:,}")

    def opcional(nombre: str, fn: Callable[[], Any]) -> None:
        try:
            log.info("%s: %s", nombre, fn())
        except Exception as exc:  # noqa: BLE001
            log.warning("%s no se pudo actualizar: %s", nombre, exc)

    ingest_procesos.DB_PATH = completa
    opcional("Procesos de licitación", lambda: ingest_procesos.ingest_contratos(silencioso=True))
    conn = db.connect(completa)
    opcional("Registros de sanciones", lambda: registros.actualizar(conn, forzar=True))
    conn.commit()
    r = IrregularityEngine(completa).run_full_scan()
    if r.get("status") != "ok":
        raise RuntimeError(f"El análisis no terminó: {r}")
    log.info("Análisis: %s alertas en %s contratos", r["total_alerts"], r["contracts_with_alerts"])
    opcional("Procesos abiertos", lambda: abiertos.actualizar(conn))
    conn.commit()
    conn.close()
    return {"contratos": n, "alertas": r["total_alerts"]}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Prepara (o descarga) los datos de la versión pública de Vigía")
    p.add_argument("--salida", type=Path, help="Carpeta donde quedan los archivos para publicar")
    p.add_argument("--anterior", help="Dirección del version.json ya publicado, para saber qué cambió")
    p.add_argument("--meses", type=int, default=MESES)
    p.add_argument("--desde-base", type=Path, help="Usa una base ya descargada y analizada")
    p.add_argument("--minimo", type=int, default=0, help="No publica si hay menos contratos que estos")
    p.add_argument("--bajar", metavar="URL", nargs="?", const=publico.VERSION_URL, help="Descarga la base ya preparada a SECOP_DB_PATH")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    if a.bajar:
        print("Datos nuevos listos" if publico.traer_datos(db.resolve_db_path(), a.bajar) else "Ya estaban los datos más recientes")
        return
    if not a.salida:
        p.error("indica --salida o --bajar")
    a.salida.mkdir(parents=True, exist_ok=True)
    completa = a.desde_base
    if not completa:
        completa = a.salida / "completa.db"
        completa.unlink(missing_ok=True)
        hoy = date.today()
        r = analizar(completa, hoy - timedelta(days=round(a.meses * 30.44)), hoy + timedelta(days=1))
        if r["contratos"] < a.minimo:
            raise SystemExit(f"Solo llegaron {r['contratos']:,} contratos: datos.gov.co debe tener un problema. No se publica.")
    anterior = None
    if a.anterior:
        try:
            anterior = a.salida / "anterior.db"
            publico.traer_datos(anterior, a.anterior)
        except urllib.error.HTTPError as exc:
            if exc.code != 404:  # 404: todavía no se ha publicado nada
                raise
            anterior = None
    info = empacar(completa, a.salida, anterior)
    print(json.dumps(info, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
