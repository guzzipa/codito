"""Alertas del crawl: si algo anda mal, el workflow termina en rojo y GitHub te manda un mail.

Reglas (pensadas para no molestar por fallas sueltas, que las guardas ya absorben):
- una fuente que falla o trae 0 promos en 3 corridas seguidas;
- el total publicado cae por debajo de MINIMO_TOTAL;
- más de la mitad de las fuentes de la corrida fallan.
El contador de fallas seguidas vive en data/alertas_estado.json (se commitea con los datos).

    python tools/alertas.py --partes partes --promos data/promos.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

MINIMO_TOTAL = 250
SEGUIDAS = 3


def evaluar(partes: dict[str, dict], promos: list[dict], estado: dict) -> tuple[list[str], dict]:
    alertas, estado = [], dict(estado)
    for fid, d in partes.items():
        mal = (not d.get("ok")) or not d.get("promos")
        estado[fid] = estado.get(fid, 0) + 1 if mal else 0
        if estado[fid] >= SEGUIDAS:
            motivo = d.get("error") or "0 promos"
            alertas.append(f"{fid}: {estado[fid]} corridas seguidas sin datos nuevos ({str(motivo)[:120]})")
    if partes:
        malas = sum(1 for d in partes.values() if (not d.get("ok")) or not d.get("promos"))
        if malas > len(partes) / 2:
            alertas.append(f"{malas} de {len(partes)} fuentes fallaron en esta corrida")
    if len(promos) < MINIMO_TOTAL:
        alertas.append(f"Solo {len(promos)} promos publicadas (mínimo esperado {MINIMO_TOTAL})")
    return alertas, estado


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--partes", default="partes")
    ap.add_argument("--promos", default="data/promos.json")
    ap.add_argument("--estado", default="data/alertas_estado.json")
    a = ap.parse_args(argv)
    partes = {}
    for f in sorted(Path(a.partes).rglob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        partes[d["fuente"]] = d
    raw = json.loads(Path(a.promos).read_text(encoding="utf-8"))
    promos = raw if isinstance(raw, list) else raw.get("promos", [])
    p_estado = Path(a.estado)
    estado = json.loads(p_estado.read_text()) if p_estado.exists() else {}
    alertas, estado = evaluar(partes, promos, estado)
    p_estado.write_text(json.dumps(estado, indent=1, sort_keys=True))
    por_fuente = Counter(p["fuente"] for p in promos)
    print(f"{len(promos)} promos publicadas; por fuente: {dict(por_fuente.most_common())}")
    for x in alertas:
        print(f"::error::{x}")
    return 1 if alertas else 0


if __name__ == "__main__":
    sys.exit(main())
