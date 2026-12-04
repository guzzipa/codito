"""Adapter MODO.

Nivel 1 (este archivo): parsea https://www.modo.com.ar/promos/llms.txt, un
índice en markdown que MODO publica para IAs. Trae título, comercio,
beneficio, vigencia y slug, pero NO bancos/días/tope.

Nivel 2 (TODO, ver fetch.py + extract.py): abrir cada /promos/{slug} con
Playwright (el detalle se renderiza con JS) y completar bancos, días y tope
con el extractor LLM. Recién ahí `verificada=True`.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone

from ...schema import Canal, Promo
from ..normalize import emisores_en, inferir_rubro, parse_beneficio, zonas_en

BASE = "https://www.modo.com.ar/promos/"
JSONLD_URL = BASE + "ai-feed.jsonld"
ART = timezone(timedelta(hours=-3))
FILA = re.compile(r"^\|\s*\d+\s*\|(.+)\|$")


BULLET = re.compile(r"^[-*]\s*\[(?P<titulo>[^\]]+)\]\((?P<url>[^)]+)\)\s*:?\s*(?P<resto>.*)$")


def _fecha_art(iso: str | None) -> date | None:
    """validThrough viene en UTC (2027-03-29T02:59:59Z = 28/03 23:59 en Argentina)."""
    if not iso:
        return None
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return dt.astimezone(ART).date()


def parse_jsonld(texto: str, fuente: str = "modo") -> list[Promo]:
    """Parser del feed schema.org (ai-feed.jsonld). Es la vía preferida: estructurado."""
    data = json.loads(texto)
    grafo = data.get("@graph", [data])
    filas = []
    for nodo in grafo:
        if nodo.get("@type") != "ItemList":
            continue
        for li in nodo.get("itemListElement", []):
            it = li.get("item", li)
            url = it.get("url") or it.get("@id") or ""
            slug = url.rstrip("/").rsplit("/", 1)[-1]
            lugar = it.get("availableAtOrFrom") or {}
            filas.append(dict(titulo=it.get("name", slug), comercio=lugar.get("name") or it.get("name", ""),
                              beneficio=it.get("description") or it.get("name", ""), slug=slug,
                              desde=_fecha_art(it.get("validFrom")), hasta=_fecha_art(it.get("validThrough"))))
    return [_promo(fuente, **f) for f in filas]


def parse_llms_txt(texto: str, fuente: str = "modo") -> list[Promo]:
    """Acepta el formato de llms.txt (bullets `- [Título](url): beneficio · comercio · vigente hasta AAAA-MM-DD`)
    y el snapshot en tabla markdown que guardamos en data/snapshots."""
    promos: list[Promo] = []
    for linea in texto.splitlines():
        b = BULLET.match(linea.strip())
        if b and "/promos/" in b.group("url"):
            partes = [x.strip() for x in b.group("resto").split("·")]
            hasta = next((re.search(r"\d{4}-\d{2}-\d{2}", x).group(0) for x in partes
                          if re.search(r"\d{4}-\d{2}-\d{2}", x)), None)
            resto = [x for x in partes if x and not re.search(r"\d{4}-\d{2}-\d{2}", x)]
            beneficio = resto[0] if resto else b.group("titulo")
            comercio = resto[1] if len(resto) > 1 else b.group("titulo")
            slug = b.group("url").rstrip("/").rsplit("/", 1)[-1]
            promos.append(_promo(fuente, b.group("titulo"), comercio, beneficio, slug,
                                 None, date.fromisoformat(hasta) if hasta else None))
            continue
        m = FILA.match(linea.strip())
        if not m:
            continue
        cols = [c.strip() for c in m.group(1).split("|")]
        if len(cols) < 5:
            continue
        titulo, comercio, beneficio, hasta, slug = cols[:5]
        promos.append(_promo(fuente, titulo, comercio, beneficio, slug, None,
                             date.fromisoformat(hasta) if re.match(r"\d{4}-\d{2}-\d{2}", hasta) else None))
    return promos


def _promo(fuente: str, titulo: str, comercio: str, beneficio: str, slug: str,
           desde: date | None, hasta: date | None) -> Promo:
    tipo, pct, cuotas = parse_beneficio(beneficio)
    emisores = sorted(set(emisores_en(slug, en_slug=True)) | set(emisores_en(titulo)))
    segmentos = [s for s in ("selecta", "eminent", "unico") if s in slug.lower()]
    if re.search(r"(^|-)black(-|$)", slug.lower()):  # "black" sí, "blackfriday" no
        segmentos.append("black")
    return Promo(
        id=f"{fuente}:{slug}",
        fuente=fuente,
        titulo=titulo,
        comercio=comercio,
        rubro=inferir_rubro(comercio, titulo, slug),
        tipo=tipo,
        porcentaje=pct,
        cuotas_sin_interes=cuotas,
        vigencia_desde=desde,
        vigencia_hasta=hasta,
        emisores=emisores,
        billeteras=["modo"],
        segmentos=segmentos,
        canales=[Canal.presencial],
        zonas=zonas_en(slug),
        url=BASE + slug,
        condiciones=("Bancos inferidos del link, a verificar. " if emisores else "")
                    + "Días y tope: ver detalle en MODO.",
        verificada=False,
    )
