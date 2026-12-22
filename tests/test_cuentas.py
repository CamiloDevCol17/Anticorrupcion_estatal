"""Ingreso, administración y personas en línea (cuentas.py). Con VIGIA_PRUEBA_PG=postgresql://… se repite todo en PostgreSQL."""
import os
import sys
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import cuentas  # noqa: E402

CLAVE = "Prueba.larga.2026"
PG = os.environ.get("VIGIA_PRUEBA_PG")
MOVIL = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/130 Mobile Safari/537.36"
PC = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36"


@pytest.fixture(params=["sqlite", *(["postgres"] if PG else [])])
def nueva(request, tmp_path, monkeypatch):
    """Devuelve una función que abre Vigía otra vez sobre la misma base, como cuando el servidor se reinicia."""
    monkeypatch.setattr(cuentas, "_N", 2**10)  # la fuerza real de la clave se prueba aparte: aquí solo haría lentas las pruebas
    monkeypatch.setenv("VIGIA_ADMIN_CLAVE", CLAVE)
    url, abiertas = None, []
    if request.param == "postgres":
        import psycopg

        esquema = "t" + uuid.uuid4().hex[:10]
        with psycopg.connect(PG, autocommit=True) as c:
            c.execute(f"CREATE SCHEMA {esquema}")
        url = f"{PG}{'&' if '?' in PG else '?'}options=-csearch_path%3D{esquema}"

    def abrir(publico=True):
        abiertas.append(cuentas.Cuentas(url, tmp_path / "cuentas.db", publico=publico))
        return abiertas[-1]

    yield abrir
    for c in abiertas:
        c.bd.cerrar()


class Navegador:
    def __init__(self, c, quien="1.1.1.1", local=False, agente=PC):
        self.c, self.quien, self.local, self.agente, self.token = c, quien, local, agente, None

    def __call__(self, metodo, ruta, codigo=200, **cuerpo):
        n, d, galleta = self.c.atender(metodo, ruta, cuentas.Pedido(cuerpo, self.token, self.quien, True, self.agente, self.local))
        if galleta:
            assert "HttpOnly" in galleta and "SameSite=Strict" in galleta and "Secure" in galleta and galleta.startswith("__Host-")
            self.token = cuentas.leer_galleta(galleta.split(";")[0])
        assert n == codigo, (n, d)
        return d

    def entrar(self, usuario, clave, codigo=200):
        return self("POST", "/api/cuenta/entrar", codigo, usuario=usuario, clave=clave)


@pytest.fixture
def admin(nueva):
    a = Navegador(nueva())
    a.entrar("admin", CLAVE)
    return a


def _equipo(admin, usuario="ana", rol="equipo"):
    """Crea a alguien del equipo y entra con su clave ya cambiada."""
    d = admin("POST", "/api/admin/usuarios", usuario=usuario, nombre=f"{usuario.title()} Pérez", rol=rol)
    n = Navegador(admin.c, quien=f"2.2.2.{len(usuario)}")
    n.entrar(usuario, d["clave"])
    n("POST", "/api/cuenta/clave", actual=d["clave"], nueva="Otra.clave.9")
    n.id = n("GET", "/api/cuenta")["usuario"]["id"]
    return n


def test_la_clave_se_guarda_cifrada_y_cuesta_probarla():
    h = cuentas.cifrar(CLAVE)
    assert CLAVE not in h and h != cuentas.cifrar(CLAVE) and h.startswith("scrypt$16384$8$5$")
    assert cuentas.coincide(CLAVE, h) and not cuentas.coincide(CLAVE.lower(), h) and not cuentas.coincide(CLAVE, "roto")


def test_entrar_y_salir(admin):
    yo = admin("GET", "/api/cuenta")["usuario"]
    assert yo["usuario"] == "admin" and yo["rol"] == "admin" and "clave" not in yo
    sesion = admin.c.bd.uno("SELECT * FROM cuentas_sesiones")
    assert admin.token not in str(sesion), "con la base en la mano no se puede entrar"
    viejo = admin.token
    admin("POST", "/api/cuenta/salir")
    admin.token = viejo
    assert admin("GET", "/api/cuenta")["usuario"] is None
    admin("GET", "/api/admin/usuarios", 401)


def test_no_dice_si_el_usuario_existe_y_frena_los_intentos(admin):
    n = Navegador(admin.c, quien="9.9.9.9")
    assert n.entrar("admin", "mala", 401) == n.entrar("nadie", "mala", 401)
    for _ in range(4):
        n.entrar("admin", "mala", 401)
    n.entrar("admin", CLAVE, 429)  # ni con la clave buena, desde esa conexión
    Navegador(admin.c, quien="8.8.8.8").entrar("admin", CLAVE)  # el dueño sigue entrando desde otra


@pytest.mark.parametrize("metodo,ruta", [(m, r.pattern.replace(r"(\d{1,12})", "1")) for m, r, _, rol in cuentas._RUTAS if rol == "admin"])
def test_solo_el_admin_administra(admin, metodo, ruta):
    Navegador(admin.c)(metodo, ruta, 401)
    _equipo(admin)(metodo, ruta, 403)


def test_crear_usuario_con_clave_temporal(admin):
    d = admin("POST", "/api/admin/usuarios", usuario="Ana.P", nombre="  Ana   Pérez ", rol="equipo")
    assert d["usuario"] == "ana.p" and d["nombre"] == "Ana Pérez" and len(d["clave"]) == 14
    ana = Navegador(admin.c, quien="3.3.3.3")
    ana.entrar("ana.p", d["clave"])
    assert ana("GET", "/api/cuenta")["usuario"]["debe_cambiar"]
    ana("GET", "/api/cuenta/trabajo", 403)  # primero cambia la clave
    ana("POST", "/api/cuenta/clave", 400, actual="otra", nueva="Buena.clave.1")
    ana("POST", "/api/cuenta/clave", 400, actual=d["clave"], nueva="corta")
    ana("POST", "/api/cuenta/clave", actual=d["clave"], nueva="Buena.clave.1")
    assert ana("GET", "/api/cuenta/trabajo")["asignaciones"] == []
    for malo in (dict(usuario="ana.p", nombre="X"), dict(usuario="con espacio", nombre="X"), dict(usuario="beto", nombre=""), dict(usuario="beto", nombre="B", rol="jefe"),
                 dict(usuario="beto", nombre="B", clave="12345678")):
        n, _, _ = admin.c.atender("POST", "/api/admin/usuarios", cuentas.Pedido(malo, admin.token, "", True, "", False))
        assert n in (400, 409), malo


def test_gestionar_usuarios(admin):
    ana = _equipo(admin)
    ruta = f"/api/admin/usuarios/{ana.id}"
    admin("PUT", ruta, activo=False)
    ana("GET", "/api/cuenta/trabajo", 401)  # sale de inmediato
    ana.entrar("ana", "Otra.clave.9", 403)
    admin("PUT", ruta, activo=True, nombre="Ana María", rol="admin")
    ana.entrar("ana", "Otra.clave.9")
    assert [u["nombre"] for u in ana("GET", "/api/admin/usuarios")["usuarios"]] == ["Administrador", "Ana María"]
    d = admin("POST", ruta + "/clave")
    ana("GET", "/api/admin/usuarios", 401)
    ana.entrar("ana", "Otra.clave.9", 401)
    ana.entrar("ana", d["clave"])
    admin("POST", ruta + "/cerrar")
    assert ana("GET", "/api/cuenta")["usuario"] is None
    admin("DELETE", ruta)
    ana.entrar("ana", d["clave"], 401)
    acciones = [r["accion"] for r in admin("GET", "/api/admin/registro")["registro"]]
    assert {"Creó un usuario", "Cambió un usuario", "Dio una clave temporal", "Eliminó un usuario", "Entró"} <= set(acciones)


def test_nunca_se_queda_sin_administrador(admin):
    yo = admin("GET", "/api/admin/usuarios")["yo"]
    ruta = f"/api/admin/usuarios/{yo}"
    admin("DELETE", ruta, 400)
    admin("PUT", ruta, 400, activo=False)
    admin("PUT", ruta, 400, rol="equipo")
    admin("PUT", ruta, nombre="Quien administra")


def test_asignar_y_responder(admin):
    ana, beto = _equipo(admin), _equipo(admin, "beto")
    pedido = dict(tipo="contrato", clave="CO1.PCCNTR.1", titulo="Alcaldía con <b>Empresa</b>", nota="Mira si la obra existe", plazo="2030-01-15")
    assert admin("POST", "/api/admin/asignaciones", usuario_id=ana.id, **pedido)["persona"] == "Ana Pérez"
    admin("POST", "/api/admin/asignaciones", 409, usuario_id=ana.id, **pedido)
    admin("POST", "/api/admin/asignaciones", 400, usuario_id=999, **pedido)
    admin("POST", "/api/admin/asignaciones", 400, usuario_id=ana.id, **{**pedido, "plazo": "mañana"})
    assert ana("GET", "/api/cuenta")["pendientes"] == 1 and beto("GET", "/api/cuenta")["pendientes"] == 0
    a = ana("GET", "/api/cuenta/trabajo")["asignaciones"][0]
    assert a["nota"] == "Mira si la obra existe" and a["estado"] == "pendiente"
    beto("POST", f"/api/cuenta/trabajo/{a['id']}", 404, estado="listo")  # lo de otra persona no se toca
    ana("POST", f"/api/cuenta/trabajo/{a['id']}", estado="listo", respuesta="No existe.\nHay fotos.")
    a = admin("GET", "/api/admin/asignaciones")["asignaciones"][0]
    assert (a["persona"], a["estado"], a["respuesta"]) == ("Ana Pérez", "listo", "No existe.\nHay fotos.")
    admin("PUT", f"/api/admin/asignaciones/{a['id']}", usuario_id=beto.id, estado="en_curso", plazo="")
    assert ana("GET", "/api/cuenta/trabajo")["asignaciones"] == [] and beto("GET", "/api/cuenta/trabajo")["asignaciones"][0]["plazo"] is None
    admin("DELETE", f"/api/admin/usuarios/{beto.id}")
    a = admin("GET", "/api/admin/asignaciones")["asignaciones"][0]
    assert a["persona"] is None and a["respuesta"].startswith("No existe")  # el trabajo no se pierde
    admin("DELETE", f"/api/admin/asignaciones/{a['id']}")
    assert admin("GET", "/api/admin/asignaciones")["asignaciones"] == []


def test_personas_en_linea(admin, monkeypatch):
    reloj = [1000.0]
    monkeypatch.setattr(cuentas.time, "monotonic", lambda: reloj[0])
    senal = lambda i, seccion="inicio", agente=PC, token=None, nueva=True: admin.c.senal(  # noqa: E731
        cuentas.Pedido({"id": f"{i:024x}", "seccion": seccion, "nueva": nueva}, token, "", True, agente, False))
    for i in range(5):
        senal(i, agente=MOVIL if i < 2 else PC)
    senal(0, "contrato", MOVIL, nueva=False)
    senal(1, "<script>", MOVIL, nueva=False)
    senal(7, "admin", token=admin.token)
    admin.c.senal(cuentas.Pedido({"id": "corto"}, None, "", True, PC, False))
    x = admin("GET", "/api/admin/en-linea")
    assert x["total"] == 6 and x["celular"] == 2 and x["equipo"] == ["Administrador"] and x["secciones"] == {"inicio": 4, "contrato": 1, "admin": 1}
    reloj[0] += 60
    senal(0, "contrato", MOVIL, nueva=False)
    reloj[0] += 60
    assert admin("GET", "/api/admin/en-linea")["total"] == 1  # quien cerró la página deja de contar
    hoy = admin("GET", "/api/admin/resumen")["hoy"]
    assert hoy["visitas"] == 6 and hoy["pico"] == 6 and hoy["celular"] == 2 and hoy["secciones"]["contrato"] == 1


def test_al_reiniciar_no_se_pierde_nada(nueva):
    a = Navegador(nueva())
    a.entrar("admin", CLAVE)
    a.c.senal(cuentas.Pedido({"id": "a" * 24, "seccion": "inicio", "nueva": True}, None, "", True, PC, False))
    a("POST", "/api/cuenta/clave", actual=CLAVE, nueva="La.mia.propia.7")
    a.c.guardar_dias()
    b = Navegador(nueva())
    b.token = a.token
    r = b("GET", "/api/admin/resumen")  # la sesión sigue y las visitas también
    assert r["hoy"]["visitas"] == 1 and r["servidor"]["permanente"]
    otro = Navegador(b.c, quien="4.4.4.4")
    otro.entrar("admin", CLAVE, 401)  # la clave del servidor no pisa la que puso la persona
    otro.entrar("admin", "La.mia.propia.7")


def test_recuperar_la_clave_cambiandola_en_el_servidor(nueva, monkeypatch):
    a = Navegador(nueva())
    a.entrar("admin", CLAVE)
    a("POST", "/api/cuenta/clave", actual=CLAVE, nueva="La.que.olvide.1")
    monkeypatch.setenv("VIGIA_ADMIN_CLAVE", "Clave.nueva.33")
    b = Navegador(nueva())
    b.token = a.token
    assert b("GET", "/api/cuenta")["usuario"] is None
    b.entrar("admin", "Clave.nueva.33")


def test_primera_vez_en_tu_computador(nueva, monkeypatch):
    monkeypatch.delenv("VIGIA_ADMIN_CLAVE")
    c = nueva(publico=False)
    de_afuera = Navegador(c, quien="5.5.5.5")
    assert de_afuera("GET", "/api/cuenta")["primera_vez"] is False
    de_afuera("POST", "/api/cuenta/crear-admin", 403, clave=CLAVE)
    yo = Navegador(c, local=True)
    assert yo("GET", "/api/cuenta")["primera_vez"]
    yo("POST", "/api/cuenta/crear-admin", 400, clave="admin")
    yo("POST", "/api/cuenta/crear-admin", clave=CLAVE)
    assert yo("GET", "/api/cuenta")["usuario"]["rol"] == "admin"
    Navegador(c, local=True)("POST", "/api/cuenta/crear-admin", 409, clave="Otra.persona.1")


def test_en_internet_nadie_puede_crearse_como_admin(nueva, monkeypatch):
    monkeypatch.delenv("VIGIA_ADMIN_CLAVE")
    n = Navegador(nueva(), local=True)
    assert n("GET", "/api/cuenta") == {"usuario": None, "primera_vez": False, "sin_configurar": True}
    n("POST", "/api/cuenta/crear-admin", 403, clave=CLAVE)


def test_la_sesion_vence(admin):
    viejo = "2020-01-01T00:00:00+00:00"
    admin.c.bd.hacer("UPDATE cuentas_sesiones SET vista = ?", viejo)
    admin("GET", "/api/admin/usuarios", 401)
    admin.entrar("admin", CLAVE)
    admin.c.bd.hacer("UPDATE cuentas_sesiones SET creada = ?", viejo)
    admin("GET", "/api/admin/usuarios", 401)


def test_si_la_base_no_responde_lo_demas_sigue(tmp_path):
    pytest.importorskip("psycopg")
    c = cuentas.Cuentas("postgresql://nadie@127.0.0.1:1/nada", tmp_path / "x.db", publico=True)
    n = Navegador(c)
    n.entrar("admin", CLAVE, 503)
    t = time.monotonic()
    n.entrar("admin", CLAVE, 503)
    assert time.monotonic() - t < 1  # no se queda esperando en cada intento
    c.senal(cuentas.Pedido({"id": "b" * 24, "seccion": "inicio", "nueva": True}, None, "", True, PC, False))
    c.guardar_dias()
    assert c.presencia.ahora()["total"] == 1 and c.presencia.pendiente  # se guardan cuando vuelva


def test_disco_que_se_borra(tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("VIGIA_CUENTAS_DB", raising=False)
    assert not cuentas.Cuentas(None, tmp_path / "x.db", publico=True).permanente
    assert cuentas.Cuentas("postgresql://x", tmp_path / "x.db", publico=True).permanente


def test_claves_faciles_de_adivinar(admin):
    for c in ("Girasol7", "Girasol2026", "2026Girasol!", "Girasol2026x", "Prueba.2026", "colombia2026!", "1234567890", "mi-ana.perez-1", "password12", "aaaaaaaaaab"):
        assert cuentas.facil(c, "ana.perez"), c
    for c in ("mango-tren-violeta", "Otra.clave.9", "k7#pQ2v!xZ9"):
        assert not cuentas.facil(c, "ana.perez"), c
    admin("POST", "/api/admin/usuarios", 400, usuario="caro", nombre="Caro", clave="Ventana2026")


def test_avisa_si_la_clave_del_servidor_es_facil(nueva, monkeypatch):
    monkeypatch.setenv("VIGIA_ADMIN_CLAVE", "Girasol7")
    n = Navegador(nueva())
    n.entrar("admin", "Girasol7")  # no se puede dejar por fuera a quien ya la tiene
    assert n("GET", "/api/cuenta")["usuario"]["clave_facil"]
    n.c = nueva()  # se reinicia el servidor: la sesión y el aviso siguen
    assert n("GET", "/api/cuenta")["usuario"]["clave_facil"]
    n("POST", "/api/cuenta/clave", 400, actual="Girasol7", nueva="Ventana1999")
    n("POST", "/api/cuenta/clave", actual="Girasol7", nueva="mango-tren-violeta")
    assert not n("GET", "/api/cuenta")["usuario"]["clave_facil"]


def test_registra_si_prueban_claves_desde_muchas_conexiones():
    f = cuentas.Freno()
    r = [f.fallo(f"conexion-{i // 5}", "admin") for i in range(cuentas.FALLOS_USUARIO)]
    assert r[-1] == "usuario" and not any(r[:-1])
    with pytest.raises(cuentas.Error):
        f.revisar("otra-nueva", "admin")
    f = cuentas.Freno()
    assert [f.fallo("la-misma", "admin") for _ in range(cuentas.FALLOS_CONEXION)][-1] == "conexion"


def test_solicitudes_enredadas_no_tumban_nada():
    for crudo in (b"[" * 16_000, b'{"a":' * 3_000, b"[1]", b"\xff"):
        with pytest.raises(cuentas.Error):
            cuentas.leer_cuerpo(crudo)
