"""
revision_gratis.py — Análisis profundo del expediente con IA gratuita, automático.

Envía el mismo encargo que se le hace a Claude (instrucciones, ficha del contrato,
pistas automáticas y texto de los documentos) a un servicio de IA con plan
gratuito, recibe el JSON de hallazgos y Vigía comprueba cada cita contra los
documentos (revision_ia.verificar_citas). Si un servicio llega a su límite
diario, pasa al siguiente modelo o servicio configurado.

Servicios soportados (todos con API compatible con OpenAI):
    gemini   Google Gemini. Clave gratis en https://aistudio.google.com/apikey  → GEMINI_API_KEY
    mistral  Mistral AI (plan Experiment, gratis). https://console.mistral.ai → MISTRAL_API_KEY
    groq     Groq (gratis, límite por minuto bajo: solo expedientes pequeños). → GROQ_API_KEY
    ollama   Modelo local en tu computador (https://ollama.com), sin internet ni límites.

Los planes gratuitos cambian sin aviso y algunos usan lo que envías para entrenar
sus modelos: los documentos de SECOP II son públicos, pero no envíes datos personales.

Los modelos cambian seguido (Google retiró gemini-2.5-flash para cuentas nuevas en
diciembre de 2026): por eso Vigía pregunta a cada servicio qué modelos ofrece a tu
clave y elige solo el mejor disponible; si uno responde «no existe», pasa al siguiente.

Variables de entorno:
    VIGIA_IA_GRATIS_ORDEN   Orden de preferencia (por defecto gemini,mistral,groq,ollama).
    VIGIA_GEMINI_MODELO, VIGIA_MISTRAL_MODELO, VIGIA_GROQ_MODELO, VIGIA_OLLAMA_MODELO
                            Fijar los modelos a mano (separados por coma para tener respaldo);
                            sin ellas, se eligen automáticamente.
    VIGIA_<SERVICIO>_MAX_TOKENS  Tamaño máximo del expediente enviado a ese servicio.
    OLLAMA_HOST             Dirección de Ollama (por defecto http://localhost:11434).
    VIGIA_IA_GRATIS=0       Desactiva este análisis.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from typing import Any, Callable

import revision_ia
from revision_ia import RevisionIAError

log = logging.getLogger("vigia.ia_gratis")

TIMEOUT = int(os.environ.get("VIGIA_IA_GRATIS_TIMEOUT", "600"))
ESPERA_MAX = int(os.environ.get("VIGIA_IA_GRATIS_ESPERA_MAX", "90"))  # segundos que vale la pena esperar un límite por minuto


def _modelos(env: str, defecto: list[str]) -> list[str]:
    v = os.environ.get(env, "")
    return [m.strip() for m in v.split(",") if m.strip()] or defecto


def _ollama_url() -> str:
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    return host if host.startswith("http") else f"http://{host}"


def _proveedores() -> dict[str, dict[str, Any]]:
    return {
        "gemini": {
            "nombre": "Google Gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            "claves": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
            "modelos": _modelos("VIGIA_GEMINI_MODELO", ["gemini-flash-latest", "gemini-flash-lite-latest", "gemini-2.5-flash-lite"]),
            # El plan gratuito limita los tokens por minuto: un expediente más grande nunca pasaría.
            "max_entrada": int(os.environ.get("VIGIA_GEMINI_MAX_TOKENS", "200000")), "max_salida": 32768,
            "obtener": "https://aistudio.google.com/apikey",
            "pasos": "Entra con tu cuenta de Google a aistudio.google.com/apikey, pulsa «Create API key» y copia la clave. No pide tarjeta.",
        },
        "mistral": {
            "nombre": "Mistral AI", "url": "https://api.mistral.ai/v1/chat/completions",
            "claves": ["MISTRAL_API_KEY"], "modelos": _modelos("VIGIA_MISTRAL_MODELO", ["mistral-medium-latest", "mistral-small-latest"]),
            "max_entrada": int(os.environ.get("VIGIA_MISTRAL_MAX_TOKENS", "110000")), "max_salida": 16000,
            "obtener": "https://console.mistral.ai/api-keys",
            "pasos": "Crea una cuenta en console.mistral.ai, elige el plan gratuito «Experiment» (pide verificar tu celular) y crea una API key.",
        },
        "groq": {
            "nombre": "Groq", "url": "https://api.groq.com/openai/v1/chat/completions",
            "claves": ["GROQ_API_KEY"], "modelos": _modelos("VIGIA_GROQ_MODELO", ["llama-3.3-70b-versatile"]),
            "max_entrada": int(os.environ.get("VIGIA_GROQ_MAX_TOKENS", "9000")), "max_salida": 4000,
            "obtener": "https://console.groq.com/keys",
            "pasos": "Crea una cuenta en console.groq.com y una API key. Su límite gratis por minuto es bajo: sirve para expedientes pequeños.",
        },
        "ollama": {
            "nombre": "Ollama (en tu computador)", "url": _ollama_url() + "/v1/chat/completions",
            "claves": [], "modelos": _modelos("VIGIA_OLLAMA_MODELO", []),
            "max_entrada": int(os.environ.get("VIGIA_OLLAMA_MAX_TOKENS", "24000")), "max_salida": 8000,
            "obtener": "https://ollama.com/download",
            "pasos": "Instala Ollama y descarga un modelo (por ejemplo: ollama pull qwen3:8b). Funciona sin internet, pero necesita un computador con buena memoria.",
        },
    }


_OLLAMA_CACHE: dict[str, Any] = {}
_MODELOS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_NO_DISPONIBLES: set[tuple[str, str]] = set()  # (servicio, modelo) que respondieron «no existe» en esta sesión
_CACHE_LOCK = threading.Lock()
_URL_MODELOS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models",
    "mistral": "https://api.mistral.ai/v1/models",
    "groq": "https://api.groq.com/openai/v1/models",
}
# Modelos que no sirven para leer y analizar texto largo (imagen, audio, embeddings, moderación…)
_NO_TEXTO = re.compile(r"image|tts|audio|live|embed|vision|aqa|imagen|veo|lyria|robotic|computer|native|learnlm|gemma|guard|"
                       r"whisper|moderation|ocr|codestral|devstral|pixtral|voxtral|transcri|realtime|search|compound|playai|"
                       r"saba|distil|[-_](1|3|8)b\b|nano|tiny", re.I)


def _modelos_ollama() -> list[str]:
    """Modelos descargados en Ollama (vacío si no está corriendo). Se consulta como mucho cada 60 s."""
    ahora = time.time()
    if _OLLAMA_CACHE.get("t", 0) > ahora - 60:
        return _OLLAMA_CACHE["modelos"]
    modelos: list[str] = []
    try:
        import requests

        r = requests.get(_ollama_url() + "/api/tags", timeout=0.6)
        if r.ok:
            modelos = [m.get("name") for m in r.json().get("models", []) if m.get("name")]
    except Exception:  # noqa: BLE001 - Ollama no instalado o apagado
        modelos = []
    _OLLAMA_CACHE.update(t=ahora, modelos=modelos)
    return modelos


def _clave(p: dict[str, Any]) -> str | None:
    return next((os.environ[k] for k in p["claves"] if os.environ.get(k)), None)


def _get(url: str, headers: dict[str, str], params: dict[str, Any] | None = None) -> Any:
    import requests

    return requests.get(url, headers=headers, params=params, timeout=20)


def _listar_modelos(pid: str, p: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Modelos que el servicio ofrece a esta clave: [{id, contexto}]. None si no se pudo consultar."""
    clave = _clave(p)
    url = _URL_MODELOS.get(pid)
    if not clave or not url:
        return None
    try:
        if pid == "gemini":
            r = _get(url, {"x-goog-api-key": clave}, {"pageSize": 1000})
            if r.status_code != 200:
                return None
            return [{"id": m["name"].split("/", 1)[-1], "contexto": m.get("inputTokenLimit")}
                    for m in r.json().get("models", []) if "generateContent" in (m.get("supportedGenerationMethods") or [])]
        r = _get(url, {"Authorization": f"Bearer {clave}"})
        if r.status_code != 200:
            return None
        out = []
        for m in r.json().get("data", []):
            caps = m.get("capabilities") or {}
            if (caps and caps.get("completion_chat") is False) or m.get("active") is False or m.get("deprecation"):
                continue
            out.append({"id": m["id"], "contexto": m.get("max_context_length") or m.get("context_window")})
        return out
    except Exception as exc:  # noqa: BLE001 - sin internet o respuesta rara: se usan los modelos por defecto
        log.info("No se pudo consultar los modelos de %s: %s", pid, exc)
        return None


def _orden_modelo(pid: str, mid: str) -> tuple | None:
    """Clave para ordenar modelos de mejor a peor para esta tarea; None si no sirve."""
    i = mid.lower()
    if _NO_TEXTO.search(i):
        return None
    if pid == "gemini":
        if "gemini" not in i or not ("flash" in i or "pro" in i):
            return None
        m = re.search(r"gemini-(\d+(?:\.\d+)?)", i)
        version = float(m.group(1)) if m else -1.0  # los alias «-latest» van después de los modelos con versión
        preview = bool(re.search(r"preview|exp", i))
        clase = 2 if ("pro" in i and "flash" not in i) else 1 if "lite" in i else 0  # el «pro» gratis tiene muy poca cuota
        return (preview, clase, -version, len(i))
    if pid == "mistral":
        for n, base in enumerate(("mistral-medium", "mistral-large", "mistral-small")):
            if i.startswith(base):
                return (n, 0 if i.endswith("-latest") else 1, -len(i))
        return None
    if pid == "groq":
        preferidos = ("llama-3.3-70b", "gpt-oss-120b", "llama-4-maverick", "qwen3-32b", "kimi-k2", "llama-4-scout", "gpt-oss-20b")
        return next(((n, len(i)) for n, base in enumerate(preferidos) if base in i), None)
    return None


def _modelos_para(pid: str, p: dict[str, Any]) -> list[tuple[str, int | None]]:
    """Modelos a probar, en orden, con su contexto si se conoce. Fijados por variable de entorno o descubiertos."""
    fijos = os.environ.get(f"VIGIA_{pid.upper()}_MODELO")
    if fijos or pid not in _URL_MODELOS:
        return [(m, None) for m in p["modelos"]]
    llave = pid + ":" + hashlib.sha256((_clave(p) or "").encode()).hexdigest()[:16]
    with _CACHE_LOCK:
        cache = _MODELOS_CACHE.get(llave)
    if not cache or cache[0] < time.time() - 6 * 3600:
        lista = _listar_modelos(pid, p)
        if lista is None:  # no se pudo consultar: se prueban los de siempre
            return [(m, None) for m in p["modelos"] if (pid, m) not in _NO_DISPONIBLES] or [(m, None) for m in p["modelos"]]
        with _CACHE_LOCK:
            _MODELOS_CACHE[llave] = cache = (time.time(), lista)
    ordenados = sorted(((k, m) for m in cache[1] if (k := _orden_modelo(pid, m["id"])) is not None), key=lambda x: x[0])
    elegidos = [(m["id"], m.get("contexto")) for _, m in ordenados if (pid, m["id"]) not in _NO_DISPONIBLES][:4]
    return elegidos or [(m, None) for m in p["modelos"]]


def _modelo_mostrado(pid: str, p: dict[str, Any]) -> str | None:
    """Modelo que se usará (sin consultar la red: lo último descubierto o el de siempre)."""
    if not os.environ.get(f"VIGIA_{pid.upper()}_MODELO") and pid in _URL_MODELOS:
        llave = pid + ":" + hashlib.sha256((_clave(p) or "").encode()).hexdigest()[:16]
        cache = _MODELOS_CACHE.get(llave)
        if cache:
            ordenados = sorted(((k, m["id"]) for m in cache[1] if (k := _orden_modelo(pid, m["id"])) is not None
                                and (pid, m["id"]) not in _NO_DISPONIBLES), key=lambda x: x[0])
            if ordenados:
                return ordenados[0][1]
    return (p["modelos"] or [None])[0]


def _orden() -> list[str]:
    return [x.strip() for x in os.environ.get("VIGIA_IA_GRATIS_ORDEN", "gemini,mistral,groq,ollama").split(",") if x.strip()]


def _activos() -> list[tuple[str, dict[str, Any]]]:
    provs = _proveedores()
    activos = []
    for pid in _orden():
        p = provs.get(pid)
        if not p:
            continue
        if pid == "ollama":
            if os.environ.get("VIGIA_OLLAMA") == "0":
                continue
            locales = _modelos_ollama()
            if not locales:
                continue
            if not p["modelos"]:
                p["modelos"] = locales[:1]
        elif not _clave(p):
            continue
        activos.append((pid, p))
    return activos


def estado() -> dict[str, Any]:
    """Qué servicios gratuitos están listos, para mostrarlo en la interfaz (nunca devuelve claves)."""
    provs = _proveedores()
    activos = {pid for pid, _ in ([] if os.environ.get("VIGIA_IA_GRATIS") == "0" else _activos())}
    lista = []
    for pid in _orden():
        p = provs.get(pid)
        if not p:
            continue
        lista.append({"id": pid, "nombre": p["nombre"], "activo": pid in activos,
                      "modelo": _modelo_mostrado(pid, p) if pid != "ollama" else ((p["modelos"] or _modelos_ollama() or [None])[0]),
                      "obtener": p["obtener"], "pasos": p["pasos"], "variable": (p["claves"] or [None])[0]})
    disponible = bool(activos)
    motivo = None
    if os.environ.get("VIGIA_IA_GRATIS") == "0":
        motivo = "IA gratuita desactivada con VIGIA_IA_GRATIS=0."
    elif not disponible:
        motivo = "Falta conectar un servicio de IA gratuito: crea una clave gratis (por ejemplo de Google Gemini) y guárdala aquí."
    return {"disponible": disponible, "motivo": motivo, "proveedores": lista,
            "activo": next((x["nombre"] for x in lista if x["activo"]), None)}


class _Fallo(Exception):
    def __init__(self, tipo: str, mensaje: str, espera: float = 0, limite: int | None = None) -> None:
        super().__init__(mensaje)
        self.tipo, self.mensaje, self.espera, self.limite = tipo, mensaje, espera, limite


def _detalle(texto: str) -> str:
    """Mensaje de error del servicio, corto, para mostrarlo."""
    try:
        import json

        j = json.loads(texto)
        e = j.get("error") if isinstance(j, dict) else None
        msg = (e.get("message") if isinstance(e, dict) else e) or (j.get("message") if isinstance(j, dict) else None)
        if msg:
            texto = str(msg)
    except (ValueError, TypeError, AttributeError):
        pass
    return re.sub(r"\s+", " ", texto).strip()[:160]


def _post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
    import requests

    return requests.post(url, headers=headers, json=body, timeout=TIMEOUT)


def _espera(texto: str, headers: Any) -> float:
    try:
        if headers and headers.get("retry-after"):
            return float(headers["retry-after"])
    except (TypeError, ValueError):
        pass
    m = re.search(r'retry(?:Delay|[ _-]?after|[ _-]?in)?["\s:]*["\s]*(\d+(?:\.\d+)?)\s*s', texto, re.I) or \
        re.search(r"try again in\s*(?:(\d+)m)?\s*(\d+(?:\.\d+)?)s", texto, re.I)
    if not m:
        return 30.0
    if m.re.pattern.startswith("try"):
        return float(m.group(1) or 0) * 60 + float(m.group(2))
    return float(m.group(1))


def _llamar(pid: str, p: dict[str, Any], modelo: str, sistema: str, usuario: str, formato_json: bool) -> tuple[str, dict[str, Any]]:
    headers = {"Content-Type": "application/json"}
    clave = _clave(p)
    if clave:
        headers["Authorization"] = f"Bearer {clave}"
    body: dict[str, Any] = {"model": modelo, "temperature": 0.2, "max_tokens": p["max_salida"],
                            "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}]}
    if formato_json:
        body["response_format"] = {"type": "json_object"}
    try:
        r = _post(p["url"], headers, body)
    except Exception as exc:  # noqa: BLE001 - sin internet, Ollama apagado, tiempo agotado…
        raise _Fallo("conexion", f"{p['nombre']}: sin conexión ({type(exc).__name__}).") from exc
    texto = r.text or ""
    bajo = texto.lower()
    if r.status_code in (401, 403):
        raise _Fallo("clave", f"{p['nombre']}: la clave no es válida o no tiene permiso (HTTP {r.status_code}).")
    if r.status_code == 404 or (r.status_code == 400 and re.search(r"model.*(not found|does not exist|invalid|not supported|deprecat)", bajo)):
        raise _Fallo("modelo", f"{p['nombre']}: el modelo {modelo} no está disponible para tu clave ({_detalle(texto)}).")
    if r.status_code == 429:
        # Un expediente más grande que el límite de tokens por minuto del plan gratuito nunca pasaría: hay que achicarlo.
        m = re.search(r"input_token[^\n]{0,200}?limit[\"':\s]*(\d{4,})", bajo)
        aprox = (len(sistema) + len(usuario)) / revision_ia.CHARS_POR_TOKEN
        if m and aprox > int(m.group(1)) * 0.9:
            raise _Fallo("grande", f"{p['nombre']}: el expediente supera el límite gratuito de {int(m.group(1)):,} tokens por minuto.",
                         limite=int(m.group(1)))
        diario = any(x in bajo for x in ("per day", "perday", "daily", "per month", "permonth", "tokens per month"))
        espera = _espera(texto, r.headers)
        if diario or espera > ESPERA_MAX:
            raise _Fallo("cuota", f"{p['nombre']} ({modelo}): se agotó la cuota gratuita por ahora.")
        raise _Fallo("limite", f"{p['nombre']} ({modelo}): límite de uso por minuto.", espera)
    if r.status_code == 413 or (r.status_code == 400 and re.search(r"context|too (long|large)|maximum.*tokens|token.*(limit|exceed)|reduce", bajo)):
        raise _Fallo("grande", f"{p['nombre']}: el expediente es demasiado grande para este modelo.")
    if r.status_code == 400 and "response_format" in bajo:
        raise _Fallo("formato", f"{p['nombre']}: no admite respuesta JSON forzada.")
    if r.status_code >= 500:
        raise _Fallo("servicio", f"{p['nombre']}: el servicio falló (HTTP {r.status_code}).", 10)
    if r.status_code != 200:
        raise _Fallo("otro", f"{p['nombre']}: respuesta inesperada (HTTP {r.status_code}): {texto[:200]}")
    try:
        j = r.json()
        eleccion = j["choices"][0]
        contenido = eleccion["message"].get("content")
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise _Fallo("otro", f"{p['nombre']}: respuesta sin contenido.") from exc
    if isinstance(contenido, list):  # algunos servicios devuelven partes
        contenido = "".join(x.get("text", "") for x in contenido if isinstance(x, dict))
    if not contenido:
        motivo = eleccion.get("finish_reason")
        raise _Fallo("filtro", f"{p['nombre']}: no devolvió análisis (motivo: {motivo or 'desconocido'}).")
    uso = j.get("usage") or {}
    return contenido, {"tokens_entrada": uso.get("prompt_tokens"), "tokens_salida": uso.get("completion_tokens"),
                       "finish_reason": eleccion.get("finish_reason")}


def revisar(contrato: dict[str, Any], docs: list[dict[str, Any]], pistas: list[dict[str, Any]],
            avisar: Callable[[str], None] | None = None, dormir: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Analiza el expediente con el primer servicio gratuito que responda. Devuelve el JSON normalizado + «_uso»."""
    if os.environ.get("VIGIA_IA_GRATIS") == "0":
        raise RevisionIAError("IA gratuita desactivada con VIGIA_IA_GRATIS=0.")
    activos = _activos()
    if not activos:
        raise RevisionIAError(estado()["motivo"])
    if not any(d.get("paginas") and not d.get("binario") for d in docs):
        raise RevisionIAError("Ningún documento tiene texto para analizar (si son escaneos, instala el lector OCR).")
    avisar = avisar or (lambda _m: None)
    errores: list[str] = []
    for pid, p in activos:
        saltar_servicio = False
        avisar(f"Buscando el mejor modelo disponible en {p['nombre']}…")
        for modelo, contexto in _modelos_para(pid, p):
            presupuesto = min(p["max_entrada"], int(contexto * 0.85)) if contexto else p["max_entrada"]
            formato_json, intentos = True, 0
            while intentos < 5:
                intentos += 1
                docs_r, nota = revision_ia.recortar(docs, presupuesto)
                usuario = revision_ia.paquete_manual(contrato, docs_r, pistas, para_api=True, nota_recorte=nota)
                avisar(f"Analizando con {p['nombre']} ({modelo})…")
                try:
                    texto, uso = _llamar(pid, p, modelo, revision_ia.SYSTEM, usuario, formato_json)
                except _Fallo as f:
                    log.info("IA gratis %s/%s: %s", pid, modelo, f.mensaje)
                    if f.tipo == "limite" and f.espera <= ESPERA_MAX and intentos < 4:
                        avisar(f"{p['nombre']} pidió esperar {int(f.espera) + 1} s (límite gratuito por minuto)…")
                        dormir(f.espera + 1)
                        continue
                    if f.tipo == "servicio" and intentos < 2:
                        dormir(f.espera)
                        continue
                    if f.tipo == "grande" and presupuesto > 8000:
                        presupuesto = max(8000, min(presupuesto // 2, int(f.limite * 0.8)) if f.limite else presupuesto // 2)
                        continue
                    if f.tipo == "modelo":
                        _NO_DISPONIBLES.add((pid, modelo))
                    if f.tipo == "formato" and formato_json:
                        formato_json = False
                        continue
                    errores.append(f.mensaje)
                    saltar_servicio = f.tipo in ("clave", "conexion")
                    break
                try:
                    data = revision_ia.leer_respuesta(texto)
                except RevisionIAError as exc:
                    errores.append(f"{p['nombre']} ({modelo}): {exc}")
                    if uso.get("finish_reason") == "length" and presupuesto > 8000:
                        presupuesto = max(8000, presupuesto // 2)  # respuesta cortada: menos entrada, más espacio
                        continue
                    if intentos < 2:
                        continue
                    break
                data["_uso"] = {"modelo": f"{p['nombre']} · {modelo} (gratis)", "costo_usd": 0.0, "proveedor": pid,
                                "tokens_entrada": uso.get("tokens_entrada"), "tokens_salida": uso.get("tokens_salida"),
                                "recorte": nota}
                return data
            if saltar_servicio:
                break
    detalle = "; ".join(dict.fromkeys(errores[-5:])) or "sin respuesta"
    raise RevisionIAError(f"No se pudo completar el análisis con IA gratuita ({detalle}). Intenta más tarde o conecta otro servicio.")

