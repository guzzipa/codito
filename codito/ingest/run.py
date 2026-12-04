"""CLI de ingesta.

  python -m codito.ingest.run --fuente modo            # MODO en vivo (llms.txt)
  python -m codito.ingest.run --fuente modo --offline  # usa el snapshot local
  python -m codito.ingest.run --prioridad P0           # todas las P0
  python -m codito.ingest.run --demo                   # carga datos sintéticos
  python -m codito.ingest.run --listar                 # estado del registro
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .. import store
from ..schema import Promo
from .adapters.modo import parse_llms_txt

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOTS = ROOT / "data" / "snapshots"


def fuentes() -> list[dict]:
    return yaml.safe_load((ROOT / "sources.yaml").read_text(encoding="utf-8"))["fuentes"]


def correr_fuente(f: dict, offline: bool = False) -> list[Promo]:
    from .fetch import fetch_render, fetch_simple
    if f["metodo"] == "llms_txt" and f["id"] == "modo":
        if offline:
            snap = sorted(SNAPSHOTS.glob("modo_llms_*.md"))[-1]
            return parse_llms_txt(snap.read_text(encoding="utf-8"))
        return parse_llms_txt(fetch_simple("modo", f["url"]))
    if offline:
        raise RuntimeError(f"{f['id']}: no hay snapshot offline")
    from .extract import extraer
    texto = fetch_render(f["id"], f["url"]) if f["metodo"] == "render_llm" else fetch_simple(f["id"], f["url"])
    promos, errores = extraer(texto, fuente=f["id"], url=f["url"], defaults=f.get("defaults"))
    for e in errores[:10]:
        print(f"  ! {e}", file=sys.stderr)
    return promos


def cargar_demo(con) -> dict:
    data = json.loads((ROOT / "data" / "demo_promos.json").read_text(encoding="utf-8"))
    return store.upsert_fuente(con, "demo", [Promo.model_validate(p) for p in data["promos"]])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--fuente")
    ap.add_argument("--prioridad")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--listar", action="store_true")
    a = ap.parse_args(argv)
    con = store.connect()

    if a.listar:
        conteo = dict(con.execute("SELECT fuente, COUNT(*) FROM promos WHERE activa=1 GROUP BY fuente").fetchall())
        for f in fuentes():
            print(f"{f['prioridad']}  {f['id']:<14} {f['metodo']:<11} {'✔' if f.get('url_verificada') else '·'}  {conteo.get(f['id'], 0):>4} promos")
        return
    if a.demo:
        print("demo:", cargar_demo(con))
    elegidas = [f for f in fuentes() if (a.fuente and f["id"] == a.fuente) or (a.prioridad and f["prioridad"] == a.prioridad)]
    for f in elegidas:
        inicio = datetime.now(timezone.utc).isoformat()
        try:
            promos = correr_fuente(f, offline=a.offline)
            stats = store.upsert_fuente(con, f["id"], promos)
            store.registrar_corrida(con, f["id"], inicio, True, stats)
            print(f"{f['id']}: {len(promos)} promos {stats}")
        except Exception as e:
            store.registrar_corrida(con, f["id"], inicio, False, error=str(e)[:500])
            print(f"{f['id']}: ERROR {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
