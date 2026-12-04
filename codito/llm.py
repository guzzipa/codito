"""Llamadas a LLM con cadena de fallback entre proveedores.

CODITO_MODEL acepta varios modelos separados por coma (formato LiteLLM).
Si uno falla (cuota agotada, 429, caída), se prueba el siguiente. Así se
pueden encadenar free tiers: p.ej. Gemini (AI Studio) -> Groq.
"""
from __future__ import annotations

import os


def modelos(var: str = "CODITO_MODEL") -> list[str]:
    raw = (os.environ.get(var) or os.environ.get("CODITO_MODEL")
           or "gemini/gemini-3.5-flash-lite,groq/openai/gpt-oss-120b")  # free tiers por defecto
    return [m.strip() for m in raw.split(",") if m.strip()]


CLAVES = {"gemini/": "GEMINI_API_KEY", "groq/": "GROQ_API_KEY", "anthropic/": "ANTHROPIC_API_KEY",
          "openrouter/": "OPENROUTER_API_KEY"}


def falta_clave(modelo: str) -> str | None:
    for prefijo, var in CLAVES.items():
        if modelo.startswith(prefijo) and not os.environ.get(var, "").strip():
            return var
    return None


def completion(var: str = "CODITO_MODEL", **kwargs):
    import litellm
    litellm.suppress_debug_info = True
    litellm.drop_params = True  # p.ej. algunos Gemini no aceptan temperature
    errores = []
    for m in modelos(var):
        if (clave := falta_clave(m)):
            errores.append(f"{m}: falta {clave}")
            continue
        try:
            return litellm.completion(model=m, **kwargs)  # el reintento es la cadena de fallback
        except Exception as e:  # cuota, red, modelo inexistente: probar el siguiente
            errores.append(f"{m}: {str(e)[:200]}")
    raise RuntimeError("Todos los modelos fallaron. " + " | ".join(errores))
