"""Prueba cada clave de IA cargada (sin mostrarla): una llamada mínima por proveedor. Uso: python tools/probar_claves.py"""
import os
import time

import litellm

from codito.llm import CLAVES, _args

MODELOS = ["anthropic/claude-haiku-5-5", "gemini/gemini-3.5-flash-lite", "groq/openai/gpt-oss-120b",
           "cerebras/gpt-oss-120b", "mistral/mistral-small-latest", "openrouter/openai/gpt-oss-120b:free",
           "ghm/openai/gpt-4.1-mini"]
for m in MODELOS:
    var = next(v for k, v in CLAVES.items() if m.startswith(k))
    if not os.environ.get(var):
        print(f"{var:20} no cargada")
        continue
    t = time.time()
    try:
        r = litellm.completion(messages=[{"role": "user", "content": "Respondé solo: ok"}], max_tokens=20,
                               timeout=40, **_args(m))
        print(f"{var:20} OK    ({m}, {time.time() - t:.1f}s): {(r.choices[0].message.content or '').strip()[:30]!r}")
    except Exception as e:
        print(f"{var:20} FALLA ({m}): {type(e).__name__}: {str(e).splitlines()[0][:160]}")
