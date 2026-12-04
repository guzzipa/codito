"""Adapter MODO.

Nivel 1 (este archivo): parsea https://www.modo.com.ar/promos/llms.txt, un
índice en markdown que MODO publica para IAs. Trae título, comercio,
beneficio, vigencia y slug, pero NO bancos/días/tope.

Nivel 2 (TODO, ver fetch.py + extract.py): abrir cada /promos/{slug} con
Playwright (el detalle se renderiza con JS) y completar bancos, días y tope
con el extractor LLM. Recién ahí `verificada=True`.
"""
from __future__ import annotations

import re
from datetime import date

from ...schema import Canal, Promo
from ..normalize import emisores_en, inferir_rubro, parse_beneficio, zonas_en

BASE = "https://www.modo.com.ar/promos/"
FILA = re.compile(r"^\|\s*\d+\s*\|(.+)\|$")


def parse_llms_txt(texto: str, fuente: str = "modo") -> list[Promo]:
    promos: list[Promo] = []
    for linea in texto.splitlines():
        m = FILA.match(linea.strip())
        if not m:
            continue
        cols = [c.strip() for c in m.group(1).split("|")]
        if len(cols) < 5:
            continue
        titulo, comercio, beneficio, hasta, slug = cols[:5]
        tipo, pct, cuotas = parse_beneficio(beneficio)
        emisores = sorted(set(emisores_en(slug, en_slug=True)) | set(emisores_en(titulo)))
        segmentos = [s for s in ("selecta", "eminent", "unico") if s in slug.lower()]
        if re.search(r"(^|-)black(-|$)", slug.lower()):  # "black" sí, "blackfriday" no
            segmentos.append("black")
        promos.append(Promo(
            id=f"{fuente}:{slug}",
            fuente=fuente,
            titulo=titulo,
            comercio=comercio,
            rubro=inferir_rubro(comercio, titulo, slug),
            tipo=tipo,
            porcentaje=pct,
            cuotas_sin_interes=cuotas,
            vigencia_hasta=date.fromisoformat(hasta) if re.match(r"\d{4}-\d{2}-\d{2}", hasta) else None,
            emisores=emisores,
            billeteras=["modo"],
            segmentos=segmentos,
            canales=[Canal.presencial],
            zonas=zonas_en(slug),
            url=BASE + slug,
            condiciones=("Bancos inferidos del link, a verificar. " if emisores else "")
                        + "Días y tope: ver detalle en MODO.",
            verificada=False,
        ))
    return promos
