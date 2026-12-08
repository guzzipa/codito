"""Auditoría de calidad de data/promos.json.  python tools/auditoria.py"""
import collections
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from codito.engine import norm  # noqa: E402

d = json.loads((ROOT / "data" / "promos.json").read_text())["promos"]
hoy = date.today()
por = collections.defaultdict(list)
for p in d:
    por[p["fuente"]].append(p)

def pct(xs, f):
    return f"{100 * sum(1 for x in xs if f(x)) / len(xs):.0f}%" if xs else "-"

print(f"Total {len(d)} promos · generado {json.loads((ROOT/'data'/'promos.json').read_text())['generado']}\n")
print(f"{'fuente':<13}{'n':>4} {'beneficio':>9} {'días':>6} {'tope':>6} {'vence':>6} {'vencid':>7} {'otros':>6} {'reqs':>6} {'url≠home':>9}")
for f, xs in sorted(por.items(), key=lambda t: -len(t[1])):
    print(f"{f:<13}{len(xs):>4} "
          f"{pct(xs, lambda p: p.get('porcentaje') or p.get('cuotas_sin_interes') or p.get('tipo')=='2x1'):>9} "
          f"{pct(xs, lambda p: p.get('dias')):>6} {pct(xs, lambda p: p.get('tope_monto')):>6} "
          f"{pct(xs, lambda p: p.get('vigencia_hasta')):>6} "
          f"{pct(xs, lambda p: p.get('vigencia_hasta') and date.fromisoformat(p['vigencia_hasta']) < hoy):>7} "
          f"{pct(xs, lambda p: p.get('rubro', 'otros') == 'otros'):>6} "
          f"{pct(xs, lambda p: p.get('emisores') or p.get('billeteras') or p.get('membresias')):>6} "
          f"{pct(xs, lambda p: p.get('url') and p['url'].rstrip('/').count('/') > 2):>9}")

print("\nDuplicados (misma oferta exacta en una fuente: comercio, beneficio, días, tope, tarjetas, vigencia):")
from codito.ingest.normalize import clave_oferta
for f, xs in por.items():
    c = collections.Counter(clave_oferta(p) for p in xs)
    dups = [(k[1:4], v) for k, v in c.items() if v > 1]
    if dups:
        print(f"  {f}: {len(dups)} grupos, ej. {dups[:2]}")

print("\nPorcentajes raros (>60% o <5%):")
for p in d:
    if p.get("porcentaje") and (p["porcentaje"] > 60 or p["porcentaje"] < 5):
        print(f"  {p['fuente']}: {p['titulo'][:70]} -> {p['porcentaje']}")

print("\nComercios genéricos / sospechosos:")
for p in d:
    c = norm(p.get("comercio"))
    if c in {"comercios adheridos", "varios", "banco", "beneficio", ""} or len(c) < 3 or c.startswith(("hasta", "beneficio")):
        print(f"  {p['fuente']}: comercio='{p.get('comercio')}' | {p['titulo'][:60]}")

print("\nMembresías presentes:", sorted({m for p in d for m in p.get("membresias", [])}))
print("Emisores presentes:", sorted({m for p in d for m in p.get("emisores", [])}))
print("Billeteras presentes:", sorted({m for p in d for m in p.get("billeteras", [])}))
print("Segmentos presentes:", sorted({m for p in d for m in p.get("segmentos", [])}))
