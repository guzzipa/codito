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


def _texto(p: Promo) -> str:
    return " ".join(x for x in (p.titulo, p.comercio, p.condiciones or "") if x)


@lru_cache(maxsize=4096)
def _calc(pid: str, texto: str) -> tuple:
    sobre, destacable = None, True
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
    sobre, hasta, destacable = _calc(p.id, _texto(p))
    return {"sobre": sobre, "hasta": hasta, "destacable": destacable}
