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
from typing import Optional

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


# ---------------------------------------------------------------- sitemap (todas las promos, no solo 50)
SITEMAP_URL = BASE + "sitemap.xml"
MESES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8,
         "sep": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12}
PLACEHOLDER = "(pendiente de detalle)"
# Bancos que no tienen otra fuente propia andando: primero en la cola de detalles.
PRIORIDAD_BANCOS = ["bbva", "santander", "galicia", "bna", "nacion", "icbc", "patagonia", "credicoop",
                    "ciudad", "hipotecario", "supervielle", "comafi", "provincia", "brubank", "bsf", "macro"]


def parse_sitemap(xml: str) -> list[tuple[str, Optional[str]]]:
    """[(slug, lastmod)] de cada promo del sitemap."""
    out = []
    for bloque in re.findall(r"<url>(.*?)</url>", xml, re.S):
        loc = re.search(r"<loc>\s*([^<]+?)\s*</loc>", bloque)
        if not loc or "/promos/" not in loc.group(1):
            continue
        slug = loc.group(1).rstrip("/").rsplit("/", 1)[-1]
        if slug in ("promos", "") or "." in slug:
            continue
        lm = re.search(r"<lastmod>\s*([^<]+?)\s*</lastmod>", bloque)
        out.append((slug, lm.group(1)[:10] if lm else None))
    return out


def fecha_de_slug(slug: str) -> Optional[date]:
    """'coto-noviembre26' -> 2026-11; '30off-zayn-macroselecta2-oct26' -> 2026-10; '2611-macro-...' -> 2026-11."""
    s = slug.lower()
    m = re.match(r"^(2[0-9])(0[1-9]|1[0-2])-", s)
    if m:
        return date(2000 + int(m.group(1)), int(m.group(2)), 1)
    m = re.search(r"(ene|feb|mar|abr|may|jun|jul|ago|sep|set|oct|nov|dic)[a-z]*-?(2[0-9])(?:-|\d|$)", s)
    if m:
        return date(2000 + int(m.group(2)), MESES[m.group(1)], 1)
    return None


def candidatos_sitemap(xml: str, excluir: set[str], hoy: Optional[date] = None, meses: int = 2) -> list[Promo]:
    """Promos 'esqueleto' del sitemap, recientes, ordenadas por prioridad. El detalle las completa."""
    hoy = hoy or date.today()
    limite = date(hoy.year - (1 if hoy.month <= meses else 0), (hoy.month - meses - 1) % 12 + 1, 1)
    elegidos = []
    for slug, lastmod in parse_sitemap(xml):
        if f"modo:{slug}" in excluir:
            continue
        f = fecha_de_slug(slug)
        # solo slugs con fecha: el lastmod del sitemap se regenera para todo y no sirve para filtrar
        if not f or f < limite:
            continue
        prio = next((i for i, b in enumerate(PRIORIDAD_BANCOS) if b in slug.lower()), len(PRIORIDAD_BANCOS))
        elegidos.append((prio, -(f.toordinal() if f else 0), slug))
    elegidos.sort()
    out = []
    for _, _, slug in elegidos:
        tipo, pct, cuotas = parse_beneficio(slug.replace("off", "%").replace("csi", " cuotas sin interes"))
        out.append(Promo(id=f"modo:{slug}", fuente="modo", titulo=slug, comercio=PLACEHOLDER,
                         tipo=tipo, porcentaje=pct, cuotas_sin_interes=cuotas,
                         emisores=sorted(set(emisores_en(slug, en_slug=True))), billeteras=["modo"],
                         zonas=zonas_en(slug), url=BASE + slug, canales=[Canal.presencial]))
    return out
