"""Enriquecimiento con la página de detalle de cada promo.

Los listados (MODO, clubes) dicen "20% en Jumbo" pero no qué bancos, qué días ni el tope.
Eso está en la página de detalle. Acá:
  1. se renderiza cada detalle (un navegador para todas),
  2. si el texto no cambió desde la última vez (hash), se reutiliza lo extraído (cache),
  3. si cambió, el LLM extrae SOLO los campos que faltan y se mezclan en la promo base.
La cache vive en data/cache/<fuente>_detalle.json y la commitea el crawler.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

from ..schema import Promo
from .extract import _json_de

CACHE_DIR = Path(__file__).resolve().parents[2] / "data" / "cache"
MAX_DETALLES = int(os.environ.get("CODITO_MAX_DETALLES", "60"))
PAUSA = float(os.environ.get("CODITO_PAUSA_LLM", "2"))
CAMPOS = ["emisores", "redes", "tipos_tarjeta", "dias", "tope_monto", "tope_periodo", "compra_minima",
          "segmentos", "acumulable", "canales", "zonas", "condiciones", "vigencia_desde", "vigencia_hasta"]

PROMPT = """Del TEXTO de la página de detalle de una promoción argentina ("{titulo}"), devolvé SOLO un JSON con estas claves
(null o [] si el dato no figura; NO inventes):
emisores (bancos en minúscula: galicia, santander, bbva, macro, nacion, provincia, icbc, supervielle, patagonia,
credicoop, ciudad, comafi, hipotecario, brubank, uala, naranjax, columbia, ...), redes (visa|mastercard|amex|cabal),
tipos_tarjeta (credito|debito|prepaga), dias (enteros 0=lunes..6=domingo; [] = todos los días),
tope_monto (ARS, número), tope_periodo (compra|dia|semana|mes|vigencia), compra_minima (ARS),
segmentos (ej. jubilados, plan sueldo, black, selecta, eminent), acumulable (true/false/null),
canales (presencial|online), zonas (provincias si está limitado), condiciones (<= 200 caracteres),
vigencia_desde, vigencia_hasta (YYYY-MM-DD).
Si la promo vale para varios bancos con distintos días o topes, listá todos los bancos y poné el tope más bajo.

TEXTO:
{texto}
"""


def _cache_path(fuente: str) -> Path:
    return CACHE_DIR / f"{fuente}_detalle.json"


def cargar_cache(fuente: str) -> dict:
    p = _cache_path(fuente)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def guardar_cache(fuente: str, cache: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _cache_path(fuente).write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def _limpiar(texto: str) -> str:
    # recortar menús/footers: quedarnos con el bloque más relevante
    t = re.sub(r"\n{3,}", "\n\n", texto)
    return t[:12_000]


def mezclar(base: Promo, extra: dict) -> Promo:
    upd = {}
    for k in CAMPOS:
        v = extra.get(k)
        if v in (None, [], ""):
            continue
        if k in ("emisores", "redes", "tipos_tarjeta", "segmentos", "zonas", "canales"):
            v = sorted(set(getattr(base, k) or []) | {str(x).lower() for x in v})
        upd[k] = v
    if not upd:
        return base
    data = {**json.loads(base.model_dump_json()), **upd}
    data["verificada"] = bool(upd.get("emisores") or upd.get("dias") or upd.get("tope_monto"))
    if data["verificada"]:
        data["condiciones"] = upd.get("condiciones") or "Datos del detalle oficial."
    try:
        return Promo.model_validate(data)
    except Exception:
        return base


def enriquecer(promos: list[Promo], fuente: str, completion=None, fetcher=None) -> tuple[list[Promo], dict]:
    """Devuelve (promos enriquecidas, stats)."""
    from ..llm import completion as llm_completion
    from .fetch import fetch_varias
    completion = completion or (lambda prompt: llm_completion(
        "CODITO_EXTRACT_MODEL", messages=[{"role": "user", "content": prompt}], temperature=0,
        max_tokens=1500).choices[0].message.content or "")
    fetcher = fetcher or (lambda urls: fetch_varias(fuente, urls))
    cache = cargar_cache(fuente)
    con_url = [p for p in promos if p.url][:MAX_DETALLES]
    textos = fetcher([p.url for p in con_url])
    stats = {"detalles": len(con_url), "cache": 0, "llm": 0, "enriquecidas": 0, "errores": 0}
    por_id = {p.id: p for p in promos}
    for p in con_url:
        texto = textos.get(p.url) or ""
        if len(texto) < 200:
            stats["errores"] += 1
            continue
        h = hashlib.sha1(texto.encode()).hexdigest()[:16]
        entrada = cache.get(p.id)
        if entrada and entrada.get("hash") == h:
            extra = entrada["campos"]
            stats["cache"] += 1
        else:
            try:
                time.sleep(PAUSA)  # respetar los límites por minuto de los free tiers
                try:
                    respuesta = completion(PROMPT.format(titulo=p.titulo, texto=_limpiar(texto)))
                except Exception as e:
                    if "rate" not in str(e).lower() and "429" not in str(e):
                        raise
                    time.sleep(30)  # cuota por minuto agotada: esperar y reintentar una vez
                    respuesta = completion(PROMPT.format(titulo=p.titulo, texto=_limpiar(texto)))
                extra = _json_de(respuesta)
                extra = extra if isinstance(extra, dict) and "promos" not in extra else {}
            except Exception as e:
                print(f"  ! detalle {p.id}: {str(e)[:120]}")
                stats["errores"] += 1
                continue
            cache[p.id] = {"hash": h, "campos": extra}
            stats["llm"] += 1
        nueva = mezclar(p, extra)
        if nueva is not p:
            stats["enriquecidas"] += 1
        por_id[p.id] = nueva
    # limpiar cache de promos que ya no existen
    for k in list(cache):
        if k not in por_id:
            del cache[k]
    guardar_cache(fuente, cache)
    return list(por_id.values()), stats
