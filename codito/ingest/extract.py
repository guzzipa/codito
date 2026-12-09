"""Extractor genérico con LLM: texto de una página/PDF -> list[Promo].

Es el adapter por defecto para cualquier fuente sin parser propio. Usa
LiteLLM, así que funciona con Claude, Gemini (Vertex), OpenAI o un proxy
LiteLLM interno (OPENAI_API_BASE / LITELLM_PROXY).

Reglas que le damos al modelo:
- No inventar: campo que no está en el texto -> null / lista vacía.
- Una promo por combinación comercio+beneficio+días.
- Fechas ISO, días como enteros 0=lunes..6=domingo, topes en ARS.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date

from pydantic import ValidationError

from ..schema import DIAS, Promo, Rubro
from .normalize import parse_beneficio, slugify

MAX_CHARS = 14_000   # chunks chicos: la salida JSON no se trunca

PROMPT = """Sos un extractor de promociones bancarias y de clubes de beneficios de Argentina.
Del TEXTO de la fuente "{fuente}" ({url}), devolvé SOLO un JSON: {{"promos": [ ... ]}}.
Cada promo tiene estas claves (si un dato no figura en el texto, usá null o []; NO inventes):
titulo, comercio, rubro (uno de: {rubros}), tipo (descuento|reintegro|cuotas|2x1|otro),
porcentaje (número), cuotas_sin_interes (entero), dias (lista de enteros 0=lunes..6=domingo; [] = todos),
vigencia_desde, vigencia_hasta (YYYY-MM-DD), tope_monto (ARS), tope_periodo (compra|dia|semana|mes|vigencia),
compra_minima, emisores (bancos en minúscula: galicia, santander, bbva, macro, nacion, provincia, icbc,
supervielle, patagonia, credicoop, ciudad, comafi, hipotecario, brubank, uala, naranjax...),
redes (visa|mastercard|amex|cabal), tipos_tarjeta (credito|debito|prepaga), billeteras (modo|mercadopago|cuentadni|...),
membresias (clarin365|clublanacion|sportclub|...), segmentos, canales (presencial|online), zonas,
acumulable (true/false/null), condiciones (resumen de letra chica en <= 200 caracteres),
url (la URL del detalle de esa promo si aparece en la sección "LINKS:" (formato "texto | url"); si no,
la URL del encabezado "### https://..." de la sección donde aparece la promo).
Días de la semana en texto: {dias}.
IMPORTANTE:
- Solo promociones concretas de ahorro/financiación en un comercio o rubro (descuento, reintegro, cuotas sin interés, 2x1).
  NO incluyas productos del banco (tarjetas gratis, préstamos, inversiones, bonificación de comisiones), sorteos ni canje de puntos.
  NO incluyas ofertas de la propia empresa sobre sus productos (planes, packs de datos, celulares o equipos de su tienda):
  solo descuentos en OTROS comercios por ser socio o pagar con ese medio.
- Si dice "Hasta N cuotas sin interés", poné cuotas_sin_interes=N. Si dice "Hasta X%", porcentaje=X.
- Devolvé JSON compacto (sin espacios ni saltos de línea extra). Si hay más de 40 promos, devolvé las 40 más relevantes.

TEXTO:
{texto}
"""


def _completion(prompt: str) -> str:
    from ..llm import completion
    r = completion("CODITO_EXTRACT_MODEL", messages=[{"role": "user", "content": prompt}],
                           temperature=0, max_tokens=8000)
    return r.choices[0].message.content or ""


def _json_de(respuesta: str) -> dict:
    """Parsea la respuesta; si vino truncada, rescata los objetos completos."""
    m = re.search(r"\{.*", respuesta, re.S)
    if not m:
        return {"promos": []}
    txt = m.group(0)
    try:
        return json.loads(txt[: txt.rfind("}") + 1])
    except json.JSONDecodeError:
        pass
    if '"promos"' not in txt:
        return {}
    promos, dec, i = [], json.JSONDecoder(), txt.find("[")
    while i != -1 and i < len(txt):
        j = txt.find("{", i)
        if j == -1:
            break
        try:
            obj, fin = dec.raw_decode(txt, j)
            promos.append(obj)
            i = fin
        except json.JSONDecodeError:
            break
    return {"promos": promos}


def _es_promo_util(p: Promo) -> bool:
    if p.porcentaje is None and not p.cuotas_sin_interes and p.tipo.value != "2x1":
        return False
    if p.porcentaje is not None and p.porcentaje >= 100 and p.tipo.value != "reintegro":
        return False  # "tarjeta 100% gratis" y similares
    return True


def extraer(texto: str, *, fuente: str, url: str, defaults: dict | None = None,
            completion=_completion) -> tuple[list[Promo], list[str]]:
    """Devuelve (promos válidas, errores). `defaults` se mezcla en cada promo
    (p.ej. {"membresias": ["clarin365"]} para todo lo que sale de Clarín 365)."""
    defaults = defaults or {}
    promos, errores = [], []
    for i in range(0, max(len(texto), 1), MAX_CHARS):
        chunk = texto[i:i + MAX_CHARS]
        prompt = PROMPT.format(fuente=fuente, url=url, texto=chunk,
                               rubros=", ".join(r.value for r in Rubro), dias=", ".join(DIAS))
        try:
            data = _json_de(completion(prompt))
        except Exception as e:  # red, JSON roto, etc.
            errores.append(f"chunk {i}: {e}")
            continue
        for raw in data.get("promos", []):
            raw = {k: v for k, v in raw.items() if v is not None}
            raw.setdefault("comercio", "Comercios adheridos")  # p.ej. Cuenta DNI: "Ahorro en comercios de barrio"
            raw.setdefault("titulo", raw["comercio"])
            for k, v in defaults.items():
                if isinstance(v, list):
                    raw[k] = sorted(set(raw.get(k, [])) | set(v))
                else:
                    raw.setdefault(k, v)
            # id estable entre corridas: NO usar el título (el LLM lo redacta distinto cada vez).
            # Comercio + beneficio + días + medio de pago identifican la promo.
            dias = "".join(str(d) for d in sorted(raw.get("dias") or []))
            num = lambda v: f"{float(v):g}" if isinstance(v, (int, float)) else ""
            ben = f"{num(raw.get('porcentaje'))}p{num(raw.get('cuotas_sin_interes'))}c{raw.get('tipo') or ''}"
            medios = "-".join(sorted(set((raw.get("emisores") or []) + (raw.get("billeteras") or []))))
            raw["id"] = f"{fuente}:{slugify(raw['comercio'])[:50]}-{slugify(ben)}-d{dias}-{slugify(medios)[:30]}".rstrip("-")
            raw["fuente"] = fuente
            # membresía circular: "50% en SportClub" que viene de ACA no requiere ser socio de SportClub
            default_m = set((defaults or {}).get("membresias", []))
            com = re.sub(r"[^a-z0-9]", "", str(raw.get("comercio", "")).lower())
            raw["membresias"] = [m for m in raw.get("membresias", []) or []
                                 if m in default_m or re.sub(r"[^a-z0-9]", "", m) not in com]
            if not str(raw.get("url", "")).startswith("http"):
                raw["url"] = url
            try:
                p = Promo.model_validate(raw)
            except ValidationError as e:
                # un dato mal leído (p. ej. una fecha imposible) no tira la promo entera: se saca ese campo y se reintenta
                malos = {err["loc"][0] for err in e.errors() if err.get("loc")}
                opcionales = malos - {"id", "fuente", "comercio", "titulo", "url"}
                try:
                    if not opcionales or opcionales != malos:
                        raise e
                    p = Promo.model_validate({k: v for k, v in raw.items() if k not in opcionales})
                    errores.append(f"{raw.get('titulo')}: descarté {', '.join(sorted(map(str, opcionales)))} (dato inválido)")
                except ValidationError:
                    errores.append(f"{raw.get('titulo')}: {e.errors()[0]['msg']}")
                    continue
            if not p.cuotas_sin_interes or p.porcentaje is None:  # completar desde el título
                _, pct, cuotas = parse_beneficio(p.titulo)
                p = p.model_copy(update={"cuotas_sin_interes": p.cuotas_sin_interes or cuotas,
                                         "porcentaje": p.porcentaje if p.porcentaje is not None else pct})
            if p.vigencia_hasta and p.vigencia_hasta < date.today():
                errores.append(f"vencida ({p.vigencia_hasta}): {p.titulo[:60]}")
                continue
            if _es_promo_util(p):
                promos.append(p)
    # dedupe por id y por contenido (mismo comercio + beneficio + días)
    unicas, vistos = {}, set()
    for p in promos:
        clave = (p.comercio.lower(), p.porcentaje, p.cuotas_sin_interes, tuple(p.dias), tuple(p.emisores))
        if clave in vistos:
            continue
        vistos.add(clave)
        unicas[p.id] = p
    return list(unicas.values()), errores
