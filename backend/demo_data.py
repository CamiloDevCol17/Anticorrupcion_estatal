"""
demo_data.py — Genera contratos sintéticos con formato SECOP II (jbjy-vk9h)
y anomalías plantadas a propósito. Sirve para:
  * probar el motor sin conexión a datos.gov.co,
  * pruebas automáticas (cada regla debe encontrar su caso plantado),
  * medir rendimiento con volúmenes grandes (p. ej. 200.000 contratos).

Los datos son ficticios: ninguna entidad, persona ni NIT corresponde a uno real.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from typing import Any

DEPTOS = {
    "Antioquia": ["Medellín", "Envigado", "Rionegro"],
    "Cundinamarca": ["Soacha", "Zipaquirá", "Facatativá"],
    "Valle del Cauca": ["Cali", "Palmira", "Buga"],
    "Santander": ["Bucaramanga", "Floridablanca", "Girón"],
    "Nariño": ["Pasto", "Ipiales", "Tumaco"],
}
MODALIDADES = [
    ("Contratación directa", 0.55),
    ("Mínima cuantía", 0.2),
    ("Selección Abreviada de Menor Cuantía", 0.12),
    ("Licitación pública", 0.08),
    ("Concurso de méritos abiertos", 0.05),
]
OBJETOS = [
    "Prestación de servicios profesionales para apoyar la gestión de la secretaría de planeación municipal",
    "Suministro de elementos de papelería y útiles de oficina para las dependencias de la entidad",
    "Mantenimiento preventivo y correctivo de vehículos del parque automotor de la entidad",
    "Construcción de placa huella en la vereda {v} del municipio",
    "Adquisición de equipos de cómputo para las instituciones educativas del municipio",
    "Prestación de servicios de apoyo a la gestión en actividades de archivo y gestión documental",
]


def _modalidad(rng: random.Random) -> str:
    x, acc = rng.random(), 0.0
    for m, p in MODALIDADES:
        acc += p
        if x <= acc:
            return m
    return MODALIDADES[0][0]


def _record(i: int, rng: random.Random, start: date, days: int, **over: Any) -> dict[str, Any]:
    depto = rng.choice(list(DEPTOS))
    ciudad = rng.choice(DEPTOS[depto])
    firma = start + timedelta(days=rng.randrange(days))
    while firma.weekday() >= 5:  # firmas normales en días hábiles
        firma -= timedelta(days=1)
    dur = rng.choice([30, 60, 90, 120, 180, 270])
    inicio = firma + timedelta(days=rng.randrange(0, 10))
    persona_natural = rng.random() < 0.6
    doc = str(rng.randrange(10_000_000, 99_999_999) if persona_natural else rng.randrange(800_000_000, 999_999_999))
    valor = round(rng.lognormvariate(17.2, 0.9), -3)  # mediana ~30 M COP
    rec = {
        "id_contrato": f"CO1.PCCNTR.{1_000_000 + i}",
        "referencia_del_contrato": f"REF-{i}",
        "nombre_entidad": f"ALCALDÍA DE {ciudad.upper()}",
        "nit_entidad": str(890_000_000 + sum(map(ord, ciudad))),
        "departamento": depto,
        "ciudad": ciudad,
        "orden": "Territorial",
        "proveedor_adjudicado": f"{'CONTRATISTA' if persona_natural else 'EMPRESA'} DEMO {doc[-5:]}",
        "documento_proveedor": doc,
        "tipodocproveedor": "Cédula de Ciudadanía" if persona_natural else "NIT",
        "valor_del_contrato": str(valor),
        "valor_pagado": str(round(valor * rng.uniform(0, 1), -3)),
        "fecha_de_firma": f"{firma.isoformat()}T00:00:00.000",
        "fecha_de_inicio_del_contrato": f"{inicio.isoformat()}T00:00:00.000",
        "fecha_de_fin_del_contrato": f"{(inicio + timedelta(days=dur)).isoformat()}T00:00:00.000",
        "duraci_n_del_contrato": f"{dur} Dia(s)",
        "modalidad_de_contratacion": _modalidad(rng),
        "tipo_de_contrato": "Prestación de servicios" if persona_natural else rng.choice(["Suministros", "Obra", "Compraventa"]),
        "objeto_del_contrato": rng.choice(OBJETOS).format(v=rng.randrange(1, 50)) + f" No. {i}",
        "estado_contrato": rng.choice(["En ejecución", "Modificado", "Cerrado", "Activo"]),
        "dias_adicionados": "0",
        "habilita_pago_adelantado": "No",
        "valor_de_pago_adelantado": "0",
        "proceso_de_compra": f"CO1.BDOS.{2_000_000 + i}",
        "domicilio_representante_legal": f"{ciudad}, {depto}",
        "identificaci_n_representante_legal": doc if persona_natural else str(rng.randrange(10_000_000, 99_999_999)),
        "nombre_representante_legal": f"REPRESENTANTE {i}",
        "justificacion_modalidad_de": "Prestación de servicios profesionales y de apoyo a la gestión",
        "urlproceso": {"url": f"https://community.secop.gov.co/Public/Tendering/OpportunityDetail/Index?noticeUID=CO1.NTC.{i}"},
    }
    rec.update(over)
    return rec


def generate(n: int = 2000, seed: int = 7, start: date = date(2025, 11, 1), days: int = 120) -> list[dict[str, Any]]:
    """Genera `n` contratos normales + casos anómalos plantados (ids 'ANOM-*')."""
    rng = random.Random(seed)
    recs = [_record(i, rng, start, days) for i in range(n)]
    base = dict(departamento="Antioquia", ciudad="Medellín", nombre_entidad="ALCALDÍA DE MEDELLÍN")

    def anom(tag: str, k: int = 0, **over: Any) -> dict[str, Any]:
        r = _record(900_000 + len(recs), rng, start, days, **base)
        r.update(over)
        r["id_contrato"] = f"ANOM-{tag}-{k}"
        return r

    # R1: 5 contratos de mínima cuantía al mismo proveedor en 12 días
    for k in range(5):
        recs.append(anom("R1", k, modalidad_de_contratacion="Mínima cuantía", documento_proveedor="900111222",
                         tipodocproveedor="NIT", proveedor_adjudicado="SUMINISTROS FRACCION SAS",
                         fecha_de_firma=f"{(start + timedelta(days=3 + 3 * k)).isoformat()}T00:00:00.000"))
    # R2 + R7: contratación directa gigantesca
    recs.append(anom("R2", valor_del_contrato="4800000000", modalidad_de_contratacion="Contratación directa"))
    # R3: firma en domingo
    sunday = start + timedelta(days=(6 - start.weekday()) % 7)
    recs.append(anom("R3", fecha_de_firma=f"{sunday.isoformat()}T00:00:00.000"))
    # R5: inicio 60 días antes de la firma
    f = start + timedelta(days=80)
    recs.append(anom("R5", fecha_de_firma=f"{f.isoformat()}T00:00:00.000",
                     fecha_de_inicio_del_contrato=f"{(f - timedelta(days=60)).isoformat()}T00:00:00.000"))
    # R8: adición de 300 días
    recs.append(anom("R8", dias_adicionados="300"))
    # R10: objeto genérico y caro
    recs.append(anom("R10", objeto_del_contrato="Apoyo", valor_del_contrato="85000000"))
    # R12: 400 M en 7 días
    recs.append(anom("R12", valor_del_contrato="400000000", duraci_n_del_contrato="7 Dia(s)"))
    # R16: pagado más que el valor
    recs.append(anom("R16", valor_del_contrato="20000000", valor_pagado="35000000"))
    # R17: dos empresas con el mismo representante legal en la misma entidad
    for k, nit in enumerate(("901000001", "901000002")):
        recs.append(anom("R17", k, documento_proveedor=nit, tipodocproveedor="NIT",
                         proveedor_adjudicado=f"EMPRESA HERMANA {k} SAS",
                         identificaci_n_representante_legal="71555444", nombre_representante_legal="JUAN FICTICIO"))
    # R18: persona natural con 4 contratos simultáneos en distintas entidades
    for k, ent in enumerate(("ALCALDÍA DE CALI", "ALCALDÍA DE PASTO", "ALCALDÍA DE BUGA", "ALCALDÍA DE GIRÓN")):
        s = start + timedelta(days=10 + k)
        recs.append(anom("R18", k, nombre_entidad=ent, documento_proveedor="1088777666", tipo_de_contrato="Prestación de servicios",
                         tipodocproveedor="Cédula de Ciudadanía", proveedor_adjudicado="PERSONA MULTICONTRATO",
                         fecha_de_inicio_del_contrato=f"{s.isoformat()}T00:00:00.000",
                         fecha_de_fin_del_contrato=f"{(s + timedelta(days=150)).isoformat()}T00:00:00.000",
                         fecha_de_firma=f"{s.isoformat()}T00:00:00.000"))
    # R19: contratación directa en Ley de Garantías 2026
    recs.append(anom("R19", modalidad_de_contratacion="Contratación directa",
                     fecha_de_firma="2026-03-10T00:00:00.000", justificacion_modalidad_de="Servicios profesionales"))
    # R20: mismo objeto (no prestación de servicios), 3 proveedores en 20 días
    for k in range(3):
        recs.append(anom("R20", k, modalidad_de_contratacion="Mínima cuantía", tipo_de_contrato="Suministros",
                         objeto_del_contrato="Suministro de refrigerios para eventos institucionales de la alcaldía",
                         documento_proveedor=f"90200000{k}",
                         fecha_de_firma=f"{(start + timedelta(days=40 + 7 * k)).isoformat()}T00:00:00.000"))
    # R13: domicilio en otra región
    recs.append(anom("R13", domicilio_representante_legal="Riohacha, La Guajira", valor_del_contrato="90000000"))
    return recs
