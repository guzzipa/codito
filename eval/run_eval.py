"""Corre el set de evaluación.  python eval/run_eval.py [--llm]

Sin --llm usa el intérprete por reglas; con --llm usa el modelo configurado
(CODITO_MODEL) y mide lo mismo sobre las herramientas que llamó.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from codito import chat  # noqa: E402
from codito.schema import Perfil, Promo  # noqa: E402


def main():
    usar_llm = "--llm" in sys.argv
    cfg = yaml.safe_load((ROOT / "eval" / "preguntas.yaml").read_text(encoding="utf-8"))
    promos = [Promo.model_validate(p) for p in json.loads((ROOT / "data" / "demo_promos.json").read_text())["promos"]]
    perfil = Perfil.model_validate(cfg["perfil_base"])
    hoy = date.fromisoformat(str(cfg["hoy"]))
    ok = 0
    for c in cfg["casos"]:
        e = c["esperado"]
        if usar_llm:
            r = chat.responder([{"role": "user", "content": c["pregunta"]}], promos, perfil, hoy)
            call = next((h for h in r["herramientas"] if h["nombre"] == "mejor_forma_de_pago"), None)
            datos = chat.tool_mejor_forma_de_pago(promos, perfil, **call["args"]) if call else {"opciones": []}
        else:
            datos = chat.responder_offline(c["pregunta"], promos, perfil, hoy).get("datos", {})
        ops = datos.get("opciones", [])
        if e.get("sin_opciones"):
            bien = not ops
        else:
            o = ops[0] if ops else {}
            bien = (bool(o) and e["primer_medio_contiene"] in o["pagar_con"] and o["ahorro"] == e["ahorro"]
                    and (o.get("cuotas_sin_interes") or 0) == e.get("cuotas", o.get("cuotas_sin_interes") or 0))
        ok += bien
        print(f"{'✔' if bien else '✘'} {c['pregunta']}" + ("" if bien else f"  -> {ops[:1]}"))
    print(f"\nExactitud: {ok}/{len(cfg['casos'])} = {100 * ok / len(cfg['casos']):.0f}%")


if __name__ == "__main__":
    main()
