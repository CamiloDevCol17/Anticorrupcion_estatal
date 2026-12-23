"""
publico.py — Vigía abierta a cualquiera en internet (variable VIGIA_PUBLICO=1).

Qué cambia frente a la versión de tu computador:
  * La base ya viene preparada (publicar.py la hace en GitHub cada día) y nadie la puede modificar.
  * Solo se atienden las consultas de la lista PERMITIDAS: nada de subir archivos, descargar de SECOP en masa, claves ni respaldos.
  * El servidor no guarda nada de quien la consulta. Los casos que sigues y lo que vigilas quedan en tu navegador, que los envía
    con cada pregunta que los necesita; aquí viven en memoria lo que dura la respuesta. Solo el equipo tiene cuentas (cuentas.py).
  * Cuida un servidor pequeño: respuestas ya calculadas, comprimidas y en memoria, y un máximo de consultas por persona.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import hmac
import html
import json
import logging
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.request
import zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qsl, quote, urlencode

import cuentas
import db

log = logging.getLogger("vigia.publico")

ACTIVO = db.SOLO_LECTURA
ESQUEMA = 1  # forma de la base pública que entiende este servidor (publicar.py escribe el mismo número)
VERSION_URL = os.environ.get("VIGIA_DATOS_URL", "https://github.com/CamiloDevCol17/Anticorrupcion_estatal/releases/download/datos-publicos/version.json")
CADA_CUANTO = 1800  # segundos entre una revisión y otra de si hay datos nuevos
PRIMERA_REVISION = float(os.environ.get("VIGIA_DATOS_ESPERA", 120))
CASO, CONTRATO = r"[0-9a-f]{10}", r"[A-Za-z0-9._%-]{3,60}"

# (método, dirección, clase). «dato»: igual para todos, se guarda en memoria. «vivo»: consulta SECOP II en el momento.
# «documento»: escribe un PDF o un Word. «propio»: depende de lo que la persona guardó en su navegador.
PERMITIDAS: list[tuple[str, re.Pattern[str], str]] = [(m, re.compile(p + r"\Z"), c) for m, p, c in (
    ("GET", r"/api/stats/(summary|irregularidades|timeline|modalidades|top-entidades|top-proveedores)", "dato"),
    ("GET", r"/api/(contratos|casos|abiertos|buscar|departamentos|municipios|reglas|modelos)", "dato"),
    ("GET", r"/api/riesgo/(proveedores|entidades)", "dato"),
    ("GET", r"/api/ia/instrucciones", "dato"),
    ("GET", rf"/api/contratos/{CONTRATO}/(alertas|ruta|comparar|denuncia)", "dato"),
    ("GET", rf"/api/casos/{CASO}", "dato"),
    ("GET", rf"/api/abiertos/{CONTRATO}", "dato"),
    ("GET", r"/api/ficha/(entidad|proveedor|municipio|departamento)", "dato"),
    ("GET", rf"/api/contratos/{CONTRATO}/(expediente|documentos)", "vivo"),
    ("GET", rf"/api/contratos/{CONTRATO}/denuncia\.pdf", "documento"),
    ("GET", r"/api/ficha/(entidad|proveedor|municipio|departamento)/informe\.pdf", "documento"),
    ("GET", r"/api/export/(contratos|proveedores|entidades)\.csv", "documento"),
    ("GET", r"/api/lote/denuncias\.zip", "documento"),
    ("GET", r"/api/seguimiento(\.csv|\.ics)?", "propio"),
    ("PUT", rf"/api/(contratos/{CONTRATO}|casos/{CASO})/seguimiento", "propio"),
    ("POST", rf"/api/(contratos/{CONTRATO}|casos/{CASO})/documento", "documento"),
    ("POST", rf"/api/abiertos/{CONTRATO}/observacion", "documento"),
    ("POST", r"/api/vigilancia", "propio"),
)]
# Con los datos de la persona también se pueden pedir estas, que sin ellos son iguales para todos.
CON_SEGUIMIENTO = re.compile(rf"/api/(casos(/{CASO}(/documento|/seguimiento)?)?|contratos/{CONTRATO}/(ruta|documento|seguimiento)|seguimiento(\.csv|\.ics)?)\Z")

PARAMETROS = {"q", "departamento", "municipio", "modalidad", "fecha_inicio", "fecha_fin", "nivel", "regla", "orden", "page", "page_size", "limit", "offset",
              "solidez_min", "estado", "group_by", "clave", "solo_senales", "para", "formato", "ids"}
TOPES = {"page": 400, "page_size": 50, "limit": 100, "offset": 6000}
TOPE_CSV = 5000
MAX_CUERPO = 256 * 1024
POR_MINUTO = {"dato": 300, "propio": 120, "vivo": 30, "documento": 30, "presencia": 600, "cuenta": 120, "ingreso": 12}  # por conexión: en Colombia muchos celulares comparten la misma
EN_FILA = 80  # respuestas calculándose a la vez antes de pedir paciencia
MEMORIA = 40 * 1024 * 1024
SEGUNDOS_VIVO = 6 * 3600

SOLO_EN_TU_COMPUTADOR = ("Esta función está en la versión de Vigía para tu computador, que es gratis: "
                         "https://github.com/CamiloDevCol17/Anticorrupcion_estatal")
AJENA = "Esta acción solo se puede hacer desde la página de Vigía."
PREPARANDO = "Vigía está preparando los datos. Vuelve a intentar en un minuto."


# ---------------------------------------------------------------------------
# Lo que cada persona guarda en su navegador
# ---------------------------------------------------------------------------

_SEG = ("case_id", "entidad", "proveedor_key", "proveedor", "estado", "notas", "radicado_numero", "radicado_ante", "fecha_radicado", "fecha_vence",
        "creado", "actualizado", "id_contrato")
_EVE = ("case_id", "fecha", "estado", "detalle")


def _texto(v: Any, n: int = 4000) -> str | None:
    return None if v is None else str(v)[:n]


class Visitante:
    """Seguimiento de casos que envió el navegador. Se carga en tablas temporales (en memoria) y se devuelve; nunca toca el disco."""

    def __init__(self, datos: dict[str, Any]):
        filas = datos.get("seguimiento") or []
        eventos = datos.get("eventos") or []
        if not isinstance(filas, list) or not isinstance(eventos, list) or len(filas) > 500 or len(eventos) > 5000:
            raise ValueError("Los datos guardados en el navegador no son válidos.")
        self.seguimiento = {str(f["case_id"]): tuple(_texto(f.get(c)) for c in _SEG) for f in filas if isinstance(f, dict) and f.get("case_id")}
        self.eventos = [tuple(_texto(e.get(c)) for c in _EVE) for e in eventos if isinstance(e, dict) and e.get("case_id")]

    def cargar(self, conn: sqlite3.Connection) -> None:
        conn.execute(f"CREATE TEMP TABLE seguimiento ({', '.join(f'{c} TEXT' + (' PRIMARY KEY' if c == 'case_id' else '') for c in _SEG)})")
        conn.execute("CREATE TEMP TABLE seguimiento_eventos (id INTEGER PRIMARY KEY, case_id TEXT, fecha TEXT, estado TEXT, detalle TEXT)")
        conn.executemany(f"INSERT INTO temp.seguimiento VALUES ({','.join('?' * len(_SEG))})", self.seguimiento.values())
        conn.executemany("INSERT INTO temp.seguimiento_eventos (case_id, fecha, estado, detalle) VALUES (?,?,?,?)", self.eventos)

    def leer(self, conn: sqlite3.Connection) -> None:
        self.seguimiento = {r[0]: tuple(r) for r in conn.execute(f"SELECT {', '.join(_SEG)} FROM temp.seguimiento")}
        self.eventos = [tuple(r) for r in conn.execute("SELECT case_id, fecha, estado, detalle FROM temp.seguimiento_eventos ORDER BY id")]

    def salida(self) -> dict[str, Any]:
        return {"seguimiento": [dict(zip(_SEG, f)) for f in self.seguimiento.values()], "eventos": [dict(zip(_EVE, e)) for e in self.eventos]}


visitante: ContextVar[Visitante | None] = ContextVar("visitante", default=None)


# ---------------------------------------------------------------------------
# Respuestas ya calculadas y datos generales de la base
# ---------------------------------------------------------------------------

def canonica(ruta: str, parametros: list[tuple[str, str]] | dict[str, Any]) -> str:
    """La misma pregunta siempre se escribe igual, venga en el orden que venga: así una respuesta sirve para todos."""
    pares = parametros.items() if isinstance(parametros, dict) else parametros
    limpios: dict[str, str] = {}
    for k, v in pares:
        v = str(v).strip()[:400]
        if k not in PARAMETROS or not v:
            continue
        tope = TOPE_CSV if k == "limit" and ruta.endswith(".csv") else TOPES.get(k)
        if tope and v.isdigit():
            v = str(min(int(v), tope))
        limpios[k] = v
    return ruta + ("?" + urlencode(sorted(limpios.items())) if limpios else "")


def guardada(conn: sqlite3.Connection, clave: str) -> bytes | None:
    """Respuesta comprimida que publicar.py calculó con todos los contratos del país (no solo con los publicados)."""
    r = conn.execute("SELECT cuerpo FROM respuestas WHERE ruta = ?", (clave,)).fetchone()
    return bytes(r[0]) if r else None


def dato(conn: sqlite3.Connection, clave: str) -> str | None:
    r = conn.execute("SELECT valor FROM datos_publicos WHERE clave = ?", (clave,)).fetchone()
    return r[0] if r else None


def totales(conn: sqlite3.Connection, tipo: str, clave: str) -> sqlite3.Row | None:
    return conn.execute("SELECT contratos, valor, altos FROM totales WHERE tipo = ? AND clave = ?", (tipo, clave)).fetchone()


def busqueda(q: str) -> tuple[str, list[Any]]:
    """Condición para buscar palabras, un NIT o un número de contrato con los índices de la base pública."""
    fts = db.filtro_fts(q)
    partes = ["SELECT rowid FROM busca_contratos WHERE busca_contratos MATCH ?"] if fts else []
    params: list[Any] = [fts] if fts else []
    if re.fullmatch(r"\S*\d\S*", q):
        for campo in ("id_contrato", "proveedor_key", "nit_entidad"):
            partes.append(f"SELECT rowid FROM contratos WHERE {campo} = ?")
            params.append(q)
    return (f"c.rowid IN ({' UNION '.join(partes)})", params) if partes else ("1", [])


_ORDEN = {"prioridad": "c.priority", "valor": "c.valor_orden", "fecha": "c.fecha_de_firma", "riesgo": "c.total_score"}


def listar(conn: sqlite3.Connection, where: str, params: list[Any], orden: str, pagina: int, por_pagina: int) -> dict[str, Any]:
    """La lista de contratos. Filtra y ordena en la tabla «lista», que es corta, y solo lee completos los que se van a mostrar."""
    total = conn.execute(f"SELECT COUNT(*) FROM lista c {where}", params).fetchone()[0]
    filas = conn.execute(f"""
        SELECT k.id_contrato, k.nombre_entidad, k.departamento, k.municipio, k.proveedor_adjudicado, k.valor_del_contrato, k.fecha_de_firma,
               k.modalidad_de_contratacion, k.estado_contrato, k.urlproceso, k.objeto_del_contrato, k.proveedor_key, l.total_score AS risk_score,
               l.risk_level, l.alert_count, l.priority, l.rules
        FROM (SELECT c.id FROM lista c {where} ORDER BY {_ORDEN[orden]} DESC LIMIT ? OFFSET ?) p
        CROSS JOIN lista l ON l.id = p.id CROSS JOIN contratos k ON k.rowid = p.id""", (*params, por_pagina, (pagina - 1) * por_pagina)).fetchall()
    return {"total": total, "page": pagina, "page_size": por_pagina, "total_pages": max(1, -(-total // por_pagina)), "results": [dict(r) for r in filas]}


def irregularidades(conn: sqlite3.Connection, where: str, params: list[Any]) -> dict[str, Any]:
    """Cuántas alertas hay, en una sola pasada (cada contrato trae la lista de sus señales)."""
    nivel: dict[str, int] = {}
    regla: dict[str, int] = {}
    con_alertas = valor = 0
    for r in conn.execute(f"SELECT c.risk_level, c.rules, COUNT(*), SUM(c.valor_seguro) FROM lista c {where} GROUP BY c.risk_level, c.rules", params):
        if not r[1]:
            continue
        nivel[r[0]] = nivel.get(r[0], 0) + r[2]
        con_alertas += r[2]
        if r[0] in ("alto", "critico"):
            valor += r[3] or 0
        for s in r[1].split(","):
            regla[s] = regla.get(s, 0) + r[2]
    return {"total_alerts": sum(regla.values()), "contracts_with_alerts": con_alertas, "by_risk_level": nivel,
            "by_rule": dict(sorted(regla.items(), key=lambda x: -x[1])), "valor_en_riesgo_alto": valor}


def vigilancia(conn: sqlite3.Connection, lista: list[dict[str, Any]], limite: int = 60) -> dict[str, Any]:
    """Lo que apareció en cada cosa vigilada desde el día en que la persona empezó a vigilarla."""
    import vigilados

    salida, novedades = [], []
    for v in lista[:40]:
        v = {"id": v.get("id"), "tipo": str(v.get("tipo") or ""), "clave": " ".join(str(v.get("clave") or "").split())[:300],
             "nombre": str(v.get("nombre") or "")[:300], "desde": str(v.get("desde") or "")[:30], "visto": str(v.get("visto") or v.get("desde") or "")[:30]}
        if v["tipo"] not in vigilados.TIPOS or not v["clave"] or not v["desde"]:
            continue
        cond, params = vigilados._condicion(v)
        if v["tipo"] in ("entidad", "municipio", "departamento"):
            t = totales(conn, v["tipo"], v["clave"])
            n, altos = (t["contratos"], t["altos"]) if t else (0, 0)
        else:
            n, altos = conn.execute(f"SELECT COUNT(*), SUM(rs.risk_level IN ('alto','critico')) FROM contratos c LEFT JOIN risk_scores rs "
                                    f"ON rs.id_contrato = c.id_contrato WHERE {cond}", params).fetchone()
        suyas: list[dict[str, Any]] = []

        def anotar(tipo: str, cuando: str, **x: Any) -> None:
            suyas.append({"id": f"{v['id']}-{tipo}-{x['ref']}", "vigilado_id": v["id"], "vigilado": v["nombre"] or v["clave"], "tipo": tipo,
                          "tipo_nombre": vigilados.NOVEDADES[tipo], "creado": cuando, "vista": cuando <= v["visto"], **x})

        for r in conn.execute(
            f"""SELECT c.*, rs.risk_level, rs.total_score, rs.rules, rs.updated_at FROM contratos c LEFT JOIN risk_scores rs ON rs.id_contrato = c.id_contrato
                WHERE {cond} AND (c.ingested_at > ? OR rs.updated_at > ?) ORDER BY rs.priority DESC LIMIT 300""", (*params, v["desde"], v["desde"])):
            nuevo = (r["ingested_at"] or "") > v["desde"]
            anotar("contrato" if nuevo else "riesgo", r["ingested_at"] if nuevo else r["updated_at"], ref=r["id_contrato"], cambio=None, entidad=r["nombre_entidad"],
                   proveedor=r["proveedor_adjudicado"], objeto=r["objeto_del_contrato"], valor=r["valor_del_contrato"], fecha=(r["fecha_de_firma"] or "")[:10],
                   url=r["urlproceso"], risk_level=r["risk_level"] or "sin_alertas", risk_score=r["total_score"] or 0, reglas=r["rules"], puntaje=0)
        for r in conn.execute(
            f"""SELECT c.*, x.id xid, x.detectado, x.campo, x.antes, x.ahora, 'cambio' tipo, rs.risk_level, rs.total_score, rs.rules
                FROM cambios_contrato x JOIN contratos c ON c.id_contrato = x.id_contrato LEFT JOIN risk_scores rs ON rs.id_contrato = c.id_contrato
                WHERE {cond} AND x.detectado > ? AND x.campo IN ('valor_del_contrato', 'fecha_fin') ORDER BY x.id DESC LIMIT 100""", (*params, v["desde"])):
            anotar("cambio", r["detectado"], ref=r["id_contrato"], cambio=vigilados._describir_cambio(r), entidad=r["nombre_entidad"], proveedor=r["proveedor_adjudicado"],
                   objeto=r["objeto_del_contrato"], valor=r["valor_del_contrato"], fecha=(r["fecha_de_firma"] or "")[:10], url=r["urlproceso"],
                   risk_level=r["risk_level"] or "sin_alertas", risk_score=r["total_score"] or 0, reglas=r["rules"], puntaje=0)
        ab = vigilados._condicion_abiertos(conn, v)
        if ab:
            for r in conn.execute(f"SELECT * FROM procesos_abiertos a WHERE {ab[0]} AND a.primera_vez > ? ORDER BY a.puntaje DESC LIMIT 100", (*ab[1], v["desde"])):
                anotar("abierto", r["primera_vez"], ref=r["id_proceso"], cambio=None, entidad=r["entidad"], proveedor=None, objeto=r["descripcion"], valor=r["cuantia"],
                       fecha=r["fecha_cierre"], url=r["url"], risk_level="sin_alertas", risk_score=0, reglas=None, puntaje=r["puntaje"] or 0)
        nuevas = sum(not x["vista"] for x in suyas)
        salida.append({"id": v["id"], "tipo": v["tipo"], "clave": v["clave"], "nombre": v["nombre"] or v["clave"], "tipo_nombre": vigilados.TIPOS[v["tipo"]],
                       "contratos": n, "altos": altos or 0, "nuevas": nuevas})
        novedades += suyas
    novedades.sort(key=lambda x: (x["vista"], -(x["risk_score"] + x["puntaje"]), -(x["valor"] or 0)))
    salida.sort(key=lambda x: -x["nuevas"])
    return {"vigilados": salida, "sin_ver": sum(x["nuevas"] for x in salida), "novedades": novedades[:limite], "tipos": vigilados.TIPOS}


# ---------------------------------------------------------------------------
# Traer los datos que GitHub preparó
# ---------------------------------------------------------------------------

def _abrir_url(url: str) -> Any:
    if not url.startswith("https://") and "VIGIA_DATOS_URL" not in os.environ:
        raise ValueError("Los datos solo se traen por una conexión segura.")
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "VigiaAnticorrupcion/2.0", "Cache-Control": "no-cache"}), timeout=60)


def _descomprimir(url: str, destino: Path, despacio: bool) -> str:
    """Descarga y descomprime a la vez; devuelve la huella de lo descargado.

    `despacio`: usa como mucho una cuarta parte del procesador. El plan gratis tiene muy poco y la gente está usando la página."""
    h, z, escritos = hashlib.sha256(), zlib.decompressobj(31), 0
    with _abrir_url(url) as r, destino.open("wb") as f:
        while parte := r.read(1 << 18):
            t = time.thread_time()
            h.update(parte)
            escritos += f.write(z.decompress(parte))
            if escritos > 1 << 24:
                f.flush()
                os.fsync(f.fileno())
                if hasattr(os, "posix_fadvise"):  # que esto no saque de la memoria la base que se está usando
                    os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
                escritos = 0
            if despacio:
                time.sleep(3 * (time.thread_time() - t))
        f.write(z.flush())
    if not z.eof:
        raise ValueError("El archivo de datos llegó dañado")
    return h.hexdigest()


def version_local(ruta: Path) -> dict[str, Any] | None:
    try:
        return json.loads(ruta.with_suffix(".json").read_text(encoding="utf-8")) if ruta.exists() else None
    except (OSError, ValueError):
        return None


def traer_datos(ruta: Path, url: str = VERSION_URL, despacio: bool = False) -> bool:
    """Descarga la base si hay una más nueva. Se comprueba antes de usarla y se cambia de un solo golpe. Devuelve si cambió."""
    with _abrir_url(url) as r:
        remota = json.loads(r.read(1_000_000))
    local = version_local(ruta)
    if local and local.get("version") == remota.get("version"):
        return False
    if remota.get("esquema") != ESQUEMA:
        log.warning("Los datos nuevos son para otra versión del programa (%s): se conservan los que hay.", remota.get("esquema"))
        return False
    ruta.parent.mkdir(parents=True, exist_ok=True)
    nueva = ruta.with_suffix(".tmp")
    try:
        try:
            huella = _descomprimir(url.rsplit("/", 1)[0] + "/" + quote(Path(remota["archivo"]).name), nueva, despacio)
        except zlib.error:
            huella = ""
        if huella != remota["sha256"]:
            raise ValueError("El archivo de datos llegó dañado")
        c = sqlite3.connect(f"file:{quote(str(nueva))}?mode=ro&immutable=1", uri=True)
        try:
            n = c.execute("SELECT COUNT(*) FROM risk_scores").fetchone()[0]
            if not n or dato(c, "version") != remota["version"]:
                raise ValueError("La base descargada no es la que se anunció")
        finally:
            c.close()
        os.replace(nueva, ruta)
        ruta.with_suffix(".json").write_text(json.dumps(remota, ensure_ascii=False), encoding="utf-8")
        log.info("Datos del %s listos", remota["version"])
        return True
    finally:
        nueva.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# La puerta de entrada
# ---------------------------------------------------------------------------

class Respuesta:
    __slots__ = ("codigo", "tipo", "gz", "etag", "disposicion", "vence")

    def __init__(self, codigo: int, tipo: str, gz: bytes, disposicion: str | None = None, vence: float | None = None):
        self.codigo, self.tipo, self.gz, self.disposicion, self.vence = codigo, tipo, gz, disposicion, vence
        self.etag = '"' + hashlib.sha1(gz).hexdigest()[:20] + '"'


class Limites:
    """Cuántas consultas ha hecho cada conexión en el último minuto. Guarda una huella que cambia al reiniciar, nunca la dirección IP."""

    def __init__(self) -> None:
        self.sal = secrets.token_bytes(16)
        self.cuentas: dict[tuple[bytes, str], list[float]] = {}

    def pasa(self, quien: str, clase: str, ahora: float | None = None) -> bool:
        ahora = time.monotonic() if ahora is None else ahora
        tope = POR_MINUTO[clase]
        k = (hmac.new(self.sal, quien.encode(), hashlib.sha256).digest()[:8], clase)
        if len(self.cuentas) > 20_000:
            self.cuentas = {c: v for c, v in self.cuentas.items() if ahora - v[1] < 60}
        saldo, antes = self.cuentas.get(k, (float(tope), ahora))
        saldo = min(float(tope), saldo + (ahora - antes) * tope / 60)
        self.cuentas[k] = [saldo - 1 if saldo >= 1 else saldo, ahora]
        return saldo >= 1


class Puerta:
    """Aplicación ASGI que se pone delante de la API cuando Vigía está abierta en internet."""

    def __init__(self, app: Any, ruta_bd: Path, frontend: Path):
        self.app, self.ruta_bd, self.frontend = app, ruta_bd, frontend
        self.limites = Limites()
        self.memoria: OrderedDict[str, Respuesta] = OrderedDict()
        self.ocupada = 0
        self.en_curso: dict[str, asyncio.Future[Respuesta]] = {}
        self.pesadas = asyncio.Semaphore(2)
        self.vivas = asyncio.Semaphore(5)
        self.base = (os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")
        self.info: dict[str, Any] | None = None
        self.cuentas = cuentas.abrir(ruta_bd, publico=True, datos=lambda: self.info)
        self.hilos_cuentas = ThreadPoolExecutor(2, thread_name_prefix="cuentas")  # aparte: revisar claves no debe frenar las consultas de la gente
        self.cuentas_en_fila = 0
        self.estaticos: dict[str, Respuesta] = {}
        self.pagina = (frontend / "index.html").read_text(encoding="utf-8")
        self._preparar_estaticos()
        self.cargar_info()

    # -- archivos de la página -------------------------------------------------

    def _preparar_estaticos(self) -> None:
        for f in self.frontend.rglob("*"):
            if f.is_file() and f.name != "index.html":
                tipo = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                self.estaticos["/" + f.relative_to(self.frontend).as_posix()] = Respuesta(200, tipo + ("; charset=utf-8" if tipo.startswith("text/") else ""),
                                                                                          gzip.compress(f.read_bytes(), 9, mtime=0))
        # Los únicos programas que el navegador puede ejecutar son los de Vigía: aunque un dato de SECOP trajera código, no corre.
        propios = " ".join("'sha256-" + __import__("base64").b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode() + "'"
                           for s in re.findall(r"<script>(.*?)</script>", self.pagina, re.S))
        # La única conexión a otro sitio es la de Gemini: la hace el navegador con la clave de cada persona, que Vigía no recibe.
        self.cabeceras = [(k.encode(), v.encode()) for k, v in {
            "content-security-policy": f"default-src 'self'; script-src 'self' {propios}; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                       "font-src https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src 'self' https://generativelanguage.googleapis.com; object-src 'none'; base-uri 'none'; "
                                       "form-action 'self'; frame-ancestors 'none'",
            "strict-transport-security": "max-age=31536000", "x-content-type-options": "nosniff", "referrer-policy": "no-referrer",
            "permissions-policy": "geolocation=(), camera=(), microphone=()",
        }.items()]

    def _inicio(self, id_contrato: str | None) -> Respuesta | None:
        """La página, con el título y la imagen que muestran WhatsApp o Facebook cuando alguien comparte el enlace."""
        titulo, texto = "Vigía · Vigila en qué se gasta la plata pública", "Busca los contratos de tu municipio, entiende qué preocupa y mira a quién pedirle explicaciones."
        c = None
        if id_contrato:
            try:
                with _conexion(self.ruta_bd) as conn:
                    c = conn.execute("SELECT nombre_entidad, valor_del_contrato, objeto_del_contrato FROM contratos WHERE id_contrato = ?", (id_contrato,)).fetchone()
            except sqlite3.Error:
                c = None
            if not c:
                return None
            valor = f"{(c[1] or 0):,.0f}".replace(",", ".")
            titulo, texto = f"Contrato de {c[0]} por ${valor}", " ".join((c[2] or "").split())[:180]
        e = lambda t: html.escape(t, quote=True)  # noqa: E731
        etiquetas = (f'<meta property="og:type" content="website" /><meta property="og:site_name" content="Vigía" /><meta property="og:locale" content="es_CO" />'
                     f'<meta property="og:title" content="{e(titulo)}" /><meta property="og:description" content="{e(texto)}" />'
                     + (f'<meta property="og:image" content="{e(self.base)}/compartir.png" /><meta name="twitter:card" content="summary_large_image" />' if self.base else ""))
        return Respuesta(200, "text/html; charset=utf-8", gzip.compress(self.pagina.replace("</head>", etiquetas + "\n</head>", 1).encode("utf-8"), 6, mtime=0))

    # -- datos -----------------------------------------------------------------

    def cargar_info(self) -> None:
        """Se llama al empezar y cada vez que cambia la base."""
        info = None
        if self.ruta_bd.exists():
            try:
                with _conexion(self.ruta_bd) as conn:
                    info = {r[0]: r[1] for r in conn.execute("SELECT clave, valor FROM datos_publicos")}
            except sqlite3.Error as exc:
                log.warning("La base pública no se pudo abrir: %s", exc)
        self.info = {k: int(v) if str(v).isdigit() and k != "version" else v for k, v in info.items()} if info else None
        self.memoria, self.ocupada = OrderedDict(), 0
        import casos
        casos._KEYS.clear()

    def vigilar_datos(self) -> None:
        """Revisa cada media hora si GitHub publicó datos nuevos (corre en un hilo aparte)."""
        if self.info:  # recién encendida, primero se atiende a quien la despertó
            time.sleep(PRIMERA_REVISION)
        while True:
            try:
                if traer_datos(self.ruta_bd, despacio=bool(self.info)):
                    self.cargar_info()
            except Exception as exc:  # noqa: BLE001
                log.warning("No se pudieron revisar los datos nuevos: %s", exc)
            time.sleep(CADA_CUANTO if self.info else 60)

    def _recordar(self, clave: str, r: Respuesta) -> None:
        if len(r.gz) > MEMORIA // 8:
            return
        self.memoria[clave] = r
        self.ocupada += len(r.gz) + 200
        while self.ocupada > MEMORIA:
            _, vieja = self.memoria.popitem(last=False)
            self.ocupada -= len(vieja.gz) + 200

    def _en_memoria(self, clave: str) -> Respuesta | None:
        r = self.memoria.get(clave)
        if r and r.vence and r.vence < time.monotonic():
            del self.memoria[clave]
            self.ocupada -= len(r.gz) + 200
            return None
        if r:
            self.memoria.move_to_end(clave)
        return r

    # -- atención --------------------------------------------------------------

    async def __call__(self, scope: dict[str, Any], receive: Callable[[], Awaitable[dict]], send: Callable[[dict], Awaitable[None]]) -> None:
        if scope["type"] != "http":
            if scope["type"] == "lifespan" and os.environ.get("VIGIA_DISABLE_BACKGROUND") != "1":
                threading.Thread(target=self.vigilar_datos, daemon=True, name="datos").start()
            await self.app(scope, receive, send)
            if scope["type"] == "lifespan":  # se está apagando: no se pierden las visitas del último minuto
                await asyncio.to_thread(self.cuentas.guardar_dias)
            return None
        cab = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        metodo, ruta = scope["method"], scope["path"]
        cabeza = metodo == "HEAD"
        metodo = "GET" if cabeza else metodo

        async def responder(r: Respuesta, cache: str = "no-store", galleta: str | None = None) -> None:
            if r is _NADA:
                await send({"type": "http.response.start", "status": 204, "headers": [(b"cache-control", b"no-store")]})
                return await send({"type": "http.response.body", "body": b""})
            cabeceras = [*self.cabeceras, (b"cache-control", cache.encode()), (b"vary", b"accept-encoding")]
            if galleta:
                cabeceras.append((b"set-cookie", galleta.encode("latin-1")))
            if r.codigo == 200 and cache != "no-store":
                cabeceras.append((b"etag", r.etag.encode()))
                if cab.get("if-none-match", "").removeprefix("W/") == r.etag:
                    await send({"type": "http.response.start", "status": 304, "headers": cabeceras})
                    return await send({"type": "http.response.body", "body": b""})
            cuerpo = r.gz
            if "gzip" in cab.get("accept-encoding", ""):
                cabeceras.append((b"content-encoding", b"gzip"))
            else:
                cuerpo = gzip.decompress(cuerpo)
            cabeceras += [(b"content-type", r.tipo.encode()), (b"content-length", str(len(cuerpo)).encode())]
            if r.disposicion:
                cabeceras.append((b"content-disposition", r.disposicion.encode("latin-1", "replace")))
            if r.codigo in (429, 503):
                cabeceras.append((b"retry-after", b"30"))
            await send({"type": "http.response.start", "status": r.codigo, "headers": cabeceras})
            await send({"type": "http.response.body", "body": b"" if cabeza else cuerpo})

        if ruta == "/api/health":
            return await responder(_json(200, {"status": "ok" if self.info else "preparando", "publico": True, "datos": self.info}))
        if not ruta.startswith("/api/"):
            return await self._archivo(ruta, scope, responder, metodo)

        origen = cab.get("origin", "")
        ajena = metodo != "GET" and (cab.get("sec-fetch-site") == "cross-site" or (origen and origen.split("://", 1)[-1] != cab.get("host")))
        if cuentas.es_mia(ruta):
            return await self._cuenta(metodo, ruta, cab, scope, receive, responder, ajena)

        clase = "propio" if (metodo, ruta) == ("POST", "/api/mio") else next((c for m, p, c in PERMITIDAS if m == metodo and p.match(ruta)), None)
        if clase is None:
            return await responder(_json(403, {"detail": SOLO_EN_TU_COMPUTADOR}))
        if not self.limites.pasa(_quien(cab, scope), clase):
            return await responder(_json(429, {"detail": "Hiciste muchas consultas seguidas. Espera un momento y vuelve a intentar."}))
        if not self.info:
            return await responder(_json(503, {"detail": PREPARANDO}))
        if ajena:
            return await responder(_json(403, {"detail": AJENA}))

        if metodo == "PUT":  # guardar solo tiene sentido con lo que envía el navegador, por /api/mio
            return await responder(_json(403, {"detail": SOLO_EN_TU_COMPUTADOR}))
        clave = canonica(ruta, parse_qsl(scope["query_string"].decode("latin-1")))
        if metodo == "GET" and clase in ("dato", "vivo"):
            r = self._en_memoria(clave) or await self._una_vez(clave, clase)
            return await responder(r, "public, max-age=600" if r.codigo == 200 else "no-store")
        cuerpo = b""
        if metodo != "GET":
            try:
                cuerpo = await _recibir(receive, MAX_CUERPO)
            except ValueError as exc:
                return await responder(_json(413, {"detail": str(exc)}))
            if cuerpo is None:
                return
        if ruta == "/api/mio":
            return await responder(await self._con_lo_mio(cuerpo))
        return await responder(await self._calcular(metodo, clave, cuerpo, clase))

    async def _cuenta(self, metodo: str, ruta: str, cab: dict[str, str], scope: dict[str, Any], receive: Callable[[], Awaitable[dict]],
                      responder: Callable[..., Awaitable[None]], ajena: bool) -> None:
        """Ingreso, administración y señal de que la página sigue abierta (cuentas.py)."""
        quien = _quien(cab, scope)
        clase = "presencia" if ruta == "/api/presencia" else "ingreso" if ruta in ("/api/cuenta/entrar", "/api/cuenta/clave") else "cuenta"
        if ajena:
            return await responder(_json(403, {"detail": AJENA}))
        if not self.limites.pasa(quien, clase):
            return await responder(_json(429, {"detail": "Hiciste muchas consultas seguidas. Espera un momento y vuelve a intentar."}))
        try:
            crudo = await _recibir(receive, cuentas.MAX_CUERPO) if metodo != "GET" else b""
            if crudo is None:
                return
            pedido = cuentas.Pedido(cuentas.leer_cuerpo(crudo), cuentas.leer_galleta(cab.get("cookie", "")), quien,
                                    cab.get("x-forwarded-proto", scope.get("scheme")) == "https", cab.get("user-agent", ""), local=False)
        except ValueError as exc:
            return await responder(_json(413, {"detail": str(exc)}))
        except cuentas.Error as exc:
            return await responder(_json(exc.codigo, {"detail": str(exc)}))
        if self.cuentas_en_fila >= EN_FILA:
            return await responder(_json(503, {"detail": "Hay mucha gente entrando en este momento. Intenta en un minuto."}))
        self.cuentas_en_fila += 1
        try:
            en_hilo = asyncio.get_running_loop().run_in_executor
            if clase == "presencia":
                if metodo == "POST":
                    await en_hilo(self.hilos_cuentas, self.cuentas.senal, pedido)
                return await responder(_NADA)
            codigo, datos, galleta = await en_hilo(self.hilos_cuentas, self.cuentas.atender, metodo, ruta, pedido)
        finally:
            self.cuentas_en_fila -= 1
        await responder(_json(codigo, datos), galleta=galleta)

    async def _archivo(self, ruta: str, scope: dict[str, Any], responder: Callable[..., Awaitable[None]], metodo: str) -> None:
        if metodo != "GET":
            return await responder(_json(405, {"detail": "No disponible"}))
        if ruta in ("/", "/index.html"):
            contrato = dict(parse_qsl(scope["query_string"].decode("latin-1"))).get("contrato")
            r = await self._portada(contrato) if contrato and re.fullmatch(CONTRATO, contrato) else None
            return await responder(r or await self._portada(None), "no-cache")
        r = self.estaticos.get(ruta)
        if not r:
            return await responder(Respuesta(404, "text/plain; charset=utf-8", gzip.compress("Esta página no existe.".encode())))
        # Con ?v= el nombre cambia en cada versión: el navegador lo puede guardar para siempre.
        return await responder(r, "public, max-age=31536000, immutable" if b"v=" in scope["query_string"] else "public, max-age=3600")

    async def _portada(self, contrato: str | None) -> Respuesta | None:
        """Nada si ese contrato no existe: así pedir miles de números inventados no saca de la memoria las respuestas de los demás."""
        clave = f"pagina:{contrato or ''}"
        r = self._en_memoria(clave)
        if not r:
            r = await asyncio.to_thread(self._inicio, contrato)
            if r:
                self._recordar(clave, r)
        return r

    async def _una_vez(self, clave: str, clase: str) -> Respuesta:
        """Si cien personas piden lo mismo a la vez, se calcula una sola."""
        if clave in self.en_curso:
            return await asyncio.shield(self.en_curso[clave])
        futuro = self.en_curso[clave] = asyncio.get_running_loop().create_future()
        try:
            memoria = self.memoria  # si la base cambia mientras se calcula, la respuesta vieja no se guarda en la memoria nueva
            r = await asyncio.to_thread(self._guardada, clave) if clase == "dato" else None
            if not r:
                r = await self._calcular("GET", clave, b"", clase)
                # Los plazos («vence en 10 días hábiles», «cierra mañana») dependen de la hora: lo calculado ahora sirve una hora.
                r.vence = time.monotonic() + (SEGUNDOS_VIVO if clase == "vivo" else 3600)
            if r.codigo == 200 and memoria is self.memoria:
                self._recordar(clave, r)
        except BaseException as exc:
            r = _json(500, {"detail": "Algo falló al responder. Intenta otra vez."})
            if not isinstance(exc, Exception):
                raise
            log.exception("Falló una consulta")
        finally:
            del self.en_curso[clave]
            if not futuro.done():
                futuro.set_result(r if "r" in locals() and r else _json(503, {"detail": PREPARANDO}))
        return r

    def _guardada(self, clave: str) -> Respuesta | None:
        with _conexion(self.ruta_bd) as conn:
            gz = guardada(conn, clave)
        return Respuesta(200, "application/json", gz) if gz else None

    async def _con_lo_mio(self, cuerpo: bytes) -> Respuesta:
        """Pregunta que depende de los casos que la persona sigue. Responde con lo pedido y, si cambió algo, con lo que debe guardar su navegador."""
        try:
            d = json.loads(cuerpo)
            metodo, pedido, interno = str(d.get("metodo") or "GET"), str(d.get("ruta") or ""), d.get("cuerpo")
            v = Visitante(d)
        except (ValueError, AttributeError, TypeError, KeyError, RecursionError) as exc:
            return _json(400, {"detail": f"Solicitud no válida. {exc if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else ''}".strip()})
        ruta, _, consulta = pedido.partition("?")
        clase = next((c for m, p, c in PERMITIDAS if m == metodo and p.match(ruta)), None)
        if clase is None or not CON_SEGUIMIENTO.match(ruta):
            return _json(403, {"detail": SOLO_EN_TU_COMPUTADOR})
        marca = visitante.set(v)
        try:
            r = await self._calcular(metodo, canonica(ruta, parse_qsl(consulta)), json.dumps(interno).encode() if interno is not None else b"", clase)
        finally:
            visitante.reset(marca)
        if metodo == "PUT" and r.codigo == 200:
            return _json(200, {"respuesta": json.loads(gzip.decompress(r.gz)), "guardar": v.salida()})
        return r

    async def _calcular(self, metodo: str, pedido: str, cuerpo: bytes, clase: str) -> Respuesta:
        if self.ocupadas >= EN_FILA:
            return _json(503, {"detail": "Hay mucha gente usando Vigía en este momento. Intenta en un minuto."})
        self.ocupadas += 1
        try:
            if clase in ("documento", "vivo"):
                async with self.pesadas if clase == "documento" else self.vivas:
                    return await self._preguntar(metodo, pedido, cuerpo)
            return await self._preguntar(metodo, pedido, cuerpo)
        finally:
            self.ocupadas -= 1

    ocupadas = 0

    async def _preguntar(self, metodo: str, pedido: str, cuerpo: bytes) -> Respuesta:
        ruta, _, consulta = pedido.partition("?")
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": metodo, "scheme": "http", "path": ruta, "raw_path": ruta.encode(),
                 "query_string": consulta.encode(), "root_path": "", "server": ("vigia", 80), "client": ("0.0.0.0", 0),
                 "headers": [(b"host", b"vigia"), (b"content-type", b"application/json"), (b"content-length", str(len(cuerpo)).encode())]}
        entregado = False
        codigo, cabeceras, partes = 500, {}, []

        async def recibir() -> dict[str, Any]:
            nonlocal entregado
            if entregado:
                await asyncio.Event().wait()
            entregado = True
            return {"type": "http.request", "body": cuerpo, "more_body": False}

        async def enviar(m: dict[str, Any]) -> None:
            nonlocal codigo, cabeceras
            if m["type"] == "http.response.start":
                codigo, cabeceras = m["status"], {k.decode().lower(): v.decode("latin-1") for k, v in m["headers"]}
            elif m["type"] == "http.response.body":
                partes.append(m.get("body", b""))

        try:
            await self.app(scope, recibir, enviar)
        except Exception:  # noqa: BLE001
            log.exception("Falló %s %s", metodo, ruta)
            return _json(500, {"detail": "Algo falló al responder. Intenta otra vez."})
        crudo = b"".join(partes)
        gz = await asyncio.to_thread(gzip.compress, crudo, 5, mtime=0) if len(crudo) > 100_000 else gzip.compress(crudo, 5, mtime=0)
        return Respuesta(codigo, cabeceras.get("content-type", "application/json"), gz, cabeceras.get("content-disposition"))


def _json(codigo: int, datos: Any) -> Respuesta:
    return Respuesta(codigo, "application/json", gzip.compress(json.dumps(datos, ensure_ascii=False).encode("utf-8"), 5, mtime=0))


_NADA = Respuesta(204, "", b"")  # contesta la señal de «sigo aquí»: llega muchas veces, así que va sin nada más


async def _recibir(receive: Callable[[], Awaitable[dict]], tope: int) -> bytes | None:
    """Lo que envió el navegador; None si se desconectó."""
    cuerpo = b""
    while True:
        m = await receive()
        if m["type"] == "http.disconnect":
            return None
        cuerpo += m.get("body", b"")
        if len(cuerpo) > tope:
            raise ValueError("Lo que enviaste es demasiado grande.")
        if not m.get("more_body"):
            return cuerpo


def _quien(cab: dict[str, str], scope: dict[str, Any]) -> str:
    return cab.get("cf-connecting-ip") or cab.get("x-forwarded-for", "").split(",")[0].strip() or (scope.get("client") or ("",))[0]


class _conexion:
    def __init__(self, ruta: Path):
        self.ruta = ruta

    def __enter__(self) -> sqlite3.Connection:
        self.conn = sqlite3.connect(f"file:{quote(str(self.ruta))}?mode=ro&immutable=1", uri=True, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        return self.conn

    def __exit__(self, *_: Any) -> None:
        self.conn.close()
