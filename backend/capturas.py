"""
capturas.py — Pantallazos de las citas: el recorte de la página del documento
original donde aparece cada cita, con el texto resaltado.

Los originales (PDF e imágenes) se guardan fuera de la base, en
~/.vigia/originales, con el nombre de su huella SHA-256: así un mismo archivo
no se guarda dos veces y nunca se usa un archivo distinto del revisado.

Para encontrar la cita en la página:
  - PDF con texto: se usa la posición de cada letra (pypdfium2).
  - Escaneos e imágenes: se usa la posición de cada palabra leída con OCR.

Variables de entorno:
    VIGIA_DATOS_DIR             Carpeta de datos de Vigía (por defecto ~/.vigia).
    VIGIA_ORIGINALES_DIR        Carpeta de los originales (por defecto <datos>/originales).
    VIGIA_GUARDAR_ORIGINALES=0  No guardar los originales (sin pantallazos).
"""

from __future__ import annotations

import functools
import hashlib
import io
import logging
import os
import re
import threading
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

log = logging.getLogger("vigia.capturas")

ESCALA = 2.0  # 144 ppp: se lee bien impreso y en pantalla
MARGEN = 100  # píxeles de contexto arriba y abajo de la cita
ALTO_MAX = 1300  # alto máximo del recorte, en píxeles
_LOCK = threading.Lock()  # pdfium no se debe usar desde varios hilos a la vez


def _carpeta() -> Path:
    if os.environ.get("VIGIA_ORIGINALES_DIR"):
        return Path(os.environ["VIGIA_ORIGINALES_DIR"])
    return Path(os.environ.get("VIGIA_DATOS_DIR") or (Path.home() / ".vigia")) / "originales"


def activo() -> bool:
    return os.environ.get("VIGIA_GUARDAR_ORIGINALES") != "0"


def guardar_original(data: bytes) -> str | None:
    """Guarda el archivo original y devuelve su huella (o None si está desactivado o falla)."""
    if not activo() or not data:
        return None
    sha = hashlib.sha256(data).hexdigest()
    destino = _carpeta() / sha[:2] / sha
    try:
        if not destino.is_file():
            destino.parent.mkdir(parents=True, exist_ok=True)
            tmp = destino.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(destino)
    except OSError as exc:
        log.warning("No se pudo guardar el original para los pantallazos: %s", exc)
        return None
    return sha


def leer_original(sha: str | None) -> bytes | None:
    if not sha or not re.fullmatch(r"[0-9a-f]{64}", sha):
        return None
    try:
        data = (_carpeta() / sha[:2] / sha).read_bytes()
    except OSError:
        return None
    return data if hashlib.sha256(data).hexdigest() == sha else None


# ---------------------------------------------------------------------------
# Búsqueda de la cita
# ---------------------------------------------------------------------------

def _alnum(texto: str) -> tuple[str, list[int]]:
    """Solo letras y números, en minúscula y sin tildes, con la posición original de cada uno."""
    out, idx = [], []
    for i, ch in enumerate(texto):
        for c in unicodedata.normalize("NFKD", ch):
            if unicodedata.combining(c):
                continue
            c = c.lower()
            if c.isalnum():
                out.append(c)
                idx.append(i)
    return "".join(out), idx


def _palabras(texto: str) -> list[str]:
    return [w for w in re.split(r"\s+", _alnum_texto(texto)) if w]


def _alnum_texto(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto)
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"[^0-9a-z]+", " ", t)


def _trozos(cita: str) -> list[str]:
    """La cita sin los «…» que la IA usa para omitir partes."""
    return [t.strip() for t in re.split(r"\.\.\.|…|\[\s*\.*\s*\]", cita or "") if len(_alnum(t)[0]) >= 8]


def _buscar(texto: str, cita: str) -> tuple[int, int] | None:
    """Posición (inicio, fin) de la cita en el texto, sin importar espacios, tildes ni mayúsculas."""
    plano, idx = _alnum(texto)
    trozos = _trozos(cita)
    if not plano or not trozos:
        return None
    inicio = fin = None
    pos = 0
    for t in trozos:
        q = _alnum(t)[0]
        k = plano.find(q, pos)
        if k < 0 and len(q) > 60:  # la cita puede tener una diferencia menor en el medio: basta el comienzo y el final
            a, b = plano.find(q[:40], pos), -1
            if a >= 0:
                b = plano.find(q[-40:], a)
            if a < 0 or b < 0 or b - a > len(q) * 1.5:
                return None if inicio is None else (inicio, fin)
            k, q = a, plano[a:b + 40]
        elif k < 0:
            return None if inicio is None else (inicio, fin)
        inicio = idx[k] if inicio is None else inicio
        fin = idx[k + len(q) - 1] + 1
        pos = k + len(q)
    return (inicio, fin) if inicio is not None else None


def _buscar_palabras(palabras: list[str], cita: str) -> tuple[int, int] | None:
    """Ventana de palabras que más se parece a la cita (tolera errores de lectura del OCR)."""
    q = [w for t in _trozos(cita) for w in _palabras(t)]
    if len(q) < 2 or not palabras:
        return None
    n = len(q)
    objetivo = Counter(q)
    mejor, mejor_j = 0.0, None
    for j in range(0, max(1, len(palabras) - n + 1)):
        ventana = Counter(palabras[j:j + n])
        puntaje = sum((ventana & objetivo).values()) / n
        if puntaje > mejor:
            mejor, mejor_j = puntaje, j
    if mejor_j is None or mejor < 0.6:
        return None
    return mejor_j, min(len(palabras), mejor_j + n)


# ---------------------------------------------------------------------------
# Rectángulos y recorte
# ---------------------------------------------------------------------------

def _lineas(cajas: list[tuple[float, float, float, float]]) -> list[tuple[float, float, float, float]]:
    """Une las cajas de letras o palabras (x0, y0, x1, y1 en píxeles, y hacia abajo) en un rectángulo por renglón."""
    out: list[list[float]] = []
    for x0, y0, x1, y1 in sorted(cajas, key=lambda c: (c[1], c[0])):
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            continue
        for r in out:
            solape = min(r[3], y1) - max(r[1], y0)
            if solape > 0.5 * min(r[3] - r[1], y1 - y0):
                r[0], r[1], r[2], r[3] = min(r[0], x0), min(r[1], y0), max(r[2], x1), max(r[3], y1)
                break
        else:
            out.append([x0, y0, x1, y1])
    return [tuple(r) for r in out]  # type: ignore[misc]


def _recortar(img: Any, lineas: list[tuple[float, float, float, float]]) -> bytes:
    from PIL import Image, ImageDraw, ImageOps

    img = img.convert("RGB")
    ancho, alto = img.size
    # A lo ancho, solo la zona con contenido de la página (sin los márgenes en blanco): se lee más grande
    caja = ImageOps.invert(img.convert("L")).point(lambda v: 255 if v > 40 else 0).getbbox()
    xa = max(0, min(int(caja[0]) if caja else 0, int(min(r[0] for r in lineas))) - 30)
    xb = min(ancho, max(int(caja[2]) if caja else ancho, int(max(r[2] for r in lineas))) + 30)
    y0 = max(0, int(min(r[1] for r in lineas)) - MARGEN)
    y1 = min(alto, int(max(r[3] for r in lineas)) + MARGEN)
    if y1 - y0 > ALTO_MAX:
        y1 = y0 + ALTO_MAX
    # Sin franjas en blanco arriba o abajo del texto
    tinta = ImageOps.invert(img.convert("L").crop((0, y0, ancho, y1))).point(lambda v: 255 if v > 40 else 0).getbbox()
    if tinta:
        y1 = min(y1, max(int(max(r[3] for r in lineas)) + 20, y0 + tinta[3] + 20))
        y0 = max(y0, min(int(min(r[1] for r in lineas)) - 20, y0 + tinta[1] - 20))
    capa = Image.new("RGBA", img.size, (0, 0, 0, 0))
    dib = ImageDraw.Draw(capa)
    for x0, ya, x1, yb in lineas:
        dib.rectangle([x0 - 3, ya - 3, x1 + 3, yb + 3], fill=(255, 221, 0, 85), outline=(210, 30, 30, 255), width=3)
    img = Image.alpha_composite(img.convert("RGBA"), capa).convert("RGB").crop((xa, y0, xb, y1))
    marco = ImageDraw.Draw(img)
    marco.rectangle([0, 0, img.size[0] - 1, img.size[1] - 1], outline=(150, 150, 150), width=2)
    if img.size[0] > 1400:
        img = img.resize((1400, int(img.size[1] * 1400 / img.size[0])))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82, optimize=True)
    return buf.getvalue()


def _a_pixeles(pagina: Any, caja: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """De coordenadas PDF (puntos, y hacia arriba) a píxeles de la imagen generada, teniendo en cuenta la rotación."""
    l, b, r, t = pagina.get_cropbox()
    w, h = r - l, t - b
    x0, y0, x1, y1 = caja[0] - l, caja[1] - b, caja[2] - l, caja[3] - b
    rot = pagina.get_rotation() % 360
    if rot == 90:
        u0, v0, u1, v1 = y0, x0, y1, x1
    elif rot == 180:
        u0, v0, u1, v1 = w - x1, y0, w - x0, y1
    elif rot == 270:
        u0, v0, u1, v1 = h - y1, w - x1, h - y0, w - x0
    else:
        u0, v0, u1, v1 = x0, h - y1, x1, h - y0
    return (u0 * ESCALA, v0 * ESCALA, u1 * ESCALA, v1 * ESCALA)


def _pagina_pdf(documento: Any, n: int, cita: str) -> bytes | None:
    pagina = documento[n]
    try:
        tp = pagina.get_textpage()
        total = tp.count_chars()
        if total > 20:
            texto = tp.get_text_range(0, total)
            if len(texto) != total:  # caracteres raros: se arma letra por letra
                texto = "".join((tp.get_text_range(i, 1) or " ")[:1] for i in range(total))
            rango = _buscar(texto, cita)
            if rango:
                cajas = [_a_pixeles(pagina, tp.get_charbox(i)) for i in range(rango[0], rango[1]) if not texto[i].isspace()]
                lineas = _lineas([(min(c[0], c[2]), min(c[1], c[3]), max(c[0], c[2]), max(c[1], c[3])) for c in cajas])
                if lineas:
                    return _recortar(pagina.render(scale=ESCALA).to_pil(), lineas)
            tp.close()
            return None
        tp.close()
        # Página escaneada: posición de las palabras leídas con OCR
        img = pagina.render(scale=ESCALA).to_pil()
    finally:
        pagina.close()
    return _imagen_ocr(img, cita)


def _imagen_ocr(img: Any, cita: str) -> bytes | None:
    import ocr

    palabras = ocr.palabras(img)
    normal = [" ".join(_palabras(p["texto"])) for p in palabras]
    planas: list[str] = []
    mapa: list[int] = []
    for i, w in enumerate(normal):
        for x in w.split():
            planas.append(x)
            mapa.append(i)
    rango = _buscar_palabras(planas, cita)
    if not rango:
        return None
    elegidas = sorted({mapa[k] for k in range(rango[0], rango[1])})
    lineas = _lineas([(p["x"], p["y"], p["x"] + p["w"], p["y"] + p["h"]) for p in (palabras[i] for i in elegidas)])
    return _recortar(img, lineas) if lineas else None


def _paginas_a_probar(pagina: Any, total: int, escaneo: bool) -> list[int]:
    nums = [int(x) for x in re.findall(r"\d+", str(pagina or ""))]
    primero = [n - 1 for n in nums if 1 <= n <= total][:2]
    if escaneo:  # leer con OCR es lento: solo la página indicada y sus vecinas
        vecinas = [p + d for p in primero for d in (1, -1)]
        return list(dict.fromkeys(p for p in primero + vecinas if 0 <= p < total))[:4] or list(range(min(total, 3)))
    return list(dict.fromkeys(primero + list(range(min(total, 400)))))


@functools.lru_cache(maxsize=256)
def recorte(sha: str, pagina: str | None, cita: str) -> tuple[bytes, int] | None:
    """(JPEG del recorte con la cita resaltada, número de página) o None si no se encontró."""
    data = leer_original(sha)
    if not data or not _trozos(cita):
        return None
    try:
        if data[:5] == b"%PDF-":
            import pypdfium2 as pdfium

            with _LOCK:
                documento = pdfium.PdfDocument(data)
                try:
                    total = len(documento)
                    escaneo = total > 0 and documento[0].get_textpage().count_chars() <= 20
                    for n in _paginas_a_probar(pagina, total, escaneo):
                        img = _pagina_pdf(documento, n, cita)
                        if img:
                            return img, n + 1
                finally:
                    documento.close()
            return None
        from PIL import Image

        imagen = Image.open(io.BytesIO(data))
        imagen.load()
        img = _imagen_ocr(imagen, cita)
        return (img, 1) if img else None
    except Exception as exc:  # noqa: BLE001 - un archivo raro no debe impedir la denuncia
        log.warning("No se pudo generar el pantallazo: %s", exc)
        return None


def para_evidencia(docs: list[dict[str, Any]] | None, documento: str | None, pagina: Any, cita: str | None) -> dict[str, Any] | None:
    """Pantallazo de una cita: {imagen, pagina, documento} o None (Word, Excel, sin original guardado o no encontrada)."""
    if not docs or not documento or not cita:
        return None
    nombre = _alnum_texto(documento).strip()
    candidatos = [d for d in docs if d.get("sha256") and _alnum_texto(d.get("nombre") or "").strip() == nombre]
    for d in candidatos:
        res = recorte(d["sha256"], str(pagina) if pagina else None, cita[:1500])
        if res:
            return {"imagen": res[0], "pagina": res[1], "documento": d["nombre"]}
    return None
