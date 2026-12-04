"""CLI de ingesta.

  python -m codito.ingest.run --fuente modo            # MODO en vivo (llms.txt)
  python -m codito.ingest.run --fuente modo --offline  # usa el snapshot local
  python -m codito.ingest.run --prioridad P0           # todas las P0
  python -m codito.ingest.run --demo                   # carga datos sintéticos
  python -m codito.ingest.run --listar                 # estado del registro

Corrida desatendida (la que usa el cron en la nube):
  python -m codito.ingest.run --importar data/promos.json --prioridad P0 \
      --exportar data/promos.json --reporte reporte.md

Guardas: si una fuente falla, devuelve 0 promos o cae más de un 50% respecto
de la corrida anterior, NO se pisa lo que había (se conserva el snapshot
previo) y queda marcado en el reporte. Mejor dato de ayer que un hueco hoy.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .. import store
from ..schema import Promo
from .adapters.modo import JSONLD_URL, parse_jsonld, parse_llms_txt

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOTS = ROOT / "data" / "snapshots"
CAIDA_MAXIMA = float(os.environ.get("CODITO_CAIDA_MAXIMA", "0.5"))


def fuentes() -> list[dict]:
    return yaml.safe_load((ROOT / "sources.yaml").read_text(encoding="utf-8"))["fuentes"]


def correr_fuente(f: dict, offline: bool = False) -> list[Promo]:
    from .fetch import fetch_descubrir, fetch_render, fetch_simple
    if f["metodo"] == "llms_txt" and f["id"] == "modo":
        if offline:
            snap = sorted(SNAPSHOTS.glob("modo_llms_*.md"))[-1]
            return parse_llms_txt(snap.read_text(encoding="utf-8"))
        try:  # feed schema.org estructurado; si falla, el llms.txt
            promos = parse_jsonld(fetch_simple("modo", JSONLD_URL))
            if promos:
                return promos
        except Exception as e:
            print(f"  ! modo jsonld: {e}", file=sys.stderr)
        return parse_llms_txt(fetch_simple("modo", f["url"]))
    if offline:
        raise RuntimeError("no hay snapshot offline")
    from .extract import extraer
    if f["metodo"] != "render_llm":
        texto = fetch_simple(f["id"], f["url"])
    elif f.get("url_verificada"):
        texto = fetch_render(f["id"], f["url"])
    else:  # todavía no sabemos la URL exacta: seguir links de promos desde la home
        texto = fetch_descubrir(f["id"], f["url"], max_paginas=f.get("max_paginas", 4))
    promos, errores = extraer(texto, fuente=f["id"], url=f["url"], defaults=f.get("defaults"))
    for e in errores[:10]:
        print(f"  ! {e}", file=sys.stderr)
    if not promos and errores:
        raise RuntimeError(f"extractor: {errores[0][:140]}")
    return promos


def cargar_demo(con) -> dict:
    data = json.loads((ROOT / "data" / "demo_promos.json").read_text(encoding="utf-8"))
    return store.upsert_fuente(con, "demo", [Promo.model_validate(p) for p in data["promos"]])


def activas_por_fuente(con) -> dict[str, int]:
    return dict(con.execute("SELECT fuente, COUNT(*) FROM promos WHERE activa=1 GROUP BY fuente").fetchall())


def importar(con, path: Path) -> int:
    if not path.exists():
        return 0
    data = json.loads(path.read_text(encoding="utf-8"))
    por_fuente: dict[str, list[Promo]] = {}
    for raw in data["promos"]:
        p = Promo.model_validate(raw)
        por_fuente.setdefault(p.fuente, []).append(p)
    for fuente, ps in por_fuente.items():
        store.upsert_fuente(con, fuente, ps)
    return sum(len(v) for v in por_fuente.values())


def exportar(con, path: Path) -> int:
    ps = sorted(store.cargar(con, incluir_demo=False), key=lambda p: p.id)  # nunca publicar datos sintéticos
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "generado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "promos": [json.loads(p.model_dump_json(exclude_defaults=True)) for p in ps],
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(ps)


def correr(con, elegidas: list[dict], offline: bool = False) -> list[dict]:
    """Corre fuentes aplicando las guardas. Devuelve una fila de reporte por fuente."""
    filas, previas = [], activas_por_fuente(con)
    for f in elegidas:
        inicio = datetime.now(timezone.utc).isoformat()
        antes = previas.get(f["id"], 0)
        fila = {"fuente": f["id"], "antes": antes, "despues": antes, "estado": "", "detalle": ""}
        try:
            promos = correr_fuente(f, offline=offline)
            n = len(promos)
            if n == 0:
                raise RuntimeError("devolvió 0 promos")
            if antes and n < antes * (1 - CAIDA_MAXIMA):
                raise RuntimeError(f"cayó de {antes} a {n} promos (>{CAIDA_MAXIMA:.0%})")
            stats = store.upsert_fuente(con, f["id"], promos)
            store.registrar_corrida(con, f["id"], inicio, True, stats)
            fila.update(despues=n, estado="ok", detalle=f"+{stats['altas']} ~{stats['cambios']} -{stats['bajas']}")
        except Exception as e:
            store.registrar_corrida(con, f["id"], inicio, False, error=str(e)[:500])
            fila.update(estado="conservada" if antes else "error", detalle=str(e)[:160])
        print(f"{fila['fuente']:<14} {fila['estado']:<10} {fila['antes']:>4} -> {fila['despues']:<4} {fila['detalle']}")
        filas.append(fila)
    return filas


def reporte_md(filas: list[dict], total: int) -> str:
    ok = sum(f["estado"] == "ok" for f in filas)
    icon = {"ok": "✅", "conservada": "⚠️", "error": "❌"}
    lineas = [f"## Crawl Codito — {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC",
              f"{ok}/{len(filas)} fuentes OK · {total} promos activas en total", "",
              "| | Fuente | Antes | Después | Detalle |", "|---|---|---|---|---|"]
    for f in filas:
        lineas.append(f"| {icon[f['estado']]} | {f['fuente']} | {f['antes']} | {f['despues']} | {f['detalle']} |")
    return "\n".join(lineas) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--fuente")
    ap.add_argument("--prioridad")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--listar", action="store_true")
    ap.add_argument("--importar", type=Path, help="JSON de la corrida anterior (para detectar bajas y aplicar guardas)")
    ap.add_argument("--exportar", type=Path, help="Escribe todas las promos activas a este JSON")
    ap.add_argument("--reporte", type=Path, help="Escribe un resumen en markdown")
    ap.add_argument("--falla-si-todas-fallan", action="store_true")
    a = ap.parse_args(argv)
    con = store.connect()

    if a.importar:
        print(f"importadas {importar(con, a.importar)} promos de {a.importar}")
    if a.listar:
        conteo = activas_por_fuente(con)
        for f in fuentes():
            print(f"{f['prioridad']}  {f['id']:<14} {f['metodo']:<11} {'✔' if f.get('url_verificada') else '·'}  {conteo.get(f['id'], 0):>4} promos")
        return
    if a.demo:
        print("demo:", cargar_demo(con))
    elegidas = [f for f in fuentes() if (a.fuente and f["id"] == a.fuente) or (a.prioridad and f["prioridad"] == a.prioridad)]
    filas = correr(con, elegidas, offline=a.offline)
    total = len(store.cargar(con))
    if a.exportar:
        print(f"exportadas {exportar(con, a.exportar)} promos a {a.exportar}")
    if a.reporte:
        a.reporte.write_text(reporte_md(filas, total), encoding="utf-8")
    if a.falla_si_todas_fallan and filas and not any(f["estado"] == "ok" for f in filas):
        sys.exit(1)


if __name__ == "__main__":
    main()
