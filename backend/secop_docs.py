"""
secop_docs.py — Documentos publicados de un contrato: la lista y, si SECOP II lo permite, los archivos.

  1. `listar`: qué archivos publicó la entidad, según el conjunto de datos abiertos de SECOP II en
     datos.gov.co (VIGIA_DOCS_DATASET, por defecto dmgg-8hin). Es la lista que se ve en el contrato.
  2. `buscar`: además intenta descargarlos, o encontrarlos en la página pública del proceso.

SECOP II comprueba que quien descarga sea una persona en un navegador. Vigía no intenta saltarse esa
comprobación: lo informa y el usuario sube los archivos que descargue a mano.
`buscar` nunca lanza excepción: devuelve lo que logró y un registro de lo que pasó.
"""

from __future__ import annotations

import html
import os
import re
from typing import Any
from urllib.parse import unquote, urljoin

import expediente
import revision

DATASET = os.environ.get("VIGIA_DOCS_DATASET", "dmgg-8hin")
MAX_DOCS = int(os.environ.get("VIGIA_DOCS_MAX", "30"))
MAX_BYTES = 40 * 1024 * 1024
UA = {"User-Agent": "VigiaAnticorrupcion/2.0"}  # se presenta como lo que es: un programa
SOLO_NAVEGADOR = ("SECOP II comprueba que haya una persona navegando y no le entrega los archivos a un programa. "
                  "Ábrelos desde la lista de documentos del contrato, descárgalos y súbelos aquí: Vigía los lee igual.")
_RETRIEVE = re.compile(r"""(?:https?://[^"'\s<>]*?)?/Public/Archive/RetrieveFile/Index\?[^"'\s<>]*DocumentId=\d+[^"'\s<>]*""", re.I)


def _nombre(resp: Any, fallback: str) -> str:
    cd = resp.headers.get("Content-Disposition", "") or ""
    m = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", cd, re.I) or re.search(r'filename="?([^";]+)"?', cd, re.I)
    if m:
        return unquote(m.group(1).strip().strip('"'))
    return fallback


def _descargar(session: Any, url: str, nombre: str, log: list[str]) -> tuple[str, bytes] | None:
    try:
        r = session.get(url, headers=UA, timeout=60, stream=True)
        if r.status_code == 403:
            log.append(SOLO_NAVEGADOR)
            return None
        if r.status_code != 200:
            log.append(f"No se pudo descargar {nombre} (HTTP {r.status_code}).")
            return None
        data = b""
        for chunk in r.iter_content(65536):
            data += chunk
            if len(data) > MAX_BYTES:
                log.append(f"{nombre}: supera {MAX_BYTES // 1_000_000} MB, se omitió.")
                return None
        ctype = r.headers.get("Content-Type", "")
        if "text/html" in ctype and b"captcha" in data[:20000].lower():
            log.append(SOLO_NAVEGADOR)
            return None
        return _nombre(r, nombre), data
    except Exception as exc:  # noqa: BLE001
        log.append(f"Error descargando {nombre}: {exc}")
        return None


def listar(contrato: dict[str, Any], abrir: Any = None) -> list[dict[str, Any]]:
    """Archivos que la entidad publicó del contrato y de su proceso, según datos.gov.co. No abre ninguno.

    El tipo sale del nombre del archivo, que muchas veces no dice qué es («DGRG 2662.pdf»): sirve para ordenar la
    lista, no para afirmar que un documento falta.
    """
    claves = {"n_mero_de_contrato": contrato.get("id_contrato"), "proceso": contrato.get("proceso_de_compra")}
    donde = " OR ".join(f"{k}={expediente._lit(v)}" for k, v in claves.items() if v)
    if not donde or not DATASET:
        return []
    filas = expediente._consulta(abrir or expediente._abrir_por_defecto, DATASET, where=donde, limit=1000)
    out: dict[str, dict[str, Any]] = {}
    for f in filas:
        otro = f.get("n_mero_de_contrato")
        if otro and otro != contrato.get("id_contrato"):
            continue  # de otro contrato que salió del mismo proceso
        enlace = f.get("url_descarga_documento")
        enlace = enlace.get("url") if isinstance(enlace, dict) else enlace
        if not str(enlace or "").startswith("https://community.secop.gov.co/"):
            continue
        nombre = " ".join(str(f.get("nombre_archivo") or f.get("descripci_n") or "Documento sin nombre").split())
        tamano = str(f.get("tamanno_archivo") or "")
        # La entidad suele subir el mismo archivo al proceso y al contrato: se muestra una vez.
        out[f"{nombre.lower()} {tamano or f.get('id_documento')}"] = {
            "nombre": nombre, "tipo": revision.clasificar(nombre, ""), "url": enlace, "fecha": str(f.get("fecha_carga") or "")[:10] or None,
            "tamano": int(tamano) if tamano.isdigit() else None, "etapa": "contrato" if otro else "proceso"}
    return sorted(out.values(), key=lambda d: d["fecha"] or "", reverse=True)


def _desde_pagina(session: Any, contrato: dict[str, Any], log: list[str]) -> list[tuple[str, str]]:
    url = contrato.get("urlproceso")
    if isinstance(url, dict):
        url = url.get("url")
    if not url:
        log.append("El contrato no tiene enlace al proceso en SECOP II.")
        return []
    try:
        r = session.get(url, headers=UA, timeout=40)
    except Exception as exc:  # noqa: BLE001
        log.append(f"No se pudo abrir la página del proceso: {exc}")
        return []
    if r.status_code == 403:
        log.append(SOLO_NAVEGADOR)
        return []
    if r.status_code != 200:
        log.append(f"La página del proceso respondió HTTP {r.status_code}.")
        return []
    page = r.text
    if "captcha" in page.lower():
        log.append("La página del proceso en SECOP II pidió captcha; no se pueden listar los documentos automáticamente.")
    enlaces, vistos = [], set()
    for m in _RETRIEVE.finditer(page):
        link = urljoin(r.url, html.unescape(m.group(0)))
        doc_id = re.search(r"DocumentId=(\d+)", link).group(1)
        if doc_id in vistos:
            continue
        vistos.add(doc_id)
        # Nombre visible cerca del enlace (si existe)
        cerca = re.sub(r"<[^>]+>", " ", page[max(0, m.start() - 600): m.start()])
        nombres = re.findall(r"([\w\-\. ]{3,120}\.(?:pdf|docx?|xlsx?|zip|rar|jpg|png))", cerca, re.I)
        enlaces.append((link, nombres[-1].strip() if nombres else f"documento_{doc_id}.pdf"))
    if enlaces:
        log.append(f"Página del proceso: {len(enlaces)} documento(s) encontrados.")
    else:
        log.append("No se encontraron enlaces de documentos en la página del proceso.")
    return enlaces


def buscar(contrato: dict[str, Any]) -> tuple[list[tuple[str, bytes]], list[str]]:
    """Devuelve [(nombre, contenido)] y un registro en lenguaje sencillo de lo que pasó."""
    log: list[str] = []
    try:
        import requests
    except ImportError:
        return [], ["Falta la librería requests."]
    session = requests.Session()
    try:
        enlaces = [(d["url"], d["nombre"]) for d in listar(contrato)]
        if enlaces:
            log.append(f"datos.gov.co: {len(enlaces)} archivo(s) publicados de este contrato.")
    except Exception as exc:  # noqa: BLE001
        log.append(f"No se pudo consultar el listado de archivos en datos.gov.co: {exc}")
        enlaces = []
    enlaces = enlaces or _desde_pagina(session, contrato, log)
    archivos: list[tuple[str, bytes]] = []
    for url, nombre in enlaces[:MAX_DOCS]:
        got = _descargar(session, url, nombre, log)
        if got:
            archivos.append(got)
        elif SOLO_NAVEGADOR in log:
            break  # insistir con los demás no serviría y le carga la página a SECOP II
    if len(enlaces) > MAX_DOCS:
        log.append(f"Se descargaron los primeros {MAX_DOCS} de {len(enlaces)} documentos (ajusta VIGIA_DOCS_MAX).")
    if not archivos and SOLO_NAVEGADOR not in log:
        log.append("No fue posible traer los documentos automáticamente. Ábrelos con el enlace «Ver proceso en SECOP II», "
                   "descárgalos y súbelos aquí.")
    elif archivos:
        log.append(f"Se descargaron {len(archivos)} documento(s) de SECOP II.")
    return archivos, log
