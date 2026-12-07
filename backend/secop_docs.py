"""
secop_docs.py — Intento de descarga automática de los documentos de un proceso.

Es un intento de mejor esfuerzo, con dos fuentes:

  1. El conjunto de datos abiertos de archivos de SECOP II en datos.gov.co
     (VIGIA_DOCS_DATASET, por defecto dmgg-8hin). Se busca por el número de
     proceso y se toman las columnas que contengan enlaces de descarga.
  2. La página pública del proceso (urlproceso): se buscan los enlaces
     «RetrieveFile» de los documentos publicados.

SECOP II puede pedir captcha, cambiar su página o limitar descargas; en ese caso
la función lo informa y el usuario sube los archivos que descargue a mano.
Nunca lanza excepción: devuelve lo que logró y un registro de lo que pasó.
"""

from __future__ import annotations

import html
import os
import re
from typing import Any
from urllib.parse import unquote, urljoin

DATASET = os.environ.get("VIGIA_DOCS_DATASET", "dmgg-8hin")
MAX_DOCS = int(os.environ.get("VIGIA_DOCS_MAX", "30"))
MAX_BYTES = 40 * 1024 * 1024
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36 Vigia"}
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
            log.append("SECOP II pidió verificar que eres humano (captcha) al descargar; descarga los archivos a mano.")
            return None
        return _nombre(r, nombre), data
    except Exception as exc:  # noqa: BLE001
        log.append(f"Error descargando {nombre}: {exc}")
        return None


def _desde_dataset(session: Any, contrato: dict[str, Any], log: list[str]) -> list[tuple[str, str]]:
    claves = [c for c in (contrato.get("proceso_de_compra"), contrato.get("id_contrato")) if c]
    if not claves or not DATASET:
        return []
    enlaces: list[tuple[str, str]] = []
    auth = None
    if os.environ.get("SECOP_KEY_ID") and os.environ.get("SECOP_KEY_SECRET"):
        auth = (os.environ["SECOP_KEY_ID"], os.environ["SECOP_KEY_SECRET"])
    for clave in claves:
        try:
            r = session.get(f"https://www.datos.gov.co/resource/{DATASET}.json",
                            params={"$q": clave, "$limit": 300}, auth=auth, timeout=40)
        except Exception as exc:  # noqa: BLE001
            log.append(f"No se pudo consultar el listado de archivos en datos.gov.co: {exc}")
            return []
        if r.status_code != 200:
            log.append(f"El listado de archivos de datos.gov.co no respondió (HTTP {r.status_code}).")
            return []
        for row in r.json():
            valores = [str(v) for v in row.values() if v is not None]
            if not any(clave in v for v in valores):
                continue
            url = next((v.get("url") if isinstance(v, dict) else v for v in row.values()
                        if (isinstance(v, dict) and str(v.get("url", "")).startswith("http"))
                        or (isinstance(v, str) and v.startswith("http"))), None)
            if not url:
                continue
            nombre = next((str(v) for k, v in row.items() if ("nombre" in k or "archivo" in k) and isinstance(v, str)
                           and not v.startswith("http")), url.rsplit("=", 1)[-1])
            enlaces.append((url, nombre))
        if enlaces:
            log.append(f"datos.gov.co: {len(enlaces)} archivo(s) listados para {clave}.")
            break
    return enlaces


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
    enlaces = _desde_dataset(session, contrato, log) or _desde_pagina(session, contrato, log)
    archivos: list[tuple[str, bytes]] = []
    for url, nombre in enlaces[:MAX_DOCS]:
        got = _descargar(session, url, nombre, log)
        if got:
            archivos.append(got)
        elif any("captcha" in x for x in log):
            break
    if len(enlaces) > MAX_DOCS:
        log.append(f"Se descargaron los primeros {MAX_DOCS} de {len(enlaces)} documentos (ajusta VIGIA_DOCS_MAX).")
    if not archivos:
        log.append("No fue posible traer los documentos automáticamente. Ábrelos con el enlace «Ver proceso en SECOP II», "
                   "descárgalos y súbelos aquí.")
    else:
        log.append(f"Se descargaron {len(archivos)} documento(s) de SECOP II.")
    return archivos, log
