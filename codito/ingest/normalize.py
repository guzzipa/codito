"""Heurísticas de normalización compartidas por los adapters."""
from __future__ import annotations

import re
from typing import Optional

from ..engine import COMERCIO_RUBRO, norm
from ..schema import Rubro, TipoBeneficio

RUBRO_KEYWORDS: list[tuple[Rubro, list[str]]] = [
    (Rubro.supermercados, ["super", "mercado", "mayorista", "almacen", "granja", "diarco", "chango", "anonima"]),
    (Rubro.combustible, ["combustible", "ypf", "shell", "axion", "nafta", "estacion", "telepase", "peaje"]),
    (Rubro.farmacias, ["farma", "farmacia", "perfumeria"]),
    (Rubro.transporte, ["transporte", "sube", "colectivo", "subte"]),
    (Rubro.turismo, ["viaje", "vuelo", "almundo", "despegar", "hotel", "turismo", "americars", "rent"]),
    (Rubro.deportes, ["sport", "mizuno", "under armour", "nike", "adidas", "gym", "showsport"]),
    (Rubro.indumentaria, ["street", "indumentaria", "ropa", "zapat", "moda"]),
    (Rubro.electro, ["electro", "fravega", "musimundo", "tecnologia", "celular"]),
    (Rubro.hogar, ["bedtime", "hogar", "colchon", "deco", "ferreteria", "pintur"]),
    (Rubro.gastronomia, ["parrilla", "resto", "gastronom", "cafe", "bar ", "pizzer", "helad"]),
    (Rubro.entretenimiento, ["sound", "cine", "teatro", "entradas", "recital", "festival"]),
    (Rubro.mascotas, ["mascota", "veterinar", "pet"]),
]

# slug/texto -> id de emisor
EMISORES = {
    "galicia": "galicia", "bna": "nacion", "nacion": "nacion", "macro": "macro", "supervielle": "supervielle",
    "icbc": "icbc", "comafi": "comafi", "bbva": "bbva", "santander": "santander", "patagonia": "patagonia",
    "credicoop": "credicoop", "ciudad": "ciudad", "provincia": "provincia", "hipotecario": "hipotecario",
    "brubank": "brubank", "uala": "uala", "naranja": "naranjax", "columbia": "columbia",
}


def inferir_rubro(*textos: str) -> Rubro:
    t = " ".join(norm(x) for x in textos if x)
    for comercio, rub in COMERCIO_RUBRO.items():
        if re.search(rf"\b{re.escape(comercio)}\b", t):
            return rub
    for rub, kws in RUBRO_KEYWORDS:
        if any(k in t for k in kws):
            return rub
    return Rubro.otros


def _bajo(texto: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()


def parse_beneficio(texto: str) -> tuple[TipoBeneficio, Optional[float], Optional[int]]:
    t = _bajo(texto)  # no usar norm(): necesitamos conservar el "%"
    pct = re.search(r"(\d{1,3})\s*%", t)
    csi = re.search(r"(\d{1,2})\s*(cuotas sin interes|csi)", t)
    porcentaje = float(pct.group(1)) if pct else None
    cuotas = int(csi.group(1)) if csi else None
    if "2x1" in t:
        return TipoBeneficio.dos_por_uno, porcentaje, cuotas
    if porcentaje is None and cuotas:
        return TipoBeneficio.cuotas, None, cuotas
    if "reintegro" in t:
        return TipoBeneficio.reintegro, porcentaje, cuotas
    return TipoBeneficio.descuento, porcentaje, cuotas


def emisores_en(texto: str, en_slug: bool = False) -> list[str]:
    """En slugs ("30off-ypf4-macroselecta") los bancos vienen pegados a otras
    palabras, así que buscamos substrings; en texto libre, palabras enteras."""
    t = norm(texto).replace("-", " ")
    if en_slug:
        return sorted({v for k, v in EMISORES.items() if len(k) >= 4 and k in t.replace(" ", "")} |
                      {v for k, v in EMISORES.items() if k in set(re.split(r"[\s_]+", t))})
    tokens = set(re.split(r"[\s_]+", t))
    return sorted({v for k, v in EMISORES.items() if k in tokens})


PROVINCIAS = ["buenos aires", "caba", "catamarca", "chaco", "chubut", "cordoba", "corrientes", "entre rios",
              "formosa", "jujuy", "la pampa", "la rioja", "mendoza", "misiones", "neuquen", "rio negro", "salta",
              "san juan", "san luis", "santa cruz", "santa fe", "santiago del estero", "tierra del fuego", "tucuman"]


def zonas_en(texto: str) -> list[str]:
    t = " " + norm(texto).replace("-", " ").replace("_", " ") + " "
    return [p for p in PROVINCIAS if f" {p} " in t]


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", norm(s)).strip("-")
