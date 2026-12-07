"""
irregularity_engine.py — Motor automático de detección de irregularidades.

Diseño pensado para analizar cientos de miles de contratos sin intervención:
  * Trabaja sobre columnas normalizadas (ver db.py), sin parsear raw_json.
  * Cada regla recorre la base en streaming (cursor) y agrupa en SQL cuando
    puede, así la memoria no crece con el tamaño del dataset.
  * Estadística robusta (mediana / MAD sobre log10 del valor) en lugar de
    media + 3σ, que se distorsiona justamente por los valores atípicos.
  * El puntaje combina alertas con rendimientos decrecientes:
        score = 100 · (1 − Π (1 − sᵢ/100))
    así un contrato con muchas alertas leves no supera a uno con una crítica,
    y el puntaje nunca pasa de 100.
  * Prioridad de revisión = score × log10(valor): primero lo riesgoso Y caro.
  * Las reglas se pueden activar/desactivar o recalibrar con un JSON
    (variable de entorno VIGIA_RULES_CONFIG) sin tocar código.
"""

from __future__ import annotations

import itertools
import json
import math
import os
import sqlite3
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

import db
import legal

# ---------------------------------------------------------------------------
# Catálogo de reglas
# ---------------------------------------------------------------------------

RULES: dict[str, dict[str, Any]] = {
    "R1_FRACCIONAMIENTO": {
        "nombre": "Fraccionamiento de contratos",
        "descripcion": "Mismo proveedor y entidad con 4 o más contratos de mínima cuantía/directa en 30 días.",
        "requiere": None,
    },
    "R2_VALOR_ATIPICO_DIRECTA": {
        "nombre": "Valor atípico en contratación directa",
        "descripcion": "Contratación directa por encima del percentil 95 o de $500 millones.",
        "requiere": None,
    },
    "R3_FIRMA_FIN_SEMANA": {
        "nombre": "Firma en fin de semana",
        "descripcion": "Contrato firmado sábado o domingo.",
        "requiere": None,
    },
    "R4_CONCENTRACION_PROVEEDOR": {
        "nombre": "Concentración en un proveedor",
        "descripcion": "Proveedor con más de 5 contratos en la entidad o con 40% o más del valor contratado por ella.",
        "requiere": None,
    },
    "R5_ANOMALIA_FECHAS": {
        "nombre": "Anomalía de fechas",
        "descripcion": "Inicio de ejecución anterior a la firma, o fin anterior al inicio.",
        "requiere": None,
    },
    "R6_VALOR_REDONDO": {
        "nombre": "Valor redondo",
        "descripcion": "Contrato de más de $50 millones con valor exacto en millones.",
        "requiere": None,
    },
    "R7_VALOR_ATIPICO_ESTADISTICO": {
        "nombre": "Valor atípico estadístico",
        "descripcion": "Valor muy por encima de lo normal para su modalidad y departamento (z robusto > 3,5).",
        "requiere": None,
    },
    "R8_ADICION_TIEMPO": {
        "nombre": "Adición de tiempo excesiva",
        "descripcion": "Más de 90 días adicionados o adición mayor que el plazo original.",
        "requiere": None,
    },
    "R9_PAGO_ADELANTADO": {
        "nombre": "Pago anticipado",
        "descripcion": "El contrato habilita anticipo o pago adelantado.",
        "requiere": None,
    },
    "R10_OBJETO_GENERICO": {
        "nombre": "Objeto genérico",
        "descripcion": "Objeto de menos de 30 caracteres para más de $10 millones, u objeto vago («apoyo a la gestión» sin detalle) para más de $100 millones.",
        "requiere": None,
    },
    "R11_CARRUSEL_CONTRATACION": {
        "nombre": "Carrusel de contratación directa",
        "descripcion": "Proveedor con contratos directos en 5 o más entidades distintas.",
        "requiere": None,
    },
    "R12_EJECUCION_CORTA_VALOR_ALTO": {
        "nombre": "Ejecución corta con valor alto",
        "descripcion": "Más de $100 millones en menos de 30 días (o más de $50 millones en menos de 15).",
        "requiere": None,
    },
    "R13_DESAJUSTE_GEOGRAFICO": {
        "nombre": "Desajuste geográfico",
        "descripcion": "El domicilio del representante legal no coincide con la región de la entidad.",
        "requiere": None,
    },
    "R14_EMPRESA_NUEVA": {
        "nombre": "Empresa recién creada",
        "descripcion": "Empresa matriculada menos de 12 meses antes del contrato.",
        "requiere": "proveedores_enriquecidos",
    },
    "R15_VENTANA_LICITACION_CORTA": {
        "nombre": "Ventana de licitación corta",
        "descripcion": "Tres días o menos entre la publicación y el cierre del proceso (en mínima cuantía, cierre el mismo día).",
        "requiere": "procesos",
    },
    "R15_OFERENTE_UNICO": {
        "nombre": "Oferente único",
        "descripcion": "Un solo oferente en un proceso competitivo (permitido por la ley; indicio de poca competencia).",
        "requiere": "procesos",
    },
    "R16_PAGO_EXCEDE_VALOR": {
        "nombre": "Pagos mayores al valor del contrato",
        "descripcion": "El valor pagado supera el valor del contrato.",
        "requiere": None,
    },
    "R17_REPRESENTANTE_COMPARTIDO": {
        "nombre": "Representante legal compartido",
        "descripcion": "Proveedores distintos con el mismo representante legal contratando con la misma entidad.",
        "requiere": None,
    },
    "R18_CONTRATOS_SIMULTANEOS": {
        "nombre": "Contratos simultáneos de persona natural",
        "descripcion": "Persona natural con 3 o más contratos cuyas ejecuciones se traslapan.",
        "requiere": None,
    },
    "R19_LEY_GARANTIAS": {
        "nombre": "Contratación directa en Ley de Garantías",
        "descripcion": "Contratación directa (incluido régimen especial e interadministrativos) firmada en los 4 meses previos a la elección presidencial (art. 33 Ley 996 de 2005), sin una excepción legal visible.",
        "requiere": None,
    },
    "R20_OBJETO_REPETIDO": {
        "nombre": "Objeto repetido en ráfaga",
        "descripcion": "Misma entidad con 3 o más contratos de objeto idéntico en 60 días (fraccionamiento por objeto).",
        "requiere": None,
    },
    "R21_SANCIONADO_DESTITUCION": {
        "nombre": "Contratista con sanción disciplinaria",
        "descripcion": "El documento del contratista o de su representante legal aparece en el SIRI de la Procuraduría con destitución o inhabilidad vigente al firmar (Ley 80, art. 8 num. 1 lit. d).",
        "requiere": "registros",
    },
    "R22_MULTAS_REITERADAS": {
        "nombre": "Multas reiteradas del contratista",
        "descripcion": "El contratista tiene 2 o más multas o sanciones publicadas en SECOP en los 3 años previos a la firma (Ley 1474, art. 90: 5 o más inhabilitan).",
        "requiere": "registros",
    },
    "R23_CONVENIO_PERIODO_ELECTORAL": {
        "nombre": "Convenio interadministrativo en periodo electoral",
        "descripcion": "Entidad territorial que celebra un contrato o convenio interadministrativo con recursos en los 4 meses previos a una elección (parágrafo del art. 38 Ley 996 de 2005).",
        "requiere": None,
    },
}

DEFAULT_CONFIG: dict[str, Any] = {
    "rules": {},  # {"R3_FIRMA_FIN_SEMANA": {"enabled": false, "score_factor": 0.5}}
    # Periodos de restricción de contratación directa (Ley 996 de 2005, art. 33):
    # cuatro meses antes de la elección presidencial y hasta la segunda vuelta.
    "ley_garantias": [
        {"desde": "2018-01-27", "hasta": "2018-06-17", "eleccion": "Presidencial 2018"},
        {"desde": "2022-01-29", "hasta": "2022-06-19", "eleccion": "Presidencial 2022"},
        {"desde": "2026-01-31", "hasta": "2026-06-21", "eleccion": "Presidencial 2026"},
    ],
    # Parágrafo del art. 38 de la Ley 996 de 2005: los cuatro meses anteriores a CUALQUIER elección
    # (Congreso + Presidencia, o autoridades locales). Fechas de la Registraduría; las de 2025-2026
    # coinciden con la Circular Externa 006 de 2025 de Colombia Compra Eficiente.
    "ley_garantias_convenios": [
        {"desde": "2017-11-11", "hasta": "2018-06-17", "eleccion": "Congreso y Presidencia 2018"},
        {"desde": "2019-06-27", "hasta": "2019-10-27", "eleccion": "Autoridades locales 2019"},
        {"desde": "2021-11-13", "hasta": "2022-06-19", "eleccion": "Congreso y Presidencia 2022"},
        {"desde": "2023-06-29", "hasta": "2023-10-29", "eleccion": "Autoridades locales 2023"},
        {"desde": "2025-11-08", "hasta": "2026-06-21", "eleccion": "Congreso y Presidencia 2026"},
    ],
    "umbral_directa_alto": 500_000_000,
}

DIRECTA = ("contratación directa", "contratacion directa", "contratación directa (con ofertas)")
# Régimen especial sin ofertas: contratación directa de entidades con régimen propio (EICE, ESE,
# universidades...). La Ley de Garantías también las cobija (Circular CCE 006 de 2025).
REGIMEN_ESPECIAL = ("contratación régimen especial", "contratacion regimen especial")
MINIMA = ("mínima cuantía", "minima cuantia")

# Objeto vago: si al quitar estas palabras genéricas quedan menos de 3 palabras con contenido,
# el objeto no dice qué se va a hacer («prestación de servicios de apoyo a la gestión de la entidad»).
_PALABRAS_GENERICAS = set("""
prestacion prestar servicio servicios profesional profesionales apoyo apoyar apoyando gestion gestiones entidad
actividad actividades para de del la las el los en y a al con que se sus su por o u e como segun mediante
requiera requieran requeridas requeridos requerido necesidad necesidades institucional institucionales
administrativa administrativo administrativas administrativos area areas dependencia dependencias oficina
oficinas secretaria despacho municipio municipal departamento departamental alcaldia gobernacion distrito
distrital desarrollo diferentes demas toda todas todo todos proceso procesos misional misionales
fortalecimiento fortalecer acompanamiento acompanar asesoria asesorar contratar contratacion persona natural
juridica idonea idoneo objeto contrato cumplimiento funciones general generales asistencial asistencia tecnica
tecnico tecnicos operativo operativa calificada calificado especializado especializada brindar realizar
ejecutar ejecucion labores tareas nivel no
""".split())


def objeto_vago(objeto: str | None) -> bool:
    palabras = [w for w in db.normalize_text(objeto or "").replace(",", " ").replace(".", " ").split() if len(w) > 2]
    if len(palabras) < 4:
        return False  # los objetos muy cortos los cubre la otra condición de R10
    especificas = {w for w in palabras if w not in _PALABRAS_GENERICAS and not w.isdigit()}
    return len(especificas) < 3


# Excepciones del art. 33 de la Ley 996 de 2005 que se reconocen en la justificación de SECOP.
_EXCEPCION_GARANTIAS = ("defensa", "seguridad nacional", "reserva", "credito publico", "emprestito",
                        "emergencia", "desastre", "calamidad", "reconstruccion", "cooperacion", "organismos internacionales")
_ENTIDAD_SANITARIA = ("HOSPITAL", "E.S.E", "ESE ", " ESE", "EMPRESA SOCIAL DEL ESTADO", "CLINICA", "CLÍNICA",
                      "CENTRO DE SALUD", "SANITARI", "INSTITUTO NACIONAL DE CANCEROLOGIA", "INSTITUTO NACIONAL DE SALUD")


def _es_sanitaria(nombre_entidad: str | None) -> bool:
    n = f" {(nombre_entidad or '').upper()} "
    return any(k in n for k in _ENTIDAD_SANITARIA)
LEVELS = (("critico", 60), ("alto", 35), ("medio", 15), ("bajo", 0))


def risk_level(score: float) -> str:
    for name, threshold in LEVELS:
        if score >= threshold:
            return name
    return "bajo"


def combine_scores(scores: list[int]) -> float:
    remaining = 1.0
    for s in scores:
        remaining *= 1 - min(max(s, 0), 100) / 100
    return round(100 * (1 - remaining), 1)


def _d(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _money(v: float | None) -> str:
    return f"${(v or 0):,.0f}".replace(",", ".")


def _is_in(modalidad: str | None, options: tuple[str, ...]) -> bool:
    return (modalidad or "").strip().lower() in options


def analizar_desde_consola(db_path: Path | str | None = None, reglas: tuple[str, ...] = ()) -> dict[str, Any]:
    """Vuelve a analizar la base desde la línea de comandos (no hace falta el servidor) e imprime
    el resultado, con el conteo de las reglas indicadas."""
    print("🔎 Analizando de nuevo todos los contratos (no hace falta el servidor)…", flush=True)
    r = IrregularityEngine(db_path).run_full_scan()
    if r.get("status") != "ok":
        print(f"⚠️  {r.get('message', 'No se pudo analizar.')}")
        return r
    print(f"✅ Análisis listo en {r['time_seconds']} s: {r['total_alerts']:,} alertas en "
          f"{r['contracts_with_alerts']:,} de {r['total_scanned']:,} contratos.")
    if reglas:
        motor = IrregularityEngine(db_path)
        with motor.connection() as conn:
            conteo = dict(conn.execute(
                f"SELECT rule_id, COUNT(*) FROM alertas WHERE rule_id IN ({','.join('?' * len(reglas))}) GROUP BY rule_id",
                reglas).fetchall())
        r["por_tipo"] = {rid: conteo.get(rid, 0) for rid in reglas}
        for rid in reglas:
            print(f"   {RULES[rid]['nombre']} ({rid.split('_')[0]}): {r['por_tipo'][rid]:,}")
    print("   Si el dashboard está abierto, recarga la página para verlas.")
    return r


def sin_convocatoria(modalidad: str | None) -> bool:
    """Contratación directa o de régimen especial: no hay convocatoria pública, así que no hay
    ventana de ofertas ni oferentes que medir (R15 no aplica)."""
    return _is_in(modalidad, DIRECTA) or (modalidad or "").strip().lower().startswith(("contratación régimen", "contratacion regimen"))


def load_config() -> dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    path = os.environ.get("VIGIA_RULES_CONFIG")
    if path and Path(path).exists():
        user = json.loads(Path(path).read_text(encoding="utf-8"))
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


# ---------------------------------------------------------------------------
# Motor
# ---------------------------------------------------------------------------

Alert = dict[str, Any]


class IrregularityEngine:
    def __init__(self, db_path: Path | str | None = None, config: dict[str, Any] | None = None):
        self.db_path = str(db_path or db.resolve_db_path())
        self.config = config or load_config()
        self.context: dict[str, Any] = {}
        self._lock = threading.Lock()
        self.progress: dict[str, Any] = {"running": False}
        with self.connection() as conn:
            db.init_schema(conn)
            self._ensure_tables(conn)

    # -- infraestructura -------------------------------------------------

    def get_connection(self) -> sqlite3.Connection:
        return db.connect(self.db_path)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = self.get_connection()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _ensure_tables(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS alertas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                id_contrato TEXT NOT NULL,
                rule_id TEXT NOT NULL,
                severity TEXT NOT NULL,
                score INTEGER NOT NULL,
                description TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS risk_scores (
                id_contrato TEXT PRIMARY KEY,
                total_score REAL NOT NULL,
                risk_level TEXT NOT NULL,
                alert_count INTEGER NOT NULL,
                updated_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS scan_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                total_scanned INTEGER,
                total_alerts INTEGER,
                contracts_with_alerts INTEGER,
                time_seconds REAL,
                status TEXT,
                error TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_alertas_id_contrato ON alertas(id_contrato);
            CREATE INDEX IF NOT EXISTS idx_alertas_rule ON alertas(rule_id);
            CREATE INDEX IF NOT EXISTS idx_risk_score ON risk_scores(total_score DESC);
            CREATE INDEX IF NOT EXISTS idx_risk_level ON risk_scores(risk_level);
            """
        )
        cols = {r[1] for r in conn.execute("PRAGMA table_info(risk_scores)")}
        if "priority" not in cols:
            conn.execute("ALTER TABLE risk_scores ADD COLUMN priority REAL DEFAULT 0")
        if "rules" not in cols:
            conn.execute("ALTER TABLE risk_scores ADD COLUMN rules TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_risk_priority ON risk_scores(priority DESC)")
        conn.commit()

    def _rule_enabled(self, rule_id: str) -> bool:
        return self.config.get("rules", {}).get(rule_id, {}).get("enabled", True)

    def _alert(self, id_c: str, rule_id: str, severity: str, score: int, description: str) -> Alert:
        factor = self.config.get("rules", {}).get(rule_id, {}).get("score_factor", 1.0)
        return {
            "id_contrato": id_c,
            "rule_id": rule_id,
            "severity": severity,
            "score": int(round(score * factor)),
            "description": description,
        }

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone() is not None

    @staticmethod
    def _stream(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> Iterator[sqlite3.Row]:
        cur = conn.execute(sql, params)
        while True:
            rows = cur.fetchmany(5000)
            if not rows:
                return
            yield from rows

    # -- contexto estadístico ----------------------------------------------

    def _compute_context(self, conn: sqlite3.Connection) -> None:
        # p95 de contratación directa
        n = conn.execute(
            f"SELECT COUNT(*) FROM contratos WHERE lower(modalidad_de_contratacion) IN ({','.join('?'*len(DIRECTA))}) AND valor_del_contrato > 0",
            DIRECTA,
        ).fetchone()[0]
        if n:
            row = conn.execute(
                f"""SELECT valor_del_contrato FROM contratos
                    WHERE lower(modalidad_de_contratacion) IN ({','.join('?'*len(DIRECTA))}) AND valor_del_contrato > 0
                    ORDER BY valor_del_contrato LIMIT 1 OFFSET ?""",
                (*DIRECTA, min(n - 1, int(n * 0.95))),
            ).fetchone()
            self.context["p95_directa"] = row[0]
        else:
            self.context["p95_directa"] = float("inf")

        # Mediana y MAD de log10(valor) por modalidad + departamento
        stats: dict[tuple, dict[str, float]] = {}
        rows = self._stream(
            conn,
            """SELECT modalidad_de_contratacion, departamento, valor_del_contrato FROM contratos
               WHERE valor_del_contrato > 0
               ORDER BY modalidad_de_contratacion, departamento, valor_del_contrato""",
        )
        for key, group in itertools.groupby(rows, key=lambda r: (r[0], r[1])):
            logs = [math.log10(r[2]) for r in group]
            if len(logs) < 30:
                continue
            med = _median(logs)
            mad = _median(sorted(abs(x - med) for x in logs))
            stats[key] = {"median": med, "mad": mad, "n": len(logs)}
        self.context["robust_stats"] = stats

    # -- reglas ------------------------------------------------------------

    def _check_rule_1(self, conn):
        alerts: dict[str, Alert] = {}
        rows = self._stream(
            conn,
            f"""SELECT id_contrato, nombre_entidad,
                       proveedor_key AS prov,
                       proveedor_adjudicado, substr(fecha_de_firma,1,10) AS f, valor_del_contrato
                FROM contratos
                WHERE lower(modalidad_de_contratacion) IN ({','.join('?'*(len(DIRECTA)+len(MINIMA)))})
                  AND fecha_de_firma IS NOT NULL AND proveedor_key IS NOT NULL
                ORDER BY nombre_entidad, prov, f""",
            DIRECTA + MINIMA,
        )
        for _, group in itertools.groupby(rows, key=lambda r: (r["nombre_entidad"], r["prov"])):
            contracts = [(r, _d(r["f"])) for r in group]
            contracts = [c for c in contracts if c[1]]
            if len(contracts) < 4:
                continue
            j = 0
            for i in range(len(contracts)):
                j = max(j, i)
                while j + 1 < len(contracts) and (contracts[j + 1][1] - contracts[i][1]).days <= 30:
                    j += 1
                window = contracts[i : j + 1]
                if len(window) >= 4:
                    total = sum((c[0]["valor_del_contrato"] or 0) for c in window)
                    for c, _ in window:
                        alerts.setdefault(
                            c["id_contrato"],
                            self._alert(
                                c["id_contrato"], "R1_FRACCIONAMIENTO", "alta", 20,
                                f"Posible fraccionamiento: {len(window)} contratos con {c['proveedor_adjudicado']} "
                                f"en 30 días por un total de {_money(total)}.",
                            ),
                        )
        return list(alerts.values())

    def _check_rule_2(self, conn):
        p95 = self.context.get("p95_directa", float("inf"))
        high = self.config.get("umbral_directa_alto", 500_000_000)
        out = []
        for r in self._stream(
            conn,
            f"""SELECT id_contrato, valor_del_contrato FROM contratos
                WHERE lower(modalidad_de_contratacion) IN ({','.join('?'*len(DIRECTA))}) AND valor_del_contrato > ?""",
            (*DIRECTA, min(p95, high)),
        ):
            v = r["valor_del_contrato"]
            if v > high:
                out.append(self._alert(r[0], "R2_VALOR_ATIPICO_DIRECTA", "alta", 20, f"Contratación directa por valor muy alto: {_money(v)}."))
            else:
                out.append(self._alert(r[0], "R2_VALOR_ATIPICO_DIRECTA", "media", 10, f"Contratación directa por encima del percentil 95 ({_money(p95)}): {_money(v)}."))
        return out

    def _check_rule_3(self, conn):
        return [
            self._alert(r[0], "R3_FIRMA_FIN_SEMANA", "baja", 5, "Contrato firmado en fin de semana.")
            for r in self._stream(
                conn,
                "SELECT id_contrato FROM contratos WHERE fecha_de_firma IS NOT NULL AND strftime('%w', substr(fecha_de_firma,1,10)) IN ('0','6')",
            )
        ]

    def _check_rule_4(self, conn):
        out = []
        for r in self._stream(
            conn,
            """
            SELECT * FROM (
                SELECT id_contrato, proveedor_adjudicado,
                       COUNT(*) OVER w AS n,
                       SUM(COALESCE(valor_del_contrato,0)) OVER w AS v,
                       COUNT(*) OVER (PARTITION BY nombre_entidad) AS n_ent,
                       SUM(COALESCE(valor_del_contrato,0)) OVER (PARTITION BY nombre_entidad) AS v_ent
                FROM contratos
                WHERE proveedor_key IS NOT NULL
                WINDOW w AS (PARTITION BY nombre_entidad, proveedor_key)
            )
            WHERE n > 5 OR (n_ent >= 10 AND n >= 3 AND v_ent > 0 AND v * 1.0 / v_ent >= 0.4)
            """,
        ):
            share = (r["v"] / r["v_ent"]) if r["v_ent"] else 0
            if r["n"] > 10 or share >= 0.4:
                sev, score = "alta", 15
            else:
                sev, score = "media", 10
            out.append(self._alert(
                r[0], "R4_CONCENTRACION_PROVEEDOR", sev, score,
                f"Concentración: {r['proveedor_adjudicado']} tiene {r['n']} contratos con la entidad "
                f"({share:.0%} del valor contratado por ella).",
            ))
        return out

    def _check_rule_5(self, conn):
        out = []
        for r in self._stream(
            conn,
            """SELECT id_contrato, substr(fecha_de_firma,1,10) f, fecha_inicio, fecha_fin FROM contratos
               WHERE fecha_inicio IS NOT NULL AND (fecha_inicio < substr(fecha_de_firma,1,10) OR (fecha_fin IS NOT NULL AND fecha_fin < fecha_inicio))""",
        ):
            if r["fecha_fin"] and r["fecha_fin"] < r["fecha_inicio"]:
                out.append(self._alert(r[0], "R5_ANOMALIA_FECHAS", "alta", 15, f"La fecha de fin ({r['fecha_fin']}) es anterior a la de inicio ({r['fecha_inicio']})."))
            else:
                gap = (_d(r["f"]) - _d(r["fecha_inicio"])).days if _d(r["f"]) and _d(r["fecha_inicio"]) else 0
                sev, score = ("critica", 25) if gap > 30 else ("alta", 15)
                out.append(self._alert(r[0], "R5_ANOMALIA_FECHAS", sev, score, f"Inicio de ejecución {gap} días antes de la firma (posible hecho cumplido)."))
        return out

    def _check_rule_6(self, conn):
        return [
            self._alert(r[0], "R6_VALOR_REDONDO", "baja", 5, f"Valor sospechosamente redondo: {_money(r[1])}.")
            for r in self._stream(
                conn,
                "SELECT id_contrato, valor_del_contrato FROM contratos WHERE valor_del_contrato > 50000000 AND CAST(valor_del_contrato AS INTEGER) % 1000000 = 0",
            )
        ]

    def _check_rule_7(self, conn):
        stats = self.context.get("robust_stats", {})
        out = []
        for r in self._stream(
            conn,
            "SELECT id_contrato, modalidad_de_contratacion, departamento, valor_del_contrato FROM contratos WHERE valor_del_contrato > 0",
        ):
            s = stats.get((r[1], r[2]))
            if not s or s["mad"] <= 0:
                continue
            z = 0.6745 * (math.log10(r[3]) - s["median"]) / s["mad"]
            if z > 3.5:
                sev, score = ("alta", 20) if z > 5 else ("media", 15)
                out.append(self._alert(
                    r[0], "R7_VALOR_ATIPICO_ESTADISTICO", sev, score,
                    f"Valor {_money(r[3])} es {10 ** (math.log10(r[3]) - s['median']):,.0f}× la mediana de su grupo "
                    f"(z robusto {z:.1f}, n={s['n']}).",
                ))
        return out

    def _check_rule_8(self, conn):
        out = []
        for r in self._stream(
            conn,
            "SELECT id_contrato, dias_adicionados, duracion_dias FROM contratos WHERE dias_adicionados > 90 OR (dias_adicionados > 30 AND duracion_dias > 0 AND dias_adicionados > duracion_dias)",
        ):
            add, dur = r[1], r[2] or 0
            if add > 180 or (dur and add > dur):
                extra = f" (plazo original {dur} días)" if dur else ""
                out.append(self._alert(r[0], "R8_ADICION_TIEMPO", "alta", 15, f"Adición de tiempo excesiva: {add} días{extra}."))
            else:
                out.append(self._alert(r[0], "R8_ADICION_TIEMPO", "media", 10, f"Adición de tiempo considerable: {add} días."))
        return out

    def _check_rule_9(self, conn):
        return [
            self._alert(r[0], "R9_PAGO_ADELANTADO", "baja", 5, "El contrato contempla anticipo o pago adelantado.")
            for r in self._stream(conn, "SELECT id_contrato FROM contratos WHERE pago_adelantado = 1")
        ]

    def _check_rule_10(self, conn):
        out = []
        for r in self._stream(
            conn,
            """SELECT id_contrato, valor_del_contrato, objeto_del_contrato FROM contratos
               WHERE objeto_del_contrato IS NOT NULL
                 AND ((valor_del_contrato > 10000000 AND length(trim(objeto_del_contrato)) < 30)
                      OR (valor_del_contrato > 100000000 AND length(trim(objeto_del_contrato)) < 400))""",
        ):
            obj = r["objeto_del_contrato"]
            if len(obj.strip()) < 30:
                out.append(self._alert(r[0], "R10_OBJETO_GENERICO", "alta", 20, f"Objeto demasiado genérico ('{obj}') para un valor de {_money(r[1])}."))
            elif objeto_vago(obj):
                out.append(self._alert(
                    r[0], "R10_OBJETO_GENERICO", "media", 10,
                    f"El objeto no dice qué se va a hacer en concreto ('{obj[:120]}') para un valor de {_money(r[1])}.",
                ))
        return out

    def _check_rule_11(self, conn):
        ph = ",".join("?" * len(DIRECTA))
        out = []
        for r in self._stream(
            conn,
            f"""
            WITH p AS (
                SELECT proveedor_key AS prov, COUNT(DISTINCT nombre_entidad) AS n
                FROM contratos
                WHERE proveedor_key IS NOT NULL AND lower(modalidad_de_contratacion) IN ({ph})
                GROUP BY proveedor_key HAVING n >= 5
            )
            SELECT c.id_contrato, p.n FROM p JOIN contratos c ON c.proveedor_key = p.prov
            WHERE lower(c.modalidad_de_contratacion) IN ({ph})
            """,
            DIRECTA + DIRECTA,
        ):
            sev, score = ("alta", 20) if r[1] >= 10 else ("media", 10)
            out.append(self._alert(r[0], "R11_CARRUSEL_CONTRATACION", sev, score, f"El proveedor tiene contratos directos con {r[1]} entidades diferentes."))
        return out

    def _check_rule_12(self, conn):
        out = []
        for r in self._stream(
            conn,
            "SELECT id_contrato, valor_del_contrato, duracion_dias FROM contratos WHERE duracion_dias > 0 AND ((valor_del_contrato > 100000000 AND duracion_dias < 30) OR (valor_del_contrato > 50000000 AND duracion_dias < 15))",
        ):
            out.append(self._alert(r[0], "R12_EJECUCION_CORTA_VALOR_ALTO", "critica", 25, f"Ejecución de solo {r[2]} días para un valor de {_money(r[1])}."))
        return out

    _REGION_ALIASES = {
        "bogota": ["bogota"], "distrito capital": ["bogota"], "antioquia": ["antioquia", "medellin"],
        "valle del cauca": ["valle", "cali"], "santander": ["santander", "bucaramanga"],
        "atlantico": ["atlantico", "barranquilla"], "bolivar": ["bolivar", "cartagena"],
        "narino": ["narino", "pasto"], "cauca": ["cauca", "popayan"], "huila": ["huila", "neiva"],
        "tolima": ["tolima", "ibague"], "meta": ["meta", "villavicencio"], "cordoba": ["cordoba", "monteria"],
        "magdalena": ["magdalena", "santa marta"], "cesar": ["cesar", "valledupar"],
        "norte de santander": ["norte de santander", "cucuta"], "boyaca": ["boyaca", "tunja"],
        "caldas": ["caldas", "manizales"], "risaralda": ["risaralda", "pereira"], "quindio": ["quindio", "armenia"],
        "sucre": ["sucre", "sincelejo"], "la guajira": ["guajira", "riohacha"], "choco": ["choco", "quibdo"],
        "caqueta": ["caqueta", "florencia"], "casanare": ["casanare", "yopal"], "arauca": ["arauca"],
        "putumayo": ["putumayo", "mocoa"], "amazonas": ["amazonas", "leticia"], "guaviare": ["guaviare", "san jose"],
        "vaupes": ["vaupes", "mitu"], "vichada": ["vichada", "puerto carreno"], "guainia": ["guainia", "inirida"],
        "san andres": ["san andres"], "cundinamarca": ["cundinamarca"],
    }

    def _check_rule_13(self, conn):
        out = []
        for r in self._stream(
            conn,
            "SELECT id_contrato, departamento, municipio, domicilio_representante, valor_del_contrato FROM contratos WHERE domicilio_representante IS NOT NULL AND departamento IS NOT NULL",
        ):
            dep = db.normalize_text(r["departamento"])
            dom = db.normalize_text(r["domicilio_representante"])
            mun = db.normalize_text(r["municipio"])
            aliases = [dep]
            for canon, al in self._REGION_ALIASES.items():
                if canon in dep:
                    aliases.extend(al)
                    break
            if mun:
                aliases.append(mun)
            # Proveedores con domicilio en Bogotá contratan en todo el país: no es anómalo per se.
            if any(a and a in dom for a in aliases) or "bogota" in dom:
                continue
            high = (r["valor_del_contrato"] or 0) > 50000000
            out.append(self._alert(
                r[0], "R13_DESAJUSTE_GEOGRAFICO", "media" if high else "baja", 10 if high else 5,
                f"Contratista domiciliado fuera de la región de la entidad ({r['municipio'] or r['departamento']}): '{r['domicilio_representante'][:80]}'.",
            ))
        return out

    def _check_rule_14(self, conn):
        if not self._table_exists(conn, "proveedores_enriquecidos"):
            return []
        out = []
        for r in self._stream(
            conn,
            """SELECT c.id_contrato, substr(c.fecha_de_firma,1,10) f, c.proveedor_adjudicado, p.fecha_matricula
               FROM contratos c JOIN proveedores_enriquecidos p ON c.documento_proveedor = p.documento_proveedor
               WHERE c.fecha_de_firma IS NOT NULL AND p.fecha_matricula IS NOT NULL
                 AND p.fecha_matricula NOT IN ('', 'No encontrado')""",
        ):
            df, dm = _d(r["f"]), _d(r["fecha_matricula"])
            if not df or not dm:
                continue
            meses = (df - dm).days / 30
            # No es ilegal contratar con una empresa nueva (puede acreditar la experiencia de sus socios,
            # Decreto 1082 de 2015 art. 2.2.1.1.1.5.2 num. 2.5): es un indicio para verificar.
            if 0 <= meses < 6:
                out.append(self._alert(r[0], "R14_EMPRESA_NUEVA", "alta", 20, f"'{r['proveedor_adjudicado']}' fue matriculada {int(meses)} meses antes del contrato ({r['fecha_matricula']})."))
            elif 6 <= meses < 12:
                out.append(self._alert(r[0], "R14_EMPRESA_NUEVA", "media", 10, f"'{r['proveedor_adjudicado']}' tenía {int(meses)} meses de existencia al firmar ({r['fecha_matricula']})."))
        return out

    def _check_rule_15(self, conn):
        if not self._table_exists(conn, "procesos"):
            return []
        out = []
        for r in self._stream(
            conn,
            """SELECT c.id_contrato, c.valor_del_contrato, c.modalidad_de_contratacion,
                      p.fecha_publicacion, p.fecha_cierre, p.numero_oferentes
               FROM contratos c JOIN procesos p ON c.proceso_de_compra = p.proceso_de_compra""",
        ):
            modalidad = r["modalidad_de_contratacion"]
            if sin_convocatoria(modalidad):
                continue  # sin convocatoria pública no hay ventana ni oferentes que medir
            minima = _is_in(modalidad, MINIMA)
            dp, dc = _d(r["fecha_publicacion"]), _d(r["fecha_cierre"])
            if dp and dc and dc >= dp:
                dias = (dc - dp).days
                if dias < 1:
                    out.append(self._alert(r[0], "R15_VENTANA_LICITACION_CORTA", "critica" if not minima else "alta", 30 if not minima else 15,
                                           "El proceso se publicó y cerró el mismo día: casi imposible competir."))
                elif dias <= 3 and not minima:
                    # En mínima cuantía la invitación puede durar un día hábil (Decreto 1082, art. 2.2.1.2.1.5.2 num. 3).
                    out.append(self._alert(r[0], "R15_VENTANA_LICITACION_CORTA", "alta", 20, f"Solo {dias} día(s) para presentar ofertas."))
            if r["numero_oferentes"] == 1 and (r["valor_del_contrato"] or 0) > 10000000:
                out.append(self._alert(r[0], "R15_OFERENTE_UNICO", "media", 10,
                                       f"Un solo oferente en proceso competitivo de {_money(r['valor_del_contrato'])} (la ley lo permite; indica poca competencia)."))
        return out

    def _check_rule_16(self, conn):
        return [
            self._alert(
                r[0], "R16_PAGO_EXCEDE_VALOR", "critica", 25,
                f"Se ha pagado {_money(r[2])}, más que el valor del contrato ({_money(r[1])}).",
            )
            for r in self._stream(
                conn,
                "SELECT id_contrato, valor_del_contrato, valor_pagado FROM contratos WHERE valor_del_contrato > 0 AND valor_pagado > valor_del_contrato * 1.01 AND valor_pagado - valor_del_contrato > 1000000",
            )
        ]

    def _check_rule_17(self, conn):
        out = []
        for r in self._stream(
            conn,
            """
            WITH g AS (
                SELECT nombre_entidad, representante_legal_id,
                       COUNT(DISTINCT documento_proveedor) AS n_prov,
                       GROUP_CONCAT(DISTINCT proveedor_adjudicado) AS provs
                FROM contratos
                WHERE representante_legal_id IS NOT NULL AND documento_proveedor IS NOT NULL
                  AND representante_legal_id != documento_proveedor
                  AND length(representante_legal_id) >= 5
                GROUP BY nombre_entidad, representante_legal_id
                HAVING n_prov >= 2
            )
            SELECT c.id_contrato, g.n_prov, g.provs, c.representante_legal_nombre
            FROM g JOIN contratos c ON c.nombre_entidad = g.nombre_entidad AND c.representante_legal_id = g.representante_legal_id
            WHERE c.documento_proveedor IS NOT NULL AND c.representante_legal_id != c.documento_proveedor
            """,
        ):
            provs = (r["provs"] or "")[:160]
            out.append(self._alert(
                r[0], "R17_REPRESENTANTE_COMPARTIDO", "media", 15,
                f"{r['n_prov']} proveedores distintos comparten representante legal "
                f"({r['representante_legal_nombre'] or 'mismo documento'}) en esta entidad: {provs}. "
                "Verificar si compitieron en los mismos procesos.",
            ))
        return out

    def _check_rule_18(self, conn):
        out = []
        rows = self._stream(
            conn,
            """SELECT id_contrato, documento_proveedor, fecha_inicio, fecha_fin, nombre_entidad, proveedor_adjudicado
               FROM contratos
               WHERE documento_proveedor IS NOT NULL AND fecha_inicio IS NOT NULL AND fecha_fin IS NOT NULL
                 AND fecha_fin >= fecha_inicio
                 AND (lower(tipo_doc_proveedor) LIKE '%cedula%' OR lower(tipo_doc_proveedor) LIKE '%cédula%' OR tipo_doc_proveedor = 'CC')
               ORDER BY documento_proveedor, fecha_inicio""",
        )
        for _, group in itertools.groupby(rows, key=lambda r: r["documento_proveedor"]):
            items = list(group)
            if len(items) < 3:
                continue
            for i, a in enumerate(items):
                overlapping = [b for j, b in enumerate(items) if j != i and b["fecha_inicio"] <= a["fecha_fin"] and b["fecha_fin"] >= a["fecha_inicio"]]
                if len(overlapping) >= 2:
                    entidades = {a["nombre_entidad"]} | {b["nombre_entidad"] for b in overlapping}
                    n = len(overlapping) + 1
                    sev, score = ("alta", 20) if n >= 5 else ("media", 10)
                    out.append(self._alert(
                        a["id_contrato"], "R18_CONTRATOS_SIMULTANEOS", sev, score,
                        f"{a['proveedor_adjudicado']} (persona natural) ejecuta {n} contratos a la vez "
                        f"con {len(entidades)} entidad(es).",
                    ))
        return out

    def _check_rule_19(self, conn):
        periods = self.config.get("ley_garantias", [])
        if not periods:
            return []
        mods = DIRECTA + REGIMEN_ESPECIAL
        ph = ",".join("?" * len(mods))
        clauses = " OR ".join("(substr(fecha_de_firma,1,10) BETWEEN ? AND ?)" for _ in periods)
        params: list[Any] = list(mods)
        for p in periods:
            params += [p["desde"], p["hasta"]]
        out = []
        for r in self._stream(
            conn,
            f"""SELECT id_contrato, substr(fecha_de_firma,1,10) f, justificacion_modalidad, nombre_entidad FROM contratos
                WHERE lower(modalidad_de_contratacion) IN ({ph}) AND ({clauses})""",
            tuple(params),
        ):
            just = db.normalize_text(r["justificacion_modalidad"] or "")
            # Excepciones del art. 33: defensa y seguridad, crédito público, emergencias educativas,
            # sanitarias y desastres, reconstrucción, y las entidades sanitarias y hospitalarias.
            if any(k in just for k in _EXCEPCION_GARANTIAS) or _es_sanitaria(r["nombre_entidad"]):
                continue
            eleccion = next((p["eleccion"] for p in periods if p["desde"] <= r["f"] <= p["hasta"]), "")
            base = f"Contratación directa firmada el {r['f']} durante la Ley de Garantías ({eleccion})."
            if "urgencia" in just:
                # La urgencia manifiesta solo cabe si atiende emergencias educativas, sanitarias o desastres.
                out.append(self._alert(r[0], "R19_LEY_GARANTIAS", "baja", 5,
                                       base + " Se invocó urgencia manifiesta: solo está exceptuada si atiende una emergencia educativa, sanitaria o un desastre."))
            elif "salud" in just:
                out.append(self._alert(r[0], "R19_LEY_GARANTIAS", "baja", 5,
                                       base + " Es de salud: verificar si atiende una emergencia sanitaria (excepción del art. 33)."))
            elif "interadministrativ" in just:
                out.append(self._alert(r[0], "R19_LEY_GARANTIAS", "media", 10,
                                       base + " Los contratos y convenios interadministrativos también están cobijados por la prohibición."))
            else:
                out.append(self._alert(r[0], "R19_LEY_GARANTIAS", "media", 10, base + " No se ve una excepción del art. 33 de la Ley 996 de 2005."))
        return out

    def _check_rule_20(self, conn):
        out: dict[str, Alert] = {}
        rows = self._stream(
            conn,
            f"""SELECT id_contrato, nombre_entidad, objeto_del_contrato, substr(fecha_de_firma,1,10) f, valor_del_contrato, documento_proveedor
                FROM contratos
                WHERE objeto_del_contrato IS NOT NULL AND length(objeto_del_contrato) >= 25 AND fecha_de_firma IS NOT NULL
                  AND lower(modalidad_de_contratacion) IN ({','.join('?'*(len(DIRECTA)+len(MINIMA)))})
                  AND lower(COALESCE(tipo_de_contrato,'')) NOT LIKE '%prestaci%'
                ORDER BY nombre_entidad, objeto_del_contrato, f""",
            DIRECTA + MINIMA,
        )
        # Agrupa por entidad + objeto normalizado
        buckets: dict[tuple, list] = defaultdict(list)
        current_entity = None
        def flush():
            for (ent, _obj), items in buckets.items():
                if len(items) < 3:
                    continue
                items.sort(key=lambda x: x[1])
                for i in range(len(items)):
                    window = [x for x in items[i:] if (x[1] - items[i][1]).days <= 60]
                    if len(window) >= 3:
                        total = sum(x[2] or 0 for x in window)
                        for x in window:
                            out.setdefault(x[0], self._alert(
                                x[0], "R20_OBJETO_REPETIDO", "media", 15,
                                f"{len(window)} contratos con objeto idéntico en 60 días en la misma entidad, total {_money(total)}.",
                            ))
            buckets.clear()
        for r in rows:
            if r["nombre_entidad"] != current_entity:
                flush()
                current_entity = r["nombre_entidad"]
            d = _d(r["f"])
            if d:
                buckets[(r["nombre_entidad"], db.normalize_text(r["objeto_del_contrato"]))].append((r["id_contrato"], d, r["valor_del_contrato"]))
        flush()
        return list(out.values())

    def _check_rule_21(self, conn):
        """Contratista o representante legal con destitución o inhabilidad en el SIRI (registros.py)."""
        if not self._table_exists(conn, "reg_siri"):
            return []
        out = []
        for r in self._stream(
            conn,
            """SELECT c.id_contrato, substr(c.fecha_de_firma,1,10) f, c.proveedor_adjudicado, quien, s.sancion, s.desde, s.hasta,
                      s.destitucion, s.entidad
               FROM (SELECT id_contrato, fecha_de_firma, proveedor_adjudicado, documento_proveedor AS doc, 'el contratista' AS quien
                     FROM contratos WHERE documento_proveedor IS NOT NULL AND length(documento_proveedor) BETWEEN 5 AND 10
                       AND (lower(tipo_doc_proveedor) LIKE '%c%dula%' OR tipo_doc_proveedor = 'CC')
                     UNION ALL
                     SELECT id_contrato, fecha_de_firma, proveedor_adjudicado, representante_legal_id, 'el representante legal'
                     FROM contratos WHERE representante_legal_id IS NOT NULL AND length(representante_legal_id) BETWEEN 5 AND 10
                       AND representante_legal_id != COALESCE(documento_proveedor, '')) c
               JOIN reg_siri s ON s.documento = c.doc
               WHERE c.fecha_de_firma IS NOT NULL""",
        ):
            f = r["f"]
            # Destitución: inhabilita para contratar 5 años desde la ejecutoria (Ley 80, art. 8 num. 1 lit. d).
            d0 = _d(r["desde"])
            fin_destitucion = (d0 + timedelta(days=round(5 * 365.25))).isoformat() if r["destitucion"] and d0 else None
            vigente = bool(r["desde"]) and r["desde"] <= f and ((r["hasta"] and f <= r["hasta"]) or (fin_destitucion and f <= fin_destitucion))
            if not vigente:
                continue
            por_destitucion = bool(fin_destitucion and f <= fin_destitucion)
            contratista = r["quien"] == "el contratista"
            if por_destitucion and contratista:
                sev, score = "alta", 25
                nota = "La destitución inhabilita para contratar con el Estado por 5 años (Ley 80, art. 8 num. 1 lit. d)."
            elif por_destitucion:
                sev, score = "media", 15
                nota = ("La inhabilidad por destitución es de la persona: verificar si la empresa quedó afectada "
                        "o si esa persona actuó en el proceso.")
            else:
                sev, score = "media", 10
                nota = f"Inhabilidad vigente hasta {r['hasta']}: verificar si alcanza la celebración de contratos."
            out.append(self._alert(
                r["id_contrato"], "R21_SANCIONADO_DESTITUCION", sev, score,
                f"El documento de {r['quien']} de '{r['proveedor_adjudicado']}' coincide con una sanción del SIRI de la "
                f"Procuraduría: {r['sancion']} con efectos desde {r['desde']}. {nota} Confirmar identidad y vigencia.",
            ))
        return out

    def _check_rule_22(self, conn):
        """Multas y sanciones contractuales publicadas en SECOP en los 3 años previos (Ley 1474, art. 90)."""
        if not self._table_exists(conn, "reg_multas"):
            return []
        out = []
        for r in self._stream(
            conn,
            """SELECT c.id_contrato, c.proveedor_adjudicado, COUNT(DISTINCT m.resolucion) n, MIN(m.fecha) primera, MAX(m.fecha) ultima
               FROM contratos c JOIN reg_multas m ON m.documento = CASE
                    WHEN length(c.documento_proveedor) = 10 AND substr(c.documento_proveedor, 1, 1) IN ('8', '9')
                    THEN substr(c.documento_proveedor, 1, 9) ELSE c.documento_proveedor END
               WHERE c.fecha_de_firma IS NOT NULL AND m.fecha < substr(c.fecha_de_firma,1,10)
                 AND m.fecha >= date(substr(c.fecha_de_firma,1,10), '-3 years')
               GROUP BY c.id_contrato HAVING n >= 2""",
        ):
            sev, score = ("alta", 20) if r["n"] >= 5 else ("media", 10)
            nota = (" Con 5 o más multas en 3 años la ley lo inhabilita por 3 años: verificar en el RUP."
                    if r["n"] >= 5 else " Verificar en el RUP si alguna fue declaratoria de incumplimiento.")
            out.append(self._alert(
                r["id_contrato"], "R22_MULTAS_REITERADAS", sev, score,
                f"'{r['proveedor_adjudicado']}' tiene {r['n']} multas o sanciones publicadas en SECOP entre {r['primera']} y {r['ultima']}." + nota,
            ))
        return out

    def _check_rule_23(self, conn):
        """Convenios interadministrativos con recursos de entidades territoriales en los 4 meses previos a elecciones."""
        periods = self.config.get("ley_garantias_convenios", [])
        if not periods:
            return []
        clauses = " OR ".join("(substr(fecha_de_firma,1,10) BETWEEN ? AND ?)" for _ in periods)
        params: list[Any] = []
        for p in periods:
            params += [p["desde"], p["hasta"]]
        out = []
        for r in self._stream(
            conn,
            f"""SELECT id_contrato, substr(fecha_de_firma,1,10) f, nombre_entidad, orden_entidad, justificacion_modalidad,
                       valor_del_contrato
                FROM contratos
                WHERE lower(COALESCE(justificacion_modalidad,'')) LIKE '%interadministrativ%'
                  AND COALESCE(valor_del_contrato, 0) > 0 AND ({clauses})""",
            tuple(params),
        ):
            just = db.normalize_text(r["justificacion_modalidad"])
            if "valor cero" in just:
                continue  # sin ejecución de recursos no aplica la prohibición
            orden = db.normalize_text(r["orden_entidad"] or "")
            territorial = orden.startswith("territorial") if orden else legal.es_territorial(r["nombre_entidad"])
            if not territorial:
                continue
            eleccion = next((p["eleccion"] for p in periods if p["desde"] <= r["f"] <= p["hasta"]), "")
            out.append(self._alert(
                r["id_contrato"], "R23_CONVENIO_PERIODO_ELECTORAL", "media", 15,
                f"Entidad territorial celebró un contrato o convenio interadministrativo por {_money(r['valor_del_contrato'])} "
                f"el {r['f']}, dentro de los 4 meses previos a las elecciones ({eleccion}).",
            ))
        return out

    # -- orquestación ------------------------------------------------------

    def rule_checks(self) -> list[tuple[str, Callable]]:
        mapping = [
            ("R1_FRACCIONAMIENTO", self._check_rule_1), ("R2_VALOR_ATIPICO_DIRECTA", self._check_rule_2),
            ("R3_FIRMA_FIN_SEMANA", self._check_rule_3), ("R4_CONCENTRACION_PROVEEDOR", self._check_rule_4),
            ("R5_ANOMALIA_FECHAS", self._check_rule_5), ("R6_VALOR_REDONDO", self._check_rule_6),
            ("R7_VALOR_ATIPICO_ESTADISTICO", self._check_rule_7), ("R8_ADICION_TIEMPO", self._check_rule_8),
            ("R9_PAGO_ADELANTADO", self._check_rule_9), ("R10_OBJETO_GENERICO", self._check_rule_10),
            ("R11_CARRUSEL_CONTRATACION", self._check_rule_11), ("R12_EJECUCION_CORTA_VALOR_ALTO", self._check_rule_12),
            ("R13_DESAJUSTE_GEOGRAFICO", self._check_rule_13), ("R14_EMPRESA_NUEVA", self._check_rule_14),
            ("R15_VENTANA_LICITACION_CORTA", self._check_rule_15), ("R16_PAGO_EXCEDE_VALOR", self._check_rule_16),
            ("R17_REPRESENTANTE_COMPARTIDO", self._check_rule_17), ("R18_CONTRATOS_SIMULTANEOS", self._check_rule_18),
            ("R19_LEY_GARANTIAS", self._check_rule_19), ("R20_OBJETO_REPETIDO", self._check_rule_20),
            ("R21_SANCIONADO_DESTITUCION", self._check_rule_21), ("R22_MULTAS_REITERADAS", self._check_rule_22),
            ("R23_CONVENIO_PERIODO_ELECTORAL", self._check_rule_23),
        ]
        return [(rid, fn) for rid, fn in mapping if self._rule_enabled(rid)]

    def run_full_scan(self) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return {"status": "busy", "message": "Ya hay un escaneo en curso.", "progress": self.progress}
        t0 = time.time()
        conn = self.get_connection()
        run_id = conn.execute(
            "INSERT INTO scan_runs (started_at, status) VALUES (?, 'running')", (datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),)
        ).lastrowid
        conn.commit()
        checks = self.rule_checks()
        self.progress = {"running": True, "step": "contexto", "done": 0, "total": len(checks), "started_at": time.time()}
        try:
            self._compute_context(conn)
            all_alerts: list[Alert] = []
            per_rule: dict[str, int] = {}
            for i, (rid, fn) in enumerate(checks):
                self.progress.update(step=rid, done=i)
                found = fn(conn)
                per_rule[rid] = len(found)
                all_alerts.extend(found)
            self.progress.update(step="guardando", done=len(checks))

            # Deduplicar (contrato, regla): queda la alerta de mayor puntaje
            best: dict[tuple, Alert] = {}
            for a in all_alerts:
                k = (a["id_contrato"], a["rule_id"])
                if k not in best or a["score"] > best[k]["score"]:
                    best[k] = a
            alerts = list(best.values())

            per_contract: dict[str, list[Alert]] = defaultdict(list)
            for a in alerts:
                per_contract[a["id_contrato"]].append(a)

            valores = {}
            ids = list(per_contract)
            for i in range(0, len(ids), 900):
                chunk = ids[i : i + 900]
                for r in conn.execute(
                    f"SELECT id_contrato, valor_del_contrato FROM contratos WHERE id_contrato IN ({','.join('?'*len(chunk))})", chunk
                ):
                    valores[r[0]] = r[1] or 0

            now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
            risk_rows = []
            for cid, items in per_contract.items():
                score = combine_scores([a["score"] for a in items])
                priority = round(score * math.log10(max(valores.get(cid, 0), 10)), 1)
                rules = ",".join(sorted(a["rule_id"] for a in items))
                risk_rows.append((cid, score, risk_level(score), len(items), now, priority, rules))

            # Reemplazo atómico: los lectores ven los resultados anteriores hasta el COMMIT.
            conn.execute("DELETE FROM alertas")
            conn.execute("DELETE FROM risk_scores")
            conn.executemany(
                "INSERT INTO alertas (id_contrato, rule_id, severity, score, description, created_at) VALUES (:id_contrato, :rule_id, :severity, :score, :description, '" + now + "')",
                alerts,
            )
            conn.executemany(
                "INSERT INTO risk_scores (id_contrato, total_score, risk_level, alert_count, updated_at, priority, rules) VALUES (?,?,?,?,?,?,?)",
                risk_rows,
            )
            total = conn.execute("SELECT COUNT(*) FROM contratos").fetchone()[0]
            elapsed = round(time.time() - t0, 2)
            conn.execute(
                "UPDATE scan_runs SET finished_at=?, total_scanned=?, total_alerts=?, contracts_with_alerts=?, time_seconds=?, status='ok' WHERE id=?",
                (datetime.now(timezone.utc).replace(tzinfo=None).isoformat(), total, len(alerts), len(per_contract), elapsed, run_id),
            )
            conn.commit()
            return {
                "status": "ok",
                "total_scanned": total,
                "total_alerts": len(alerts),
                "contracts_with_alerts": len(per_contract),
                "by_rule": per_rule,
                "time_seconds": elapsed,
            }
        except Exception as exc:
            conn.rollback()
            conn.execute("UPDATE scan_runs SET finished_at=?, status='error', error=? WHERE id=?", (datetime.now(timezone.utc).replace(tzinfo=None).isoformat(), str(exc), run_id))
            conn.commit()
            raise
        finally:
            conn.close()
            self.progress = {"running": False}
            self._lock.release()

    # -- consultas ---------------------------------------------------------

    def get_contract_alerts(self, id_contrato: str) -> dict[str, Any]:
        with self.connection() as conn:
            alerts = [dict(r) for r in conn.execute("SELECT * FROM alertas WHERE id_contrato = ? ORDER BY score DESC", (id_contrato,))]
            score = conn.execute("SELECT * FROM risk_scores WHERE id_contrato = ?", (id_contrato,)).fetchone()
            for a in alerts:
                a["rule_name"] = RULES.get(a["rule_id"], {}).get("nombre", a["rule_id"])
            return {"id_contrato": id_contrato, "risk_score": dict(score) if score else None, "alerts": alerts}

    def get_summary(self) -> dict[str, Any]:
        with self.connection() as conn:
            total_scanned = conn.execute("SELECT COUNT(*) FROM contratos").fetchone()[0]
            total_alerts = conn.execute("SELECT COUNT(*) FROM alertas").fetchone()[0]
            contracts_with_alerts = conn.execute("SELECT COUNT(*) FROM risk_scores").fetchone()[0]
            by_level = {r[0]: r[1] for r in conn.execute("SELECT risk_level, COUNT(*) FROM risk_scores GROUP BY risk_level")}
            by_rule = {r[0]: r[1] for r in conn.execute("SELECT rule_id, COUNT(*) FROM alertas GROUP BY rule_id ORDER BY 2 DESC")}
            valor_riesgo = conn.execute(
                "SELECT COALESCE(SUM(c.valor_del_contrato),0) FROM risk_scores rs JOIN contratos c USING(id_contrato) WHERE rs.risk_level IN ('alto','critico')"
            ).fetchone()[0]
            last = conn.execute("SELECT * FROM scan_runs WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
            return {
                "total_scanned": total_scanned,
                "total_alerts": total_alerts,
                "contracts_with_alerts": contracts_with_alerts,
                "by_risk_level": by_level,
                "by_rule": by_rule,
                "valor_en_riesgo_alto": valor_riesgo,
                "last_scan": last["finished_at"] if last else None,
                "last_scan_seconds": last["time_seconds"] if last else None,
            }


def _median(sorted_values: list[float]) -> float:
    n = len(sorted_values)
    if n == 0:
        return 0.0
    mid = n // 2
    return sorted_values[mid] if n % 2 else (sorted_values[mid - 1] + sorted_values[mid]) / 2
