"""Sobre QUÉ aplica el descuento, para no vender humo.

"90% en Rappi" suena a 90% en cada pedido, pero era 90% en la suscripción a Rappi Pro por 3 meses.
Acá detectamos esos casos (suscripciones, primera compra, productos seleccionados, "hasta X%",
2da unidad) a partir del título y las condiciones, para:
- mostrarlo al lado del %: "90% en la suscripción · 3 meses";
- no destacarlos como "lo mejor de hoy" ni encabezar el mail semanal.
"""
from __future__ import annotations

import re
from functools import lru_cache

from .schema import Promo

_SUSC = re.compile(r"suscrip|membres[ií]a|rappi ?pro|\bprime\b|\babono\b|meses? (de )?(gratis|bonificad)|primeros? \d+ meses|\bplan(es)?\b(?! (sueldo|z\b|zeta))|cuota social", re.I)
_MESES = re.compile(r"(?:primeros?|por|durante)\s+(\d{1,2})\s+mes", re.I)
_PRIMERA = re.compile(r"primera compra|primer pedido|primer viaje|1ra compra|nuevos? usuarios?|usuarios? nuevos?|nuevos? clientes?|clientes? nuevos?", re.I)
_SELECC = re.compile(r"(productos|art[ií]culos|modelos|prendas)\s+seleccionad|en seleccionados", re.I)
_SEGUNDA = re.compile(r"(segunda|2da|2°|2do|segundo)\s+(unidad|producto|art[ií]culo)", re.I)
_HASTA = re.compile(r"\bhasta (un )?\d+ ?%", re.I)
# "30% en lubricante BOXES, 15% en YPF Full y 10% en Infinia": el % grande es para un producto puntual
_TRAMO = re.compile(r"(\d{1,2})\s?%\s*(?:off\s*|de \w+\s*)?(?:en|sobre)\s+([^,.;]+?)(?=\s+y\s+\d|\s+pagando|[,.;]|$)", re.I)
_ESTACION = re.compile(r"\b(ypf|shell|axion|puma energy|estaci[oó]n|aca|automóvil club)\b", re.I)
_PRINCIPAL = re.compile(r"combustible|nafta|infinia|super\b|gasoil|diesel|total de (la )?compra|todos los productos|"
                        r"todo el local|todas las compras|tus compras", re.I)
_PRODUCTO = [  # (regex, cómo mostrarlo)
    (r"lubricant|boxes", "en lubricantes"),
    (r"\bfull\b|tienda|\bspot\b|minimercado", "en la tienda de la estación"),
    (r"lavadero|lavado", "en lavadero"),
    (r"neum[aá]tic|cubiertas", "en neumáticos"),
    (r"\bcombos?\b", "en combos"),
    (r"accesorio", "en accesorios"),
]


def _texto(p: Promo) -> str:
    return " ".join(x for x in (p.titulo, p.comercio, p.condiciones or "") if x)


def _producto_puntual(texto: str, pct) -> str | None:
    """Si el porcentaje de la promo corresponde a un producto puntual (lubricantes, tienda, combos…),
    devuelve "en lubricantes · combustible 10%"; si no, None."""
    tramos = [(int(m.group(1)), m.group(2).strip()) for m in _TRAMO.finditer(texto)]
    if not tramos:
        return None
    objetivo = next((t for t in tramos if pct and t[0] == round(pct)), None) if pct else None
    if not objetivo or _PRINCIPAL.search(objetivo[1]):
        return None
    etiqueta = next((et for rx, et in _PRODUCTO if re.search(rx, objetivo[1], re.I)), None)
    if etiqueta == "en la tienda de la estación" and not _ESTACION.search(texto):
        return None  # "Tienda Malba", tiendas online: no es la tienda de una estación de servicio
    if not etiqueta:
        return None
    principal = next((t for t in tramos if t is not objetivo and _PRINCIPAL.search(t[1])), None)
    if principal:
        nombre = "combustible" if re.search(r"infinia|nafta|combustible|gasoil|diesel", principal[1], re.I) else principal[1]
        etiqueta += f" · {nombre} {principal[0]}%"
    return etiqueta


@lru_cache(maxsize=4096)
def _calc(pid: str, texto: str, pct=None) -> tuple:
    sobre, destacable = None, True
    tramo = _producto_puntual(texto, pct)
    if tramo:
        return tramo, bool(_HASTA.search(texto)), False
    if _SUSC.search(texto):
        m = _MESES.search(texto)
        if re.search(r"\bplan(es)?\b", texto, re.I) and not re.search(r"suscrip|rappi ?pro|prime", texto, re.I):
            sobre = "en planes"
        else:
            sobre = "en la suscripción"
        if m:
            sobre += f" · {m.group(1)} meses"
        destacable = False
    elif _SEGUNDA.search(texto):
        sobre = "en la 2da unidad"
        destacable = False
    elif _PRIMERA.search(texto):
        sobre = "solo primera compra / usuarios nuevos"
        destacable = False
    elif _SELECC.search(texto):
        sobre = "en productos seleccionados"
    return sobre, bool(_HASTA.search(texto)), destacable


def describir(p: Promo) -> dict:
    """{"sobre": texto o None, "hasta": bool, "destacable": bool}"""
    sobre, hasta, destacable = _calc(p.id, _texto(p), p.porcentaje)
    return {"sobre": sobre, "hasta": hasta, "destacable": destacable}
