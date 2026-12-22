"""
cuentas.py — Ingreso con usuario y clave, administración y cuántas personas hay en línea.

Buscar, denunciar y vigilar no necesita cuenta: las cuentas son para el equipo que administra Vigía.
  * admin   ve cuánta gente hay en línea, crea y gestiona usuarios y les asigna contratos para revisar.
  * equipo  ve lo que le asignaron y anota en qué va.

Dónde se guarda: en PostgreSQL si existe VIGIA_CUENTAS_URL (así sobrevive cuando el servidor se reinicia) o en un archivo
SQLite aparte de los contratos. Las claves se guardan con scrypt y las sesiones como huella: con la base en la mano no se puede
entrar. De quien solo visita la página no se guarda nada: se cuentan números al azar que cambian cada día.

La clave del administrador nunca va en el código, que es público:
  * en internet se pone en la variable VIGIA_ADMIN_CLAVE; si se cambia ahí, queda esa (sirve si se olvida);
  * en tu computador se crea la primera vez que entras.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("vigia.cuentas")

ROLES = {"admin": "Administrador", "equipo": "Equipo"}
ESTADOS = {"pendiente": "Pendiente", "en_curso": "En curso", "listo": "Listo"}
TIPOS = {"contrato": "Contrato", "entidad": "Entidad", "proveedor": "Contratista", "municipio": "Municipio", "departamento": "Departamento"}
SECCIONES = {"inicio", "contratos", "abiertos", "casos", "vigilancia", "lote", "estadisticas", "estado", "acerca", "cuenta", "admin", "contrato", "ficha"}

SESION_DIAS = 7  # una sesión nunca dura más
SESION_QUIETA = 24 * 3600  # segundos sin usarla antes de pedir la clave otra vez
EN_LINEA = 100  # segundos: el navegador avisa cada 45 mientras la página está a la vista
MAX_GENTE = 50_000
MAX_CUERPO = 16 * 1024
FALLOS_CONEXION, FALLOS_USUARIO, VENTANA_FALLOS = 6, 60, 15 * 60
MAX_REGISTRO = 3000
COLOMBIA = timezone(timedelta(hours=-5))
COOKIE, COOKIE_SEGURA = "vigia_sesion", "__Host-vigia"


class Error(Exception):
    def __init__(self, codigo: int, mensaje: str):
        super().__init__(mensaje)
        self.codigo = codigo


def ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hoy() -> str:
    return datetime.now(COLOMBIA).date().isoformat()


# ---------------------------------------------------------------------------
# Claves
# ---------------------------------------------------------------------------

_N, _R, _P = 2**14, 8, 5  # 16 MB por intento: cuesta adivinar y cabe en el servidor pequeño
_una_a_la_vez = threading.Lock()


def _derivar(clave: str, sal: bytes, n: int, r: int, p: int) -> bytes:
    with _una_a_la_vez:
        return hashlib.scrypt(clave.encode("utf-8"), salt=sal, n=n, r=r, p=p, dklen=32, maxmem=64 * 1024 * 1024)


def cifrar(clave: str) -> str:
    sal = secrets.token_bytes(16)
    return "$".join(["scrypt", str(_N), str(_R), str(_P), base64.b64encode(sal).decode(), base64.b64encode(_derivar(clave, sal, _N, _R, _P)).decode()])


def coincide(clave: str, guardada: str) -> bool:
    try:
        _, n, r, p, sal, esperada = guardada.split("$")
        return hmac.compare_digest(_derivar(clave, base64.b64decode(sal), int(n), int(r), int(p)), base64.b64decode(esperada))
    except (ValueError, TypeError):
        return False


_FALSA = "$".join(["scrypt", str(_N), str(_R), str(_P), base64.b64encode(b"\0" * 16).decode(), base64.b64encode(b"\0" * 32).decode()])


_COMUNES = {"password", "contraseña", "contrasena", "qwerty", "qwertyuiop", "admin", "administrador", "vigia", "colombia", "anticorrupcion", "secop"}


def facil(clave: str, usuario: str) -> bool:
    """Si alguien la podría adivinar probando: corta, solo números o una sola palabra con números y signos alrededor (Girasol2026!)."""
    c = clave.lower()
    letras = re.findall(r"[^\W\d_]+", c)
    palabras = [x for x in letras if len(x) > 3]
    return (len(c) < 10 or len(set(c)) < 5 or c.isdigit() or (len(usuario) > 2 and usuario.lower() in c) or (len(palabras) == 1 and palabras[0] in _COMUNES)
            or (len(c) < 16 and len(palabras) == 1 and sum(map(len, letras)) - len(palabras[0]) < 3))


def clave_temporal() -> str:
    """Fácil de dictar por teléfono: sin letras que se confundan."""
    letras = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(letras) for _ in range(4)) for _ in range(3))


def _huella(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Dónde se guarda
# ---------------------------------------------------------------------------

_TABLAS = """
CREATE TABLE IF NOT EXISTS cuentas_usuarios (
    id {ID}, usuario TEXT NOT NULL UNIQUE, nombre TEXT NOT NULL, clave TEXT NOT NULL, rol TEXT NOT NULL, activo INTEGER NOT NULL DEFAULT 1,
    debe_cambiar INTEGER NOT NULL DEFAULT 0, creado TEXT NOT NULL, creado_por TEXT, ultimo_ingreso TEXT, clave_env TEXT);
CREATE TABLE IF NOT EXISTS cuentas_sesiones (
    huella TEXT PRIMARY KEY, usuario_id INTEGER NOT NULL, creada TEXT NOT NULL, vista TEXT NOT NULL, equipo TEXT);
CREATE TABLE IF NOT EXISTS cuentas_asignaciones (
    id {ID}, usuario_id INTEGER, tipo TEXT NOT NULL, clave TEXT NOT NULL, titulo TEXT NOT NULL, nota TEXT, plazo TEXT, estado TEXT NOT NULL,
    respuesta TEXT, creada_por TEXT, creada TEXT NOT NULL, actualizada TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cuentas_registro (id {ID}, fecha TEXT NOT NULL, usuario TEXT, accion TEXT NOT NULL, detalle TEXT);
CREATE TABLE IF NOT EXISTS cuentas_dias (dia TEXT NOT NULL, clave TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (dia, clave));
"""


class Almacen:
    """Lo mínimo para usar igual SQLite y PostgreSQL. Las consultas se escriben con «?»."""

    def __init__(self, url: str | None, ruta: Path):
        self.url, self.ruta = url, ruta
        self._conn: Any = None
        self._turno = threading.RLock()

    def _conectar(self) -> Any:
        if self.url:
            import psycopg
            from psycopg.rows import dict_row

            conn = psycopg.connect(self.url, autocommit=True, connect_timeout=8, row_factory=dict_row, application_name="vigia")
            ident = "BIGSERIAL PRIMARY KEY"
        else:
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.ruta, check_same_thread=False, isolation_level=None, timeout=20)
            conn.row_factory = lambda c, f: {d[0]: v for d, v in zip(c.description, f)}
            ident = "INTEGER PRIMARY KEY AUTOINCREMENT"
        for sentencia in _TABLAS.replace("{ID}", ident).split(";"):
            if sentencia.strip():
                conn.execute(sentencia)
        return conn

    def _ejecutar(self, sql: str, params: tuple[Any, ...]) -> Any:
        with self._turno:
            for intento in (1, 2):
                try:
                    if self._conn is None:
                        self._conn = self._conectar()
                    cur = self._conn.execute(sql.replace("?", "%s") if self.url else sql, params)
                    return cur.fetchall() if cur.description else cur.rowcount
                except Exception as exc:
                    # PostgreSQL cierra las conexiones quietas o se reinicia: se vuelve a conectar una vez
                    if not self.url or type(exc).__name__ not in ("OperationalError", "InterfaceError", "AdminShutdown", "ConnectionTimeout") or intento == 2:
                        raise
                    self.cerrar()

    def filas(self, sql: str, *params: Any) -> list[dict[str, Any]]:
        return self._ejecutar(sql, params)

    def uno(self, sql: str, *params: Any) -> dict[str, Any] | None:
        f = self._ejecutar(sql, params)
        return f[0] if f else None

    def hacer(self, sql: str, *params: Any) -> int:
        r = self._ejecutar(sql, params)
        return r if isinstance(r, int) else len(r)

    def cerrar(self) -> None:
        with self._turno:
            conn, self._conn = self._conn, None
            try:
                if conn is not None:
                    conn.close()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# Personas en línea
# ---------------------------------------------------------------------------

class Presencia:
    """Quién tiene la página abierta en este momento. Vive en memoria y no sabe quién es cada visitante."""

    def __init__(self) -> None:
        self._turno = threading.Lock()
        self.gente: dict[str, tuple[float, str, bool, str | None]] = {}  # número al azar → (visto, sección, celular, nombre si es del equipo)
        self.pendiente: dict[tuple[str, str], int] = {}  # cuentas del día que faltan por guardar
        self.pico: dict[str, int] = {}

    def anotar(self, ident: str, seccion: str, celular: bool, nombre: str | None, nueva: bool, t: float | None = None) -> None:
        t = time.monotonic() if t is None else t
        dia = hoy()
        with self._turno:
            antes = self.gente.pop(ident, None)
            if antes is None and len(self.gente) >= MAX_GENTE:
                self._limpiar(t)
                if len(self.gente) >= MAX_GENTE:
                    return
            self.gente[ident] = (t, seccion, celular, nombre)  # al final: el diccionario queda ordenado por la última señal
            if nueva and antes is None:
                self._sumar(dia, "visitas")
                self._sumar(dia, "celular" if celular else "computador")
            if antes is None or antes[1] != seccion:
                self._sumar(dia, f"ver:{seccion}")
            self._limpiar(t)
            self.pico[dia] = max(self.pico.get(dia, 0), len(self.gente))

    def _sumar(self, dia: str, clave: str) -> None:
        self.pendiente[(dia, clave)] = self.pendiente.get((dia, clave), 0) + 1

    def _limpiar(self, t: float) -> None:
        for k in list(self.gente):
            if t - self.gente[k][0] <= EN_LINEA:
                break
            del self.gente[k]

    def ahora(self, t: float | None = None) -> dict[str, Any]:
        with self._turno:
            self._limpiar(time.monotonic() if t is None else t)
            gente = list(self.gente.values())
        secciones: dict[str, int] = {}
        for _, s, _, _ in gente:
            secciones[s] = secciones.get(s, 0) + 1
        return {"total": len(gente), "celular": sum(c for _, _, c, _ in gente), "secciones": dict(sorted(secciones.items(), key=lambda x: -x[1])),
                "equipo": sorted({n for _, _, _, n in gente if n})}

    def sacar(self) -> list[tuple[str, str, int]]:
        with self._turno:
            filas = [(d, k, n) for (d, k), n in self.pendiente.items()] + [(d, "pico", n) for d, n in self.pico.items()]
            self.pendiente, self.pico = {}, {}
        return filas

    def devolver(self, filas: list[tuple[str, str, int]]) -> None:
        with self._turno:
            for d, k, n in filas:
                if k == "pico":
                    self.pico[d] = max(self.pico.get(d, 0), n)
                else:
                    self.pendiente[(d, k)] = self.pendiente.get((d, k), 0) + n


class Freno:
    """Intentos fallidos recientes por conexión y por usuario. De la conexión guarda una huella que cambia al reiniciar, no la dirección."""

    def __init__(self) -> None:
        self.sal, self.fallos, self._turno = secrets.token_bytes(16), {}, threading.Lock()

    def _claves(self, quien: str, usuario: str) -> tuple[tuple[bytes, int], tuple[bytes, int]]:
        h = lambda x: hmac.new(self.sal, x.encode(), hashlib.sha256).digest()[:10]  # noqa: E731
        return (h("c" + quien), FALLOS_CONEXION), (h("u" + usuario), FALLOS_USUARIO)

    def revisar(self, quien: str, usuario: str) -> None:
        t = time.monotonic()
        with self._turno:
            for k, tope in self._claves(quien, usuario):
                recientes = [x for x in self.fallos.get(k, ()) if t - x < VENTANA_FALLOS]
                if len(recientes) >= tope:
                    minutos = int((VENTANA_FALLOS - (t - recientes[0])) // 60) + 1
                    raise Error(429, f"Demasiados intentos. Vuelve a probar en {minutos} minuto{'' if minutos == 1 else 's'}.")

    def fallo(self, quien: str, usuario: str) -> str:
        """Anota el fallo. Devuelve qué se bloqueó con este: «conexion», «usuario» (lo están probando desde muchas) o nada."""
        t = time.monotonic()
        with self._turno:
            if len(self.fallos) > 20_000:
                self.fallos = {k: v for k, v in self.fallos.items() if t - v[-1] < VENTANA_FALLOS}
            for k, tope in self._claves(quien, usuario):
                self.fallos[k] = [x for x in self.fallos.get(k, ()) if t - x < VENTANA_FALLOS][-tope:] + [t]
            return next((q for q, (k, tope) in zip(("usuario", "conexion"), reversed(self._claves(quien, usuario))) if len(self.fallos[k]) == tope), "")

    def olvidar(self, quien: str, usuario: str) -> None:
        with self._turno:
            self.fallos.pop(self._claves(quien, usuario)[0][0], None)


# ---------------------------------------------------------------------------
# Consultas
# ---------------------------------------------------------------------------

class Pedido:
    """Lo que se necesita saber de cada consulta, venga del servidor público o del de tu computador."""

    __slots__ = ("cuerpo", "token", "quien", "seguro", "agente", "local", "galleta", "yo")

    def __init__(self, cuerpo: dict[str, Any], token: str | None, quien: str, seguro: bool, agente: str, local: bool):
        self.cuerpo, self.token, self.quien, self.seguro, self.agente, self.local = cuerpo, token, quien, seguro, agente, local
        self.galleta: str | None = None
        self.yo: dict[str, Any] = {}

    def texto(self, campo: str, largo: int, obligatorio: str = "") -> str:
        v = " ".join(str(self.cuerpo.get(campo) or "").split())[:largo]
        if obligatorio and not v:
            raise Error(400, obligatorio)
        return v

    def parrafo(self, campo: str, largo: int) -> str:
        return str(self.cuerpo.get(campo) or "").strip()[:largo]


def leer_galleta(cabecera: str) -> str | None:
    pares = dict(p.strip().split("=", 1) for p in cabecera.split(";") if "=" in p)
    t = pares.get(COOKIE_SEGURA) or pares.get(COOKIE)
    return t if t and re.fullmatch(r"[A-Za-z0-9_-]{20,100}", t) else None


def es_celular(agente: str) -> bool:
    return bool(re.search(r"Mobi|Android|iPhone|iPad", agente))


def _equipo(agente: str) -> str:
    nav = next((n for p, n in (("Edg", "Edge"), ("OPR", "Opera"), ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("CriOS", "Chrome"), ("Safari", "Safari")) if p in agente), "Navegador")
    so = next((n for p, n in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"), ("Mac OS", "Mac"), ("Linux", "Linux")) if p in agente), "")
    return f"{nav} en {so}" if so else nav


class Cuentas:
    def __init__(self, url: str | None, ruta: Path, *, publico: bool, datos: Callable[[], dict[str, Any] | None] = lambda: None):
        self.bd, self.publico, self.datos = Almacen(url, ruta), publico, datos
        self.presencia, self.freno = Presencia(), Freno()
        self.encendida, self._turno = ahora(), threading.RLock()
        self._lista, self._reintentar, self._guardado = False, 0.0, time.monotonic()
        self._faciles: set[int] = set()  # quién entró con una clave fácil de adivinar: se le pide cambiarla
        self._conocidos: dict[str, tuple[float, str | None]] = {}  # sesión → nombre, para no preguntar a la base en cada señal
        # En el plan gratis de Render el disco se borra al reiniciar: si las cuentas quedan ahí, hay que decirlo.
        self.permanente = bool(url or os.environ.get("VIGIA_CUENTAS_DB") or not os.environ.get("RENDER"))

    # -- arranque ---------------------------------------------------------------

    def _preparar(self) -> None:
        if self._lista:
            return
        with self._turno:
            if self._lista:
                return
            if time.monotonic() < self._reintentar:
                raise Error(503, "La base de las cuentas no responde. Intenta en un momento.")
            try:
                self._admin_inicial()
                self._lista = True
            except Exception as exc:
                self._reintentar = time.monotonic() + 15
                log.error("No se pudo abrir la base de las cuentas: %s", type(exc).__name__)
                raise Error(503, "La base de las cuentas no responde. El resto de Vigía sigue funcionando.") from exc

    def _admin_inicial(self) -> None:
        clave = os.environ.get("VIGIA_ADMIN_CLAVE", "")
        nombre = (os.environ.get("VIGIA_ADMIN_USUARIO") or "admin").strip().lower()
        u = self.bd.uno("SELECT * FROM cuentas_usuarios WHERE usuario = ?", nombre)
        if u and clave and facil(clave, nombre) and coincide(clave, u["clave"]):
            self._faciles.add(u["id"])
        if not clave or (u and u["clave_env"] and coincide(clave, u["clave_env"])):
            return  # si ya se usó esa clave, manda la que la persona haya puesto después en la página
        cifrada = cifrar(clave)
        if u:
            self.bd.hacer("UPDATE cuentas_usuarios SET clave = ?, clave_env = ?, rol = 'admin', activo = 1, debe_cambiar = 0 WHERE id = ?", cifrada, cifrada, u["id"])
            self.bd.hacer("DELETE FROM cuentas_sesiones WHERE usuario_id = ?", u["id"])
            self._anotar(None, "Clave del administrador puesta desde el servidor", nombre)
        else:
            self.bd.hacer("INSERT INTO cuentas_usuarios (usuario, nombre, clave, rol, creado, clave_env) VALUES (?,?,?,'admin',?,?)",
                          nombre, "Administrador", cifrada, ahora(), cifrada)

    def _anotar(self, usuario: str | None, accion: str, detalle: str = "") -> None:
        self.bd.hacer("INSERT INTO cuentas_registro (fecha, usuario, accion, detalle) VALUES (?,?,?,?)", ahora(), usuario, accion, detalle[:300])

    # -- atención ---------------------------------------------------------------

    def atender(self, metodo: str, ruta: str, p: Pedido) -> tuple[int, dict[str, Any], str | None]:
        """Devuelve (código, respuesta, cookie). Nunca lanza errores."""
        try:
            for m, patron, funcion, rol in _RUTAS:
                hay = patron.fullmatch(ruta) if m == metodo else None
                if hay:
                    self._preparar()
                    if rol:
                        p.yo = self._exigir(p, rol)
                    return 200, funcion(self, p, *(int(x) for x in hay.groups())), p.galleta
            return 404, {"detail": "Esta dirección no existe."}, None
        except Error as exc:
            return exc.codigo, {"detail": str(exc)}, p.galleta
        except Exception as exc:  # noqa: BLE001
            log.exception("Falló %s %s", metodo, ruta)
            if type(exc).__module__.startswith("psycopg"):
                return 503, {"detail": "La base de las cuentas no responde. Intenta en un momento."}, None
            return 500, {"detail": "Algo falló al responder. Intenta otra vez."}, None

    def _sesion(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        s = self.bd.uno("SELECT s.huella, s.creada, s.vista, u.id, u.usuario, u.nombre, u.rol, u.activo, u.debe_cambiar "
                        "FROM cuentas_sesiones s JOIN cuentas_usuarios u ON u.id = s.usuario_id WHERE s.huella = ?", _huella(token))
        if not s:
            return None
        t = datetime.now(timezone.utc)
        if not s["activo"] or t - datetime.fromisoformat(s["creada"]) > timedelta(days=SESION_DIAS) or (t - datetime.fromisoformat(s["vista"])).total_seconds() > SESION_QUIETA:
            self.bd.hacer("DELETE FROM cuentas_sesiones WHERE huella = ?", s["huella"])
            return None
        if (t - datetime.fromisoformat(s["vista"])).total_seconds() > 300:
            self.bd.hacer("UPDATE cuentas_sesiones SET vista = ? WHERE huella = ?", ahora(), s["huella"])
        return s

    def _exigir(self, p: Pedido, rol: str) -> dict[str, Any]:
        s = self._sesion(p.token)
        if not s:
            raise Error(401, "Tu sesión terminó. Entra otra vez.")
        if rol == "admin" and s["rol"] != "admin":
            raise Error(403, "Solo quien administra Vigía puede hacer esto.")
        if s["debe_cambiar"] and rol != "clave":
            raise Error(403, "Primero cambia la clave temporal por una tuya.")
        return s

    def _abrir_sesion(self, p: Pedido, u: dict[str, Any]) -> None:
        token = secrets.token_urlsafe(32)
        limite = (datetime.now(timezone.utc) - timedelta(days=SESION_DIAS)).isoformat(timespec="seconds")
        self.bd.hacer("DELETE FROM cuentas_sesiones WHERE creada < ?", limite)
        self.bd.hacer("INSERT INTO cuentas_sesiones (huella, usuario_id, creada, vista, equipo) VALUES (?,?,?,?,?)", _huella(token), u["id"], ahora(), ahora(), _equipo(p.agente))
        self.bd.hacer("UPDATE cuentas_usuarios SET ultimo_ingreso = ? WHERE id = ?", ahora(), u["id"])
        p.galleta = self._galleta(token, SESION_DIAS * 86400, p.seguro)

    @staticmethod
    def _galleta(valor: str, dura: int, seguro: bool) -> str:
        return f"{COOKIE_SEGURA if seguro else COOKIE}={valor}; Path=/; HttpOnly; SameSite=Strict; Max-Age={dura}" + ("; Secure" if seguro else "")

    def _cerrar_sesiones(self, uid: int, menos: str = "") -> None:
        self.bd.hacer("DELETE FROM cuentas_sesiones WHERE usuario_id = ? AND huella <> ?", uid, menos)
        self._conocidos.clear()

    # -- presencia ----------------------------------------------------------------

    def senal(self, p: Pedido) -> None:
        """Aviso del navegador de que la página sigue abierta. No espera a la base: si no responde, la cuenta en línea funciona igual."""
        ident = str(p.cuerpo.get("id") or "")
        seccion = str(p.cuerpo.get("seccion") or "")
        if not re.fullmatch(r"[a-z0-9]{12,40}", ident):
            return
        nombre = None
        if p.token and self._lista:
            t, h = time.monotonic(), _huella(p.token)
            conocido = self._conocidos.get(h)
            if not conocido or t - conocido[0] > 300:
                try:
                    s = self._sesion(p.token)
                except Exception:  # noqa: BLE001
                    s = None
                if len(self._conocidos) > 2000:
                    self._conocidos.clear()
                conocido = self._conocidos[h] = (t, s["nombre"] if s else None)
            nombre = conocido[1]
        self.presencia.anotar(ident, seccion if seccion in SECCIONES else "inicio", es_celular(p.agente), nombre, bool(p.cuerpo.get("nueva")))
        if time.monotonic() - self._guardado > 60:
            self.guardar_dias()

    def guardar_dias(self) -> None:
        self._guardado = time.monotonic()
        filas = self.presencia.sacar()
        try:
            if filas:
                self._preparar()
            while filas:
                d, k, n = filas[-1]
                nuevo = "CASE WHEN excluded.n > cuentas_dias.n THEN excluded.n ELSE cuentas_dias.n END" if k == "pico" else "cuentas_dias.n + excluded.n"
                self.bd.hacer(f"INSERT INTO cuentas_dias (dia, clave, n) VALUES (?,?,?) ON CONFLICT (dia, clave) DO UPDATE SET n = {nuevo}", d, k, n)
                filas.pop()
        except Exception as exc:  # noqa: BLE001
            self.presencia.devolver(filas)
            log.warning("No se pudieron guardar las visitas: %s", type(exc).__name__)

    # -- mi cuenta ------------------------------------------------------------------

    def ver_cuenta(self, p: Pedido) -> dict[str, Any]:
        s = self._sesion(p.token)
        hay_admin = bool(s) or bool(self.bd.uno("SELECT id FROM cuentas_usuarios WHERE rol = 'admin' LIMIT 1"))
        r: dict[str, Any] = {"usuario": None, "primera_vez": not hay_admin and p.local and not self.publico, "sin_configurar": not hay_admin and not (p.local and not self.publico)}
        if s:
            r["usuario"] = {k: s[k] for k in ("id", "usuario", "nombre", "rol")} | {"debe_cambiar": bool(s["debe_cambiar"]), "clave_facil": s["id"] in self._faciles}
            r["pendientes"] = self.bd.uno("SELECT COUNT(*) AS n FROM cuentas_asignaciones WHERE usuario_id = ? AND estado <> 'listo'", s["id"])["n"]
        return r

    def crear_admin(self, p: Pedido) -> dict[str, Any]:
        """Solo en tu computador y solo mientras no exista ningún administrador."""
        if self.publico or not p.local:
            raise Error(403, "En internet, la clave del administrador se pone en Render con la variable VIGIA_ADMIN_CLAVE.")
        with self._turno:
            if self.bd.uno("SELECT id FROM cuentas_usuarios WHERE rol = 'admin' LIMIT 1"):
                raise Error(409, "Ya hay un administrador. Entra con su usuario y su clave.")
            clave = self._clave_valida(p.cuerpo.get("clave"), "admin")
            self.bd.hacer("INSERT INTO cuentas_usuarios (usuario, nombre, clave, rol, creado) VALUES ('admin','Administrador',?,'admin',?)", cifrar(clave), ahora())
        self._abrir_sesion(p, self.bd.uno("SELECT id FROM cuentas_usuarios WHERE usuario = 'admin'") or {})
        self._anotar("admin", "Creó la cuenta de administrador")
        return {"ok": True}

    def entrar(self, p: Pedido) -> dict[str, Any]:
        usuario, clave = p.texto("usuario", 60).lower(), str(p.cuerpo.get("clave") or "")[:300]
        if not usuario or not clave:
            raise Error(400, "Escribe tu usuario y tu clave.")
        self.freno.revisar(p.quien, usuario)
        u = self.bd.uno("SELECT * FROM cuentas_usuarios WHERE usuario = ?", usuario)
        if not coincide(clave, u["clave"] if u else _FALSA) or not u:
            bloqueo = self.freno.fallo(p.quien, usuario)
            if bloqueo and u:
                self._anotar(usuario, "Intentos fallidos de entrar", f"Se bloqueó esa conexión por {VENTANA_FALLOS // 60} minutos" if bloqueo == "conexion"
                             else f"Están probando claves desde muchas conexiones: se bloqueó el ingreso de este usuario por {VENTANA_FALLOS // 60} minutos")
            raise Error(401, "El usuario o la clave no son correctos.")
        if not u["activo"]:
            raise Error(403, "Esta cuenta está desactivada. Habla con quien administra Vigía.")
        self.freno.olvidar(p.quien, usuario)
        (self._faciles.add if facil(clave, usuario) and not u["debe_cambiar"] else self._faciles.discard)(u["id"])
        self._abrir_sesion(p, u)
        self._anotar(usuario, "Entró", _equipo(p.agente))
        return {"ok": True}

    def salir(self, p: Pedido) -> dict[str, Any]:
        if p.token:
            self.bd.hacer("DELETE FROM cuentas_sesiones WHERE huella = ?", _huella(p.token))
            self._conocidos.pop(_huella(p.token), None)
        p.galleta = self._galleta("", 0, p.seguro)
        return {"ok": True}

    @staticmethod
    def _clave_valida(clave: Any, usuario: str) -> str:
        clave = str(clave or "")
        if len(clave) < 10:
            raise Error(400, "La clave debe tener al menos 10 caracteres.")
        if len(clave) > 200:
            raise Error(400, "La clave es demasiado larga.")
        if facil(clave, usuario):
            raise Error(400, "Esa clave es fácil de adivinar. Usa tres o cuatro palabras que no tengan relación, por ejemplo.")
        return clave

    def cambiar_clave(self, p: Pedido) -> dict[str, Any]:
        u = self.bd.uno("SELECT * FROM cuentas_usuarios WHERE id = ?", p.yo["id"]) or {}
        self.freno.revisar(p.quien, u["usuario"])
        if not coincide(str(p.cuerpo.get("actual") or "")[:300], u["clave"]):
            self.freno.fallo(p.quien, u["usuario"])
            raise Error(400, "La clave actual no es correcta.")
        nueva = self._clave_valida(p.cuerpo.get("nueva"), u["usuario"])
        if nueva == p.cuerpo.get("actual"):
            raise Error(400, "La clave nueva debe ser distinta de la actual.")
        self.bd.hacer("UPDATE cuentas_usuarios SET clave = ?, debe_cambiar = 0 WHERE id = ?", cifrar(nueva), u["id"])
        self._faciles.discard(u["id"])
        self._cerrar_sesiones(u["id"], menos=p.yo["huella"])
        self._anotar(u["usuario"], "Cambió su clave")
        return {"ok": True}

    # -- lo que me asignaron ----------------------------------------------------------

    def mi_trabajo(self, p: Pedido) -> dict[str, Any]:
        return {"asignaciones": self._asignaciones("WHERE a.usuario_id = ?", p.yo["id"]), "estados": ESTADOS, "tipos": TIPOS}

    def avanzar(self, p: Pedido, aid: int) -> dict[str, Any]:
        a = self.bd.uno("SELECT * FROM cuentas_asignaciones WHERE id = ? AND usuario_id = ?", aid, p.yo["id"])
        if not a:
            raise Error(404, "Esa asignación ya no está en tu lista.")
        estado = p.texto("estado", 20) or a["estado"]
        if estado not in ESTADOS:
            raise Error(400, "Ese estado no existe.")
        respuesta = p.parrafo("respuesta", 4000) if "respuesta" in p.cuerpo else a["respuesta"]
        self.bd.hacer("UPDATE cuentas_asignaciones SET estado = ?, respuesta = ?, actualizada = ? WHERE id = ?", estado, respuesta, ahora(), aid)
        if estado != a["estado"]:
            self._anotar(p.yo["usuario"], f"Marcó como «{ESTADOS[estado].lower()}»", a["titulo"])
        return {"ok": True}

    def _asignaciones(self, donde: str = "", *params: Any) -> list[dict[str, Any]]:
        return self.bd.filas(f"""SELECT a.*, u.nombre AS persona, u.usuario FROM cuentas_asignaciones a LEFT JOIN cuentas_usuarios u ON u.id = a.usuario_id {donde}
            ORDER BY CASE a.estado WHEN 'listo' THEN 1 ELSE 0 END, CASE WHEN a.plazo IS NULL THEN 1 ELSE 0 END, a.plazo, a.id DESC LIMIT 1000""", *params)

    # -- administración ------------------------------------------------------------------

    def resumen(self, p: Pedido) -> dict[str, Any]:
        self.guardar_dias()
        desde = (datetime.now(COLOMBIA).date() - timedelta(days=29)).isoformat()
        dias: dict[str, dict[str, int]] = {}
        for r in self.bd.filas("SELECT dia, clave, n FROM cuentas_dias WHERE dia >= ?", desde):
            dias.setdefault(r["dia"], {})[r["clave"]] = r["n"]
        de_hoy = dias.get(hoy(), {})
        serie = []
        for i in range(30):
            d = (datetime.now(COLOMBIA).date() - timedelta(days=29 - i)).isoformat()
            serie.append({"dia": d, "visitas": dias.get(d, {}).get("visitas", 0), "pico": dias.get(d, {}).get("pico", 0)})
        u = self.bd.uno("SELECT COUNT(*) AS total, SUM(activo) AS activos FROM cuentas_usuarios") or {}
        a = self.bd.uno("SELECT COUNT(*) AS n FROM cuentas_asignaciones WHERE estado <> 'listo'") or {}
        return {
            "en_linea": self.presencia.ahora(),
            "hoy": {"visitas": de_hoy.get("visitas", 0), "pico": de_hoy.get("pico", 0), "celular": de_hoy.get("celular", 0),
                    "secciones": {k[4:]: n for k, n in sorted(de_hoy.items(), key=lambda x: -x[1]) if k.startswith("ver:")}},
            "dias": serie, "usuarios": {"total": u.get("total") or 0, "activos": int(u.get("activos") or 0)}, "asignaciones_abiertas": a.get("n") or 0,
            "servidor": {"encendido": self.encendida, "permanente": self.permanente, "datos": self.datos(), "publico": self.publico},
        }

    def en_linea(self, p: Pedido) -> dict[str, Any]:
        return self.presencia.ahora()

    def usuarios(self, p: Pedido) -> dict[str, Any]:
        abiertas = {r["usuario_id"]: r for r in self.bd.filas(
            "SELECT usuario_id, SUM(CASE WHEN estado = 'listo' THEN 0 ELSE 1 END) AS abiertas, COUNT(*) AS total FROM cuentas_asignaciones GROUP BY usuario_id")}
        sesiones: dict[int, list[dict[str, Any]]] = {}
        for s in self.bd.filas("SELECT usuario_id, vista, equipo FROM cuentas_sesiones ORDER BY vista DESC"):
            sesiones.setdefault(s["usuario_id"], []).append({"vista": s["vista"], "equipo": s["equipo"]})
        lista = self.bd.filas("SELECT id, usuario, nombre, rol, activo, debe_cambiar, creado, creado_por, ultimo_ingreso FROM cuentas_usuarios ORDER BY activo DESC, rol, nombre")
        for u in lista:
            u["activo"], u["debe_cambiar"] = bool(u["activo"]), bool(u["debe_cambiar"])
            u["abiertas"], u["asignadas"] = (int(abiertas[u["id"]][k] or 0) if u["id"] in abiertas else 0 for k in ("abiertas", "total"))
            u["sesiones"] = sesiones.get(u["id"], [])
        return {"usuarios": lista, "roles": ROLES, "yo": p.yo["id"]}

    def crear_usuario(self, p: Pedido) -> dict[str, Any]:
        usuario = p.texto("usuario", 60, "Escribe el usuario.").lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,29}", usuario):
            raise Error(400, "El usuario debe tener entre 3 y 30 letras o números, sin espacios ni tildes.")
        nombre = p.texto("nombre", 80, "Escribe el nombre de la persona.")
        rol = p.texto("rol", 20) or "equipo"
        if rol not in ROLES:
            raise Error(400, "Ese rol no existe.")
        clave = self._clave_valida(p.cuerpo["clave"], usuario) if p.cuerpo.get("clave") else clave_temporal()
        cifrada = cifrar(clave)
        with self._turno:
            if self.bd.uno("SELECT id FROM cuentas_usuarios WHERE usuario = ?", usuario):
                raise Error(409, f"Ya existe el usuario «{usuario}».")
            self.bd.hacer("INSERT INTO cuentas_usuarios (usuario, nombre, clave, rol, debe_cambiar, creado, creado_por) VALUES (?,?,?,?,1,?,?)",
                          usuario, nombre, cifrada, rol, ahora(), p.yo["usuario"])
        self._anotar(p.yo["usuario"], "Creó un usuario", f"{nombre} ({usuario}), {ROLES[rol]}")
        return {"usuario": usuario, "nombre": nombre, "clave": clave}

    def _otro(self, uid: int, p: Pedido, accion: str) -> dict[str, Any]:
        u = self.bd.uno("SELECT * FROM cuentas_usuarios WHERE id = ?", uid)
        if not u:
            raise Error(404, "Ese usuario ya no existe.")
        if uid == p.yo["id"]:  # así siempre queda al menos quien está administrando
            raise Error(400, f"No puedes {accion} tu propia cuenta.")
        return u

    def editar_usuario(self, p: Pedido, uid: int) -> dict[str, Any]:
        with self._turno:
            u = self.bd.uno("SELECT * FROM cuentas_usuarios WHERE id = ?", uid)
            if not u:
                raise Error(404, "Ese usuario ya no existe.")
            nombre = p.texto("nombre", 80) or u["nombre"]
            rol = p.texto("rol", 20) or u["rol"]
            activo = int(bool(p.cuerpo["activo"])) if "activo" in p.cuerpo else u["activo"]
            if rol not in ROLES:
                raise Error(400, "Ese rol no existe.")
            if rol != u["rol"] or activo != u["activo"]:
                self._otro(uid, p, "desactivar" if activo != u["activo"] else "cambiarle el rol a")
            self.bd.hacer("UPDATE cuentas_usuarios SET nombre = ?, rol = ?, activo = ? WHERE id = ?", nombre, rol, activo, uid)
            if not activo:
                self._cerrar_sesiones(uid)
        self._conocidos.clear()
        cambios = [f"nombre: {nombre}"] * (nombre != u["nombre"]) + [f"rol: {ROLES[rol]}"] * (rol != u["rol"]) + ["activado" if activo else "desactivado"] * (activo != u["activo"])
        if cambios:
            self._anotar(p.yo["usuario"], "Cambió un usuario", f"{u['usuario']}, {', '.join(cambios)}")
        return {"ok": True}

    def clave_nueva(self, p: Pedido, uid: int) -> dict[str, Any]:
        u = self._otro(uid, p, "restablecer desde aquí la clave de")
        clave = clave_temporal()
        self.bd.hacer("UPDATE cuentas_usuarios SET clave = ?, debe_cambiar = 1 WHERE id = ?", cifrar(clave), uid)
        self._cerrar_sesiones(uid)
        self._anotar(p.yo["usuario"], "Dio una clave temporal", u["usuario"])
        return {"usuario": u["usuario"], "nombre": u["nombre"], "clave": clave}

    def cerrar_sesiones(self, p: Pedido, uid: int) -> dict[str, Any]:
        u = self.bd.uno("SELECT usuario FROM cuentas_usuarios WHERE id = ?", uid)
        if not u:
            raise Error(404, "Ese usuario ya no existe.")
        self._cerrar_sesiones(uid, menos=p.yo["huella"])
        self._anotar(p.yo["usuario"], "Cerró las sesiones", u["usuario"])
        return {"ok": True}

    def borrar_usuario(self, p: Pedido, uid: int) -> dict[str, Any]:
        with self._turno:
            u = self._otro(uid, p, "eliminar")
            self.bd.hacer("UPDATE cuentas_asignaciones SET usuario_id = NULL WHERE usuario_id = ?", uid)  # su trabajo queda, sin dueño, para reasignarlo
            self._cerrar_sesiones(uid)
            self.bd.hacer("DELETE FROM cuentas_usuarios WHERE id = ?", uid)
        self._anotar(p.yo["usuario"], "Eliminó un usuario", f"{u['nombre']} ({u['usuario']})")
        return {"ok": True}

    def asignaciones(self, p: Pedido) -> dict[str, Any]:
        return {"asignaciones": self._asignaciones(), "estados": ESTADOS, "tipos": TIPOS,
                "personas": self.bd.filas("SELECT id, nombre, usuario FROM cuentas_usuarios WHERE activo = 1 ORDER BY nombre")}

    def _persona(self, valor: Any) -> dict[str, Any]:
        u = self.bd.uno("SELECT id, nombre FROM cuentas_usuarios WHERE id = ? AND activo = 1", int(valor)) if str(valor or "").isdigit() else None
        if not u:
            raise Error(400, "Elige a quién se lo asignas.")
        return u

    @staticmethod
    def _plazo(valor: Any) -> str | None:
        if not valor:
            return None
        try:
            return datetime.strptime(str(valor), "%Y-%m-%d").date().isoformat()
        except ValueError as exc:
            raise Error(400, "La fecha no es válida.") from exc

    def asignar(self, p: Pedido) -> dict[str, Any]:
        tipo, clave = p.texto("tipo", 20), p.texto("clave", 400, "Falta qué se va a revisar.")
        if tipo not in TIPOS:
            raise Error(400, "Eso no se puede asignar.")
        plazo, titulo = self._plazo(p.cuerpo.get("plazo")), p.texto("titulo", 300) or clave
        with self._turno:
            u = self._persona(p.cuerpo.get("usuario_id"))
            if self.bd.uno("SELECT id FROM cuentas_asignaciones WHERE usuario_id = ? AND tipo = ? AND clave = ? AND estado <> 'listo'", u["id"], tipo, clave):
                raise Error(409, f"{u['nombre']} ya lo tiene asignado.")
            self.bd.hacer("INSERT INTO cuentas_asignaciones (usuario_id, tipo, clave, titulo, nota, plazo, estado, creada_por, creada, actualizada) VALUES (?,?,?,?,?,?,'pendiente',?,?,?)",
                          u["id"], tipo, clave, titulo, p.parrafo("nota", 2000), plazo, p.yo["usuario"], ahora(), ahora())
        self._anotar(p.yo["usuario"], f"Asignó a {u['nombre']}", titulo)
        return {"ok": True, "persona": u["nombre"]}

    def editar_asignacion(self, p: Pedido, aid: int) -> dict[str, Any]:
        a = self.bd.uno("SELECT * FROM cuentas_asignaciones WHERE id = ?", aid)
        if not a:
            raise Error(404, "Esa asignación ya no existe.")
        u = self._persona(p.cuerpo["usuario_id"]) if "usuario_id" in p.cuerpo else None
        estado = p.texto("estado", 20) or a["estado"]
        if estado not in ESTADOS:
            raise Error(400, "Ese estado no existe.")
        self.bd.hacer("UPDATE cuentas_asignaciones SET usuario_id = ?, estado = ?, nota = ?, plazo = ?, actualizada = ? WHERE id = ?", u["id"] if u else a["usuario_id"], estado,
                      p.parrafo("nota", 2000) if "nota" in p.cuerpo else a["nota"], self._plazo(p.cuerpo["plazo"]) if "plazo" in p.cuerpo else a["plazo"], ahora(), aid)
        self._anotar(p.yo["usuario"], f"Reasignó a {u['nombre']}" if u and u["id"] != a["usuario_id"] else "Cambió una asignación", a["titulo"])
        return {"ok": True}

    def borrar_asignacion(self, p: Pedido, aid: int) -> dict[str, Any]:
        a = self.bd.uno("SELECT titulo FROM cuentas_asignaciones WHERE id = ?", aid)
        if not a:
            raise Error(404, "Esa asignación ya no existe.")
        self.bd.hacer("DELETE FROM cuentas_asignaciones WHERE id = ?", aid)
        self._anotar(p.yo["usuario"], "Quitó una asignación", a["titulo"])
        return {"ok": True}

    def registro(self, p: Pedido) -> dict[str, Any]:
        tope = self.bd.uno("SELECT MAX(id) AS n FROM cuentas_registro") or {}
        self.bd.hacer("DELETE FROM cuentas_registro WHERE id <= ?", (tope.get("n") or 0) - MAX_REGISTRO)
        return {"registro": self.bd.filas("SELECT fecha, usuario, accion, detalle FROM cuentas_registro ORDER BY id DESC LIMIT 200")}


_RUTAS: list[tuple[str, re.Pattern[str], Callable[..., dict[str, Any]], str]] = [(m, re.compile(r), f, rol) for m, r, f, rol in (
    ("GET", r"/api/cuenta", Cuentas.ver_cuenta, ""),
    ("POST", r"/api/cuenta/entrar", Cuentas.entrar, ""),
    ("POST", r"/api/cuenta/crear-admin", Cuentas.crear_admin, ""),
    ("POST", r"/api/cuenta/salir", Cuentas.salir, ""),
    ("POST", r"/api/cuenta/clave", Cuentas.cambiar_clave, "clave"),
    ("GET", r"/api/cuenta/trabajo", Cuentas.mi_trabajo, "equipo"),
    ("POST", r"/api/cuenta/trabajo/(\d{1,12})", Cuentas.avanzar, "equipo"),
    ("GET", r"/api/admin/resumen", Cuentas.resumen, "admin"),
    ("GET", r"/api/admin/en-linea", Cuentas.en_linea, "admin"),
    ("GET", r"/api/admin/usuarios", Cuentas.usuarios, "admin"),
    ("POST", r"/api/admin/usuarios", Cuentas.crear_usuario, "admin"),
    ("PUT", r"/api/admin/usuarios/(\d{1,12})", Cuentas.editar_usuario, "admin"),
    ("DELETE", r"/api/admin/usuarios/(\d{1,12})", Cuentas.borrar_usuario, "admin"),
    ("POST", r"/api/admin/usuarios/(\d{1,12})/clave", Cuentas.clave_nueva, "admin"),
    ("POST", r"/api/admin/usuarios/(\d{1,12})/cerrar", Cuentas.cerrar_sesiones, "admin"),
    ("GET", r"/api/admin/asignaciones", Cuentas.asignaciones, "admin"),
    ("POST", r"/api/admin/asignaciones", Cuentas.asignar, "admin"),
    ("PUT", r"/api/admin/asignaciones/(\d{1,12})", Cuentas.editar_asignacion, "admin"),
    ("DELETE", r"/api/admin/asignaciones/(\d{1,12})", Cuentas.borrar_asignacion, "admin"),
    ("GET", r"/api/admin/registro", Cuentas.registro, "admin"),
)]


def es_mia(ruta: str) -> bool:
    return ruta in ("/api/presencia", "/api/cuenta") or ruta.startswith(("/api/cuenta/", "/api/admin/"))


def leer_cuerpo(crudo: bytes) -> dict[str, Any]:
    try:
        d = json.loads(crudo) if crudo else {}
    except (ValueError, RecursionError):  # lo segundo, con miles de corchetes uno dentro de otro
        d = None
    if not isinstance(d, dict):
        raise Error(400, "Solicitud no válida.")
    return d


def abrir(ruta_bd: Path, *, publico: bool, datos: Callable[[], dict[str, Any] | None] = lambda: None) -> Cuentas:
    archivo = os.environ.get("VIGIA_CUENTAS_DB")
    return Cuentas(os.environ.get("VIGIA_CUENTAS_URL") or None, Path(archivo) if archivo else Path(ruta_bd).with_name("cuentas.db"), publico=publico, datos=datos)
