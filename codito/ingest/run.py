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
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from pathlib import Path

import yaml

from .. import store
from ..schema import Promo
from .adapters.modo import JSONLD_URL, parse_jsonld, parse_llms_txt

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOTS = ROOT / "data" / "snapshots"
CAIDA_MAXIMA = float(os.environ.get("CODITO_CAIDA_MAXIMA", "0.5"))


def toca_hoy(f: dict, hoy: Optional[date] = None) -> bool:
    hoy = hoy or (datetime.now(timezone.utc) - timedelta(hours=3)).date()  # hora argentina
    frec = f.get("frecuencia", "diaria")
    return frec == "diaria" or (frec == "semanal" and hoy.weekday() == 0) or (frec == "mensual" and hoy.day == 1)


def fuentes() -> list[dict]:
    return yaml.safe_load((ROOT / "sources.yaml").read_text(encoding="utf-8"))["fuentes"]


def correr_fuente(f: dict, offline: bool = False) -> list[Promo]:
    """Trae las promos de una fuente y une las ofertas idénticas que el banco publica más de una vez."""
    from .normalize import deduplicar
    return deduplicar(_correr_fuente_crudo(f, offline=offline))


def _correr_fuente_crudo(f: dict, offline: bool = False) -> list[Promo]:
    from .fetch import fetch_descubrir, fetch_render, fetch_simple
    if f["metodo"] == "llms_txt" and f["id"] == "modo":
        if offline:
            snap = sorted(SNAPSHOTS.glob("modo_llms_*.md"))[-1]
            return parse_llms_txt(snap.read_text(encoding="utf-8"))
        promos = []
        try:  # feed schema.org estructurado; si falla, el llms.txt
            promos = parse_jsonld(fetch_simple("modo", JSONLD_URL))
        except Exception as e:
            print(f"  ! modo jsonld: {e}", file=sys.stderr)
        if not promos:
            promos = parse_llms_txt(fetch_simple("modo", f["url"]))
        if f.get("detalle", True) and promos:
            promos = _modo_con_detalle(promos)
        return promos
    if f["metodo"] == "modo_hub":  # portal del banco = hub web de MODO (uso conversado con MODO y el banco)
        if offline:
            raise RuntimeError("no hay snapshot offline")
        from .adapters.modohub import obtener_banco
        return obtener_banco(f["id"])
    if f["metodo"].endswith("_api"):  # API del portal público del banco (uso conversado con cada banco)
        if offline:
            raise RuntimeError("no hay snapshot offline")
        import importlib
        mod = importlib.import_module(f".adapters.{f['metodo'][:-4]}", __package__)
        return mod.obtener(detalle_max=int(f.get("detalle_max", 400)))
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
    promos = asignar_urls(promos, texto, f["url"])
    for e in errores[:10]:
        print(f"  ! {e}", file=sys.stderr)
    if (patron := f.get("excluir_url")):  # p.ej. la tienda propia de una telco no es un beneficio del club
        import re
        antes = len(promos)
        promos = [p for p in promos if not re.search(patron, p.url or "", re.I)]
        if antes != len(promos):
            print(f"  {f['id']}: {antes - len(promos)} descartadas por excluir_url")
    if not promos and errores:
        raise RuntimeError(f"extractor: {errores[0][:140]}")
    if f.get("detalle", True) and promos:  # por defecto todas: solo abre promos con URL propia
        promos = _detalle_generico(f, promos)
    return promos


def asignar_urls(promos: list[Promo], texto: str, listado: str) -> list[Promo]:
    """Si el extractor dejó la URL del listado, busca en el bloque LINKS (texto | url) el link de esa promo:
    el que comparte el beneficio ("10% de reintegro en combustible") o el nombre del comercio."""
    import re
    from .normalize import norm
    if "\nLINKS:\n" not in texto:
        return promos
    links = []
    for fila in texto.split("\nLINKS:\n", 1)[1].splitlines():
        if " | " in fila:
            t, u = fila.rsplit(" | ", 1)
            if u.rstrip("/") != listado.rstrip("/"):
                links.append((norm(t), u.strip()))
    usados, out = set(), []
    for p in promos:
        if p.url and p.url.rstrip("/") != listado.rstrip("/"):
            out.append(p)
            continue
        tit, com = norm(p.titulo), norm(p.comercio)
        cand = [u for t, u in links if u not in usados and ((len(tit) > 12 and tit in t)
                or (com and com != "comercios adheridos" and (com in t or re.sub(r"\W", "", com) in u.lower())))]
        if len(cand) == 1 or (cand and len(set(cand)) == 1):
            usados.add(cand[0])
            p = p.model_copy(update={"url": cand[0]})
        out.append(p)
    return out


def _detalle_generico(f: dict, promos: list[Promo]) -> list[Promo]:
    """Abre el detalle de las promos que tienen URL propia (no la del listado) y completa días/tope."""
    from collections import Counter
    from .detalle import enriquecer, podar_cache
    usos = Counter(p.url for p in promos)
    propias = [p for p in promos if p.url and usos[p.url] == 1 and p.url.rstrip("/") != f["url"].rstrip("/")]
    resto = [p for p in promos if p not in propias]
    try:
        llenas, st = enriquecer(propias, f["id"], limite_nuevas=f.get("detalle_max", 60))
        print(f"  {f['id']} detalle: {st}")
        podar_cache(f["id"], {p.id for p in promos})
        return llenas + resto
    except Exception as e:
        print(f"  ! {f['id']} detalle: {e}", file=sys.stderr)
        return promos


def _modo_con_detalle(destacadas: list[Promo]) -> list[Promo]:
    """Las 50 destacadas + las promos recientes del sitemap (BBVA, Santander, Galicia... vía MODO),
    completadas con el detalle de cada una. Lo que todavía no tiene detalle no se publica."""
    from .adapters.modo import PLACEHOLDER, SITEMAP_URL, candidatos_sitemap
    from .detalle import NUEVAS_POR_CORRIDA, enriquecer, podar_cache
    from .fetch import fetch_simple
    try:
        destacadas, st = enriquecer(destacadas, "modo", limite_nuevas=NUEVAS_POR_CORRIDA // 2)
        print(f"  modo detalle destacadas: {st}")
    except Exception as e:  # el detalle es un plus: si falla, seguimos con el listado
        print(f"  ! modo detalle: {e}", file=sys.stderr)
    extra: list[Promo] = []
    try:
        xml = fetch_simple("modo", SITEMAP_URL)
        esqueletos = candidatos_sitemap(xml, excluir={p.id for p in destacadas})
        print(f"  modo sitemap: {len(esqueletos)} promos recientes")
        llenas, st = enriquecer(esqueletos, "modo", completar_base=True,
                                limite_nuevas=int(os.environ.get("CODITO_MODO_SITEMAP_MAX", "300")))
        print(f"  modo detalle sitemap: {st}")
        hoy = date.today()
        extra = [p for p in llenas if p.comercio != PLACEHOLDER
                 and (p.porcentaje or p.cuotas_sin_interes or p.tipo.value == "2x1")
                 and not (p.vigencia_hasta and p.vigencia_hasta < hoy)]
        podar_cache("modo", {p.id for p in destacadas} | {p.id for p in esqueletos})
    except Exception as e:
        print(f"  ! modo sitemap: {e}", file=sys.stderr)
    return destacadas + extra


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
    faltas = {}
    for raw in data["promos"]:
        if raw.get("_faltas"):
            faltas[raw["id"]] = raw["_faltas"]
        p = Promo.model_validate({k: v for k, v in raw.items() if not k.startswith("_")})
        por_fuente.setdefault(p.fuente, []).append(p)
    for fuente, ps in por_fuente.items():
        store.upsert_fuente(con, fuente, ps, faltas_previas=faltas, gracia=1)
    return sum(len(v) for v in por_fuente.values())


def exportar(con, path: Path) -> int:
    hoy = date.today()
    ps = sorted((p for p in store.cargar(con, incluir_demo=False)  # nunca publicar datos sintéticos
                 if not (p.vigencia_hasta and p.vigencia_hasta < hoy)), key=lambda p: p.id)
    fal = store.faltas(con)
    filas = []
    for p in ps:
        d = json.loads(p.model_dump_json(exclude_defaults=True))
        if fal.get(p.id):
            d["_faltas"] = fal[p.id]
        filas.append(d)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "generado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "promos": filas,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(ps)


HISTORIAL = Path(__file__).resolve().parents[2] / "data" / "historial_crawl.json"
CAIDAS_PARA_ACEPTAR = int(os.environ.get("CODITO_CAIDAS_PARA_ACEPTAR", "3"))
CONSERVAR_MAX = int(os.environ.get("CODITO_CONSERVAR_MAX", "7"))  # corridas seguidas conservando datos viejos


def caida_sostenida(fid: str, n: int, path: Path = HISTORIAL) -> bool:
    """La fuente viene trayendo ~n promos (±30%) en las últimas corridas: no es una falla, la página cambió
    (p. ej. terminó una campaña). Después de CAIDAS_PARA_ACEPTAR corridas así, se acepta el número nuevo."""
    try:
        hist = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    todas = [h["fuentes"][fid] for h in hist if fid in h.get("fuentes", {})]
    # tope de antigüedad: después de una semana conservando datos viejos, si la página trae algo (>0), vale lo nuevo
    ult = todas[-CONSERVAR_MAX:]
    if n > 0 and len(ult) >= CONSERVAR_MAX and all(c.get("estado") == "conservada" for c in ult):
        return True
    previas = todas[-CAIDAS_PARA_ACEPTAR:]
    if len(previas) < CAIDAS_PARA_ACEPTAR:
        return False
    return all(c.get("estado") == "conservada" and (c.get("encontradas") or 0) > 0
               and abs((c.get("encontradas") or 0) - n) <= max(2, 0.3 * n) for c in previas)


def correr(con, elegidas: list[dict], offline: bool = False, obtener=None) -> list[dict]:
    """Corre fuentes aplicando las guardas. Devuelve una fila de reporte por fuente.
    `obtener(f)` permite inyectar el resultado (p.ej. las partes del crawl en paralelo)."""
    obtener = obtener or (lambda f: correr_fuente(f, offline=offline))
    filas, previas = [], activas_por_fuente(con)
    for f in elegidas:
        inicio = datetime.now(timezone.utc).isoformat()
        antes = previas.get(f["id"], 0)
        fila = {"fuente": f["id"], "antes": antes, "despues": antes, "estado": "", "detalle": ""}
        try:
            promos = obtener(f)
            n = len(promos)
            fila["encontradas"] = n
            if n == 0:
                raise RuntimeError("devolvió 0 promos")
            if antes and n < antes * (1 - CAIDA_MAXIMA):
                if not caida_sostenida(f["id"], n):
                    raise RuntimeError(f"cayó de {antes} a {n} promos (>{CAIDA_MAXIMA:.0%})")
                fila["detalle"] = f"acepto la baja de {antes} a {n}: se repite hace {CAIDAS_PARA_ACEPTAR} corridas"
            hoy_ar = (datetime.now(timezone.utc) - timedelta(hours=3)).date()
            promos = [p.model_copy(update={"visto": hoy_ar}) for p in promos]  # confirmada hoy en la fuente
            stats = store.upsert_fuente(con, f["id"], promos)
            store.registrar_corrida(con, f["id"], inicio, True, stats)
            fila.update(despues=len(store.cargar_fuente(con, f["id"])), estado="ok",
                        detalle=(fila["detalle"] + " · " if fila["detalle"] else "") + f"+{stats['altas']} ~{stats['cambios']} -{stats['bajas']}"
                                + (f" ({stats['en_gracia']} en gracia)" if stats.get("en_gracia") else ""))
        except Exception as e:
            store.registrar_corrida(con, f["id"], inicio, False, error=str(e)[:500])
            fila.update(estado="conservada" if antes else "error", detalle=str(e)[:160])
        print(f"{fila['fuente']:<14} {fila['estado']:<10} {fila['antes']:>4} -> {fila['despues']:<4} {fila['detalle']}")
        filas.append(fila)
    return filas


def guardar_parte(path: Path, f: dict, offline: bool = False) -> None:
    """Corre UNA fuente y guarda el resultado crudo (sin guardas): lo usa cada job del crawl paralelo."""
    parte = {"fuente": f["id"], "ok": True, "error": None, "promos": []}
    try:
        parte["promos"] = [json.loads(p.model_dump_json(exclude_defaults=True)) for p in correr_fuente(f, offline)]
    except Exception as e:
        parte.update(ok=False, error=str(e)[:500])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(parte, ensure_ascii=False), encoding="utf-8")
    print(f"{f['id']}: {'ok' if parte['ok'] else 'ERROR'} {len(parte['promos'])} promos {parte['error'] or ''}")


def combinar(con, carpeta: Path) -> list[dict]:
    """Junta las partes del crawl paralelo aplicando las mismas guardas que la corrida secuencial."""
    partes = {}
    for archivo in sorted(carpeta.rglob("*.json")):
        d = json.loads(archivo.read_text(encoding="utf-8"))
        partes[d["fuente"]] = d
    def obtener(f):
        d = partes[f["id"]]
        if not d["ok"]:
            raise RuntimeError(d["error"])
        return [Promo.model_validate(x) for x in d["promos"]]
    elegidas = [f for f in fuentes() if f["id"] in partes]
    return correr(con, elegidas, obtener=obtener)


HISTORIAL_MAX = 400


def guardar_historial(path: Path, filas: list[dict], total: int, por_fuente: dict[str, int]) -> None:
    """Suma esta corrida al historial que lee el tablero /estado (lo commitea el workflow o el crawl local)."""
    import os
    hist = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    origen = os.environ.get("CODITO_ORIGEN") or ("github" if os.environ.get("GITHUB_ACTIONS") else "local")
    hist.append({"fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"), "origen": origen, "total": total,
                 "publicadas": por_fuente,
                 "fuentes": {f["fuente"]: {k: f.get(k) for k in ("estado", "antes", "despues", "encontradas", "detalle")}
                             for f in filas}})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(hist[-HISTORIAL_MAX:], ensure_ascii=False, indent=0), encoding="utf-8")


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
    ap.add_argument("--historial", type=Path, help="Suma la corrida a este JSON (tablero /estado)")
    ap.add_argument("--falla-si-todas-fallan", action="store_true")
    ap.add_argument("--parte", type=Path, help="Con --fuente: guarda el resultado crudo en este JSON (crawl paralelo)")
    ap.add_argument("--combinar", type=Path, help="Carpeta con partes del crawl paralelo a combinar")
    ap.add_argument("--listar-ids", action="store_true", help="Imprime los ids de --prioridad como JSON (para la matrix)")
    ap.add_argument("--segun-frecuencia", action="store_true",
                    help="Con --listar-ids: diarias siempre, semanales los lunes, mensuales el día 1 (ahorra minutos de CI)")
    a = ap.parse_args(argv)
    con = store.connect()

    if a.importar:
        print(f"importadas {importar(con, a.importar)} promos de {a.importar}")
    if a.listar_ids:
        print(json.dumps([f["id"] for f in fuentes() if (not a.prioridad or f["prioridad"] == a.prioridad)
                          and (not a.segun_frecuencia or toca_hoy(f))]))
        return
    if a.parte and a.fuente:
        f = next(f for f in fuentes() if f["id"] == a.fuente)
        guardar_parte(a.parte, f, offline=a.offline)
        return
    if a.listar:
        conteo = activas_por_fuente(con)
        for f in fuentes():
            print(f"{f['prioridad']}  {f['id']:<14} {f['metodo']:<11} {'✔' if f.get('url_verificada') else '·'}  {conteo.get(f['id'], 0):>4} promos")
        return
    if a.demo:
        print("demo:", cargar_demo(con))
    if a.combinar:
        filas = combinar(con, a.combinar)
    else:
        elegidas = [f for f in fuentes() if (a.fuente and f["id"] == a.fuente) or (a.prioridad and f["prioridad"] == a.prioridad)]
        filas = correr(con, elegidas, offline=a.offline)
    total = len(store.cargar(con))
    if a.exportar:
        print(f"exportadas {exportar(con, a.exportar)} promos a {a.exportar}")
    if a.reporte:
        a.reporte.write_text(reporte_md(filas, total), encoding="utf-8")
    if a.historial and filas:
        guardar_historial(a.historial, filas, total, activas_por_fuente(con))
    if a.falla_si_todas_fallan and filas and not any(f["estado"] == "ok" for f in filas):
        sys.exit(1)


if __name__ == "__main__":
    main()
