"""API HTTP de Codito.  uvicorn codito.api:app --reload"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import chat, store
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


class MejorReq(BaseModel):
    comercio: str
    monto: float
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
