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

from pydantic import ValidationError

from ..schema import DIAS, Promo, Rubro
from .normalize import slugify

MODELO = os.environ.get("CODITO_EXTRACT_MODEL", os.environ.get("CODITO_MODEL", "anthropic/claude-sonnet-5-5"))
MAX_CHARS = 24_000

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
acumulable (true/false/null), condiciones (resumen de letra chica en <= 200 caracteres).
Días de la semana en texto: {dias}.

TEXTO:
{texto}
"""


def _completion(prompt: str) -> str:
    import litellm
    r = litellm.completion(model=MODELO, messages=[{"role": "user", "content": prompt}],
                           temperature=0, max_tokens=8000)
    return r.choices[0].message.content or ""


def _json_de(respuesta: str) -> dict:
    m = re.search(r"\{.*\}", respuesta, re.S)
    if not m:
        return {"promos": []}
    return json.loads(m.group(0))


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
            for k, v in defaults.items():
                if isinstance(v, list):
                    raw[k] = sorted(set(raw.get(k, [])) | set(v))
                else:
                    raw.setdefault(k, v)
            base = f"{raw.get('comercio','')}-{raw.get('titulo','')}-{raw.get('dias','')}"
            raw["id"] = f"{fuente}:{slugify(base)[:80]}"
            raw["fuente"] = fuente
            raw.setdefault("url", url)
            try:
                promos.append(Promo.model_validate(raw))
            except ValidationError as e:
                errores.append(f"{raw.get('titulo')}: {e.errors()[0]['msg']}")
    # dedupe por id
    unicas = {p.id: p for p in promos}
    return list(unicas.values()), errores
