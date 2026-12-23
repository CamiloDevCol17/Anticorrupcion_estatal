"""
ocr.py — Lectura de documentos escaneados (OCR) gratis y en tu propio computador.

Muchos documentos de SECOP II son escaneos: PDF que solo traen la imagen de la
hoja. Este módulo convierte cada página en imagen (pypdfium2) y la lee con
Tesseract en español, para que la revisión automática, la IA gratuita, el
paquete para claude.ai y la verificación de citas trabajen sobre el texto.

Instalación (una sola vez):
    Windows:  winget install --id UB-Mannheim.TesseractOCR
    Linux:    sudo apt install tesseract-ocr tesseract-ocr-spa
    macOS:    brew install tesseract tesseract-lang
    Python:   python -m pip install pypdfium2 pillow

Si Tesseract no trae el idioma español, Vigía descarga el archivo «spa.traineddata»
(unos 2 MB) en la carpeta ~/.vigia/tessdata la primera vez que lo necesita.

Variables de entorno:
    VIGIA_OCR=0               Desactiva el OCR.
    VIGIA_TESSERACT           Ruta de tesseract.exe si no está en el PATH.
    VIGIA_OCR_IDIOMA          Idioma de Tesseract (por defecto spa).
    VIGIA_OCR_MAX_PAGINAS     Máximo de páginas por documento (por defecto 150).
    VIGIA_OCR_DPI             Resolución de lectura (por defecto 200).
    VIGIA_OCR_HILOS           Páginas leídas en paralelo (por defecto hasta 4).
"""

from __future__ import annotations

import importlib.util
import io
import logging
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

log = logging.getLogger("vigia.ocr")

IDIOMA = os.environ.get("VIGIA_OCR_IDIOMA", "spa")
MAX_PAGINAS = int(os.environ.get("VIGIA_OCR_MAX_PAGINAS", "150"))
DPI = int(os.environ.get("VIGIA_OCR_DPI", "200"))
HILOS = int(os.environ.get("VIGIA_OCR_HILOS", str(max(1, min(4, os.cpu_count() or 1)))))
TESSDATA_URL = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/{idioma}.traineddata"
MIN_CARACTERES = 80  # menos que esto: la lectura no sirvió (página en blanco, foto, etc.)

_LOCK = threading.Lock()
_PDFIUM_LOCK = threading.Lock()  # pdfium no es seguro entre hilos
_CACHE: dict[str, Any] = {}


def _dir_datos() -> Path:
    return Path(os.environ.get("VIGIA_DATOS_DIR") or (Path.home() / ".vigia")) / "tessdata"


def _ejecutable() -> str | None:
    env = os.environ.get("VIGIA_TESSERACT")
    if env and Path(env).is_file():
        return env
    encontrado = shutil.which("tesseract")
    if encontrado:
        return encontrado
    if sys.platform == "win32":
        bases = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"), os.path.join(os.environ.get("LOCALAPPDATA", ""), "Tesseract-OCR")]
        for base in bases:
            for p in (Path(base) / "Tesseract-OCR" / "tesseract.exe", Path(base) / "tesseract.exe"):
                if p.is_file():
                    return str(p)
    return None


def _run(args: list[str], entrada: bytes | None = None, timeout: int = 180) -> subprocess.CompletedProcess:
    # Un hilo por página: Tesseract tarda lo mismo o menos, y no traba el computador cuando hay más cosas corriendo.
    extra: dict[str, Any] = {"env": {**os.environ, "OMP_THREAD_LIMIT": "1"}}
    if sys.platform == "win32":
        extra["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # sin ventanas negras en Windows
    return subprocess.run(args, input=entrada, capture_output=True, timeout=timeout, check=False, **extra)


def _idiomas(exe: str, tessdata: str | None = None) -> set[str]:
    args = [exe, "--list-langs"] + (["--tessdata-dir", tessdata] if tessdata else [])
    try:
        r = _run(args, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return set()
    salida = (r.stdout or b"").decode("utf-8", "ignore") + (r.stderr or b"").decode("utf-8", "ignore")
    return {ln.strip() for ln in salida.splitlines()[1:] if ln.strip() and " " not in ln.strip()}


def _preparar_idioma(exe: str) -> tuple[str | None, str | None]:
    """Devuelve (carpeta tessdata a usar o None si basta la del sistema, error)."""
    if IDIOMA in _idiomas(exe):
        return None, None
    carpeta = _dir_datos()
    destino = carpeta / f"{IDIOMA}.traineddata"
    if not destino.is_file():
        try:
            carpeta.mkdir(parents=True, exist_ok=True)
            tmp = destino.with_suffix(".descargando")
            with urllib.request.urlopen(TESSDATA_URL.format(idioma=IDIOMA), timeout=90) as resp:  # noqa: S310 - URL fija
                tmp.write_bytes(resp.read())
            tmp.replace(destino)
            log.info("Idioma %s de Tesseract descargado en %s", IDIOMA, destino)
        except Exception as exc:  # noqa: BLE001
            return None, (f"Tesseract no tiene el idioma «{IDIOMA}» y no se pudo descargar ({exc}). Reinstálalo marcando "
                          "«Spanish» en «Additional language data» o copia spa.traineddata en " + str(carpeta))
    if IDIOMA not in _idiomas(exe, str(carpeta)):
        return None, f"El archivo de idioma {destino} no es válido; bórralo para que se descargue de nuevo."
    return str(carpeta), None


def _instrucciones() -> str:
    if sys.platform == "win32":
        return ("Instala Tesseract (gratis) abriendo PowerShell y ejecutando: winget install --id UB-Mannheim.TesseractOCR "
                "— luego cierra y vuelve a abrir la terminal y reinicia Vigía.")
    if sys.platform == "darwin":
        return "Instala Tesseract (gratis): brew install tesseract tesseract-lang — y reinicia Vigía."
    return "Instala Tesseract (gratis): sudo apt install tesseract-ocr tesseract-ocr-spa — y reinicia Vigía."


def estado(refrescar: bool = False) -> dict[str, Any]:
    """Si el OCR está listo y, si no, qué hacer. Se calcula una vez y se guarda."""
    with _LOCK:
        if _CACHE.get("estado") and not refrescar:
            return _CACHE["estado"]
        res: dict[str, Any] = {"disponible": False, "motivo": None, "motor": None, "idioma": IDIOMA}
        if os.environ.get("VIGIA_OCR") == "0":
            res["motivo"] = "OCR desactivado con VIGIA_OCR=0."
        elif importlib.util.find_spec("pypdfium2") is None or importlib.util.find_spec("PIL") is None:
            res["motivo"] = "Faltan librerías para leer escaneos: python -m pip install pypdfium2 pillow"
        else:
            exe = _ejecutable()
            if not exe:
                res["motivo"] = "No se encontró Tesseract (el lector de escaneos). " + _instrucciones()
            else:
                tessdata, error = _preparar_idioma(exe)
                if error:
                    res["motivo"] = error
                else:
                    version = ""
                    try:
                        version = (_run([exe, "--version"], timeout=20).stdout or b"").decode("utf-8", "ignore").splitlines()[0]
                    except (OSError, subprocess.SubprocessError, IndexError):
                        pass
                    res.update(disponible=True, motor=version or "tesseract")
                    _CACHE["exe"], _CACHE["tessdata"] = exe, tessdata
        _CACHE["estado"] = res
        return res


def disponible() -> bool:
    return bool(estado()["disponible"])


def _leer_png(png: bytes) -> str:
    args = [_CACHE["exe"], "stdin", "stdout", "-l", IDIOMA, "--psm", "3"]
    if _CACHE.get("tessdata"):
        args += ["--tessdata-dir", _CACHE["tessdata"]]
    try:
        r = _run(args, entrada=png)
    except subprocess.TimeoutExpired:
        return ""
    return (r.stdout or b"").decode("utf-8", "ignore")


def palabras(img: Any) -> list[dict[str, Any]]:
    """Palabras leídas en una imagen (PIL) con su posición en píxeles, para resaltar citas en los pantallazos."""
    if not disponible():
        return []
    args = [_CACHE["exe"], "stdin", "stdout", "-l", IDIOMA, "--psm", "3"]
    if _CACHE.get("tessdata"):
        args += ["--tessdata-dir", _CACHE["tessdata"]]
    try:
        r = _run(args + ["tsv"], entrada=_png(img))
    except subprocess.TimeoutExpired:
        return []
    out = []
    for linea in (r.stdout or b"").decode("utf-8", "ignore").splitlines()[1:]:
        c = linea.split("\t")
        if len(c) < 12 or not c[11].strip():
            continue
        try:
            out.append({"texto": c[11], "x": int(c[6]), "y": int(c[7]), "w": int(c[8]), "h": int(c[9]),
                        "linea": (int(c[2]), int(c[3]), int(c[4]))})
        except ValueError:
            continue
    return out


def _png(img: Any) -> bytes:
    buf = io.BytesIO()
    img.convert("L").save(buf, "PNG")
    return buf.getvalue()


def pdf(data: bytes) -> tuple[list[str], int]:
    """Lee un PDF escaneado. Devuelve (texto por página, total de páginas del documento)."""
    if not disponible():
        return [], 0
    import pypdfium2 as pdfium

    with _PDFIUM_LOCK:
        documento = pdfium.PdfDocument(data)
        total = len(documento)
    n = min(total, MAX_PAGINAS)
    resultados: list[Any] = []
    with ThreadPoolExecutor(max_workers=HILOS) as pool:
        for i in range(n):
            with _PDFIUM_LOCK:
                pagina = documento[i]
                img = pagina.render(scale=DPI / 72).to_pil()
                pagina.close()
            resultados.append(pool.submit(_leer_png, _png(img)))
            del img
            pendientes = [f for f in resultados if not f.done()]
            if len(pendientes) >= HILOS * 2:  # no acumular cientos de imágenes en memoria
                wait(pendientes, return_when=FIRST_COMPLETED)
        paginas = [f.result() for f in resultados]
    with _PDFIUM_LOCK:
        documento.close()
    return paginas, total


def imagen(data: bytes) -> str:
    """Lee una foto o imagen de un documento (JPG, PNG…)."""
    if not disponible():
        return ""
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:  # noqa: BLE001
        return ""
    return _leer_png(_png(img))


def util(paginas: list[str]) -> bool:
    return sum(len(p.strip()) for p in paginas) >= MIN_CARACTERES
