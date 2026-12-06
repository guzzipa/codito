"""'Cerca tuyo': comercios a pocas cuadras con promo hoy para tu billetera.

Los lugares salen de OpenStreetMap (Overpass API, gratis). Las coordenadas del usuario solo se
usan para esa consulta: no se guardan ni se loguean. Se cachea en memoria por zona (~100 m) 15 min.
"""
from __future__ import annotations

import math
import time
from datetime import date
from typing import Optional

from . import engine
from .schema import Perfil, Promo

# Instancias públicas de Overpass: si una está saturada o bloquea la IP del server, probamos la siguiente.
OVERPASS = ["https://overpass-api.de/api/interpreter",
            "https://overpass.private.coffee/api/interpreter",
            ]  # 2 x 6 s como máximo: si no, el navegador consulta por su cuenta
UA = "Codito/0.1 (+https://github.com/guzzipa/codito)"
_cache: dict[tuple, tuple[float, list[dict]]] = {}

QUERY = """[out:json][timeout:20];
(
  nwr(around:{r},{lat},{lon})["shop"~"^(supermarket|convenience|chemist|clothes|shoes|electronics|sports|department_store|mall|cosmetics|books|toys|pet|hardware|optician)$"]["name"];
  nwr(around:{r},{lat},{lon})["amenity"~"^(fuel|pharmacy|restaurant|fast_food|cafe|cinema|ice_cream|bar)$"]["name"];
);
out center 250;"""


def distancia_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def lugares_osm(lat: float, lon: float, radio: int = 1500, fetch=None) -> list[dict]:
    clave = (round(lat, 3), round(lon, 3), radio)
    if clave in _cache and time.time() - _cache[clave][0] < 900:
        return _cache[clave][1]
    if fetch is None:
        import httpx

        def fetch(q):
            errores = []
            for url in OVERPASS:
                try:
                    r = httpx.post(url, data={"data": q}, headers={"User-Agent": UA}, timeout=6)
                    r.raise_for_status()
                    return r.json()
                except Exception as e:
                    errores.append(f"{url.split('/')[2]}: {str(e)[:80]}")
            raise RuntimeError("Overpass no respondió: " + " | ".join(errores))
    data = fetch(QUERY.format(r=radio, lat=lat, lon=lon))
    out = parsear_osm(data)
    _cache[clave] = (time.time(), out)
    return out


_SUC: Optional[list[dict]] = None


def sucursales() -> list[dict]:
    """Sucursales precalculadas (tools/sucursales.py, semanal). Vacío si todavía no se generaron."""
    global _SUC
    if _SUC is None:
        from pathlib import Path
        import json
        f = Path(__file__).resolve().parents[1] / "data" / "sucursales.json"
        try:
            _SUC = json.loads(f.read_text()).get("lugares", []) if f.exists() else []
        except Exception:
            _SUC = []
    return _SUC


def lugares_locales(lat: float, lon: float, radio: int) -> list[dict]:
    dlat = radio / 111_000
    dlon = radio / (111_000 * max(math.cos(math.radians(lat)), 0.2))
    out = []
    for s in sucursales():
        if abs(s["la"] - lat) <= dlat and abs(s["lo"] - lon) <= dlon and distancia_m(lat, lon, s["la"], s["lo"]) <= radio:
            out.append({"nombre": s["n"], "marca": s.get("b", ""), "lat": s["la"], "lon": s["lo"],
                        "tipo": s.get("t", ""), "direccion": s.get("d", "")})
    return out


def parsear_osm(data: dict) -> list[dict]:
    out = []
    for e in data.get("elements", []):
        tags = e.get("tags", {})
        la = e.get("lat") or (e.get("center") or {}).get("lat")
        lo = e.get("lon") or (e.get("center") or {}).get("lon")
        if la is None or lo is None or not tags.get("name"):
            continue
        out.append({"nombre": tags["name"], "marca": tags.get("brand") or "", "lat": la, "lon": lo,
                    "tipo": tags.get("shop") or tags.get("amenity"),
                    "direccion": " ".join(x for x in [tags.get("addr:street"), tags.get("addr:housenumber")] if x)})
    return out


def cerca(promos: list[Promo], perfil: Perfil, lat: float, lon: float, radio: int = 1500,
          fecha: Optional[date] = None, fetch=None, limite: int = 25,
          lugares: Optional[list[dict]] = None) -> list[dict]:
    fecha = fecha or date.today()
    tiene_algo = bool(perfil.instrumentos or perfil.billeteras or perfil.membresias)
    res = []
    vistos = set()
    # índice barato: solo se corre el motor contra promos cuyo comercio comparte inicio o palabra con el lugar
    por_inicio: dict[str, list[Promo]] = {}
    for p in promos:
        pcc = engine.compacto(p.comercio)
        if len(pcc) >= 3 and engine.norm(p.comercio) not in engine.GENERICOS:
            por_inicio.setdefault(pcc[:3], []).append(p)
    palabras: dict[str, list[Promo]] = {}
    for lst in por_inicio.values():
        for p in lst:
            for w in engine.norm(p.comercio).split():
                if len(w) >= 3:
                    palabras.setdefault(w, []).append(p)
    memo: dict[str, list[Promo]] = {}

    def candidatas_para(nombre: str) -> list[Promo]:
        cc = engine.compacto(nombre)
        if cc not in memo:
            sub = {id(p): p for p in por_inicio.get(cc[:3], [])}
            for w in engine.norm(nombre).split():
                for p in palabras.get(w, []):
                    sub[id(p)] = p
            memo[cc] = engine.buscar(list(sub.values()), comercio=nombre, fecha=fecha, perfil=perfil,
                                     solo_mias=tiene_algo, limite=3) if sub else []
        return memo[cc]

    if lugares is None:
        # primero lo precalculado (instantáneo); el mapa en vivo solo si todavía no hay archivo de sucursales
        lugares = lugares_locales(lat, lon, radio) if sucursales() else lugares_osm(lat, lon, radio, fetch)
    for l in lugares:
        mejor = None
        for nombre in filter(None, [l["marca"], l["nombre"]]):
            candidatas = candidatas_para(nombre)
            # solo matches por nombre (no "supermercados adheridos" genérico): queremos certeza en el mapa
            candidatas = [p for p in candidatas if engine.coincide_lugar(p.comercio, nombre)]
            if candidatas:
                mejor = candidatas[0]
                break
        if not mejor:
            continue
        d = distancia_m(lat, lon, l["lat"], l["lon"])
        clave = (engine.compacto(l["nombre"]), round(d, -1))
        if clave in vistos:
            continue
        vistos.add(clave)
        res.append({"lugar": l["nombre"], "direccion": l["direccion"], "distancia_m": round(d),
                    "lat": l["lat"], "lon": l["lon"], "promo": mejor,
                    "como_pagar": (engine.Recomendacion(ops[0], 0, [engine.Ahorro(mejor, 0, False)]).etiqueta()
                                   if (ops := engine.opciones_para(mejor, perfil)) else None)})
    res.sort(key=lambda r: (r["distancia_m"] // 300, -(r["promo"].porcentaje or 0)))
    return res[:limite]
