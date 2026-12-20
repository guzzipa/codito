"""Enriquecimiento con la página de detalle de cada promo.

Los listados (MODO, clubes) dicen "20% en Jumbo" pero no qué bancos, qué días ni el tope.
Eso está en la página de detalle. Acá:
  1. si la cache tiene esa promo y es reciente (< FRESCURA_DIAS), se reutiliza sin abrir la página,
  2. si no, se renderiza el detalle (un navegador para todas),
  3. si el texto no cambió desde la última vez (hash), se reutiliza lo extraído,
  4. si cambió, el LLM extrae los campos y se mezclan en la promo base.
Hay un presupuesto de páginas nuevas por corrida (NUEVAS_POR_CORRIDA): la cache se va completando
día a día sin pasarse de los límites gratis de los LLM ni del tiempo de la job.
La cache vive en data/cache/<fuente>_detalle.json y la commitea el crawler.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional

from ..schema import Promo
from .extract import _json_de

CACHE_DIR = Path(__file__).resolve().parents[2] / "data" / "cache"
NUEVAS_POR_CORRIDA = int(os.environ.get("CODITO_MAX_DETALLES", "80"))
FRESCURA_DIAS = int(os.environ.get("CODITO_FRESCURA_DIAS", "3"))
PAUSA = float(os.environ.get("CODITO_PAUSA_LLM", "2"))
PRESUPUESTO_SEG = int(os.environ.get("CODITO_PRESUPUESTO_SEG", "900"))  # 15 min por fuente
CAMPOS = ["emisores", "redes", "tipos_tarjeta", "dias", "tope_monto", "tope_periodo", "compra_minima",
          "segmentos", "acumulable", "canales", "zonas", "condiciones", "vigencia_desde", "vigencia_hasta"]
CAMPOS_BASE = ["titulo", "comercio", "rubro", "tipo", "porcentaje", "cuotas_sin_interes"]

PROMPT = """Del TEXTO de la página de detalle de una promoción argentina ("{titulo}"), devolvé SOLO un JSON con estas claves
(null o [] si el dato no figura; NO inventes):
titulo, comercio (nombre del comercio o "Comercios adheridos"), rubro (supermercados|combustible|gastronomia|farmacias|
indumentaria|electro|hogar|turismo|entretenimiento|transporte|deportes|educacion|salud_belleza|mascotas|
jugueterias_librerias|otros), tipo (descuento|reintegro|cuotas|2x1|otro), porcentaje (número), cuotas_sin_interes (entero),
emisores (bancos en minúscula: galicia, santander, bbva, macro, nacion, provincia, icbc, supervielle, patagonia,
credicoop, ciudad, comafi, hipotecario, brubank, uala, naranjax, columbia, ...), redes (visa|mastercard|amex|cabal),
tipos_tarjeta (credito|debito|prepaga), dias (enteros 0=lunes..6=domingo; [] si vale todos los días o el texto
no restringe días), tope_monto (ARS, número), tope_periodo (compra|dia|semana|mes|vigencia),
sin_tope (true si el texto dice que no hay tope o, leyendo las condiciones completas, no menciona ningún tope ni
límite de reintegro/descuento), compra_minima (ARS),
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
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        print(f"  ! cache {fuente} ilegible: se empieza de cero")
        return {}


def guardar_cache(fuente: str, cache: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _cache_path(fuente).write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def _limpiar(texto: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", texto)[:12_000]


def _fresca(entrada: Optional[dict]) -> bool:
    if not entrada or not entrada.get("fecha"):
        return False
    return date.fromisoformat(entrada["fecha"]) >= date.today() - timedelta(days=FRESCURA_DIAS)


def mezclar(base: Promo, extra: dict, completar_base: bool = False) -> Promo:
    leida = isinstance(extra, dict) and any(extra.get(k) not in (None, [], "") for k in
                                            ("porcentaje", "cuotas_sin_interes", "comercio", "condiciones", "tipo"))
    upd = {}
    campos = CAMPOS + (CAMPOS_BASE if completar_base else [])
    if not completar_base and (base.comercio or "").lower() in ("comercios adheridos", "") and extra.get("comercio") \
            and str(extra["comercio"]).lower() != "comercios adheridos":
        campos = campos + ["comercio"]  # el listado decía "Comercios adheridos" y el detalle dice cuál (p. ej. YPF)
    for k in campos:
        v = extra.get(k)
        if v in (None, [], ""):
            continue
        if k in ("emisores", "redes", "tipos_tarjeta", "segmentos", "zonas", "canales"):
            v = sorted(set(getattr(base, k) or []) | {str(x).lower() for x in v})
        upd[k] = v
    if not upd and not (leida and not base.verificada):
        return base
    data = {**json.loads(base.model_dump_json()), **upd}
    # Leímos la página de detalle completa: lo que no figura (días, tope) se interpreta como
    # "todos los días" / "sin tope" en vez de quedar "a confirmar".
    data["verificada"] = bool(leida or upd.get("emisores") or upd.get("dias") or upd.get("tope_monto"))
    if data["verificada"]:
        data["condiciones"] = upd.get("condiciones") or "Datos del detalle oficial."
    try:
        return Promo.model_validate(data)
    except Exception:
        return base


def _llm_por_defecto(prompt: str) -> str:
    from ..llm import completion as llm_completion
    r = llm_completion("CODITO_EXTRACT_MODEL", messages=[{"role": "user", "content": prompt}],
                       temperature=0, max_tokens=1500)
    return r.choices[0].message.content or ""


def _llamar(completion, prompt: str) -> str:
    time.sleep(PAUSA)  # respetar los límites por minuto de los free tiers
    try:
        return completion(prompt)
    except Exception as e:
        if "rate" not in str(e).lower() and "429" not in str(e):
            raise
        time.sleep(30)  # cuota por minuto agotada: esperar y reintentar una vez
        return completion(prompt)


def enriquecer(promos: list[Promo], fuente: str, completion: Optional[Callable[[str], str]] = None,
               fetcher=None, completar_base: bool = False, limite_nuevas: Optional[int] = None) -> tuple[list[Promo], dict]:
    """Devuelve (promos enriquecidas, stats). Las promos que no se pudieron procesar quedan como vinieron."""
    from .fetch import fetch_varias
    completion = completion or _llm_por_defecto
    fetcher = fetcher or (lambda urls: fetch_varias(fuente, urls))
    limite_nuevas = NUEVAS_POR_CORRIDA if limite_nuevas is None else limite_nuevas
    inicio = time.time()
    cache = cargar_cache(fuente)
    stats = {"total": len(promos), "cache_fresca": 0, "cache_hash": 0, "llm": 0, "enriquecidas": 0,
             "errores": 0, "pendientes": 0}
    por_id = {p.id: p for p in promos}

    # 1) lo que está fresco en cache no se vuelve a abrir
    a_abrir = []
    for p in promos:
        e = cache.get(p.id)
        if _fresca(e):
            stats["cache_fresca"] += 1
            nueva = mezclar(p, e["campos"], completar_base)
            stats["enriquecidas"] += nueva is not p
            por_id[p.id] = nueva
        elif p.url:
            a_abrir.append(p)

    # 2) abrir el resto respetando el presupuesto (primero lo que nunca vimos)
    # primero lo que nunca vimos; después lo que sigue incompleto (sin días ni tope confirmados)
    a_abrir.sort(key=lambda p: (p.id in cache, p.verificada))
    a_abrir, sobran = a_abrir[:limite_nuevas], a_abrir[limite_nuevas:]
    stats["pendientes"] = len(sobran)
    for p in sobran:  # usar lo viejo de la cache mientras tanto
        if p.id in cache:
            por_id[p.id] = mezclar(p, cache[p.id]["campos"], completar_base)
    textos = fetcher([p.url for p in a_abrir]) if a_abrir else {}
    hoy = date.today().isoformat()
    for p in a_abrir:
        if time.time() - inicio > PRESUPUESTO_SEG:
            stats["pendientes"] += 1
            continue
        texto = textos.get(p.url) or ""
        if len(texto) < 200:
            stats["errores"] += 1
            continue
        h = hashlib.sha1(texto.encode()).hexdigest()[:16]
        entrada = cache.get(p.id)
        if entrada and entrada.get("hash") == h:
            extra = entrada["campos"]
            entrada["fecha"] = hoy
            stats["cache_hash"] += 1
        else:
            try:
                extra = _json_de(_llamar(completion, PROMPT.format(titulo=p.titulo, texto=_limpiar(texto))))
                extra = extra if isinstance(extra, dict) and "promos" not in extra else {}
            except Exception as e:
                print(f"  ! detalle {p.id}: {str(e)[:120] if stats['errores'] > 2 else str(e)[:1500]}")
                stats["errores"] += 1
                continue
            cache[p.id] = {"hash": h, "campos": extra, "fecha": hoy}
            stats["llm"] += 1
        nueva = mezclar(p, extra, completar_base)
        stats["enriquecidas"] += nueva is not p
        por_id[p.id] = nueva
    guardar_cache(fuente, cache)
    return list(por_id.values()), stats


def podar_cache(fuente: str, vigentes: set[str]) -> None:
    """Saca de la cache lo que ya no está en ningún listado (llamar al final de la corrida de la fuente)."""
    cache = cargar_cache(fuente)
    for k in list(cache):
        if k not in vigentes:
            del cache[k]
    guardar_cache(fuente, cache)
