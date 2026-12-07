"""
revision_ia.py — Análisis profundo de los documentos de un contrato con Claude.

Las verificaciones automáticas (revision.py) encuentran patrones conocidos; la
IA lee los documentos completos como lo haría un auditor: entiende estudios
previos, pliegos, informes técnicos y escaneos, contrasta lo que dicen entre sí
y devuelve hallazgos con citas textuales, página, norma y pregunta para la
entidad. También revisa las pistas automáticas y descarta los falsos positivos.

Configuración (variables de entorno):
    ANTHROPIC_API_KEY     Clave de la API de Claude (o inicia sesión con `ant auth login`).
    VIGIA_IA_MODELO       Modelo (por defecto claude-opus-5-5).
    VIGIA_IA_ESFUERZO     low | medium | high | xhigh | max (por defecto high).
    VIGIA_IA_MAX_TOKENS   Tope de tokens de entrada por revisión (por defecto 400000).
    VIGIA_IA=0            Desactiva la IA aunque haya clave.

Costo orientativo con claude-opus-5-5 (US$4 por millón de tokens de entrada y
US$20 por millón de salida): un expediente de ~150 páginas de texto son ~100 mil
tokens, del orden de US$0,40–0,90 por contrato. La interfaz muestra el costo
estimado antes de enviar y el costo real después.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

log = logging.getLogger("vigia.ia")

MODELO = os.environ.get("VIGIA_IA_MODELO", "claude-opus-5-5")
ESFUERZO = os.environ.get("VIGIA_IA_ESFUERZO", "high")
MAX_INPUT_TOKENS = int(os.environ.get("VIGIA_IA_MAX_TOKENS", "400000"))
# US$ por millón de tokens (entrada, salida)
PRECIOS = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-fable-5-2": (8.0, 40.0),
}
# Modelos que admiten el reintento automático en otro modelo si el primero declina
CON_FALLBACK = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1"}
TOKENS_POR_PAGINA_PDF = 2000
CHARS_POR_TOKEN = 3.2


class RevisionIAError(Exception):
    pass


SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "resumen": {"type": "string"},
        "nivel_preocupacion": {"type": "string", "enum": ["bajo", "medio", "alto", "critico"]},
        "hallazgos": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "titulo": {"type": "string"},
                    "severidad": {"type": "string", "enum": ["alta", "media", "baja"]},
                    "etapa": {"type": "string", "enum": ["planeacion", "seleccion", "contratacion", "ejecucion", "liquidacion", "documental"]},
                    "descripcion": {"type": "string"},
                    "evidencia": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "documento": {"type": "string"},
                                "pagina": {"type": "string"},
                                "cita": {"type": "string"},
                            },
                            "required": ["documento", "pagina", "cita"],
                            "additionalProperties": False,
                        },
                    },
                    "norma": {"type": "string"},
                    "pregunta": {"type": "string"},
                },
                "required": ["titulo", "severidad", "etapa", "descripcion", "evidencia", "norma", "pregunta"],
                "additionalProperties": False,
            },
        },
        "pistas_descartadas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"codigo": {"type": "string"}, "motivo": {"type": "string"}},
                "required": ["codigo", "motivo"],
                "additionalProperties": False,
            },
        },
        "documentos_faltantes": {"type": "array", "items": {"type": "string"}},
        "preguntas_peticion": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["resumen", "nivel_preocupacion", "hallazgos", "pistas_descartadas", "documentos_faltantes", "preguntas_peticion"],
    "additionalProperties": False,
}

SYSTEM = """Eres un analista experto en contratación estatal colombiana (Ley 80 de 1993, Ley 1150 de 2007, Ley 1474 de 2011, \
Decreto 1082 de 2015, Decreto 111 de 1996, Ley 1712 de 2014, Ley 2195 de 2022). Revisas el expediente de un contrato publicado \
en SECOP II para ayudar a un ciudadano que ejerce control social. No es abogado ni ingeniero: no puede leer cientos de páginas \
técnicas y necesita que tú lo hagas y le digas, con pruebas, qué está mal.

Lee todos los documentos y busca posibles irregularidades verificables en cualquier etapa, por ejemplo:
- Planeación: estudios previos genéricos o copiados, presupuesto sin soporte de mercado, necesidad mal justificada, \
documentos elaborados después de la firma, CDP insuficiente.
- Selección: requisitos habilitantes desproporcionados o hechos a la medida, marcas sin «o equivalente», plazos muy cortos, \
adendas que cambian las reglas al final, evaluación inconsistente, rechazo de ofertas por requisitos subsanables, oferente único.
- Precio: cantidades o precios unitarios que no cuadran, valores distintos entre documentos, ítems no previstos.
- Contratación y ejecución: fechas incoherentes, garantías insuficientes o tardías, anticipos de más del 50 %, adiciones de más \
del 50 %, prórrogas sucesivas, informes de supervisión genéricos o copiados, pagos o recibos «a satisfacción» sin evidencia de \
lo entregado, objeto ejecutado distinto del contratado.

Reglas:
- Cada hallazgo se apoya en citas textuales exactas copiadas del documento (máximo unas 300 letras por cita), con el nombre del \
documento y la página. En el texto, «[Página N]» marca el inicio de cada página; si no hay marca, usa "s/p".
- No inventes hechos ni cifras. Lo que no puedas comprobar con los documentos no es un hallazgo: inclúyelo en \
documentos_faltantes o en preguntas_peticion.
- Lenguaje prudente: «posible», «no se observa», «amerita verificación». No acuses a personas ni afirmes delitos.
- Explica cada hallazgo en 2 a 4 frases sencillas, para alguien sin formación jurídica ni técnica.
- Te entregamos pistas de un revisor automático. Confírmalas como hallazgo solo si los documentos las sostienen; si son \
falsos positivos, ponlas en pistas_descartadas con el motivo.
- Las preguntas deben poder hacerse en un derecho de petición: concretas, sobre documentos o datos.
- Si no encuentras irregularidades, dilo en el resumen y deja hallazgos vacío.
- Ordena los hallazgos de mayor a menor severidad. Responde en español."""


def _dir_config_anthropic() -> Path:
    """Carpeta donde «ant auth login» guarda la sesión (la misma que usa la librería anthropic)."""
    if os.environ.get("ANTHROPIC_CONFIG_DIR"):
        return Path(os.environ["ANTHROPIC_CONFIG_DIR"])
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        return (Path(appdata) if appdata else Path.home() / "AppData" / "Roaming") / "Anthropic"
    return Path.home() / ".config" / "anthropic"


def _sesion_ant() -> bool:
    d = _dir_config_anthropic()
    return any(d.glob("credentials/*.json")) or any(d.glob("configs/*.json"))


def estado() -> dict[str, Any]:
    """Si la IA está disponible y por qué no, para mostrarlo en la interfaz."""
    precio = PRECIOS.get(MODELO)
    base = {"modelo": MODELO, "esfuerzo": ESFUERZO, "precio_entrada_millon": precio[0] if precio else None,
            "precio_salida_millon": precio[1] if precio else None, "max_tokens_entrada": MAX_INPUT_TOKENS}
    if os.environ.get("VIGIA_IA") == "0":
        return {**base, "disponible": False, "motivo": "Desactivada con VIGIA_IA=0."}
    if importlib.util.find_spec("anthropic") is None:
        return {**base, "disponible": False, "motivo": "Falta instalar la librería: python -m pip install anthropic"}
    con_credencial = any(os.environ.get(k) for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE")) or \
        _sesion_ant()
    if not con_credencial:
        return {**base, "disponible": False,
                "motivo": "Falta la credencial de Claude: inicia sesión con «ant auth login» o define la variable ANTHROPIC_API_KEY y reinicia el servidor."}
    return {**base, "disponible": True, "motivo": None}


def _texto_documento(i: int, d: dict[str, Any]) -> str:
    paginas = d.get("paginas") or []
    if len(paginas) > 1:
        cuerpo = "\n".join(f"[Página {n}]\n{p.strip()}" for n, p in enumerate(paginas, 1))
    else:
        cuerpo = (paginas[0] if paginas else "").strip()
    return f'<documento indice="{i}" nombre="{d["nombre"]}" tipo="{d.get("tipo_nombre") or d.get("tipo")}">\n{cuerpo}\n</documento>'


def estimar(docs: list[dict[str, Any]]) -> dict[str, Any]:
    tokens = 3000
    for i, d in enumerate(docs, 1):
        if d.get("binario") and d.get("media_type") == "application/pdf":
            tokens += TOKENS_POR_PAGINA_PDF * max(1, len(d.get("paginas") or []))
        elif d.get("binario"):
            tokens += 1600
        else:
            tokens += int(len(_texto_documento(i, d)) / CHARS_POR_TOKEN)
    pin, pout = PRECIOS.get(MODELO, (4.0, 20.0))
    costo = tokens * pin / 1e6 + 12000 * pout / 1e6
    return {"tokens_aprox": tokens, "costo_aprox_usd": round(costo, 2), "excede_tope": tokens > MAX_INPUT_TOKENS}


def _contenido(contrato: dict[str, Any], docs: list[dict[str, Any]], pistas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ficha = {k: contrato.get(k) for k in (
        "id_contrato", "nombre_entidad", "proveedor_adjudicado", "documento_proveedor", "valor_del_contrato", "valor_pagado",
        "fecha_de_firma", "fecha_inicio", "fecha_fin", "modalidad_de_contratacion", "tipo_de_contrato", "objeto_del_contrato",
        "proceso_de_compra", "departamento", "municipio")}
    pistas_txt = [{"codigo": h["codigo"], "titulo": h["titulo"], "detalle": h["detalle"]} for h in pistas]
    bloques: list[dict[str, Any]] = [{
        "type": "text",
        "text": "Datos del contrato según SECOP II:\n" + json.dumps(ficha, ensure_ascii=False, indent=1)
                + "\n\nPistas del revisor automático (verifícalas):\n" + json.dumps(pistas_txt, ensure_ascii=False, indent=1)
                + f"\n\nSiguen {len(docs)} documento(s) del expediente.",
    }]
    for i, d in enumerate(docs, 1):
        if d.get("binario") and d.get("media_type") == "application/pdf":
            bloques.append({"type": "text", "text": f'<documento indice="{i}" nombre="{d["nombre"]}" tipo="{d.get("tipo_nombre")}"> (PDF escaneado, a continuación)'})
            bloques.append({"type": "document", "title": d["nombre"][:200],
                            "source": {"type": "base64", "media_type": "application/pdf", "data": base64.standard_b64encode(d["binario"]).decode()}})
        elif d.get("binario") and (d.get("media_type") or "").startswith("image/"):
            bloques.append({"type": "text", "text": f'<documento indice="{i}" nombre="{d["nombre"]}"> (imagen, a continuación)'})
            bloques.append({"type": "image", "source": {"type": "base64", "media_type": d["media_type"],
                                                         "data": base64.standard_b64encode(d["binario"]).decode()}})
        elif d.get("paginas"):
            bloques.append({"type": "text", "text": _texto_documento(i, d)})
    # Punto de caché tras los documentos: si se repite la revisión del mismo expediente, se cobra ~10 % de la entrada.
    bloques[-1]["cache_control"] = {"type": "ephemeral"}
    bloques.append({"type": "text", "text": "Revisa el expediente completo y entrega tu análisis."})
    return bloques


def _costo(usage: Any, modelo: str) -> float:
    pin, pout = PRECIOS.get(modelo, PRECIOS.get(MODELO, (4.0, 20.0)))
    entrada = (usage.input_tokens or 0) + 1.25 * (getattr(usage, "cache_creation_input_tokens", 0) or 0) \
        + 0.1 * (getattr(usage, "cache_read_input_tokens", 0) or 0)
    return round(entrada * pin / 1e6 + (usage.output_tokens or 0) * pout / 1e6, 4)


def _cliente():
    import anthropic
    return anthropic.Anthropic()


def revisar(contrato: dict[str, Any], docs: list[dict[str, Any]], pistas: list[dict[str, Any]]) -> dict[str, Any]:
    """Envía el expediente a Claude y devuelve el análisis estructurado + costo."""
    import anthropic

    est = estimar(docs)
    if est["excede_tope"]:
        raise RevisionIAError(
            f"El expediente es demasiado grande para una sola revisión (~{est['tokens_aprox']:,} tokens; tope "
            f"{MAX_INPUT_TOKENS:,}). Sube solo los documentos clave (estudios previos, pliego, evaluación, contrato, "
            "informes de supervisión) o sube el tope con VIGIA_IA_MAX_TOKENS.")
    if not any(d.get("paginas") or d.get("binario") for d in docs):
        raise RevisionIAError("No hay documentos con contenido para analizar.")

    kwargs: dict[str, Any] = {
        "model": MODELO,
        "max_tokens": 64000,
        "system": SYSTEM,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": ESFUERZO, "format": {"type": "json_schema", "schema": SCHEMA}},
        "messages": [{"role": "user", "content": _contenido(contrato, docs, pistas)}],
    }
    client = _cliente()
    try:
        if MODELO in CON_FALLBACK:
            # Si el modelo declina por un falso positivo de sus filtros, la API reintenta en el modelo recomendado.
            with client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs) as stream:
                msg = stream.get_final_message()
        else:
            with client.messages.stream(**kwargs) as stream:
                msg = stream.get_final_message()
    except anthropic.AuthenticationError as exc:
        raise RevisionIAError("La credencial de Claude no es válida. Revisa ANTHROPIC_API_KEY o vuelve a iniciar sesión.") from exc
    except anthropic.PermissionDeniedError as exc:
        raise RevisionIAError("La credencial no tiene permiso para usar este modelo.") from exc
    except anthropic.RateLimitError as exc:
        raise RevisionIAError("Límite de uso de la API alcanzado; intenta de nuevo en unos minutos.") from exc
    except anthropic.BadRequestError as exc:
        raise RevisionIAError(f"La API rechazó la solicitud: {exc.message}") from exc
    except anthropic.APIStatusError as exc:
        raise RevisionIAError(f"Error del servicio de IA ({exc.status_code}). Intenta más tarde.") from exc
    except anthropic.APIConnectionError as exc:
        raise RevisionIAError("No hay conexión con el servicio de IA. Revisa tu internet.") from exc

    modelo_usado = getattr(msg, "model", MODELO) or MODELO
    costo = _costo(msg.usage, modelo_usado)
    if msg.stop_reason == "refusal":
        raise RevisionIAError("El modelo no completó la revisión de este expediente (declinó la solicitud). "
                              "Usa los hallazgos automáticos o intenta con menos documentos.")
    if msg.stop_reason == "max_tokens":
        raise RevisionIAError("La respuesta quedó incompleta por su longitud. Intenta con menos documentos.")
    texto = next((b.text for b in msg.content if b.type == "text"), "")
    try:
        data = json.loads(texto)
    except json.JSONDecodeError as exc:
        raise RevisionIAError("La respuesta de la IA no tuvo el formato esperado.") from exc
    data["_uso"] = {"modelo": modelo_usado, "costo_usd": costo, "tokens_entrada": msg.usage.input_tokens,
                    "tokens_salida": msg.usage.output_tokens,
                    "tokens_cache": getattr(msg.usage, "cache_read_input_tokens", 0) or 0}
    return data
