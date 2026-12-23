"""
escalamiento.py — Qué hacer cuando pedir explicaciones no basta: documentos listos para firmar.

  * tutela               La entidad no respondió el derecho de petición (art. 86 C.P. y Decreto 2591 de 1991).
  * insistencia          La entidad negó documentos diciendo que son reservados (art. 26 de la Ley 1437 de 2011).
  * queja_no_respuesta   No contestar una petición es falta disciplinaria (art. 31 de la Ley 1437 de 2011).
  * reclamacion_previa   Paso obligatorio antes de una acción popular (art. 144 de la Ley 1437 de 2011).
  * accion_popular       Borrador de demanda para proteger la moralidad administrativa y el patrimonio público (Ley 472 de 1998).
  * solicitud_nulidad    Pedirle a la Procuraduría que demande la nulidad del contrato (art. 141 de la Ley 1437 de 2011).

Los campos que falten salen resaltados en amarillo. Son modelos orientativos: no reemplazan a un abogado.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from casos import sumar_dias_habiles
from docgen import Doc, _anexo, _firma, _hechos, _pet, fecha_larga, hallazgos_relevantes
from legal import es_territorial

DOCUMENTOS = {
    "tutela": "Tutela porque no respondieron",
    "insistencia": "Insistencia: dicen que es reservado",
    "queja_no_respuesta": "Queja disciplinaria por no responder",
    "reclamacion_previa": "Reclamación previa a la acción popular",
    "accion_popular": "Borrador de acción popular",
    "solicitud_nulidad": "Pedir a la Procuraduría que demande la nulidad",
}
_MUNICIPAL = ("MUNICIP", "ALCALD", "CONCEJO", "PERSONER")
_COMPETENCIA = {"R1_FRACCIONAMIENTO", "R15_BAJA_COMPETENCIA", "R17_REPRESENTANTE_COMPARTIDO", "R28_OFERENTE_UNICO_REITERADO",
                "R31_CAUSAL_NO_CORRESPONDE", "R32_COMPRA_PARTIDA"}


def _fecha(iso: str | None) -> str:
    try:
        return fecha_larga(date.fromisoformat((iso or "")[:10]))
    except ValueError:
        return "[FECHA DE RADICADO]"


def _municipal(entidad: str | None) -> bool:
    return any(k in (entidad or "").upper() for k in _MUNICIPAL)


def _encabezado(d: Doc, pet: dict[str, str], destinatario: str, lugar: str, asunto: str) -> None:
    d.p(f"{pet['ciudad']}, {fecha_larga()}", align="left", after=360)
    d.p("Señores", align="left", after=0)
    d.p(destinatario, bold=True, align="left", after=0)
    d.p(lugar or "E. S. D.", align="left", after=360)
    d.mixed([("Asunto: ", True), (asunto, False)], after=240)


def _peticion(case: dict[str, Any], seg: dict[str, Any] | None) -> dict[str, str]:
    """Datos del derecho de petición que ya se radicó ante la entidad."""
    s = seg if seg and seg.get("radicado_ante") in ("entidad", None, "") else None
    ids = ", ".join(c["id_contrato"] for c in case["contratos"][:5])
    return {"fecha": _fecha(s.get("fecha_radicado")) if s else "[FECHA DE RADICADO]",
            "numero": (s or {}).get("radicado_numero") or "[NÚMERO DE RADICADO]",
            "vencio": _fecha(s.get("fecha_vence")) if s and s.get("fecha_vence") else "[FECHA EN QUE VENCIÓ EL PLAZO]", "contratos": ids}


def _identidad(pet: dict[str, str]) -> str:
    return f"Yo, {pet['nombre']}, identificado(a) con cédula de ciudadanía No. {pet['cedula']}"


def _notificaciones(d: Doc, pet: dict[str, str]) -> None:
    d.p("NOTIFICACIONES", bold=True)
    d.p(f"Recibiré notificaciones en el correo {pet['correo']} o en la dirección {pet['direccion']}, {pet['ciudad']}. Teléfono: {pet['telefono']}.")


def tutela(case: dict[str, Any], seg: dict[str, Any] | None, pet: dict[str, str]) -> Doc:
    p, d = _peticion(case, seg), Doc()
    _encabezado(d, pet, "JUEZ (REPARTO)", pet["ciudad"], f"Acción de tutela contra {case['entidad']} por vulneración del derecho de petición.")
    d.p(f"{_identidad(pet)}, actuando en nombre propio, presento acción de tutela contra {case['entidad']}, con fundamento en el artículo 86 de la "
        "Constitución Política y el Decreto 2591 de 1991, para que se proteja mi derecho fundamental de petición (artículo 23 de la Constitución).")
    d.p("HECHOS", bold=True)
    d.items([
        f"El {p['fecha']} radiqué ante {case['entidad']} un derecho de petición con el radicado No. {p['numero']}, en el que pedí documentos e "
        f"información sobre el (los) contrato(s) {p['contratos']}.",
        "Por tratarse de documentos e información, la entidad debía responder dentro de los diez (10) días siguientes a la recepción (artículo 14, "
        f"numeral 1, de la Ley 1437 de 2011, sustituido por la Ley 1755 de 2015). Ese plazo venció el {p['vencio']}.",
        "A la fecha no he recibido una respuesta de fondo, y la entidad tampoco me informó un nuevo plazo antes del vencimiento.",
    ])
    d.p("FUNDAMENTOS", bold=True)
    d.p("El derecho de petición exige una respuesta oportuna, clara, completa y de fondo. Según el artículo 14 de la Ley 1437 de 2011, si no hay "
        "respuesta en el término, la solicitud de documentos se entiende aceptada, la autoridad ya no puede negar su entrega y las copias deben "
        "entregarse dentro de los tres (3) días siguientes. No existe otro medio judicial igual de eficaz para proteger este derecho.")
    d.p("PRETENSIONES", bold=True)
    d.items(["Que se tutele mi derecho fundamental de petición.",
             f"Que se ordene a {case['entidad']} responder de fondo la petición y entregar los documentos solicitados dentro de las cuarenta y ocho (48) "
             "horas siguientes a la notificación del fallo."])
    d.p("PRUEBAS", bold=True)
    d.items(["Copia del derecho de petición. [ADJUNTAR]", "Constancia de radicación o correo de envío. [ADJUNTAR]"])
    d.p("JURAMENTO", bold=True)
    d.p("Manifiesto bajo la gravedad del juramento que no he presentado otra acción de tutela por los mismos hechos y derechos (artículo 37 del "
        "Decreto 2591 de 1991).")
    return d


def insistencia(case: dict[str, Any], seg: dict[str, Any] | None, pet: dict[str, str]) -> Doc:
    p, d = _peticion(case, seg), Doc()
    juez = "juez administrativo" if _municipal(case["entidad"]) and "BOGOT" not in (case["entidad"] or "").upper() else "Tribunal Administrativo"
    _encabezado(d, pet, case["entidad"] or "[ENTIDAD]", ", ".join(x for x in (case.get("municipio"), case.get("departamento")) if x),
                f"Insistencia por negativa de documentos con el argumento de reserva. Radicado No. {p['numero']}.")
    d.p(f"{_identidad(pet)}, con fundamento en el artículo 26 de la Ley 1437 de 2011 (sustituido por la Ley 1755 de 2015), insisto en la petición que "
        f"radiqué el {p['fecha']} sobre el (los) contrato(s) {p['contratos']}, porque la entidad negó documentos alegando que son reservados.")
    d.items([
        "El [FECHA DE LA NEGATIVA] me notificaron la negativa. Presento este escrito dentro de los diez (10) días siguientes.",
        "Los documentos negados son: [DOCUMENTOS NEGADOS].",
        "La información sobre contratación con recursos públicos es pública por regla general (Ley 1712 de 2014). La reserva solo puede fundarse en una "
        "norma de la Constitución o la ley, y la decisión que niega el acceso debe indicar cuál es y estar motivada (artículo 25 de la Ley 1437 de 2011).",
        "La reserva no se extiende a las demás piezas del expediente que no estén cubiertas por ella (artículo 25 de la Ley 1437 de 2011): esas deben "
        "entregarse.",
    ])
    d.p("SOLICITUD", bold=True)
    d.p(f"Que se entreguen los documentos o, si la entidad mantiene la negativa, que envíe de inmediato la documentación al {juez} para que decida en "
        "única instancia, como lo ordena el artículo 26 citado.")
    return d


def queja_no_respuesta(case: dict[str, Any], seg: dict[str, Any] | None, pet: dict[str, str]) -> Doc:
    p, d = _peticion(case, seg), Doc()
    destino = (f"PERSONERÍA MUNICIPAL DE {(case.get('municipio') or '[MUNICIPIO]').upper()}" if _municipal(case["entidad"]) else "PROCURADURÍA GENERAL DE LA NACIÓN")
    _encabezado(d, pet, destino, "", f"Queja disciplinaria por falta de respuesta a un derecho de petición. Entidad: {case['entidad']}.")
    d.p(f"{_identidad(pet)}, pongo en su conocimiento los siguientes hechos:")
    d.items([
        f"El {p['fecha']} radiqué ante {case['entidad']} un derecho de petición de documentos e información (radicado No. {p['numero']}) sobre el (los) "
        f"contrato(s) {p['contratos']}.",
        f"El plazo legal de diez (10) días venció el {p['vencio']} y no he recibido una respuesta de fondo.",
    ])
    d.p("La falta de atención a las peticiones y a los términos para resolver constituye falta para el servidor público (artículo 31 de la Ley 1437 de "
        "2011, sustituido por el artículo 1 de la Ley 1755 de 2015).")
    d.p("SOLICITUD", bold=True)
    d.items(["Que se verifique quién era el responsable de responder y, si hay mérito, se adelante la actuación disciplinaria que corresponda.",
             "Que se requiera a la entidad para que responda de fondo y entregue los documentos.",
             "Que se me informe el número de radicado y el trámite de esta queja."])
    d.p("Adjunto copia de la petición y de la constancia de radicación. [ADJUNTAR]")
    return d


def _derechos(case: dict[str, Any]) -> list[str]:
    out = ["La moralidad administrativa (artículo 4, literal b, de la Ley 472 de 1998).",
           "La defensa del patrimonio público (artículo 4, literal e, de la Ley 472 de 1998)."]
    if _COMPETENCIA & set(case.get("reglas") or []):
        out.append("La libre competencia económica (artículo 4, literal i, de la Ley 472 de 1998).")
    return out


_MEDIDAS = [
    "Revisar el contrato y sus soportes, y publicar en SECOP II los documentos que falten.",
    "Abstenerse de hacer pagos, adiciones o prórrogas que no tengan soporte técnico y presupuestal verificable.",
    "Si se comprueba un pago no debido, adelantar lo necesario para recuperar los recursos.",
]


def reclamacion_previa(case: dict[str, Any], seg: dict[str, Any] | None, pet: dict[str, str]) -> Doc:
    d = Doc()
    _encabezado(d, pet, case["entidad"] or "[ENTIDAD]", ", ".join(x for x in (case.get("municipio"), case.get("departamento")) if x),
                "Solicitud de medidas para proteger derechos e intereses colectivos (artículo 144 de la Ley 1437 de 2011).")
    d.p(f"{_identidad(pet)}, solicito que la entidad adopte las medidas necesarias para proteger los siguientes derechos e intereses colectivos:")
    d.items(_derechos(case), numbered=False)
    d.p("HECHOS", bold=True)
    d.items(_hechos(case))
    d.p("MEDIDAS QUE SOLICITO", bold=True)
    d.items(_MEDIDAS)
    d.p("Esta solicitud es el requisito previo del artículo 144 de la Ley 1437 de 2011. Si no se atiende dentro de los quince (15) días siguientes a su "
        "presentación, o si la entidad se niega, podré acudir ante el juez mediante el medio de control de protección de derechos e intereses colectivos "
        "(acción popular).")
    return d


def accion_popular(case: dict[str, Any], seg: dict[str, Any] | None, pet: dict[str, str]) -> Doc:
    d = Doc()
    territorial = es_territorial(case["entidad"])
    d.p("BORRADOR. Antes de presentarlo pide que lo revise la Defensoría del Pueblo, la personería o el consultorio jurídico gratuito de una universidad, "
        "y borra este párrafo.", size=18, align="left", after=240)
    _encabezado(d, pet, "JUEZ ADMINISTRATIVO (REPARTO)" if territorial else "TRIBUNAL ADMINISTRATIVO (REPARTO)", "E. S. D.",
                f"Demanda de protección de derechos e intereses colectivos (acción popular) contra {case['entidad']}.")
    d.p(f"{_identidad(pet)}, en nombre propio y con fundamento en el artículo 88 de la Constitución Política, la Ley 472 de 1998 y el artículo 144 de la "
        f"Ley 1437 de 2011, presento demanda contra {case['entidad']}.")
    d.p("I. DERECHOS E INTERESES COLECTIVOS VULNERADOS O AMENAZADOS", bold=True)
    d.items(_derechos(case), numbered=False)
    d.p("II. HECHOS", bold=True)
    hechos = _hechos(case)
    hechos.append("El [FECHA DE LA RECLAMACIÓN] solicité a la entidad que adoptara medidas para proteger estos derechos (artículo 144 de la Ley 1437 de "
                  "2011). Pasados quince (15) días, la entidad [NO RESPONDIÓ O SE NEGÓ].")
    d.items(hechos)
    d.p("III. PRETENSIONES", bold=True)
    d.items(["Que se declare que la entidad demandada vulneró o amenaza los derechos e intereses colectivos indicados.",
             "Que se ordenen las medidas necesarias para hacer cesar la vulneración y, en particular: " +
             " ".join(f"({chr(96 + i)}) {m[0].lower() + m[1:]}" for i, m in enumerate(_MEDIDAS, 1)),
             "Que, de comprobarse un daño al patrimonio público, se condene al pago de los perjuicios a favor de la entidad pública no culpable que "
             "lo tenga a su cargo (artículo 34 de la Ley 472 de 1998)."])
    d.p("Entiendo que en este trámite el juez no puede anular el contrato, pero sí adoptar las medidas necesarias para hacer cesar la amenaza o la "
        "vulneración (artículo 144 de la Ley 1437 de 2011).")
    d.p("IV. MEDIDAS CAUTELARES", bold=True)
    d.p("Solicito que se evalúe ordenar la suspensión de pagos, adiciones o prórrogas sin soporte mientras se decide el proceso (artículo 25 de la Ley "
        "472 de 1998). [CONSERVA ESTE PUNTO SOLO SI EL CONTRATO SIGUE EN EJECUCIÓN]")
    d.p("V. PRUEBAS", bold=True)
    d.items(["Relación de contratos y enlaces públicos de SECOP II (Anexo 1).",
             "Copia de la reclamación previa con su constancia de radicación. [ADJUNTAR]",
             "Copia de los derechos de petición y de sus respuestas. [ADJUNTAR SI EXISTEN]",
             "Que se ordene a la entidad aportar el expediente contractual completo, incluidos estudios previos, informes de supervisión y soportes de pago."])
    d.p("VI. COMPETENCIA", bold=True)
    d.p(("Los juzgados administrativos conocen en primera instancia de estas demandas contra autoridades departamentales, distritales y municipales "
         "(artículo 155, numeral 10, de la Ley 1437 de 2011).") if territorial else
        ("Los tribunales administrativos conocen en primera instancia de estas demandas contra autoridades del orden nacional (artículo 152, numeral 14, "
         "de la Ley 1437 de 2011)."))
    return d


def solicitud_nulidad(case: dict[str, Any], seg: dict[str, Any] | None, pet: dict[str, str]) -> Doc:
    d = Doc()
    _encabezado(d, pet, "PROCURADURÍA GENERAL DE LA NACIÓN", "Delegada para la conciliación y el Ministerio Público ante la jurisdicción contencioso administrativa",
                f"Solicitud para que se evalúe demandar la nulidad absoluta de contrato(s) de {case['entidad']}.")
    d.p(f"{_identidad(pet)}, solicito que el Ministerio Público evalúe si hay lugar a demandar la nulidad absoluta del (los) contrato(s) relacionados. El "
        "artículo 141 de la Ley 1437 de 2011 permite pedirla al Ministerio Público o a un tercero que acredite un interés directo.")
    d.p("HECHOS", bold=True)
    d.items(_hechos(case))
    normas = list(dict.fromkeys(n for h in hallazgos_relevantes(case) for n in h["normas"]))
    if normas:
        d.p("NORMAS QUE PODRÍAN ESTAR COMPROMETIDAS", bold=True)
        d.items(normas, numbered=False)
    d.p("SOLICITUD", bold=True)
    d.items(["Que se revise el expediente contractual y se determine si existe una causal de nulidad absoluta (artículo 44 de la Ley 80 de 1993).",
             "Que, si hay mérito, se presente la demanda o se adopten las medidas de intervención que correspondan.",
             "Que, si se trata de los casos de los numerales 1, 2 o 4 del artículo 44, se requiera a la entidad para que dé por terminado el contrato y "
             "ordene su liquidación, como lo manda el artículo 45 de la misma ley.",
             "Que se me informe el número de radicado y la decisión."])
    return d


_CON_ANEXO = {"reclamacion_previa", "accion_popular", "solicitud_nulidad"}


def documento(tipo: str, case: dict[str, Any], seg: dict[str, Any] | None, peticionario: dict[str, Any] | None = None) -> bytes:
    if tipo not in DOCUMENTOS:
        raise ValueError(f"Tipo no válido. Opciones: {', '.join(DOCUMENTOS)}")
    pet = _pet(peticionario)
    d: Doc = globals()[tipo](case, seg, pet)
    _notificaciones(d, pet)
    _firma(d, pet)
    if tipo in _CON_ANEXO:
        d.page_break()
        _anexo(d, case)
    return d.to_bytes()


# ---------------------------------------------------------------------------
# Calendario (.ics) con los vencimientos
# ---------------------------------------------------------------------------

def _ics(texto: str) -> str:
    return texto.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def _doblar(linea: str) -> str:
    """El formato iCalendar no admite líneas de más de 75 bytes: se parten con un salto y un espacio."""
    partes, actual = [], ""
    for ch in linea:
        if len((actual + ch).encode()) > (73 if partes else 75):
            partes.append(actual)
            actual = ""
        actual += ch
    return "\r\n ".join([*partes, actual])


def calendario(seguimientos: list[dict[str, Any]]) -> str:
    """Un evento por cada respuesta que se espera, con aviso el día anterior."""
    sello = date.today().strftime("%Y%m%dT000000Z")
    lineas = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Vigia//Control ciudadano//ES", "CALSCALE:GREGORIAN", "X-WR-CALNAME:Vigía: plazos"]
    for s in seguimientos:
        if s["dias_para_vencer"] is None:
            continue
        vence = date.fromisoformat(s["fecha_vence"][:10])
        siguiente = sumar_dias_habiles(vence, 1)
        ante = "la entidad" if s.get("radicado_ante") in (None, "", "entidad") else s["radicado_ante"]
        detalle = (f"Radicado {s.get('radicado_numero') or 's/n'} del {s.get('fecha_radicado') or '—'} ante {ante}. Contratista: {s.get('proveedor') or '—'}. "
                   f"Si no han respondido, desde el {siguiente.isoformat()} puedes descargar la tutela o la queja en Vigía.")
        lineas += ["BEGIN:VEVENT", f"UID:vigia-{s['case_id']}-{vence:%Y%m%d}@vigia.local", f"DTSTAMP:{sello}", f"DTSTART;VALUE=DATE:{vence:%Y%m%d}",
                   f"SUMMARY:{_ics('Vence respuesta: ' + (s.get('entidad') or 'entidad'))}", f"DESCRIPTION:{_ics(detalle)}",
                   "BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-P1D", "DESCRIPTION:Mañana vence la respuesta", "END:VALARM", "END:VEVENT"]
    lineas.append("END:VCALENDAR")
    return "\r\n".join(_doblar(x) for x in lineas) + "\r\n"
