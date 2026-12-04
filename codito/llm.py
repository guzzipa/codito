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


def completion(var: str = "CODITO_MODEL", **kwargs):
    import litellm
    litellm.suppress_debug_info = True
    ultimo_error = None
    for m in modelos(var):
        try:
            return litellm.completion(model=m, **kwargs)  # el reintento es la cadena de fallback
        except Exception as e:  # cuota, red, modelo inexistente: probar el siguiente
            ultimo_error = e
    raise RuntimeError(f"Todos los modelos fallaron ({', '.join(modelos(var))}): {ultimo_error}")
