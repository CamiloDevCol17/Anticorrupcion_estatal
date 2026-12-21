"""
config_local.py — Claves y ajustes guardados en el archivo .env de tu computador.

Vigía lee al arrancar el archivo «.env» de la carpeta del proyecto (no se sube a
GitHub: está en .gitignore). Ahí quedan, por ejemplo, las claves gratuitas de
Gemini o Mistral que guardas desde la interfaz. Las variables que ya existan en
el sistema tienen prioridad sobre las del archivo.
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
ARCHIVO = Path(os.environ.get("VIGIA_ENV_FILE") or (RAIZ / ".env"))
# Solo estas variables se pueden guardar desde la interfaz.
PERMITIDAS = {"GEMINI_API_KEY", "MISTRAL_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "VIGIA_OLLAMA_MODELO"}
_LINEA = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
_LOCK = threading.Lock()


def _leer(archivo: Path) -> list[str]:
    try:
        return archivo.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []


def cargar(archivo: Path | None = None) -> int:
    """Pone en el entorno las variables del .env que no estén ya definidas. Devuelve cuántas cargó."""
    n = 0
    for linea in _leer(archivo or ARCHIVO):
        if linea.lstrip().startswith("#"):
            continue
        m = _LINEA.match(linea)
        if not m:
            continue
        nombre, valor = m.group(1), m.group(2).strip().strip('"').strip("'")
        if valor and nombre not in os.environ:
            os.environ[nombre] = valor
            n += 1
    return n


def guardar(nombre: str, valor: str, archivo: Path | None = None) -> None:
    """Guarda (o borra, si valor es vacío) una variable permitida en el .env y la aplica de inmediato."""
    if nombre not in PERMITIDAS:
        raise ValueError(f"No se puede guardar {nombre} desde aquí.")
    valor = (valor or "").strip()
    if len(valor) > 400 or re.search(r"[\s\"'#]", valor):
        raise ValueError("El valor no parece una clave válida (sin espacios ni comillas).")
    archivo = archivo or ARCHIVO
    with _LOCK:
        lineas = [ln for ln in _leer(archivo) if not ((m := _LINEA.match(ln)) and m.group(1) == nombre)]
        if valor:
            lineas.append(f"{nombre}={valor}")
        archivo.write_text("\n".join(lineas).strip() + "\n", encoding="utf-8")
        if valor:
            os.environ[nombre] = valor
        else:
            os.environ.pop(nombre, None)
