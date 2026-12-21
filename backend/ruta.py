"""
ruta.py — La ruta para actuar sobre un contrato, paso a paso y en lenguaje sencillo.

Responde tres preguntas de cualquier persona: ¿a quién le pido explicaciones?, ¿a quién denuncio? y ¿se puede demandar?
Los pasos cambian según el seguimiento: qué ya se hizo, qué toca ahora y qué queda para después.

Base legal (verificada en el texto oficial): arts. 14, 26, 31, 141, 144, 152 y 155 de la Ley 1437 de 2011; arts. 4, 12, 13, 18 y 34
de la Ley 472 de 1998; arts. 10, 14, 29 y 37 del Decreto 2591 de 1991; art. 178 de la Ley 136 de 1994; arts. 69 y 70 de la Ley 1757
de 2015; arts. 1, 3 y 17 de la Ley 850 de 2003.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any
from urllib.parse import quote_plus

import casos
import escalamiento
import seguimiento
from docgen import fecha_larga
from irregularity_engine import R_VALOR_DUDOSO
from legal import AUTORIDADES, contraloria_sugerida, es_territorial

# Lo que se puede pedir de cualquier contrato. Denunciar o demandar exige que haya al menos un hallazgo.
SIN_HALLAZGOS = {"peticion_entidad", "tutela", "insistencia", "queja_no_respuesta"}

QUE_HACE = {
    "contraloria": ("Cuida la plata pública.", "Puede investigar si se perdió dinero y ordenar que lo devuelvan."),
    "procuraduria": ("Vigila a los funcionarios.", "Puede investigar y sancionar a los servidores públicos que contrataron o supervisaron mal."),
    "fiscalia": ("Investiga delitos.", "Es para hechos graves con pruebas: por ejemplo, contratos sin requisitos legales o plata desviada."),
    "sic": ("Protege la competencia.", "Investiga cuando varias empresas se ponen de acuerdo para ganar contratos."),
}


def hay_hechos(case: dict[str, Any]) -> bool:
    """Un valor que parece mal escrito se pide corregir; por sí solo no es un hecho para denunciar o demandar."""
    return any(h["regla"] != R_VALOR_DUDOSO for h in case.get("hallazgos") or [])


def _f(iso: str | None) -> str:
    try:
        return fecha_larga(date.fromisoformat((iso or "")[:10]))
    except ValueError:
        return "—"


def _doc(tipo: str, texto: str, principal: bool = False) -> dict[str, Any]:
    return {"documento": tipo, "texto": texto, "principal": principal}


def _buscar_canal(entidad: str) -> str:
    return "https://www.google.com/search?q=" + quote_plus(f"{entidad} PQRSD radicar petición correo notificaciones judiciales sitio oficial gov.co")


def responsables(c: dict[str, Any]) -> list[dict[str, Any]]:
    """Quiénes responden por el contrato, según SECOP II."""
    out = [{"rol": "Entidad que contrató", "nombre": c["nombre_entidad"], "explica": "Es a quien le diriges la petición. Está obligada a responderte."}]
    if c.get("ordenador_nombre"):
        out.append({"rol": "Quien autorizó el gasto", "nombre": c["ordenador_nombre"], "explica": "Ordenador del gasto: firma y compromete el dinero."})
    if c.get("supervisor_nombre"):
        out.append({"rol": "Quien lo supervisa", "nombre": c["supervisor_nombre"], "explica": "Debe verificar que se cumpla antes de autorizar cada pago."})
    else:
        out.append({"rol": "Quien lo supervisa", "nombre": None, "explica": "SECOP II no muestra el nombre del supervisor. Pregúntalo en tu petición."})
    out.append({"rol": "Quien lo ejecuta", "nombre": c["proveedor_adjudicado"], "explica": "Contratista que recibe el pago."})
    return out


def _paso_actual(seg: dict[str, Any] | None) -> int:
    estado = (seg or {}).get("estado") or "nuevo"
    return {"nuevo": 1, "en_revision": 1, "descartado": 0, "peticion_radicada": 2, "respuesta_recibida": 3, "escalado": 4, "cerrado": 5}[estado]


def construir(conn: sqlite3.Connection, id_contrato: str, hoy: date | None = None) -> dict[str, Any] | None:
    hoy = hoy or date.today()
    fila = conn.execute("SELECT * FROM contratos WHERE id_contrato = ?", (id_contrato,)).fetchone()
    if not fila:
        return None
    c = dict(fila)
    case = casos.caso_de_contrato(conn, id_contrato) or {}
    seg = seguimiento.obtener(conn, case["id"], historial=False)
    entidad = c["nombre_entidad"] or "la entidad"
    territorial = es_territorial(entidad)
    ahora = _paso_actual(seg)
    vence = (seg or {}).get("fecha_vence")
    esperando = ahora == 2
    vencido = bool(esperando and seg.get("vencido"))
    si_hoy = casos.sumar_dias_habiles(hoy, 10)
    autoridades = [a for a in case["autoridades"] if a != "entidad"] or ["contraloria", "procuraduria"]

    if vencido:
        espera = f"El plazo venció el {_f(vence)} y no han respondido. Ya puedes presentar una tutela: es gratis y no necesitas abogado."
    elif esperando:
        espera = f"Radicaste el {_f(seg.get('fecha_radicado'))}. Deben responderte a más tardar el {_f(vence)}."
    else:
        espera = f"Tienen 10 días hábiles para entregarte los documentos. Si radicas hoy, el plazo vence el {_f(si_hoy.isoformat())}."
    pasos = [
        {
            "n": 1, "titulo": "Pide explicaciones a la entidad", "quien": entidad,
            "texto": "Un derecho de petición es una carta que la entidad está obligada a responder. Vigía ya la escribió con las preguntas de este contrato.",
            "como": ["Descarga la carta, completa tus datos y fírmala.",
                     "Envíala al correo o a la ventanilla de peticiones (PQRSD) de la entidad.",
                     "Guarda el número de radicado y anótalo aquí: Vigía te avisa cuando se venza el plazo."],
            "acciones": [_doc("peticion_entidad", "Descargar la carta (Word)", True)],
            "enlaces": [{"texto": "Buscar el canal oficial de la entidad", "url": _buscar_canal(entidad)}],
        },
        {
            "n": 2, "titulo": "Espera la respuesta", "quien": entidad, "texto": espera,
            "como": ["Si responden, compara lo que dicen con el contrato y sus documentos.",
                     "Si no responden, presenta la tutela en cualquier juzgado o en el portal de tutelas en línea de la Rama Judicial. El juez decide en 10 días.",
                     "Si te niegan documentos diciendo que son reservados, tienes 10 días para insistir."],
            "acciones": [_doc("tutela", "No respondieron: descargar tutela", vencido),
                         _doc("queja_no_respuesta", "Queja contra quien no respondió"),
                         _doc("insistencia", "Dicen que es reservado: insistir")],
            "enlaces": [],
        },
        {
            "n": 3, "titulo": "Denuncia ante quien vigila", "quien": ", ".join(AUTORIDADES[a]["nombre"].split(" (")[0] for a in autoridades),
            "texto": "Si la respuesta no te convence, o si prefieres no dar tu nombre, denuncia. Puedes hacerlo de forma anónima y sin haber pasado por los pasos 1 y 2.",
            "como": [], "autoridades": [
                {"clave": a, "nombre": (contraloria_sugerida(entidad, c.get("departamento")).split(". Si")[0].rstrip(".") if a == "contraloria"
                                        else AUTORIDADES[a]["nombre"].split(" (")[0]),
                 "que_hace": QUE_HACE[a][0], "para_que": QUE_HACE[a][1], "documento": f"solicitud_{a}"} for a in autoridades if a in QUE_HACE],
            "acciones": [], "enlaces": [], "anonima": True,
        },
        {
            "n": 4, "titulo": "Demanda, si lo anterior no funciona", "quien": "Un juez",
            "texto": "Hay tres caminos según lo que busques. Antes de demandar pide asesoría gratuita en la personería, la Defensoría del Pueblo o el consultorio "
                     "jurídico de una universidad.",
            "como": [], "acciones": [], "enlaces": [], "demandas": [
                {"si": "No te respondieron la petición", "accion": "Tutela", "quien_puede": "Tú, sin abogado y gratis.",
                 "donde": "Cualquier juez del lugar.", "tiempo": "El juez decide en 10 días.", "ojo": "Sirve para que te respondan, no para anular el contrato.",
                 "acciones": [_doc("tutela", "Descargar tutela")], "norma": "Art. 86 de la Constitución y arts. 10, 29 y 37 del Decreto 2591 de 1991."},
                {"si": "Se está perdiendo plata pública o el contrato es contrario a la moralidad administrativa", "accion": "Acción popular",
                 "quien_puede": "Cualquier persona, sin abogado. La Defensoría del Pueblo puede acompañarte.",
                 "donde": f"{'Juez administrativo' if territorial else 'Tribunal administrativo'} (esta entidad es {'territorial' if territorial else 'del orden nacional o autónoma'}).",
                 "tiempo": "Primero pídele a la entidad que corrija y espera 15 días. Si no lo hace, demanda.",
                 "ojo": "El juez puede ordenar medidas y que se repare el daño, pero no puede anular el contrato. Una demanda sin pruebas puede traer costos.",
                 "acciones": [_doc("reclamacion_previa", "1. Reclamo previo a la entidad"), _doc("accion_popular", "2. Borrador de la demanda")],
                 "norma": "Arts. 4, 12, 13 y 18 de la Ley 472 de 1998 y art. 144 de la Ley 1437 de 2011."},
                {"si": "Quieres que anulen el contrato", "accion": "Nulidad del contrato",
                 "quien_puede": "Solo las partes, la Procuraduría o alguien con un interés directo (por ejemplo, quien perdió la licitación).",
                 "donde": "Pídele a la Procuraduría que la demande.", "tiempo": "La Procuraduría decide si demanda.",
                 "ojo": "Si perdiste la licitación, busca un abogado pronto: hay plazos cortos.",
                 "acciones": [_doc("solicitud_nulidad", "Pedírselo a la Procuraduría")], "norma": "Art. 141 de la Ley 1437 de 2011 y arts. 44 y 45 de la Ley 80 de 1993."},
            ],
        },
    ]
    if not hay_hechos(case):
        # Sin hallazgos no hay denuncia que escribir: primero se piden los documentos.
        por_valor = bool(case["hallazgos"])
        pasos[0]["texto"] = ("Un derecho de petición es una carta que la entidad está obligada a responder. Vigía ya la escribió: "
                             + ("pregunta cuál es el valor real y pide que corrijan SECOP II." if por_valor
                                else "pide el contrato, los pagos y los informes de supervisión."))
        pasos[2].update(titulo="Denuncia, si encuentras algo", anonima=False,
                        texto=("El valor parece un error al escribirlo en SECOP II: eso se pide corregir, no se denuncia. "
                               if por_valor else "Vigía no encontró señales de alerta en este contrato. ") +
                              "Si al leer la respuesta o los documentos encuentras algo, "
                              "cuéntaselo con tus palabras a estas autoridades. También puedes pedir que no revelen tu nombre.")
        for a in pasos[2]["autoridades"]:
            a["documento"] = None
        for d in pasos[3]["demandas"]:
            d["acciones"] = [x for x in d["acciones"] if x["documento"] in SIN_HALLAZGOS]
    for p in pasos:
        p["estado"] = "hecho" if p["n"] < ahora else "ahora" if p["n"] == ahora else "despues"
    municipio = c.get("municipio") or "tu municipio"
    return {
        "id_contrato": id_contrato, "case_id": case["id"], "entidad": entidad, "proveedor": c["proveedor_adjudicado"],
        "hallazgos": len(case["hallazgos"]), "solidez": case["solidez"] if case["hallazgos"] else None,
        "preguntas": case["preguntas"][:8], "documentos": case["documentos_a_pedir"][:10],
        "responsables": responsables(c), "pasos": pasos, "seguimiento": seg, "vencido": vencido,
        "ayuda": [
            {"nombre": f"Personería de {municipio}", "texto": "Te ayuda gratis a redactar y radicar, y vigila a los funcionarios del municipio."},
            {"nombre": "Defensoría del Pueblo", "texto": "Orienta y puede acompañar tutelas y acciones populares. Es gratis."},
            {"nombre": "Una veeduría ciudadana", "texto": "Si se unen varios vecinos y se inscriben en la personería o en la Cámara de Comercio, "
                                                         "supervisores, contratistas y entidades están obligados a darles información."},
        ],
        "aviso": "Es una guía general, no asesoría legal. Los hallazgos son indicios: pide que los verifiquen y no acuses a nadie por su nombre.",
    }


def tipos_documento() -> set[str]:
    return set(escalamiento.DOCUMENTOS)
