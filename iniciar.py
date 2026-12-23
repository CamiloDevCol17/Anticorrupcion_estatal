#!/usr/bin/env python3
"""
iniciar.py — Abre Vigía con doble clic (en Windows, con «Iniciar Vigia.bat»).

  1. trae la última versión del programa, si la carpeta es un repositorio de Git y no tiene cambios tuyos;
  2. instala las librerías que falten;
  3. enciende el servidor (o usa el que ya esté encendido) y abre el navegador.

    python iniciar.py                    # todo lo anterior
    python iniciar.py --sin-actualizar   # no busca una versión nueva
    python iniciar.py --puerto 8005 --sin-navegador

Solo usa la biblioteca estándar: debe funcionar antes de instalar nada.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
BACKEND = RAIZ / "backend"
REQUISITOS = BACKEND / "requirements.txt"
OPCIONALES = {"scikit-learn"}  # sin ella Vigía funciona igual, solo que sin los modelos que aprenden de los contratos
MARCA = Path.home() / ".vigia" / "instalado.txt"
PUERTO = 8001
ESPERA = 180  # segundos: la primera vez tras una actualización puede reorganizar la base


def decir(texto: str) -> None:
    print(f"  {texto}", flush=True)


def actualizar_programa() -> None:
    """Solo avanza si no hay conflicto posible (--ff-only); nunca toca cambios locales ni la base."""
    git = shutil.which("git")
    if not git or not (RAIZ / ".git").exists():
        return
    entorno = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    decir("Buscando una versión nueva de Vigía…")
    try:
        r = subprocess.run([git, "pull", "--ff-only", "--quiet"], cwd=RAIZ, env=entorno, capture_output=True, text=True, timeout=45)
    except (subprocess.TimeoutExpired, OSError):
        decir("No se pudo buscar (¿sin internet?). Sigo con la versión que tienes.")
        return
    decir("Tienes la última versión de esta rama." if r.returncode == 0 else "No se pudo actualizar solo. Sigo con la versión que tienes.")


def paquetes_faltantes(requisitos: Path = REQUISITOS) -> list[str]:
    faltan = []
    for linea in requisitos.read_text(encoding="utf-8").splitlines():
        nombre = re.split(r"[\[<>=!~;\s]", linea.split("#")[0].strip(), maxsplit=1)[0]
        if not nombre:
            continue
        try:
            importlib.metadata.version(nombre)
        except importlib.metadata.PackageNotFoundError:
            faltan.append(nombre)
    return faltan


def _huella() -> str:
    return hashlib.sha256(REQUISITOS.read_bytes() + sys.executable.encode()).hexdigest()


def instalar_librerias() -> bool:
    faltan = paquetes_faltantes()
    try:
        al_dia = MARCA.read_text(encoding="utf-8").strip() == _huella()
    except OSError:
        al_dia = False
    if not faltan and al_dia:
        return True
    decir(f"Instalando librerías ({', '.join(faltan)}). La primera vez tarda unos minutos…" if faltan else "Revisando las librerías…")
    r = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r", str(REQUISITOS)])
    importlib.invalidate_caches()
    siguen = paquetes_faltantes()
    if set(siguen) - OPCIONALES and set(siguen) & OPCIONALES:  # pip instala todo o nada: que lo opcional no impida abrir Vigía
        necesarios = [x for x in (ln.split("#")[0].strip() for ln in REQUISITOS.read_text(encoding="utf-8").splitlines()) if x and re.split(r"[\[<>=!~;\s]", x)[0] not in OPCIONALES]
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", *necesarios])
        importlib.invalidate_caches()
        siguen = paquetes_faltantes()
    if siguen and not set(siguen) - OPCIONALES:
        decir(f"No se pudo instalar {', '.join(siguen)}: Vigía abre igual, sin las señales que aprende de los contratos.")
        return True
    if siguen:
        decir(f"No se pudieron instalar: {', '.join(siguen)}. Revisa tu internet y vuelve a intentarlo.")
        return False
    if r.returncode == 0:
        try:
            MARCA.parent.mkdir(parents=True, exist_ok=True)
            MARCA.write_text(_huella(), encoding="utf-8")
        except OSError:
            pass  # solo sirve para no revisar de nuevo la próxima vez
    return True


def es_vigia(puerto: int) -> bool:
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{puerto}/api/health", timeout=3) as r:
            d = json.loads(r.read())
            return isinstance(d, dict) and "db_path" in d
    except (OSError, ValueError):
        return False


def puerto_libre(puerto: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        if s.connect_ex(("127.0.0.1", puerto)) == 0:
            return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", puerto))
            return True
        except OSError:
            return False


def elegir_puerto(preferido: int = PUERTO) -> int | None:
    return next((p for p in range(preferido, preferido + 20) if puerto_libre(p)), None)


def abrir(puerto: int, navegador: bool) -> None:
    url = f"http://127.0.0.1:{puerto}"
    decir(f"Vigía está lista en {url}")
    if navegador:
        webbrowser.open(url)


def encender(puerto: int, navegador: bool) -> int:
    # Se entra a «backend» y se nombra la carpeta: así nunca sale «Could not import module api»
    orden = [sys.executable, "-m", "uvicorn", "api:app", "--host", "127.0.0.1", "--port", str(puerto), "--app-dir", str(BACKEND), "--log-level", "warning"]
    servidor = subprocess.Popen(orden, cwd=BACKEND)
    try:
        decir("Encendiendo Vigía…")
        limite = time.monotonic() + ESPERA
        while not es_vigia(puerto):
            if servidor.poll() is not None:
                decir("El servidor se apagó al arrancar. El motivo está arriba, en las últimas líneas.")
                return servidor.returncode or 1
            if time.monotonic() > limite:
                decir("Está tardando más de lo normal. Déjala abierta y entra en un rato.")
                break
            time.sleep(0.4)
        abrir(puerto, navegador)
        decir("Deja esta ventana abierta mientras la usas. Para apagarla, ciérrala.")
        return servidor.wait()
    except KeyboardInterrupt:
        decir("Apagando Vigía…")
        return 0
    finally:
        if servidor.poll() is None:
            servidor.terminate()
            try:
                servidor.wait(timeout=10)
            except subprocess.TimeoutExpired:
                servidor.kill()


def main(argv: list[str] | None = None) -> int:
    for salida in (sys.stdout, sys.stderr):
        if hasattr(salida, "reconfigure"):
            salida.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Enciende Vigía y la abre en el navegador.")
    ap.add_argument("--puerto", type=int, default=PUERTO)
    ap.add_argument("--sin-navegador", action="store_true")
    ap.add_argument("--sin-actualizar", action="store_true", help="no busca una versión nueva del programa")
    a = ap.parse_args(argv)
    print("\n  VIGÍA\n", flush=True)
    if sys.version_info < (3, 10):
        decir("Vigía necesita Python 3.10 o más nuevo. Descárgalo en https://www.python.org/downloads/")
        return 1
    if es_vigia(a.puerto):
        decir("Ya estaba encendida.")
        abrir(a.puerto, not a.sin_navegador)
        return 0
    if not a.sin_actualizar:
        actualizar_programa()
    if not instalar_librerias():
        return 1
    puerto = elegir_puerto(a.puerto)
    if puerto is None:
        decir("No encontré un puerto libre. Reinicia el computador y vuelve a intentarlo.")
        return 1
    return encender(puerto, not a.sin_navegador)


if __name__ == "__main__":
    raise SystemExit(main())
