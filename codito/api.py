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
app = FastAPI(title="Codito", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
from .seguridad import Seguridad  # noqa: E402
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402
app.add_middleware(GZipMiddleware, minimum_size=1000)  # la página principal baja ~4 veces menos en el celular
app.add_middleware(Seguridad)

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


@app.get("/api/promos/ids")
def por_ids(ids: str = ""):
    """Promos guardadas: devuelve las que siguen publicadas (las que ya no están, no vienen)."""
    pedidos = [x for x in ids.split(",") if x][:100]
    por_id = {p.id: p for p in promos()}
    return {"promos": [chat.promo_a_dict(por_id[i]) for i in pedidos if i in por_id]}


@app.get("/api/config")
def config():
    """Config pública para el front. La anon key de Supabase es pública por diseño (la seguridad la da RLS)."""
    import os
    url, key = os.environ.get("SUPABASE_URL", ""), os.environ.get("SUPABASE_ANON_KEY", "")
    return {"login": bool(url and key), "supabase_url": url, "supabase_anon_key": key,
            "google": os.environ.get("CODITO_LOGIN_GOOGLE", "0") == "1"}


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


class CercaReq(BaseModel):
    perfil: Perfil = Perfil()
    lat: float
    lon: float
    radio: int = 1500
    limite: int = 25          # el mapa pide más
    osm: Optional[dict] = None  # respuesta cruda de Overpass consultada por el navegador (plan B)


@app.post("/api/cerca")
def promos_cerca(req: CercaReq):
    """Las coordenadas se usan solo para consultar OpenStreetMap; no se guardan."""
    from . import cerca
    if not (-56 < req.lat < -21 and -74 < req.lon < -53):
        raise HTTPException(400, "Por ahora solo funciona en Argentina")
    try:
        lugares = cerca.parsear_osm(req.osm) if req.osm else None
        res = cerca.cerca(promos(), req.perfil, req.lat, req.lon, min(max(req.radio, 300), 3000), lugares=lugares,
                          limite=min(max(req.limite, 1), 150))
    except Exception as e:
        print(f"cerca: {str(e)[:400]}", flush=True)
        raise HTTPException(503, "No pude consultar el mapa ahora. Probá en un rato.")
    return {"lugares": [{**{k: v for k, v in r.items() if k != "promo"}, "promo": chat.promo_a_dict(r["promo"])}
                        for r in res]}


class ResumenReq(BaseModel):
    perfil: Perfil
    texto: Optional[str] = None            # texto pegado
    archivo_b64: Optional[str] = None      # PDF/CSV/TXT en base64 (data URL o crudo)
    nombre: str = "resumen.pdf"
    tarjeta: Optional[int] = None          # índice en perfil.instrumentos de la tarjeta del resumen


@app.post("/api/resumen")
def analizar_resumen(req: ResumenReq):
    """Procesa en memoria: no se guarda el documento ni los consumos."""
    from . import resumen
    if not (req.texto or req.archivo_b64):
        raise HTTPException(400, "Mandá el archivo o pegá el texto del resumen")
    if req.archivo_b64 and len(req.archivo_b64) > 14_000_000:
        raise HTTPException(413, "El archivo es muy grande (máx. ~10 MB)")
    try:
        texto = req.texto or resumen.desde_base64(req.nombre, req.archivo_b64)
    except Exception:
        raise HTTPException(422, "No pude leer el archivo. Probá con el PDF original del banco o pegá el texto.")
    completion = None
    if chat.hay_llm():
        from .llm import completion as llm
        completion = lambda prompt: llm(messages=[{"role": "user", "content": prompt}], temperature=0,
                                        max_tokens=6000).choices[0].message.content or ""
    consumos, metodo = resumen.extraer_consumos(texto, completion)
    if not consumos:
        raise HTTPException(422, "No encontré consumos en el resumen. Si es un PDF escaneado (foto), pegá el texto.")
    tarjeta = req.perfil.instrumentos[req.tarjeta] if req.tarjeta is not None and \
        0 <= req.tarjeta < len(req.perfil.instrumentos) else None
    out = resumen.analizar(consumos, promos(), req.perfil, tarjeta)
    out["metodo"] = metodo
    return out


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
    req.mensajes = req.mensajes[-20:]  # alcanza para el contexto y acota el costo
    if any(len(str(m.get("content", ""))) > 2000 for m in req.mensajes):
        raise HTTPException(413, "El mensaje es demasiado largo.")
    if not req.mensajes:
        raise HTTPException(400, "mensajes vacío")
    hoy = date.fromisoformat(req.hoy) if req.hoy else None
    return chat.responder(req.mensajes, promos(), req.perfil, hoy)


@app.get("/")
def index():
    # no-cache: el navegador revalida siempre (si no, por heurística puede mostrar una versión vieja tras un deploy)
    import os
    import html as _h
    from fastapi.responses import HTMLResponse
    # Google Search Console: verificación por meta tag (el código no es secreto; va en CODITO_GOOGLE_VERIFICACION)
    cod = os.environ.get("CODITO_GOOGLE_VERIFICACION", "").strip()
    meta = f'<meta name="google-site-verification" content="{_h.escape(cod)}">' if cod else ""
    return HTMLResponse((WEB / "index.html").read_text(encoding="utf-8").replace("__VERIFICACION__", meta),
                        headers={"Cache-Control": "no-cache"})


from fastapi.staticfiles import StaticFiles  # noqa: E402
app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(WEB / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    return FileResponse(WEB / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/c/{slug}")
def pagina_comercio(slug: str):
    from fastapi.responses import HTMLResponse
    from . import paginas
    h = paginas.pagina_comercio(slug, promos())
    if h is None:
        raise HTTPException(404, "No hay promos vigentes para ese comercio.")
    return HTMLResponse(h, headers={"Cache-Control": "public, max-age=1800"})


@app.get("/comercios")
def pagina_comercios():
    from fastapi.responses import HTMLResponse
    from . import paginas
    return HTMLResponse(paginas.pagina_indice(promos()), headers={"Cache-Control": "public, max-age=1800"})


@app.get("/sitemap.xml")
def sitemap():
    from fastapi.responses import Response
    from . import paginas
    return Response(paginas.sitemap(promos()), media_type="application/xml")


@app.get("/robots.txt")
def robots():
    from fastapi.responses import PlainTextResponse
    from .paginas import base
    return PlainTextResponse(f"User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /estado\nSitemap: {base()}/sitemap.xml\n")


@app.get("/api/estado")
def api_estado():
    """Tablero del crawl: corridas, estado por fuente y comparación contra corridas previas."""
    from . import estado
    return estado.analizar()


_USO: dict = {"t": 0.0, "v": None}


@app.get("/api/uso")
def api_uso():
    """Totales de uso (Supabase, función metricas_publicas: solo agregados). Caché de 10 minutos."""
    import os
    import time as _t
    import httpx
    if _USO["v"] is not None and _t.time() - _USO["t"] < 600:
        return _USO["v"]
    url, key = os.environ.get("SUPABASE_URL", ""), os.environ.get("SUPABASE_ANON_KEY", "")
    if not (url and key):
        return {"disponible": False, "motivo": "Supabase no configurado"}
    try:
        r = httpx.post(f"{url}/rest/v1/rpc/metricas_publicas", json={"dias": 30}, timeout=8,
                       headers={"apikey": key, "Authorization": f"Bearer {key}"})
        r.raise_for_status()
        v = {"disponible": True, **r.json()}
    except Exception as e:  # p. ej. todavía no se corrió sql/metricas_publicas.sql
        return {"disponible": False, "motivo": str(e)[:120]}
    _USO.update(t=_t.time(), v=v)
    return v


@app.get("/estado")
def pagina_estado():
    from fastapi.responses import HTMLResponse
    return HTMLResponse((WEB / "estado.html").read_text(encoding="utf-8"),
                        headers={"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"})


@app.get("/privacidad")
def privacidad():
    import os
    from fastapi.responses import HTMLResponse
    mail = os.environ.get("CODITO_CONTACTO", "").strip()
    contacto = (f'Escribinos a <a href="mailto:{mail}">{mail}</a>.' if mail
                else "Usá el link “Esta promo está mal” de cualquier promo o escribinos al contacto que figure en la app.")
    return HTMLResponse((WEB / "privacidad.html").read_text(encoding="utf-8").replace("__CONTACTO__", contacto))
