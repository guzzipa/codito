"""Baja de OpenStreetMap las sucursales de los comercios que tienen promo y las guarda en data/sucursales.json.

Así "Cerca tuyo" no depende de consultar el mapa en vivo (las instancias públicas de Overpass se saturan):
la búsqueda pasa a ser una cuenta de distancias local, instantánea.
Corre semanal en GitHub Actions (.github/workflows/sucursales.yml).

    python -m tools.sucursales            # usa data/promos.json
    python -m tools.sucursales --dry-run  # muestra la consulta
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import httpx

from codito import engine

RAIZ = Path(__file__).resolve().parents[1]
SALIDA = RAIZ / "data" / "sucursales.json"
OVERPASS = ["https://overpass-api.de/api/interpreter",
            "https://overpass.private.coffee/api/interpreter",
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter"]
UA = "Codito/0.1 (+https://github.com/guzzipa/codito)"
# tipos de lugar donde tiene sentido una promo
SHOP = "supermarket|convenience|chemist|clothes|shoes|electronics|sports|department_store|mall|cosmetics|books|toys|pet|hardware|optician|beauty|bakery|confectionery|furniture|houseware|jewelry|perfumery|wine|alcohol|mobile_phone|computer|variety_store|garden_centre|doityourself|gift|baby_goods|bag|car_repair|tyres|ice_cream|deli"
AMENITY = "fuel|pharmacy|restaurant|fast_food|cafe|cinema|ice_cream|bar|pub|theatre|car_wash|parking"


def nombres_con_promo(promos: list[dict]) -> list[str]:
    vistos, out = set(), []
    for p in promos:
        c = engine.norm(p.get("comercio") or "")
        if len(c) < 3 or c in engine.GENERICOS or "adherid" in c or len(c) > 40:
            continue
        if c not in vistos:
            vistos.add(c)
            out.append(c)
    return sorted(out)


def consulta(bbox: tuple[float, float, float, float] = (-55.1, -73.6, -21.7, -53.6)) -> str:
    # Todo lo que tenga nombre en esos rubros dentro del recuadro; el cruce con los comercios con promo se hace
    # acá, con el mismo matcher del motor (acentos, "Mc Donald's", sucursales "Jumbo Unicenter"...).
    s, w, n, e = bbox
    return f"""[out:json][timeout:180][bbox:{s},{w},{n},{e}];
(
  nwr["shop"~"^({SHOP})$"]["name"];
  nwr["amenity"~"^({AMENITY})$"]["name"];
);
out center tags;"""


def recuadros(paso: float = 1.5):
    """Grilla sobre Argentina continental (las consultas de todo el país dan timeout en Overpass)."""
    lat = -55.1
    while lat < -21.7:
        lon = -73.6
        while lon < -53.6:
            yield (round(lat, 3), round(lon, 3), round(min(lat + paso, -21.7), 3), round(min(lon + paso, -53.6), 3))
            lon += paso
        lat += paso


def filtro(nombres: list[str]):
    """Devuelve f(nombre_osm) -> bool: True si algún comercio con promo matchea por nombre (no genérico)."""
    from types import SimpleNamespace
    por_inicio: dict[str, list] = {}
    palabras: dict[str, list] = {}
    for n in nombres:
        p = SimpleNamespace(comercio=n, rubro=None)
        por_inicio.setdefault(engine.compacto(n)[:3], []).append(p)
        for w in n.split():
            if len(w) >= 3:
                palabras.setdefault(w, []).append(p)
    memo: dict[str, bool] = {}

    def f(nombre: str) -> bool:
        cc = engine.compacto(nombre)
        if cc not in memo:
            cands = list(por_inicio.get(cc[:3], []))
            for w in engine.norm(nombre).split():
                cands += palabras.get(w, [])
            memo[cc] = any(engine.match_comercio(p, nombre) == (True, False) for p in cands)
        return memo[cc]
    return f


def bajar(q: str, intentos: int = 2) -> dict:
    errores = []
    for i in range(intentos):
        for url in OVERPASS:
            try:
                r = httpx.post(url, data={"data": q}, headers={"User-Agent": UA}, timeout=200)
                r.raise_for_status()
                return r.json()
            except Exception as e:
                errores.append(f"{url.split('/')[2]}: {str(e)[:100]}")
        time.sleep(10 * (i + 1))
    raise RuntimeError(" | ".join(errores))


def bajar_recuadro(bbox, profundidad: int = 0) -> tuple[list[dict], int]:
    """Si un recuadro denso falla, se parte en 4 (hasta 2 niveles). Devuelve (elementos, recuadros_fallidos)."""
    try:
        return bajar(consulta(bbox)).get("elements", []), 0
    except Exception as e:
        if profundidad >= 2:
            print(f"  ! {bbox}: {str(e)[:200]}", file=sys.stderr)
            return [], 1
        s, w, n, e2 = bbox
        ml, mo = (s + n) / 2, (w + e2) / 2
        out, fallas = [], 0
        for sub in [(s, w, ml, mo), (s, mo, ml, e2), (ml, w, n, mo), (ml, mo, n, e2)]:
            el, f = bajar_recuadro(sub, profundidad + 1)
            out += el
            fallas += f
        return out, fallas


def compactar(data: dict, coincide=lambda n: True) -> list[dict]:
    out, vistos = [], set()
    for e in data.get("elements", []):
        t = e.get("tags", {})
        if not (coincide(t.get("brand") or "") or coincide(t.get("name") or "")):
            continue
        la = e.get("lat") or (e.get("center") or {}).get("lat")
        lo = e.get("lon") or (e.get("center") or {}).get("lon")
        if la is None or lo is None or not t.get("name"):
            continue
        clave = (engine.compacto(t["name"]), round(la, 4), round(lo, 4))
        if clave in vistos:
            continue
        vistos.add(clave)
        out.append({"n": t["name"], "b": t.get("brand") or "", "la": round(la, 5), "lo": round(lo, 5),
                    "t": t.get("shop") or t.get("amenity") or "",
                    "d": " ".join(x for x in [t.get("addr:street"), t.get("addr:housenumber")] if x)})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--promos", default=str(RAIZ / "data" / "promos.json"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    d = json.loads(Path(a.promos).read_text())
    promos = d if isinstance(d, list) else d.get("promos", [])
    nombres = nombres_con_promo(promos)
    tiles = list(recuadros())
    print(f"{len(nombres)} comercios con promo; {len(tiles)} recuadros")
    if a.dry_run:
        print(consulta(tiles[0]))
        return 0
    elementos, fallas = [], 0
    for i, t in enumerate(tiles):
        el, f = bajar_recuadro(t)
        elementos += el
        fallas += f
        if el:
            print(f"  {t}: {len(el)}")
        time.sleep(1)
    print(f"{len(elementos)} lugares con nombre en OSM; {fallas} recuadros fallidos")
    lugares = compactar({"elements": elementos}, filtro(nombres))
    previas = json.loads(SALIDA.read_text()).get("lugares", []) if SALIDA.exists() else []
    if previas and len(lugares) < len(previas) * 0.5:
        print(f"Solo {len(lugares)} sucursales (antes {len(previas)}): conservo las anteriores", file=sys.stderr)
        return 1
    SALIDA.write_text(json.dumps({"generado": time.strftime("%Y-%m-%d"), "lugares": lugares},
                                 ensure_ascii=False, separators=(",", ":")))
    print(f"{len(lugares)} sucursales -> {SALIDA}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
