"""Arranque con doble clic (iniciar.py e «Iniciar Vigia.bat»)."""
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import iniciar  # noqa: E402


def test_detecta_librerias_faltantes(tmp_path):
    r = tmp_path / "r.txt"
    r.write_text("# comentario\npytest>=8\nno-existe-jamas[extra]>=1.0  # nota\n\n", encoding="utf-8")
    assert iniciar.paquetes_faltantes(r) == ["no-existe-jamas"]
    assert iniciar.paquetes_faltantes() == []


def test_no_instala_si_todo_esta_al_dia(tmp_path, monkeypatch):
    monkeypatch.setattr(iniciar, "MARCA", tmp_path / "x" / "instalado.txt")
    llamadas = []
    monkeypatch.setattr(iniciar.subprocess, "run", lambda orden, **_: llamadas.append(orden) or subprocess.CompletedProcess(orden, 0))
    assert iniciar.instalar_librerias() and len(llamadas) == 1  # la primera vez revisa
    assert iniciar.instalar_librerias() and len(llamadas) == 1  # después no


def test_lo_opcional_no_impide_abrir(tmp_path, monkeypatch, capsys):
    """Si scikit-learn no se puede instalar en ese computador, Vigía instala lo demás y abre."""
    monkeypatch.setattr(iniciar, "MARCA", tmp_path / "x" / "instalado.txt")
    faltan, ordenes = [["fastapi", "scikit-learn"], ["scikit-learn"]], []
    monkeypatch.setattr(iniciar, "paquetes_faltantes", lambda *_: faltan[min(len(ordenes) - 1, 1)] if ordenes else faltan[0])
    monkeypatch.setattr(iniciar.subprocess, "run", lambda orden, **_: ordenes.append(orden) or subprocess.CompletedProcess(orden, 1))
    assert iniciar.instalar_librerias()
    assert len(ordenes) == 2 and any(x.startswith("fastapi") for x in ordenes[1]) and not any("scikit" in x for x in ordenes[1])
    assert "Vigía abre igual" in capsys.readouterr().out
    monkeypatch.setattr(iniciar, "paquetes_faltantes", lambda *_: ["fastapi"])
    assert not iniciar.instalar_librerias()


def test_actualizar_sin_internet_no_impide_abrir(monkeypatch, capsys):
    def lento(*a, **k):
        assert "--ff-only" in a[0] and k["env"]["GIT_TERMINAL_PROMPT"] == "0"
        raise subprocess.TimeoutExpired("git", 45)
    monkeypatch.setattr(iniciar.shutil, "which", lambda _: "git")
    monkeypatch.setattr(iniciar.subprocess, "run", lento)
    iniciar.actualizar_programa()
    assert "Sigo con la versión que tienes" in capsys.readouterr().out


def test_bat_para_windows():
    b = (ROOT / "Iniciar Vigia.bat").read_bytes()
    assert b.count(b"\n") == b.count(b"\r\n") and b.isascii()  # CRLF y sin tildes: cmd las muestra mal
    assert b"iniciar.py" in b and b'cd /d "%~dp0"' in b
    assert "*.bat -text" in (ROOT / ".gitattributes").read_text(encoding="utf-8")


def test_enciende_de_verdad_y_reconoce_la_que_ya_esta(tmp_path):
    puerto = iniciar.elegir_puerto(8730)
    env = {**os.environ, "SECOP_DB_PATH": str(tmp_path / "s.db"), "VIGIA_DISABLE_BACKGROUND": "1", "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    with (tmp_path / "salida.txt").open("w") as salida:
        p = subprocess.Popen([sys.executable, str(ROOT / "iniciar.py"), "--sin-navegador", "--sin-actualizar", "--puerto", str(puerto)],
                             cwd=tmp_path, env=env, stdout=salida, stderr=subprocess.STDOUT)
        try:
            limite = time.monotonic() + 60
            while not iniciar.es_vigia(puerto):
                assert p.poll() is None and time.monotonic() < limite, (tmp_path / "salida.txt").read_text(encoding="utf-8")
                time.sleep(0.2)
            assert not iniciar.puerto_libre(puerto) and iniciar.elegir_puerto(puerto) != puerto
            otra = subprocess.run([sys.executable, str(ROOT / "iniciar.py"), "--sin-navegador", "--sin-actualizar", "--puerto", str(puerto)],
                                  env=env, capture_output=True, text=True, encoding="utf-8", timeout=30)
            assert otra.returncode == 0 and "Ya estaba encendida" in otra.stdout
        finally:
            p.send_signal(signal.SIGINT if os.name != "nt" else signal.SIGTERM)
            p.wait(timeout=20)
    assert not iniciar.es_vigia(puerto)  # al cerrarla no queda el servidor prendido


def test_puerto_ocupado_por_otro_programa():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        ocupado = s.getsockname()[1]
        assert not iniciar.es_vigia(ocupado) and iniciar.elegir_puerto(ocupado) != ocupado


@pytest.mark.parametrize("ruta", ["/api/diagnostico", "/api/stats/summary", "/api/contratos", "/api/abiertos", "/api/casos", "/api/vigilados",
                                  "/api/novedades", "/api/stats/irregularidades", "/api/lote", "/api/riesgo/entidades", "/api/buscar?q=cali"])
def test_con_la_base_vacia_nada_falla(tmp_path, ruta, monkeypatch):
    """Primera vez: antes de descargar datos la página no debe mostrar errores."""
    import importlib
    monkeypatch.setenv("SECOP_DB_PATH", str(tmp_path / "vacia.db"))
    monkeypatch.setenv("VIGIA_DISABLE_BACKGROUND", "1")
    sys.path.insert(0, str(ROOT / "backend"))
    import api
    importlib.reload(api)
    from fastapi.testclient import TestClient
    with TestClient(api.app) as c:
        assert c.get(ruta).status_code == 200


def test_la_version_de_la_pagina_es_la_misma_en_todas_partes():
    """Si no coincide, a todos les sale el aviso de «versión anterior» o el navegador usa archivos viejos."""
    frontend = ROOT / "frontend"
    html = (frontend / "index.html").read_text(encoding="utf-8")
    js = (frontend / "apps.js").read_text(encoding="utf-8")
    versiones = set(re.findall(r"\?v=(\d+)", html)) | set(re.findall(r'VIGIA_JS_VERSION\s*(?:=|!==)\s*"(\d+)"', html + js))
    assert len(versiones) == 1, versiones
    assert len(re.findall(r'VIGIA_JS_VERSION\s*!==\s*"', html)) == 1
