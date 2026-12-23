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
    "sic": {
        "nombre": "Superintendencia de Industria y Comercio (protección de la competencia)",
        "para_que": "Posible colusión: oferentes que se ponen de acuerdo, o empresas vinculadas que simulan competir "
                    "en un mismo proceso de contratación.",
        "canal": "https://www.sic.gov.co (sección de Protección de la Competencia: denuncias por prácticas restrictivas).",
        "plazo": "Puedes pedir el número de radicado para seguimiento.",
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
        "solidez": "media",
        "explicacion": "La entidad firmó varios contratos pequeños con el mismo proveedor en pocos días. Sumados, "
                       "podrían haber exigido un proceso de selección más exigente y competitivo. Solo es "
                       "fraccionamiento si se trata de una misma necesidad dividida para evitar ese proceso; "
                       "necesidades distintas pueden contratarse por separado.",
        "normas": [
            "Prohibición de eludir los procedimientos de selección objetiva (art. 24 numeral 8 de la Ley 80 de 1993).",
            "Deber de selección objetiva (art. 5 de la Ley 1150 de 2007).",
            "Reglas de las modalidades de selección según la cuantía (art. 2 de la Ley 1150 de 2007 y Decreto 1082 de 2015).",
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
        "explicacion": "El valor es muchas veces mayor que el de contratos similares (misma modalidad, tipo y departamento).",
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
        "explicacion": "El contrato contempla anticipo o pago anticipado. Es legal, pero tiene límites: no puede "
                       "superar el 50% del valor del contrato y, en ciertos contratos, debe manejarse en una fiducia.",
        "normas": [
            "El anticipo o pago anticipado no puede superar el 50% del valor del contrato (parágrafo del art. 40 de la Ley 80 de 1993).",
            "En contratos de obra, concesión, salud o adjudicados por licitación pública, el anticipo debe manejarse en una "
            "fiducia o patrimonio autónomo irrevocable, salvo en los de menor o mínima cuantía (art. 91 de la Ley 1474 de 2011).",
            "La garantía de cumplimiento debe amparar el buen manejo del anticipo o la devolución del pago anticipado "
            "(Decreto 1082 de 2015, art. 2.2.1.2.3.1.7).",
        ],
        "documentos": ["Plan de inversión del anticipo y soportes de su amortización; contrato de fiducia, si aplica; "
                       "póliza con el amparo del anticipo."],
        "preguntas": ["¿Cuánto se giró como anticipo o pago anticipado, qué porcentaje del valor representa y cuánto se ha amortizado?"],
        "autoridades": ["entidad"],
    },
    "R10_OBJETO_GENERICO": {
        "solidez": "media",
        "explicacion": "El objeto del contrato es demasiado corto o vago para el dinero que compromete. Frases como "
                       "«apoyo a la gestión» sin detalle técnico permiten ejecutar casi cualquier cosa y dificultan "
                       "verificar qué se pagó.",
        "normas": [
            "Deber de planeación (art. 25 numerales 7 y 12 de la Ley 80 de 1993).",
            "Los estudios previos deben describir el objeto con sus especificaciones (Decreto 1082 de 2015, art. 2.2.1.1.2.1.1).",
        ],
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
        "solidez": "media",
        "explicacion": "Un contrato de alto valor tiene un plazo de ejecución muy corto. En obras y servicios es difícil de "
                       "cumplir y conviene verificar que el trabajo se hizo completo; en compras y seguros es corriente.",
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
        "explicacion": "La dirección que registró el representante legal nombra una región distinta a la de la entidad. Es "
                       "legal y frecuente; solo sirve como contexto junto a otras señales.",
        "normas": [],
        "documentos": [],
        "preguntas": [],
        "autoridades": ["entidad"],
    },
    "R14_EMPRESA_NUEVA": {
        "solidez": "media",
        "explicacion": "La empresa fue creada pocos meses antes de recibir el contrato. No está prohibido: una empresa "
                       "con menos de tres años puede acreditar la experiencia de sus socios o accionistas. Conviene "
                       "verificar que la experiencia y la capacidad acreditadas fueran reales y proporcionales al contrato.",
        "normas": [
            "Los requisitos habilitantes de experiencia y capacidad deben ser adecuados y proporcionales al contrato "
            "(art. 5 numeral 1 de la Ley 1150 de 2007).",
            "Una empresa constituida hace menos de tres años puede acreditar la experiencia de sus accionistas, socios o "
            "constituyentes (Decreto 1082 de 2015, art. 2.2.1.1.1.5.2, numeral 2.5).",
        ],
        "documentos": ["Documentos con los que el contratista acreditó experiencia e idoneidad (incluida la de sus socios); "
                       "certificado de existencia y representación legal; RUP."],
        "preguntas": ["¿Con qué experiencia acreditó el contratista su idoneidad y de quién era esa experiencia?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R15_VENTANA_LICITACION_CORTA": {
        "solidez": "media",
        "explicacion": "Entre la primera publicación del proceso y el cierre de ofertas pasaron muy pocos días, lo que limita la competencia. "
                       "Los plazos mínimos dependen de la modalidad: en mínima cuantía la invitación puede durar desde "
                       "un día hábil, por eso allí solo se alerta si se abrió y cerró el mismo día.",
        "normas": [
            "Principios de transparencia y publicidad (art. 24 de la Ley 80 de 1993).",
            "Cronograma y plazos de cada modalidad (Decreto 1082 de 2015; en mínima cuantía, la invitación se publica "
            "por un término no inferior a un día hábil: art. 2.2.1.2.1.5.2 numeral 3).",
        ],
        "documentos": ["Cronograma del proceso, adendas y constancia de publicación."],
        "preguntas": ["¿Por qué se fijó un plazo tan corto para presentar ofertas?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R15_OFERENTE_UNICO": {
        "solidez": "debil",
        "explicacion": "En un proceso competitivo se presentó un solo oferente. La ley permite adjudicar con una sola "
                       "oferta si cumple el pliego, así que no es ilegal por sí mismo; es un indicio de poca "
                       "competencia que merece revisar si el pliego tenía requisitos que excluían a otros.",
        "normas": [
            "Adjudicación con oferta única, permitida si cumple los requisitos (Decreto 1082 de 2015, art. 2.2.1.1.2.2.6).",
            "Los requisitos habilitantes deben ser adecuados y proporcionales (art. 5 numeral 1 de la Ley 1150 de 2007).",
        ],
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
        "solidez": "media",
        "explicacion": "Empresas distintas con el mismo representante legal contratan con la misma entidad. Eso no está "
                       "prohibido por sí mismo. El riesgo aparece si se presentaron al mismo proceso: la competencia "
                       "sería aparente (posible colusión).",
        "normas": [
            "Prohibición de acuerdos entre competidores para alterar licitaciones o procesos de contratación "
            "(colusión: art. 47 numeral 9 del Decreto 2153 de 1992; la investiga la Superintendencia de Industria y Comercio).",
            "Delito de acuerdos restrictivos de la competencia en procesos de contratación pública (art. 410A del "
            "Código Penal, adicionado por el art. 27 de la Ley 1474 de 2011).",
            "Inhabilidad por vínculos de parentesco entre proponentes de una misma licitación o concurso (art. 8 "
            "numeral 1, literales g y h de la Ley 80 de 1993).",
        ],
        "documentos": [
            "Relación de procesos en los que participaron estas empresas y las ofertas presentadas.",
            "Certificados de existencia y representación legal aportados por cada empresa.",
        ],
        "preguntas": ["¿Estas empresas participaron como oferentes en los mismos procesos? ¿La entidad verificó vínculos entre ellas?"],
        "autoridades": ["entidad", "sic", "procuraduria"],
    },
    "R18_CONTRATOS_SIMULTANEOS": {
        "solidez": "media",
        "explicacion": "Una persona natural ejecuta varios contratos a la vez. Tener contratos simultáneos no está "
                       "prohibido; el riesgo es que no pueda cumplirlos todos y se paguen servicios no prestados. "
                       "Le corresponde al supervisor verificar el cumplimiento real.",
        "normas": [
            "El contrato de prestación de servicios con personas naturales procede solo cuando la actividad no puede "
            "realizarse con personal de planta, por el término estrictamente indispensable (art. 32 numeral 3 de la Ley 80 de 1993).",
            "Vigilancia de la ejecución contractual (arts. 83 y 84 de la Ley 1474 de 2011).",
            "Responsabilidad de los servidores que certifican el cumplimiento (art. 26 de la Ley 80 de 1993).",
        ],
        "documentos": ["Informes de actividades del contratista, certificaciones de cumplimiento del supervisor y horario o productos entregados."],
        "preguntas": ["¿Cómo verificó el supervisor que el contratista cumplió las obligaciones, dados los otros contratos simultáneos?"],
        "autoridades": ["entidad", "contraloria"],
    },
    "R19_LEY_GARANTIAS": {
        "solidez": "media",
        "explicacion": "Se contrató de forma directa durante los cuatro meses anteriores a la elección presidencial "
                       "(hasta la segunda vuelta), cuando la Ley de Garantías lo prohíbe a todas las entidades, incluidas "
                       "las de régimen especial y los contratos o convenios interadministrativos. Solo se exceptúan: "
                       "defensa y seguridad del Estado, crédito público, emergencias educativas, sanitarias y desastres, "
                       "reconstrucción por atentados, desastres o fuerza mayor, y los contratos de entidades sanitarias y "
                       "hospitalarias. La «urgencia manifiesta» no es por sí sola una excepción.",
        "normas": [
            "Prohibición de contratación directa en periodo electoral y sus excepciones (art. 33 de la Ley 996 de 2005; la "
            "excepción de «gastos inaplazables» fue declarada inexequible en la Sentencia C-1153 de 2005).",
            "Alcance de la restricción a todas las entidades públicas, incluidas las de régimen especial, y a los convenios "
            "interadministrativos (Circular Externa 006 de 2025 de Colombia Compra Eficiente).",
        ],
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
    "R21_SANCIONADO_DESTITUCION": {
        "solidez": "media",
        "explicacion": "El contratista (o el representante legal de la empresa contratista) tiene el mismo número de "
                       "documento que una persona sancionada disciplinariamente con destitución o inhabilidad, según el "
                       "registro de la Procuraduría (SIRI) publicado en datos abiertos. Quien fue destituido queda "
                       "inhabilitado para contratar con el Estado durante cinco años. Hay que confirmar que se trata de "
                       "la misma persona y que la sanción estaba vigente (pudo ser revocada o anulada).",
        "normas": [
            "Inhabilidad para contratar de quienes hayan sido sancionados disciplinariamente con destitución, por cinco años "
            "desde la ejecutoria del acto (art. 8 numeral 1, literal d, y su inciso final, de la Ley 80 de 1993).",
            "Inhabilidad para contratar de quienes estén inhabilitados por la Constitución y la ley (art. 8 numeral 1, literal a, de la Ley 80 de 1993).",
            "Delito de violación del régimen legal de inhabilidades e incompatibilidades (art. 408 del Código Penal).",
        ],
        "documentos": [
            "Certificado de antecedentes disciplinarios de la Procuraduría del contratista y de su representante legal, "
            "con fecha anterior a la firma, que la entidad debió verificar.",
            "Declaración del contratista de no estar incurso en inhabilidades.",
        ],
        "preguntas": ["¿La entidad consultó los antecedentes disciplinarios del contratista antes de firmar? ¿Qué resultado obtuvo?"],
        "autoridades": ["entidad", "procuraduria", "fiscalia"],
    },
    "R22_MULTAS_REITERADAS": {
        "solidez": "media",
        "explicacion": "El contratista tiene varias multas o sanciones contractuales publicadas en SECOP en los tres años "
                       "anteriores a la firma. La ley inhabilita por tres años a quien acumule cinco o más multas en ese "
                       "periodo (o dos declaratorias de incumplimiento, o dos multas y un incumplimiento en una misma "
                       "vigencia); en el Programa de Alimentación Escolar basta un incumplimiento o dos multas. El dato "
                       "público no distingue multas de incumplimientos: hay que verificarlo en el RUP.",
        "normas": [
            "Inhabilidad por incumplimiento reiterado (art. 90 de la Ley 1474 de 2011, modificado por el art. 43 de la Ley "
            "1955 de 2019 y adicionado por el art. 51 de la Ley 2195 de 2022 para el PAE).",
            "Las multas y sanciones deben imponerse con debido proceso y publicarse (art. 17 de la Ley 1150 de 2007; art. 31 de la Ley 80 de 1993, modificado por el art. 218 del Decreto Ley 019 de 2012).",
        ],
        "documentos": ["Registro Único de Proponentes (RUP) del contratista con las multas y declaratorias de incumplimiento reportadas.",
                       "Actos administrativos de imposición de multas o de declaratoria de incumplimiento."],
        "preguntas": ["¿La entidad verificó en el RUP las multas e incumplimientos del contratista antes de contratar?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R23_CONVENIO_PERIODO_ELECTORAL": {
        "solidez": "media",
        "explicacion": "Una entidad territorial (alcaldía, gobernación o sus entidades descentralizadas) celebró un "
                       "contrato o convenio interadministrativo con recursos durante los cuatro meses anteriores a unas "
                       "elecciones, cuando la Ley de Garantías se lo prohíbe a gobernadores, alcaldes, secretarios, "
                       "gerentes y directores de entidades descentralizadas territoriales.",
        "normas": [
            "Prohibición de celebrar convenios interadministrativos para la ejecución de recursos públicos dentro de los "
            "cuatro meses anteriores a las elecciones (parágrafo del art. 38 de la Ley 996 de 2005).",
            "Fechas y alcance de la restricción (Circular Externa 006 de 2025 de Colombia Compra Eficiente).",
        ],
        "documentos": ["Convenio o contrato interadministrativo, estudios previos y acto de justificación; soporte de que no "
                       "implica ejecución de recursos públicos, si esa es la explicación."],
        "preguntas": ["¿Por qué se celebró este convenio interadministrativo dentro de los cuatro meses anteriores a las elecciones?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R24_ADICION_SUPERA_TOPE": {
        "solidez": "fuerte",
        "explicacion": "El contrato vale hoy bastante más de lo que se adjudicó, y el aumento supera el tope legal: los "
                       "contratos no pueden adicionarse en más del 50 % de su valor inicial, medido en salarios mínimos. "
                       "Adicionar de más evita una nueva convocatoria y entrega recursos sin competencia. Hay que descartar "
                       "un error de registro en SECOP o que el valor inicial real fuera distinto del adjudicado.",
        "normas": [
            "Los contratos no podrán adicionarse en más del 50 % de su valor inicial, expresado en salarios mínimos legales "
            "mensuales (parágrafo del art. 40 de la Ley 80 de 1993). Las interventorías tienen una excepción (art. 85 de la Ley 1474 de 2011).",
            "Principio de planeación: los estudios previos deben ser completos desde antes de abrir el proceso (art. 25 numerales 7 y 12 de la Ley 80 de 1993).",
            "Posible contrato sin cumplimiento de requisitos legales (art. 410 del Código Penal), a valorar por la autoridad.",
        ],
        "documentos": ["Todos los otrosíes y adiciones, con su fecha, valor y justificación técnica y presupuestal.",
                       "Cálculo del límite del 50 % en salarios mínimos que hizo la entidad para cada adición."],
        "preguntas": ["¿Cuál fue el valor inicial del contrato, cuánto suman sus adiciones y cómo se verificó el tope del 50 % en salarios mínimos?"],
        "autoridades": ["entidad", "contraloria", "procuraduria"],
    },
    "R24_ADICION_CERCA_TOPE": {
        "solidez": "debil",
        "explicacion": "El contrato creció casi la mitad de su valor o hasta el máximo que permite la ley. No es ilegal por sí "
                       "mismo, pero sugiere que la necesidad se calculó mal al comienzo o que se prefirió adicionar en lugar de "
                       "abrir una nueva convocatoria.",
        "normas": ["Límite de adiciones del 50 % del valor inicial en salarios mínimos (parágrafo del art. 40 de la Ley 80 de 1993).",
                   "Principio de planeación (art. 25 numerales 7 y 12 de la Ley 80 de 1993)."],
        "documentos": ["Otrosíes y adiciones con su justificación técnica y presupuestal."],
        "preguntas": ["¿Qué hechos posteriores a la firma hicieron necesario aumentar el valor del contrato y por qué no se previeron?"],
        "autoridades": ["entidad", "contraloria"],
    },
    "R25_SUPERVISOR_CONTRATISTA": {
        "solidez": "media",
        "explicacion": "La persona registrada como supervisora del contrato tenía, cuando se firmó, su propio contrato de "
                       "prestación de servicios con la misma entidad. La supervisión la debe ejercer la entidad con sus "
                       "servidores; un contratista puede apoyarla, pero no asumirla por completo. Hay que verificar si esa "
                       "persona ya se había vinculado como funcionaria o si figura solo como apoyo.",
        "normas": [
            "La supervisión la ejerce la misma entidad estatal cuando no se requieren conocimientos especializados; para apoyarla "
            "puede contratar personal de apoyo mediante prestación de servicios (art. 83 de la Ley 1474 de 2011).",
            "Los contratistas de apoyo no pueden asumir de forma íntegra, directa y excluyente la supervisión (Concepto C-654 de 2021 de Colombia Compra Eficiente).",
            "Responsabilidad de los supervisores e interventores (art. 84 de la Ley 1474 de 2011).",
        ],
        "documentos": ["Acto o comunicación de designación del supervisor y prueba de su vinculación con la entidad en esa fecha.",
                       "Informes de supervisión firmados, para verificar quién los suscribe."],
        "preguntas": ["¿Qué cargo o vínculo tenía con la entidad la persona designada como supervisora en la fecha de firma y durante la ejecución?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R26_VENCIDO_SIN_CERRAR": {
        "solidez": "debil",
        "explicacion": "La fecha de terminación pasó hace meses, pero el contrato sigue abierto en SECOP y no aparece liquidado. "
                       "Puede ser solo un registro sin actualizar, pero también una obra sin terminar, un servicio no recibido o "
                       "saldos sin devolver. Sin liquidación nadie certifica qué se entregó y qué se debe.",
        "normas": [
            "Los contratos de tracto sucesivo y los que lo requieran deben liquidarse; no es obligatorio en servicios profesionales y "
            "de apoyo a la gestión (art. 60 de la Ley 80 de 1993, modificado por el art. 217 del Decreto Ley 019 de 2012).",
            "Plazos para liquidar: de mutuo acuerdo en el término pactado o en 4 meses; luego unilateralmente en 2 meses; y hasta 2 "
            "años después (art. 11 de la Ley 1150 de 2007).",
            "Publicidad de la ejecución de los contratos (Ley 1712 de 2014, arts. 9 literal e y 10).",
        ],
        "documentos": ["Acta de recibo final o de entrega a satisfacción.", "Acta de liquidación, o el acto que explique por qué no se ha liquidado.",
                       "Balance financiero del contrato: pagos, saldos y anticipos por amortizar."],
        "preguntas": ["¿Se recibió a satisfacción lo contratado, en qué fecha, y por qué el contrato no figura cerrado ni liquidado en SECOP II?"],
        "autoridades": ["entidad", "contraloria"],
    },
    "R27_HONORARIOS_ATIPICOS": {
        "solidez": "debil",
        "explicacion": "Lo que se paga al mes a esta persona natural está muy por encima de lo que la misma entidad, u otras "
                       "del país, pagan normalmente por servicios de este tipo. Puede tener explicación (alta especialización, que el valor incluya "
                       "materiales o un producto completo), y esa explicación debe estar en los estudios previos.",
        "normas": [
            "Los estudios previos deben justificar el valor estimado del contrato (art. 2.2.1.1.2.1.1 numeral 4 del Decreto 1082 de 2015).",
            "La contratación directa de servicios profesionales exige verificar la idoneidad o experiencia (art. 2.2.1.2.1.4.9 del Decreto 1082 de 2015).",
            "En entidades del presupuesto nacional los honorarios tienen un tope: la remuneración total mensual del jefe de la entidad, "
            "con una excepción para servicios altamente calificados (art. 2.8.4.4.6 del Decreto 1068 de 2015). A las entidades "
            "territoriales solo les aplica si sus propias normas de presupuesto lo disponen (Concepto C-418 de 2020 de Colombia Compra Eficiente).",
        ],
        "documentos": ["Análisis del sector y sustento del valor de los honorarios.", "Hoja de vida y soportes de idoneidad y experiencia del contratista."],
        "preguntas": ["¿Cómo se calculó el valor mensual de este contrato y por qué es tan distinto de otros contratos de servicios de la entidad?"],
        "autoridades": ["entidad", "contraloria"],
    },
    "R31_CAUSAL_NO_CORRESPONDE": {
        "solidez": "media",
        "explicacion": "El contrato se firmó sin concurso usando la causal de «servicios profesionales y de apoyo a la gestión», pero lo "
                       "que describe es una obra o una compra de bienes. Esa causal solo cubre trabajo intelectual o de apoyo; las obras "
                       "y las compras se eligen por convocatoria según su valor. Lo detectó un programa que lee el objeto: hay que "
                       "confirmarlo en el contrato. Puede tener explicación si la causal quedó mal registrada en SECOP II, si había una "
                       "urgencia declarada o si la entidad tiene un régimen de contratación propio.",
        "normas": [
            "La contratación directa solo procede en los casos que la ley enumera; uno de ellos es la prestación de servicios "
            "profesionales y de apoyo a la gestión (art. 2 numeral 4 literal h de la Ley 1150 de 2007).",
            "Esos servicios son los de naturaleza intelectual distintos de la consultoría y los relacionados con actividades operativas, "
            "logísticas o asistenciales (art. 2.2.1.2.1.4.9 del Decreto 1082 de 2015).",
            "Construir, mantener, instalar o hacer cualquier otro trabajo material sobre inmuebles es un contrato de obra (art. 32 "
            "numeral 1 de la Ley 80 de 1993).",
            "Prohibición de eludir los procedimientos de selección objetiva (art. 24 numeral 8 de la Ley 80 de 1993).",
        ],
        "documentos": ["Acto administrativo o documento que justificó la contratación directa y la causal invocada.",
                       "Estudios previos, con el análisis de la modalidad de selección.",
                       "Listado de bienes entregados u obras ejecutadas, con cantidades y precios unitarios."],
        "preguntas": ["¿Por qué se usó la causal de servicios profesionales y de apoyo a la gestión para este objeto, y por qué no se abrió un "
                      "proceso con convocatoria?"],
        "autoridades": ["entidad", "procuraduria", "contraloria"],
    },
    "R32_COMPRA_PARTIDA": {
        "solidez": "media",
        "explicacion": "La entidad firmó con el mismo proveedor, en 30 días o menos, dos o más contratos de mínima cuantía que piden casi "
                       "lo mismo, aunque cambien algunas palabras. Juntos superan la mínima cuantía de la entidad, así que podrían haber "
                       "exigido un proceso con más competencia. Solo es fraccionamiento si era una misma necesidad dividida para "
                       "evitar ese proceso; si eran necesidades distintas o surgieron después, es válido.",
        "normas": [
            "Prohibición de eludir los procedimientos de selección objetiva (art. 24 numeral 8 de la Ley 80 de 1993).",
            "La mínima cuantía solo cubre contratos que no pasen del 10 % de la menor cuantía de la entidad (art. 2 numeral 5 de la Ley 1150 de 2007).",
        ],
        "documentos": ["Estudios previos y análisis del sector de cada contrato.", "Plan Anual de Adquisiciones, en la línea que corresponda a estas compras.",
                       "Actas de recibo de cada contrato, con cantidades y fechas."],
        "preguntas": ["¿Por qué no se hizo un solo proceso por el valor total de estas compras, si se firmaron con pocos días de diferencia?"],
        "autoridades": ["entidad", "procuraduria"],
    },
    "R28_OFERENTE_UNICO_REITERADO": {
        "solidez": "media",
        "explicacion": "El mismo proveedor ganó varios procesos de la misma entidad y en todos fue el único que presentó oferta. "
                       "Un proceso con un solo oferente es legal, pero que se repita con el mismo ganador puede indicar "
                       "requisitos hechos a la medida, plazos que nadie más alcanza o acuerdos para no competir. También puede "
                       "tener explicación: en municipios pequeños a veces hay un solo proveedor (por ejemplo, de combustible).",
        "normas": [
            "Selección objetiva y requisitos proporcionales (art. 5 de la Ley 1150 de 2007); los pliegos deben permitir ofrecimientos "
            "de la misma índole y escogencia objetiva (art. 24 numeral 5 de la Ley 80 de 1993).",
            "Prohibición de acuerdos colusorios en contratación pública (art. 47 numeral 9 del Decreto 2153 de 1992; art. 410A del Código Penal).",
        ],
        "documentos": ["Pliegos o invitaciones de esos procesos, con los requisitos habilitantes exigidos.",
                       "Observaciones recibidas y sus respuestas, y las manifestaciones de interés o invitaciones enviadas.",
                       "Análisis del sector y de los posibles proveedores."],
        "preguntas": ["¿Por qué solo participó el mismo proveedor en estos procesos y qué hizo la entidad para lograr más competencia?"],
        "autoridades": ["entidad", "sic", "procuraduria"],
    },
    "R29_URGENCIA_MANIFIESTA": {
        "solidez": "media",
        "explicacion": "Se contrató directamente alegando una urgencia manifiesta. La ley lo permite solo ante calamidad, fuerza "
                       "mayor, desastre o situaciones parecidas que no dejan tiempo para un proceso de selección; la falta de "
                       "planeación no es urgencia. La contraloría debe pronunciarse sobre cada caso y su uso indebido es causal de mala conducta.",
        "normas": [
            "Cuándo existe urgencia manifiesta; se declara mediante acto administrativo motivado (art. 42 de la Ley 80 de 1993).",
            "Los contratos, el acto y el expediente se envían de inmediato al control fiscal, que debe pronunciarse dentro de los "
            "dos meses siguientes; el uso indebido es causal de mala conducta (art. 43 de la Ley 80 de 1993).",
        ],
        "documentos": ["Acto administrativo motivado que declaró la urgencia manifiesta, con las pruebas de los hechos.",
                       "Constancia del envío del expediente a la contraloría y el pronunciamiento de esta."],
        "preguntas": ["¿Qué hecho concreto originó la urgencia, por qué no daba tiempo de abrir un proceso, y en qué fecha se envió el expediente a la contraloría?"],
        "autoridades": ["entidad", "contraloria"],
    },
    "R30_VALOR_POR_CONFIRMAR": {
        "solidez": "debil",
        "explicacion": "El valor publicado en SECOP II no cuadra con lo pagado, con el presupuesto del proceso o con el tamaño de la "
                       "entidad. Casi siempre son ceros o decimales de más. Mientras se aclara, Vigía no lo suma en los totales. "
                       "Pide que lo corrijan: con el dato malo nadie puede vigilar ese contrato.",
        "normas": [
            "La información que publica la entidad debe ser oportuna, objetiva, veraz y completa: principio de calidad de la "
            "información (art. 3 de la Ley 1712 de 2014).",
        ],
        "documentos": ["Contrato firmado y registro presupuestal, donde conste el valor real."],
        "preguntas": ["¿Cuál es el valor real del contrato? Si el publicado en SECOP II está mal escrito, ¿cuándo lo corrigen?"],
        "autoridades": ["entidad"],
    },
}

# Señales del expediente en vivo de SECOP II (ver expediente.py). No son alertas del escaneo masivo:
# se calculan al abrir un contrato con datos que no están en la base local.
SENALES_EXPEDIENTE: dict[str, dict[str, Any]] = {
    "SIN_SUPERVISOR": {
        "titulo": "No hay supervisor registrado en SECOP II",
        "explicacion": "Sin supervisor nadie responde por vigilar que el contrato se cumpla.",
        "normas": ["Las entidades deben vigilar la ejecución del contrato mediante un supervisor o interventor "
                   "(art. 83 de la Ley 1474 de 2011); el supervisor responde por esa vigilancia (art. 84)."],
        "pregunta": "¿Quién fue designado supervisor o interventor del contrato y en qué acto consta la designación?",
    },
    "SIN_GARANTIA": {
        "titulo": "No se ve garantía registrada que proteja el dinero público",
        "explicacion": "Las garantías protegen al Estado si el contratista incumple.",
        "normas": ["Los contratistas prestan garantía única de cumplimiento (art. 7 de la Ley 1150 de 2007). No es "
                   "obligatoria en contratación directa, empréstitos, interadministrativos, seguros y mínima cuantía, "
                   "pero la entidad debe justificar en los estudios previos por qué no la exige (Decreto 1082 de 2015, "
                   "art. 2.2.1.2.1.4.5)."],
        "pregunta": "¿Qué garantía constituyó el contratista y cuándo fue aprobada? Si no se exigió, ¿dónde consta la justificación?",
    },
    "ENTREGAS_RETRASADAS": {
        "titulo": "Entregas o avances registrados después de lo pactado",
        "explicacion": "La entrega real fue posterior a la fecha pactada, o la fecha ya venció y no hay entrega registrada.",
        "normas": ["La entidad debe exigir la ejecución idónea y oportuna del objeto (art. 4 numeral 1 de la Ley 80 de 1993).",
                   "El supervisor debe informar los incumplimientos (art. 84 de la Ley 1474 de 2011); las multas y la "
                   "declaratoria de incumplimiento requieren debido proceso (art. 17 de la Ley 1150 de 2007)."],
        "pregunta": "¿Qué explica los retrasos en las entregas y qué medidas tomó la entidad (requerimientos, multas, prórrogas)?",
    },
    "POCAS_VISUALIZACIONES": {
        "titulo": "Casi nadie vio el proceso publicado",
        "explicacion": "La poca difusión limita la competencia. No es ilegal por sí mismo.",
        "normas": ["Principios de transparencia y publicidad (art. 24 de la Ley 80 de 1993; Decreto 1082 de 2015, art. 2.2.1.1.1.7.1)."],
        "pregunta": "¿Cómo se divulgó el proceso para atraer oferentes?",
    },
    "VENTANA_CORTA": {
        "titulo": "Pocos días para presentar ofertas",
        "explicacion": LEGAL["R15_VENTANA_LICITACION_CORTA"]["explicacion"],
        "normas": LEGAL["R15_VENTANA_LICITACION_CORTA"]["normas"],
        "pregunta": LEGAL["R15_VENTANA_LICITACION_CORTA"]["preguntas"][0],
    },
    "OFERENTE_UNICO": {
        "titulo": "Un solo oferente en un proceso competitivo",
        "explicacion": LEGAL["R15_OFERENTE_UNICO"]["explicacion"],
        "normas": LEGAL["R15_OFERENTE_UNICO"]["normas"],
        "pregunta": LEGAL["R15_OFERENTE_UNICO"]["preguntas"][0],
    },
    "SIN_INICIO": {
        "titulo": "No hay fecha de inicio registrada",
        "explicacion": "Sin fecha de inicio (o acta de inicio) no se sabe cuándo empezó realmente la ejecución.",
        "normas": ["Para ejecutar el contrato se requiere la aprobación de la garantía y el registro presupuestal "
                   "(art. 41 de la Ley 80 de 1993, modificado por el art. 23 de la Ley 1150 de 2007); la información de "
                   "la ejecución debe publicarse (Ley 1712 de 2014, arts. 9 literal e y 10)."],
        "pregunta": "¿En qué fecha inició la ejecución del contrato y dónde consta (acta de inicio)?",
    },
    "DEPENDENCIA_PROVEEDOR": {
        "titulo": "El proveedor depende casi por completo de esta entidad",
        "explicacion": "La mayor parte de lo que este proveedor ha recibido en SECOP II viene de esta entidad. No es "
                       "irregular por sí mismo; es contexto para valorar las demás señales.",
        "normas": [],
        "pregunta": "",
    },
}

# Título de cada señal en lenguaje de todos los días (el nombre técnico se conserva en RULES)
SENCILLO: dict[str, str] = {
    "R1_FRACCIONAMIENTO": "Muchos contratos pequeños al mismo contratista en pocos días",
    "R2_VALOR_ATIPICO_DIRECTA": "Contrato sin concurso por un valor muy alto",
    "R3_FIRMA_FIN_SEMANA": "Se firmó en fin de semana",
    "R4_CONCENTRACION_PROVEEDOR": "Un solo contratista se queda con gran parte",
    "R5_ANOMALIA_FECHAS": "Las fechas no cuadran",
    "R6_VALOR_REDONDO": "El valor es una cifra redonda",
    "R7_VALOR_ATIPICO_ESTADISTICO": "Cuesta mucho más que otros parecidos",
    "R8_ADICION_TIEMPO": "Lo alargaron demasiado",
    "R9_PAGO_ADELANTADO": "Se paga antes de recibir el trabajo",
    "R10_OBJETO_GENERICO": "No queda claro qué se está comprando",
    "R11_CARRUSEL_CONTRATACION": "Recibe contratos sin concurso de muchas entidades",
    "R12_EJECUCION_CORTA_VALOR_ALTO": "Mucha plata en muy poco tiempo",
    "R13_DESAJUSTE_GEOGRAFICO": "El contratista es de otra región",
    "R14_EMPRESA_NUEVA": "La empresa es recién creada",
    "R15_VENTANA_LICITACION_CORTA": "Dieron muy pocos días para presentar ofertas",
    "R15_OFERENTE_UNICO": "Solo se presentó un competidor",
    "R16_PAGO_EXCEDE_VALOR": "Pagaron más de lo que vale el contrato",
    "R17_REPRESENTANTE_COMPARTIDO": "Empresas distintas con el mismo representante",
    "R18_CONTRATOS_SIMULTANEOS": "Una persona con varios contratos al mismo tiempo",
    "R19_LEY_GARANTIAS": "Contrato sin concurso en época de elecciones",
    "R20_OBJETO_REPETIDO": "Contrataron lo mismo varias veces seguidas",
    "R21_SANCIONADO_DESTITUCION": "El contratista aparece sancionado por la Procuraduría",
    "R22_MULTAS_REITERADAS": "El contratista tiene varias multas",
    "R23_CONVENIO_PERIODO_ELECTORAL": "Convenio entre entidades en época de elecciones",
    "R24_ADICION_SUPERA_TOPE": "Creció más de lo que permite la ley",
    "R24_ADICION_CERCA_TOPE": "Creció casi la mitad de su valor",
    "R25_SUPERVISOR_CONTRATISTA": "Quien lo supervisa también es contratista",
    "R26_VENCIDO_SIN_CERRAR": "Ya venció y sigue abierto",
    "R27_HONORARIOS_ATIPICOS": "Le pagan al mes mucho más que a otros",
    "R28_OFERENTE_UNICO_REITERADO": "Gana una y otra vez sin competencia",
    "R29_URGENCIA_MANIFIESTA": "Se contrató por urgencia, sin concurso",
    "R30_VALOR_POR_CONFIRMAR": "El valor parece mal escrito en SECOP",
    "R31_CAUSAL_NO_CORRESPONDE": "Una obra o una compra firmada como servicios",
    "R32_COMPRA_PARTIDA": "Compró casi lo mismo dos veces en un mes",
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
                     "SECOP II, a la luz de los delitos contra la administración pública en la contratación (arts. 408, "
                     "409, 410 y 410A del Código Penal) y, si encuentra mérito, adelante la investigación correspondiente.",
    },
    "sic": {
        "destinatario": "SUPERINTENDENCIA DE INDUSTRIA Y COMERCIO – DELEGATURA PARA LA PROTECCIÓN DE LA COMPETENCIA",
        "asunto": "Queja por posible colusión en contratación pública",
        "solicitud": "Que, en ejercicio de sus funciones de protección de la libre competencia (Ley 1340 de 2009 y art. 47 "
                     "numeral 9 del Decreto 2153 de 1992), verifique si entre los oferentes de los procesos descritos hubo "
                     "acuerdos para alterar la competencia y, si encuentra mérito, adelante la investigación correspondiente.",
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
