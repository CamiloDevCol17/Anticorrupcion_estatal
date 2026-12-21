@echo off
rem Abre Vigia con doble clic. Todo lo hace iniciar.py.
chcp 65001 >nul
title Vigia
cd /d "%~dp0"
set "PY="
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set "PY=python"
if not defined PY py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set "PY=py -3"
if not defined PY (
  echo.
  echo   Falta Python 3.10 o mas nuevo.
  echo   Descargalo en https://www.python.org/downloads/
  echo   Al instalarlo marca la casilla "Add python.exe to PATH" y vuelve a abrir este archivo.
  echo.
  pause
  exit /b 1
)
rem En una sola linea: si la actualizacion cambia este archivo, Windows no sigue leyendo uno distinto.
%PY% iniciar.py %* || pause & exit /b
