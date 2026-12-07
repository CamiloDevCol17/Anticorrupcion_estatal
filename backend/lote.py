"""
lote.py — Revisión en lote: muchos contratos seguidos, sin intervención.

Para cada contrato de la lista (normalmente los de mayor riesgo):
  1. trae los documentos de SECOP II (secop_docs),
  2. los lee, incluidos los escaneos con OCR (revision.extract),
  3. corre las verificaciones automáticas (revision.analizar),
  4. hace el análisis profundo con IA gratuita si está conectada,
  5. guarda la revisión, que queda lista para generar la denuncia anónima.

Si las cuotas gratuitas de IA se agotan, el lote sigue solo con las
verificaciones automáticas; la IA se puede repetir después en cada revisión.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import traceback
from datetime import datetime
from typing import Any, Callable, ContextManager

import revision
import secop_docs
from revision_ia import RevisionIAError

log = logging.getLogger("vigia.lote")

PAUSA = float(os.environ.get("VIGIA_LOTE_PAUSA", "3"))  # segundos entre contratos, para no saturar SECOP II
MAX_FALLOS_IA = 3  # fallos de IA seguidos antes de pausarla por el resto del lote


def _ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def revisar_contrato(conn_factory: Callable[[], ContextManager[Any]], contrato: dict[str, Any], motor: str | None,
                     analizar_ia: Callable[..., dict[str, Any]] | None, avisar: Callable[[str], None] = lambda _m: None,
                     buscar: Callable[[dict[str, Any]], tuple[list[tuple[str, bytes]], list[str]]] | None = None,
                     al_guardar: Callable[[int], None] = lambda _rid: None) -> dict[str, Any]:
    """Revisa un contrato de punta a punta. Devuelve un resumen para el listado del lote."""
    buscar = buscar or secop_docs.buscar
    item: dict[str, Any] = {"id_contrato": contrato["id_contrato"], "entidad": contrato.get("nombre_entidad"),
                            "proveedor": contrato.get("proveedor_adjudicado"), "valor": contrato.get("valor_del_contrato"),
                            "rid": None, "nivel": None, "hallazgos": 0, "documentos": 0, "ocr": 0, "escaneos_sin_leer": 0,
                            "ia_estado": None, "nota": None}
    avisar("Buscando documentos en SECOP II…")
    archivos, registro = buscar(contrato)
    if not archivos:
        item["nota"] = registro[-1] if registro else "No se encontraron documentos."
        item["ia_estado"] = "sin_documentos"
        return item
    avisar(f"Leyendo {len(archivos)} documento(s) (los escaneos con OCR)…")
    docs: list[dict[str, Any]] = []
    for nombre, data in archivos:
        docs.extend(revision.extract(nombre, data))
    docs = docs[: revision.MAX_FILES]
    resultado = revision.analizar(contrato, docs)
    estado_ia = "procesando" if motor else "no_solicitada"
    with conn_factory() as conn:
        rid = revision.guardar(conn, contrato["id_contrato"], resultado, docs, registro, estado_ia)
    al_guardar(rid)
    item.update(rid=rid, nivel=resultado["nivel"], documentos=len(docs), ocr=sum(1 for d in docs if d.get("ocr")),
                escaneos_sin_leer=sum(1 for d in docs if d.get("binario")),
                hallazgos=sum(1 for h in resultado["hallazgos"] if h["severidad"] in ("alta", "media")))
    if motor and analizar_ia:
        try:
            data = analizar_ia(motor, contrato, docs, resultado["hallazgos"], avisar)
            uso = data.get("_uso", {})
            with conn_factory() as conn:
                revision.actualizar_ia(conn, rid, "listo", data, None, uso.get("modelo"), uso.get("costo_usd"))
                rev = revision.obtener(conn, rid)
            item["ia_estado"] = "listo"
            item["nivel"] = data.get("nivel_preocupacion") or item["nivel"]
            item["hallazgos"] = len(revision.hallazgos_finales(rev))
        except RevisionIAError as exc:
            with conn_factory() as conn:
                revision.actualizar_ia(conn, rid, "error", error=str(exc))
            item["ia_estado"] = "error"
            item["nota"] = str(exc)
    else:
        item["ia_estado"] = "no_solicitada"
    return item


class Lote:
    """Un lote a la vez, en un hilo aparte. El estado se consulta con estado()."""

    def __init__(self, conn_factory: Callable[[], ContextManager[Any]],
                 analizar_ia: Callable[..., dict[str, Any]]) -> None:
        self.conn_factory = conn_factory
        self.analizar_ia = analizar_ia
        self._lock = threading.Lock()
        self._detener = threading.Event()
        self._hilo: threading.Thread | None = None
        self._estado: dict[str, Any] = {"estado": "inactivo", "items": [], "registro": []}
        self._rid_actual: int | None = None
        self._progreso: str | None = None

    # -- consulta -----------------------------------------------------------
    def estado(self) -> dict[str, Any]:
        with self._lock:
            e = dict(self._estado)
            e["items"] = [dict(i) for i in self._estado.get("items", [])]
            e["registro"] = list(self._estado.get("registro", []))[-30:]
            e["progreso"] = self._progreso
            return e

    def corriendo(self) -> bool:
        return bool(self._hilo and self._hilo.is_alive())

    def en_cola(self, rid: int) -> bool:
        """La revisión rid está siendo analizada por el lote ahora mismo."""
        return self.corriendo() and self._rid_actual == rid

    def progreso_ia(self, rid: int) -> str | None:
        return self._progreso if self.en_cola(rid) else None

    def ids_revisados(self) -> list[int]:
        with self._lock:
            return [i["rid"] for i in self._estado.get("items", []) if i.get("rid")]

    # -- control ------------------------------------------------------------
    def detener(self) -> None:
        self._detener.set()

    def iniciar(self, contratos: list[dict[str, Any]], motor: str | None, motivo_sin_ia: str | None = None,
                buscar: Callable[..., Any] | None = None, pausa: float = PAUSA) -> dict[str, Any]:
        if self.corriendo():
            return {**self.estado(), "ya_corriendo": True}
        self._detener.clear()
        with self._lock:
            self._estado = {
                "estado": "corriendo", "inicio": _ahora(), "fin": None, "total": len(contratos), "hechos": 0, "actual": None,
                "motor": motor, "ia_pausada": False, "items": [], "registro": [],
            }
            if not motor:
                self._estado["registro"].append(f"Sin análisis con IA: {motivo_sin_ia or 'no solicitado'}. Se harán solo las verificaciones automáticas.")
        self._hilo = threading.Thread(target=self._correr, args=(contratos, motor, buscar, pausa), daemon=True, name="lote")
        self._hilo.start()
        return self.estado()

    # -- trabajo ------------------------------------------------------------
    def _log(self, msg: str) -> None:
        with self._lock:
            self._estado["registro"].append(f"{datetime.now():%H:%M:%S} {msg}")

    def _avisar(self, msg: str) -> None:
        self._progreso = msg

    def _correr(self, contratos: list[dict[str, Any]], motor: str | None, buscar: Callable[..., Any] | None, pausa: float) -> None:
        fallos_ia = 0
        for n, contrato in enumerate(contratos, 1):
            if self._detener.is_set():
                self._log("Lote detenido por ti.")
                break
            with self._lock:
                self._estado["actual"] = contrato["id_contrato"]
            motor_ahora = None if self._estado.get("ia_pausada") else motor
            self._progreso = None
            try:
                item = revisar_contrato(self.conn_factory, contrato, motor_ahora, self.analizar_ia, self._avisar, buscar,
                                        al_guardar=lambda rid: setattr(self, "_rid_actual", rid))
            except Exception as exc:  # noqa: BLE001 - un contrato con problemas no detiene el lote
                log.error("Lote: %s falló: %s\n%s", contrato["id_contrato"], exc, traceback.format_exc())
                item = {"id_contrato": contrato["id_contrato"], "entidad": contrato.get("nombre_entidad"),
                        "valor": contrato.get("valor_del_contrato"), "rid": None, "ia_estado": "error_revision",
                        "nota": f"Error inesperado: {exc}"}
            self._rid_actual = None
            if item.get("ia_estado") == "error":
                fallos_ia += 1
                if fallos_ia >= MAX_FALLOS_IA and not self._estado.get("ia_pausada"):
                    with self._lock:
                        self._estado["ia_pausada"] = True
                    self._log("La IA gratuita falló varias veces seguidas (¿cuota diaria agotada?). El resto del lote sigue con las "
                              "verificaciones automáticas; repite la IA mañana desde cada revisión.")
            elif item.get("ia_estado") == "listo":
                fallos_ia = 0
            with self._lock:
                self._estado["items"].append(item)
                self._estado["hechos"] = n
            self._log(f"{contrato['id_contrato']}: " + (
                f"{item.get('documentos', 0)} documento(s), {item.get('hallazgos', 0)} hallazgo(s)" if item.get("rid")
                else (item.get("nota") or "sin documentos")))
            if n < len(contratos) and pausa:
                self._detener.wait(pausa)
        with self._lock:
            self._estado.update(estado="detenido" if self._detener.is_set() else "terminado", fin=_ahora(), actual=None)
        self._progreso = None
