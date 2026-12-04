"""API HTTP de Codito.  uvicorn codito.api:app --reload"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

import json
from collections import Counter

from . import chat, engine, store
from .schema import Perfil

WEB = Path(__file__).resolve().parent.parent / "web"
app = FastAPI(title="Codito", version="0.1.0")

_cache: dict = {}


def promos():
    if "promos" not in _cache:
        _cache["promos"] = store.cargar(store.connect())
    return _cache["promos"]


@app.post("/api/recargar")
def recargar():
    _cache.clear()
    return {"promos": len(promos())}


@app.get("/api/salud")
def salud():
    ps = promos()
    return {"ok": True, "promos": len(ps), "fuentes": sorted({p.fuente for p in ps}), "llm": chat.hay_llm()}


@app.get("/api/promos")
def listar(comercio: str = "", rubro: Optional[str] = None, fecha: Optional[str] = None):
    return chat.tool_buscar_promos(promos(), Perfil(), comercio=comercio, rubro=rubro, fecha=fecha)


@app.get("/api/meta")
def meta():
    """Para el pie de la UI: cuántas promos, de qué fuentes y de cuándo son."""
    ps = [p for p in promos() if not p.demo]
    generado = None
    archivo = WEB.parent / "data" / "promos.json"
    if archivo.exists():
        generado = json.loads(archivo.read_text(encoding="utf-8")).get("generado")
    por_fuente = Counter(p.fuente for p in ps)
    return {"promos": len(ps), "fuentes": len(por_fuente), "por_fuente": dict(por_fuente.most_common()),
            "generado": generado, "llm": chat.hay_llm()}


class ExplorarReq(BaseModel):
    perfil: Perfil = Perfil()
    fecha: Optional[str] = None
    rubro: Optional[str] = None
    membresia: Optional[str] = None
    q: str = ""
    solo_mias: bool = True
    limite: int = 40


@app.post("/api/explorar")
def explorar(req: ExplorarReq):
    """Listado de promos para la pestaña Explorar y la home ('Hoy para vos')."""
    fecha = chat._fecha(req.fecha)
    ps = promos()
    if req.membresia:
        ps = [p for p in ps if req.membresia in p.membresias]
    res = engine.buscar(ps, comercio=req.q, rubro=req.rubro, fecha=fecha, perfil=req.perfil,
                        solo_mias=req.solo_mias and bool(req.perfil.instrumentos or req.perfil.billeteras
                                                         or req.perfil.membresias),
                        limite=req.limite)
    salida = []
    for p in res:
        d = chat.promo_a_dict(p)
        ops = engine.opciones_para(p, req.perfil) if req.perfil else []
        d["como_pagar"] = engine.Recomendacion(ops[0], 0, [engine.Ahorro(p, 0, False)]).etiqueta() if ops else None
        salida.append(d)
    return {"fecha": str(fecha), "dia": chat.DIAS[fecha.weekday()], "promos": salida}


class MejorReq(BaseModel):
    comercio: str
    monto: Optional[float] = None
    perfil: Perfil
    fecha: Optional[str] = None


@app.post("/api/mejor")
def mejor(req: MejorReq):
    return chat.tool_mejor_forma_de_pago(promos(), req.perfil, req.comercio, req.monto, req.fecha)


class ChatReq(BaseModel):
    mensajes: list[dict]
    perfil: Perfil
    hoy: Optional[str] = None


@app.post("/api/chat")
def chatear(req: ChatReq):
    if not req.mensajes:
        raise HTTPException(400, "mensajes vacío")
    hoy = date.fromisoformat(req.hoy) if req.hoy else None
    return chat.responder(req.mensajes, promos(), req.perfil, hoy)


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")
