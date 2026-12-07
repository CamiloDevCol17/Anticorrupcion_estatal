"""
legal.py — Base de conocimiento jurídico para convertir alertas en acciones.

Para cada regla del motor define:
  * solidez:      qué tan concluyente es la evidencia por sí sola
                  ("fuerte" = hecho verificable en el dato; "media" = estadística;
                   "debil" = indicio que solo suma contexto)
  * explicacion:  el hallazgo en lenguaje ciudadano
  * normas:       normas que podrían estar comprometidas (para que la autoridad valore)
  * documentos:   qué pedirle a la entidad para verificar
  * preguntas:    preguntas concretas para la entidad
  * autoridades:  a quién acudir si la entidad no aclara (claves de AUTORIDADES)

IMPORTANTE: los textos están redactados como solicitud de verificación, no como
acusación. Las alertas son patrones en datos públicos y pueden deberse a errores
de registro en SECOP II. Afirmar un delito sin pruebas puede configurar injuria
o calumnia (arts. 220 y 221 del Código Penal); por eso los documentos piden
información y verificación, sin imputar conductas a personas.

Esta información es orientativa y no reemplaza la asesoría de un abogado.
"""

from __future__ import annotations

from typing import Any

AUTORIDADES: dict[str, dict[str, Any]] = {
    "entidad": {
        "nombre": "La propia entidad contratante",
        "para_que": "Pedir los documentos del contrato y explicaciones (derecho de petición). Es el primer paso: "
                    "aclara si se trata de un error de registro y deja prueba escrita para las autoridades.",
        "canal": "Ventanilla de PQRSD o correo de notificaciones publicado en el sitio web oficial de la entidad "
                 "(sección «Transparencia y acceso a la información pública» o «Atención al ciudadano»).",
        "plazo": "10 días hábiles para entregar documentos e información (art. 14 Ley 1437 de 2011, sustituido por la Ley 1755 de 2015).",
    },
    "contraloria": {
        "nombre": "Contraloría (control fiscal)",
        "para_que": "Posible pérdida o mal uso de recursos públicos: sobrecostos, pagos sin soporte, pagos por encima "
                    "del valor del contrato, obras o bienes no recibidos.",
        "canal": "Contraloría General de la República: https://www.contraloria.gov.co (sección de denuncias / "
                 "participación ciudadana). Para alcaldías, gobernaciones y sus entidades: la contraloría territorial "
                 "(departamental, o la distrital/municipal si el municipio tiene una propia).",
        "plazo": "La contraloría debe dar trámite y responder la denuncia; puedes pedir el número de radicado para hacer seguimiento.",
    },
    "procuraduria": {
        "nombre": "Procuraduría General de la Nación (control disciplinario)",
        "para_que": "Posibles faltas de los servidores públicos al contratar: fraccionar contratos, saltarse la "
                    "modalidad de selección, contratar en Ley de Garantías, iniciar ejecución sin contrato.",
        "canal": "https://www.procuraduria.gov.co (quejas y denuncias) o la Procuraduría Regional/Provincial de tu "
                 "departamento. La personería municipal también recibe quejas y puede acompañarte.",
        "plazo": "Puedes pedir el número de radicado para seguimiento.",
    },
    "fiscalia": {
        "nombre": "Fiscalía General de la Nación (penal)",
        "para_que": "Solo cuando hay indicios serios y concurrentes de un posible delito contra la administración "
                    "pública (p. ej. contratos sin requisitos legales, interés indebido, peculado). Recomendable "
                    "después de tener la respuesta de la entidad o con apoyo de un abogado o veeduría.",
        "canal": "https://www.fiscalia.gov.co (denuncia en línea) o cualquier sede de la Fiscalía / URI.",
        "plazo": "La denuncia se presenta bajo juramento: describe solo hechos que consten en documentos públicos.",
    },
    "transparencia": {
        "nombre": "Secretaría de Transparencia de la Presidencia",
        "para_que": "Reportar posibles actos de corrupción y pedir acompañamiento; coordina con los órganos de control.",
        "canal": "https://www.secretariatransparencia.gov.co",
        "plazo": "—",
    },
}

LEGAL: dict[str, dict[str, Any]] = {
    "R1_FRACCIONAMIENTO": {
        "solidez": "fuerte",
        "explicacion": "La entidad firmó varios contratos pequeños con el mismo proveedor en pocos días. Sumados, "
                       "podrían haber exigido un proceso de selección más exigente y competitivo.",
        "normas": [
            "Principio de transparencia y deber de selección objetiva (art. 24 de la Ley 80 de 1993 y art. 5 de la Ley 1150 de 2007).",
            "Reglas de las modalidades de selección (art. 2 de la Ley 1150 de 2007 y Decreto 1082 de 2015).",
        ],
        "documentos": [
            "Estudios previos y análisis del sector de cada contrato.",
            "Plan Anual de Adquisiciones vigente, en la línea que corresponda a estas compras.",
            "Certificados de disponibilidad presupuestal (CDP) de cada contrato.",
        ],
        "preguntas": [
            "¿Por qué las necesidades de estos contratos no se agruparon en un solo proceso de selección?",
            "¿Qué modalidad de selección habría correspondido si se hubiera contratado el valor total en un solo proceso?",
        ],
        "autoridades": ["entidad", "procuraduria", "contraloria"],
    },
    "R2_VALOR_ATIPICO_DIRECTA": {
        "solidez": "media",
        "explicacion": "Se contrató de forma directa (sin competencia) por un valor muy alto comparado con los demás "
                       "contratos directos.",
        "normas": ["Causales taxativas de contratación directa (art. 2 numeral 4 de la Ley 1150 de 2007)."],
        "documentos": [
            "Acto administrativo de justificación de la contratación directa.",
            "Estudios previos, análisis del sector y estudio de mercado que sustentan el valor.",
        ],
        "preguntas": [
            "¿Qué causal legal de contratación directa se invocó y cómo se acreditó?",
            "¿Cómo se determinó que el valor pactado corresponde a precios de mercado?",
        ],
        "autoridades": ["entidad", "contraloria"],
    },
    "R3_FIRMA_FIN_SEMANA": {
        "solidez": "debil",
        "explicacion": "El contrato aparece firmado un sábado o domingo.",
        "normas": [],
        "documentos": [],
        "preguntas": ["¿En qué fecha y por quién fue efectivamente suscrito el contrato?"],
        "autoridades": ["entidad"],
    },
    "R4_CONCENTRACION_PROVEEDOR": {
        "solidez": "media",
        "explicacion": "Un mismo proveedor concentra muchos contratos o gran parte del dinero que contrata la entidad.",
        "normas": ["Principios de transparencia, economía y selección objetiva (arts. 24 y 25 de la Ley 80 de 1993; art. 5 de la Ley 1150 de 2007)."],
        "documentos": ["Relación de todos los contratos celebrados con este proveedor en la vigencia, con su modalidad de selección."],
        "preguntas": ["¿Qué procesos competitivos se adelantaron para estas necesidades y cuántos oferentes participaron?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R5_ANOMALIA_FECHAS": {
        "solidez": "media",
        "explicacion": "Según SECOP, la ejecución empezó antes de la firma del contrato (o termina antes de empezar). "
                       "Puede ser un error de registro o un «hecho cumplido» (ejecutar sin contrato).",
        "normas": [
            "Requisitos de perfeccionamiento y ejecución del contrato (art. 41 de la Ley 80 de 1993).",
            "Prohibición de comprometer recursos sin respaldo presupuestal (Estatuto Orgánico de Presupuesto, Decreto 111 de 1996, art. 71).",
        ],
        "documentos": ["Contrato firmado, registro presupuestal, aprobación de garantías y acta de inicio."],
        "preguntas": ["¿Se ejecutaron actividades o se entregaron bienes antes de la firma y del registro presupuestal del contrato?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R6_VALOR_REDONDO": {
        "solidez": "debil",
        "explicacion": "El valor es una cifra exacta en millones, lo que a veces indica que no salió de un estudio de costos.",
        "normas": [],
        "documentos": ["Estudio de mercado o presupuesto detallado que soporta el valor del contrato."],
        "preguntas": ["¿Cómo se calculó el valor del contrato?"],
        "autoridades": ["entidad"],
    },
    "R7_VALOR_ATIPICO_ESTADISTICO": {
        "solidez": "media",
        "explicacion": "El valor es muchas veces mayor que el de contratos similares (misma modalidad y departamento).",
        "normas": ["Principio de economía (art. 25 de la Ley 80 de 1993)."],
        "documentos": ["Estudio de mercado, cotizaciones y análisis del sector que soportan el valor."],
        "preguntas": ["¿Qué cotizaciones o referencias de precio se usaron para fijar el valor?"],
        "autoridades": ["entidad", "contraloria"],
    },
    "R8_ADICION_TIEMPO": {
        "solidez": "media",
        "explicacion": "Al contrato se le sumó mucho tiempo adicional, a veces más que el plazo original.",
        "normas": ["Las modificaciones y prórrogas deben estar justificadas y respetar el deber de planeación (art. 25 de la Ley 80 de 1993; Decreto 1082 de 2015)."],
        "documentos": ["Otrosíes, prórrogas y sus justificaciones técnicas; informes de supervisión o interventoría."],
        "preguntas": ["¿Qué causas justificaron cada prórroga y quién las aprobó?"],
        "autoridades": ["entidad", "contraloria"],
    },
    "R9_PAGO_ADELANTADO": {
        "solidez": "debil",
        "explicacion": "El contrato contempla anticipo o pago anticipado.",
        "normas": ["Manejo del anticipo en fiducia o patrimonio autónomo cuando aplica (art. 91 de la Ley 1474 de 2011)."],
        "documentos": ["Plan de inversión del anticipo y soportes de su amortización; contrato de fiducia, si aplica."],
        "preguntas": ["¿Cuánto se giró como anticipo y cuánto se ha amortizado?"],
        "autoridades": ["entidad"],
    },
    "R10_OBJETO_GENERICO": {
        "solidez": "media",
        "explicacion": "El objeto del contrato es demasiado corto o vago para el dinero que compromete.",
        "normas": ["Deber de planeación y definición precisa del objeto (art. 25 de la Ley 80 de 1993; Decreto 1082 de 2015)."],
        "documentos": ["Estudios previos con la descripción de la necesidad y las especificaciones técnicas."],
        "preguntas": ["¿Cuáles son las actividades, productos o bienes concretos que se pactaron?"],
        "autoridades": ["entidad"],
    },
    "R11_CARRUSEL_CONTRATACION": {
        "solidez": "media",
        "explicacion": "El proveedor recibe contratos directos (sin competencia) de muchas entidades distintas.",
        "normas": ["Causales taxativas de contratación directa (art. 2 numeral 4 de la Ley 1150 de 2007)."],
        "documentos": ["Justificación de la contratación directa y verificación de idoneidad del contratista."],
        "preguntas": ["¿Por qué se eligió a este proveedor sin un proceso competitivo?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R12_EJECUCION_CORTA_VALOR_ALTO": {
        "solidez": "fuerte",
        "explicacion": "Un contrato de alto valor tiene un plazo de ejecución muy corto, lo que es difícil de cumplir "
                       "y puede indicar pagos por trabajo no realizado.",
        "normas": ["Deber de planeación (art. 25 de la Ley 80 de 1993) y vigilancia de la ejecución (arts. 83 y 84 de la Ley 1474 de 2011)."],
        "documentos": [
            "Informes de supervisión o interventoría y acta de recibo a satisfacción.",
            "Comprobantes de pago y evidencias (fotografías, entregables) de la ejecución.",
        ],
        "preguntas": ["¿Cómo se ejecutó en ese plazo la totalidad del objeto y quién certificó el recibo?"],
        "autoridades": ["entidad", "contraloria"],
    },
    "R13_DESAJUSTE_GEOGRAFICO": {
        "solidez": "debil",
        "explicacion": "El contratista tiene domicilio en una región distinta a la de la entidad.",
        "normas": [],
        "documentos": [],
        "preguntas": [],
        "autoridades": ["entidad"],
    },
    "R14_EMPRESA_NUEVA": {
        "solidez": "fuerte",
        "explicacion": "La empresa fue creada pocos meses antes de recibir el contrato; puede no tener la experiencia requerida.",
        "normas": ["Requisitos habilitantes de experiencia y capacidad (art. 5 de la Ley 1150 de 2007; Decreto 1082 de 2015)."],
        "documentos": ["Documentos con los que el contratista acreditó experiencia e idoneidad; certificado de existencia y representación legal."],
        "preguntas": ["¿Con qué experiencia acreditó el contratista su idoneidad para ejecutar el contrato?"],
        "autoridades": ["entidad", "procuraduria", "fiscalia"],
    },
    "R15_VENTANA_LICITACION_CORTA": {
        "solidez": "fuerte",
        "explicacion": "El proceso estuvo abierto muy pocos días para recibir ofertas, lo que limita la competencia.",
        "normas": ["Principio de transparencia y publicidad (art. 24 de la Ley 80 de 1993); plazos del Decreto 1082 de 2015."],
        "documentos": ["Cronograma del proceso, adendas y constancia de publicación."],
        "preguntas": ["¿Por qué se fijó un plazo tan corto para presentar ofertas?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R15_OFERENTE_UNICO": {
        "solidez": "media",
        "explicacion": "En un proceso competitivo se presentó un solo oferente.",
        "normas": ["Principio de transparencia y selección objetiva (art. 24 de la Ley 80 de 1993)."],
        "documentos": ["Pliego de condiciones, observaciones recibidas y acta de cierre."],
        "preguntas": ["¿Qué requisitos del pliego pudieron limitar la participación de otros oferentes?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R16_PAGO_EXCEDE_VALOR": {
        "solidez": "fuerte",
        "explicacion": "SECOP registra pagos mayores al valor total del contrato. Si no hay adiciones que lo expliquen, "
                       "podría haber un pago de más con recursos públicos.",
        "normas": [
            "Adiciones limitadas al 50% del valor inicial (parágrafo del art. 40 de la Ley 80 de 1993).",
            "Responsabilidad fiscal por pérdida de recursos públicos (Ley 610 de 2000).",
        ],
        "documentos": [
            "Relación de todos los pagos efectuados con sus órdenes de pago y facturas.",
            "Contratos adicionales u otrosíes que modificaron el valor.",
            "Informes de supervisión que autorizaron cada pago.",
        ],
        "preguntas": ["¿Cuál es el valor total pagado al contratista y qué documento autorizó pagar por encima del valor del contrato?"],
        "autoridades": ["entidad", "contraloria"],
    },
    "R17_REPRESENTANTE_COMPARTIDO": {
        "solidez": "fuerte",
        "explicacion": "Empresas distintas con el mismo representante legal contratan con la misma entidad. Si compiten "
                       "en los mismos procesos, la competencia sería aparente.",
        "normas": [
            "Inhabilidades e incompatibilidades para contratar (art. 8 de la Ley 80 de 1993).",
            "Acuerdos restrictivos de la competencia (art. 410A del Código Penal).",
        ],
        "documentos": [
            "Relación de procesos en los que participaron estas empresas y las ofertas presentadas.",
            "Certificados de existencia y representación legal aportados por cada empresa.",
        ],
        "preguntas": ["¿Estas empresas participaron como oferentes en los mismos procesos? ¿La entidad verificó vínculos entre ellas?"],
        "autoridades": ["entidad", "procuraduria", "fiscalia"],
    },
    "R18_CONTRATOS_SIMULTANEOS": {
        "solidez": "media",
        "explicacion": "Una persona natural ejecuta varios contratos a la vez con distintas entidades; puede ser "
                       "imposible cumplirlos todos (pagos por servicios no prestados).",
        "normas": ["Vigilancia de la ejecución contractual (arts. 83 y 84 de la Ley 1474 de 2011)."],
        "documentos": ["Informes de actividades del contratista, certificaciones de cumplimiento del supervisor y horario o productos entregados."],
        "preguntas": ["¿Cómo verificó el supervisor que el contratista cumplió las obligaciones, dados los otros contratos simultáneos?"],
        "autoridades": ["entidad", "contraloria"],
    },
    "R19_LEY_GARANTIAS": {
        "solidez": "media",
        "explicacion": "Se contrató de forma directa durante el periodo electoral en el que la Ley de Garantías lo "
                       "restringe, salvo excepciones.",
        "normas": ["Restricción de contratación directa en periodo electoral (art. 33 de la Ley 996 de 2005)."],
        "documentos": ["Justificación de la contratación directa indicando la excepción legal aplicada."],
        "preguntas": ["¿Qué excepción del artículo 33 de la Ley 996 de 2005 se aplicó para contratar directamente en ese periodo?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R20_OBJETO_REPETIDO": {
        "solidez": "media",
        "explicacion": "La entidad firmó varios contratos con el mismo objeto en pocas semanas, lo que puede indicar "
                       "fraccionamiento de una sola necesidad.",
        "normas": ["Selección objetiva y reglas de modalidad (art. 5 y art. 2 de la Ley 1150 de 2007)."],
        "documentos": ["Estudios previos de cada contrato y Plan Anual de Adquisiciones."],
        "preguntas": ["¿Por qué no se agruparon estas compras con el mismo objeto en un solo proceso?"],
        "autoridades": ["entidad", "procuraduria"],
    },
}

SOLIDEZ_ORDEN = {"fuerte": 3, "media": 2, "debil": 1}

# Documentos que conviene pedir siempre
DOCUMENTOS_BASE = [
    "El contrato y todas sus modificaciones (otrosíes, adiciones, prórrogas).",
    "Informes de supervisión y/o interventoría.",
    "Relación de pagos efectuados al contratista a la fecha.",
]

# Normas de soporte comunes a todos los documentos
NORMAS_PETICION = (
    "artículo 23 de la Constitución Política, la Ley 1755 de 2015 (que regula el derecho fundamental de petición) "
    "y la Ley 1712 de 2014 (transparencia y acceso a la información pública)"
)

AUTORIDAD_TEXTO = {
    "contraloria": {
        "destinatario": "CONTRALORÍA COMPETENTE",
        "asunto": "Denuncia ciudadana para control fiscal",
        "solicitud": "Que, en ejercicio de sus competencias de vigilancia y control fiscal (Decreto Ley 403 de 2020 y "
                     "Ley 610 de 2000), verifique la correcta inversión de los recursos comprometidos en los contratos "
                     "descritos y, si encuentra mérito, adelante las actuaciones que correspondan.",
    },
    "procuraduria": {
        "destinatario": "PROCURADURÍA GENERAL DE LA NACIÓN",
        "asunto": "Queja disciplinaria ciudadana",
        "solicitud": "Que, en ejercicio de sus competencias (Ley 1952 de 2019, Código General Disciplinario), valore los "
                     "hechos descritos y, si encuentra mérito, adelante las actuaciones disciplinarias que correspondan "
                     "frente a los servidores responsables de la gestión contractual.",
    },
    "fiscalia": {
        "destinatario": "FISCALÍA GENERAL DE LA NACIÓN",
        "asunto": "Denuncia ciudadana",
        "solicitud": "Que valore los hechos descritos, que se fundamentan exclusivamente en información pública del "
                     "SECOP II, a la luz de los delitos contra la administración pública en la contratación (arts. 409, "
                     "410 y 410A del Código Penal) y, si encuentra mérito, adelante la investigación correspondiente.",
    },
    "transparencia": {
        "destinatario": "SECRETARÍA DE TRANSPARENCIA DE LA PRESIDENCIA DE LA REPÚBLICA",
        "asunto": "Reporte ciudadano de posibles riesgos de corrupción",
        "solicitud": "Que, en el marco de sus funciones, analice los hechos descritos y los remita o articule con los "
                     "órganos de control competentes.",
    },
}

ENTIDAD_TERRITORIAL = (
    "ALCALD", "MUNICIPIO", "GOBERNACI", "DEPARTAMENTO", "DISTRITO", "CONCEJO", "ASAMBLEA",
    "PERSONER", "E.S.E", "ESE ", "EMPRESA SOCIAL DEL ESTADO", "SECRETAR",
)


def es_territorial(nombre_entidad: str | None) -> bool:
    n = (nombre_entidad or "").upper()
    return any(k in n for k in ENTIDAD_TERRITORIAL)


def contraloria_sugerida(nombre_entidad: str | None, departamento: str | None) -> str:
    if es_territorial(nombre_entidad):
        dep = departamento or "su departamento"
        return (f"Contraloría Departamental de {dep} (o la contraloría distrital/municipal si el municipio tiene una "
                f"propia). Si los recursos provienen de la Nación —SGP o regalías—, también la Contraloría General de la República.")
    return "Contraloría General de la República."
