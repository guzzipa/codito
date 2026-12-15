"""Llamadas a LLM con cadena de fallback entre proveedores.

CODITO_MODEL acepta varios modelos separados por coma (formato LiteLLM).
Si uno falla (cuota agotada, 429, caída), se prueba el siguiente. Así se
pueden encadenar free tiers: p.ej. Gemini (AI Studio) -> GitHub Models -> Groq -> ...

Prefijo propio "ghm/": GitHub Models (gratis, autentica con GITHUB_TOKEN; en Actions
alcanza con `permissions: models: read`, sin crear ninguna clave).
Los proveedores sin clave configurada se saltean solos.
Un modelo que devuelve 429 se deja descansar un rato en vez de reintentarlo en cada llamada.
"""
from __future__ import annotations

import os


# free tiers, en orden de preferencia
POR_DEFECTO = ",".join([
    "anthropic/claude-haiku-5-5",  # solo si hay ANTHROPIC_API_KEY (sin clave se salta solo)
    "gemini/gemini-3.5-flash-lite",
    "ghm/openai/gpt-4.1-mini",
    "groq/openai/gpt-oss-120b",
    "cerebras/gpt-oss-120b",
    "mistral/mistral-small-latest",
    "openrouter/openai/gpt-oss-120b:free",
    "ghm/openai/gpt-4.1-nano",
])
GHM_BASE = "https://models.github.ai/inference"
DESCANSO_SEG = 90
_descansando: dict[str, float] = {}


# Para el chat importa la latencia: Groq primero (responde en ~1 s), Gemini de respaldo.
POR_DEFECTO_CHAT = ",".join(["groq/openai/gpt-oss-120b", "gemini/gemini-3.5-flash-lite", "cerebras/gpt-oss-120b",
                             "mistral/mistral-small-latest", "openrouter/openai/gpt-oss-120b:free"])


def modelos(var: str = "CODITO_MODEL") -> list[str]:
    raw = (os.environ.get(var) or os.environ.get("CODITO_MODEL")
           or (POR_DEFECTO_CHAT if var == "CODITO_CHAT_MODEL" else POR_DEFECTO))
    return [m.strip() for m in raw.split(",") if m.strip()]


CLAVES = {"gemini/": "GEMINI_API_KEY", "groq/": "GROQ_API_KEY", "anthropic/": "ANTHROPIC_API_KEY",
          "openrouter/": "OPENROUTER_API_KEY", "cerebras/": "CEREBRAS_API_KEY",
          "mistral/": "MISTRAL_API_KEY", "ghm/": "GITHUB_TOKEN"}


def _args(m: str) -> dict:
    if m.startswith("ghm/"):
        return {"model": "openai/" + m[4:], "api_base": GHM_BASE, "api_key": os.environ["GITHUB_TOKEN"]}
    return {"model": m}


def _es_cuota(e: Exception) -> bool:
    """Errores por los que conviene dejar descansar al proveedor un rato (cuota, saturación o timeout):
    así la próxima consulta no espera de nuevo a un modelo que ya sabemos que no responde."""
    t = (type(e).__name__ + str(e)).lower()
    return any(x in t for x in ("ratelimit", "429", "quota", "resource_exhausted", "too many requests",
                                "timeout", "timed out", "serviceunavailable", "503", "overloaded"))


def falta_clave(modelo: str) -> str | None:
    for prefijo, var in CLAVES.items():
        if modelo.startswith(prefijo) and not os.environ.get(var, "").strip():
            return var
    return None


def completion(var: str = "CODITO_MODEL", **kwargs):
    import litellm
    litellm.suppress_debug_info = True
    litellm.drop_params = True  # p.ej. algunos Gemini no aceptan temperature
    import time
    errores = []
    for m in modelos(var):
        if (clave := falta_clave(m)):
            errores.append(f"{m}: falta {clave}")
            continue
        if _descansando.get(m, 0) > time.time():
            errores.append(f"{m}: cuota agotada, en pausa")
            continue
        try:
            return litellm.completion(**_args(m), **kwargs)  # el reintento es la cadena de fallback
        except Exception as e:  # cuota, red, modelo inexistente: probar el siguiente
            if _es_cuota(e):
                _descansando[m] = time.time() + DESCANSO_SEG
            errores.append(f"{m}: {str(e)[:200]}")
    raise RuntimeError("Todos los modelos fallaron. " + " | ".join(errores))
