"""Santander: el portal público santander.com.ar/personas/beneficios consume una API JSON (/bff-benefits).
Uso conversado con el banco (dic-2026).

- /bff-benefits/brands?limit=1000   -> las ~900 marcas con beneficio
- /bff-benefits/brands/<id>         -> sus publicaciones: % de ahorro, tope y período, días (monday..sunday),
  cuotas sin interés, medio de pago (MODO, QR, NFC), categorías (rubro, "Exclusiva Visa", "Sorpresa"), legales.
  Se pide solo para marcas nuevas o cuya descripción cambió (caché en data/cache/santander_detalle.json).

Sin LLM: todo viene estructurado. Pausa entre pedidos para no cargar el servicio.
"""
from __future__ import annotations

import html
import json
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional

from ...schema import PeriodoTope, Promo, TipoBeneficio
from ..normalize import inferir_rubro

API = "https://www.santander.com.ar/bff-benefits"
WEB = "https://www.santander.com.ar/personas/beneficios#/?brandId={id}"
CACHE = Path(__file__).resolve().parents[3] / "data" / "cache" / "santander_detalle.json"
HEADERS = {"Referer": "https://www.santander.com.ar/personas/beneficios", "Accept": "application/json",
           "User-Agent": "Mozilla/5.0 (Codito; +https://codito.ar)"}
DIAS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
PERIODO = {"mensual": PeriodoTope.mes, "semanal": PeriodoTope.semana, "diari": PeriodoTope.dia,
           "transacci": PeriodoTope.compra, "compra": PeriodoTope.compra}
# categorías que no son rubro sino condición
SEGMENTO = {"SOR": "sorpresa", "SEC": "select"}
CODIGO_RUBRO = {"GAS": "gastronomía", "IND": "indumentaria", "PER": "perfumería", "VIA": "viajes", "ESP": "espectáculos",
                "DIN": "gastronomía", "PET": "mascotas", "CON": "compra online", "HOG": "hogar", "SUP": "supermercado"}
NO_RUBRO = {"MOD", "SMI", "GET", "VAR"}  # Modo, Súper Miércoles, Getnet, Varios: no dicen el rubro
RED = {"EXV": "visa", "EXM": "mastercard", "EXA": "amex"}


def _texto(x) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(str(x or "")))).strip()


def _fecha(s) -> Optional[date]:
    try:
        return datetime.fromisoformat(s).date() if s else None
    except ValueError:
        return None


def desde_publicacion(marca: dict, pub: dict, hoy: Optional[date] = None) -> Optional[Promo]:
    hoy = hoy or date.today()
    comercio = (marca.get("name") or "").strip()
    pct = float(pub.get("customerDiscount") or 0) or None
    cuotas = int(pub.get("finalQuote") or 0) if pub.get("interestFreeFees") else None
    if not comercio or not (pct or cuotas):
        return None
    hasta = _fecha(pub.get("endDatePublication"))
    if hasta and hasta < hoy:
        return None
    cats = pub.get("categories") or []
    codigos = {c.get("code") for c in cats}
    rubro_txt = " ".join(c.get("description") or CODIGO_RUBRO.get(c.get("code"), "") for c in cats if c.get("code") not in SEGMENTO and c.get("code") not in RED
                         and c.get("code") not in NO_RUBRO)
    dias = [i for i, d in enumerate(DIAS) if pub.get(d)]
    pago = ((pub.get("paymentType") or {}).get("description") or "")
    legal = _texto(pub.get("legal"))
    extra = _texto(pub.get("additionalText"))
    titulo = ((pub.get("texts") or {}).get("title")) or (f"{pct:g}% de ahorro" if pct else f"{cuotas} cuotas sin interés")
    datos = dict(id=f"santander:{pub['id']}:{marca['id']}", fuente="santander", titulo=f"{titulo} en {comercio}", comercio=comercio,
                 rubro=inferir_rubro(rubro_txt, comercio), porcentaje=pct, cuotas_sin_interes=cuotas or None,
                 tipo=TipoBeneficio.reintegro if pct else TipoBeneficio.cuotas,
                 dias=[] if pub.get("fullWeek") or len(dias) == 7 else dias,
                 vigencia_desde=_fecha(pub.get("startDatePublication")), vigencia_hasta=hasta,
                 emisores=["santander"], url=WEB.format(id=marca["id"]), verificada=True)
    if pub.get("topAmount"):
        datos["tope_monto"] = float(pub["topAmount"])
        per = ((pub.get("frecuency") or {}).get("description") or "").lower()
        datos["tope_periodo"] = next((v for k, v in PERIODO.items() if k in per), None)
    segs = sorted({SEGMENTO[c] for c in codigos if c in SEGMENTO})
    if segs:
        datos["segmentos"] = segs
    redes = sorted({RED[c] for c in codigos if c in RED})
    if redes:
        datos["redes"] = redes
    p = pago.upper()
    if "MODO" in p and not re.search(r"NFC|F[IÍ]SICA|TARJETA", p):
        datos["billeteras"] = ["modo"]
    if pago.lower() in ("no aplica", ""):
        pago = ""
    cond = " ".join(x for x in (pago and f"Pagando con {pago}.", extra) if x)
    if cond:
        datos["condiciones"] = cond[:400]
    return Promo(**datos)


SEMILLA = Path(__file__).resolve().parents[3] / "data" / "semillas" / "santander.json"
SEMILLA_DIAS = 10
CAMPOS = ["marca", "nombre", "id", "customerDiscount", "topAmount", "frecuencia", "dias", "fullWeek", "cuotas",
          "desde", "hasta", "cats", "pago", "titulo", "extra"]


def _fecha_semilla(path: Path) -> float:
    """Cuándo se tomó el export. En GitHub el checkout pone la hora actual al archivo, así que se usa la fecha del
    último commit que lo tocó (y la del archivo solo si no hay git)."""
    import subprocess
    lado = path.with_suffix(".fecha")  # fecha del export escrita al lado (vale también en checkouts superficiales)
    if lado.exists():
        try:
            return datetime.fromisoformat(lado.read_text().strip()).timestamp()
        except ValueError:
            pass
    try:
        r = subprocess.run(["git", "log", "-1", "--format=%ct", "--", str(path)], capture_output=True, text=True,
                           cwd=path.parent, timeout=10)
        if r.stdout.strip():
            return float(r.stdout.strip())
    except Exception:
        pass
    return path.stat().st_mtime


def desde_semilla(path: Path = SEMILLA, hoy: Optional[date] = None) -> list[Promo]:
    """Respaldo: export tomado desde un navegador en el portal público (cuando el servidor del banco corta
    conexiones que no son de navegador). Filas compactas en el orden de CAMPOS."""
    hoy = hoy or date.today()
    if not path.exists() or (time.time() - _fecha_semilla(path)) > SEMILLA_DIAS * 86400:
        print(f"  ! santander: el export del portal no existe o tiene más de {SEMILLA_DIAS} días: hay que renovarlo")
        return []
    promos, ids = [], set()
    for fila in json.loads(path.read_text(encoding="utf-8")):
        r = dict(zip(CAMPOS, fila))
        pub = {"id": r["id"], "customerDiscount": r["customerDiscount"], "topAmount": r["topAmount"],
               "frecuency": {"description": r["frecuencia"]}, "fullWeek": bool(r["fullWeek"]),
               "interestFreeFees": bool(r["cuotas"]), "finalQuote": r["cuotas"],
               "startDatePublication": r["desde"] or None, "endDatePublication": r["hasta"] or None,
               "categories": [{"code": c.split(":", 1)[0], "description": c.split(":", 1)[1] if ":" in c else ""}
                              for c in (r["cats"] or "").split("|") if c],
               "paymentType": {"description": r["pago"]}, "texts": {"title": r["titulo"]}, "additionalText": r["extra"],
               **{d: r["dias"][i] == "1" for i, d in enumerate(DIAS)}}
        p = desde_publicacion({"id": r["marca"], "name": r["nombre"]}, pub, hoy)
        if p and p.id not in ids:
            ids.add(p.id)
            promos.append(p)
    return promos


def _get(url: str, client):
    r = client.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def obtener(client=None, detalle_max: int = 1000, pausa: float = 0.35,
            reloj: Callable[[], float] = time.time, presupuesto_seg: float = 1200) -> list[Promo]:
    import httpx
    client = client or httpx.Client(follow_redirects=True)
    try:
        marcas = [m for m in (_get(f"{API}/brands?limit=1000", client).get("items") or []) if m.get("active", True)]
    except Exception as e:  # el servidor corta conexiones que no son de navegador: usar el export reciente
        semilla = desde_semilla()
        if semilla:
            print(f"  santander api no disponible ({str(e)[:60]}); uso el export del portal: {len(semilla)} promos")
            return semilla
        raise
    try:
        cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    except ValueError:
        cache = {}
    inicio, nuevos, promos, ids = reloj(), 0, [], set()
    for m in marcas:
        clave, firma = str(m["id"]), f"{m.get('benefitDescription')}|{m.get('name')}"
        pubs = (cache.get(clave) or {}).get("d") if (cache.get(clave) or {}).get("f") == firma else None
        if pubs is None and nuevos < detalle_max and reloj() - inicio < presupuesto_seg:
            try:
                pubs = [{k: v for k, v in p.items() if "Image" not in k and k not in ("brands", "relatedPublications")}
                        for p in (_get(f"{API}/brands/{clave}", client).get("items") or [])]
                cache[clave] = {"f": firma, "d": pubs}
                nuevos += 1
                time.sleep(pausa)
            except Exception as e:
                print(f"  ! santander marca {clave}: {str(e)[:100]}")
        for pub in pubs or []:
            p = desde_publicacion(m, pub)
            if p and p.id not in ids:
                ids.add(p.id)
                promos.append(p)
    vivos = {str(m["id"]) for m in marcas}
    cache = {k: v for k, v in cache.items() if k in vivos}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, separators=(",", ":")))
    print(f"  santander api: {len(marcas)} marcas, {len(promos)} promos, {nuevos} marcas consultadas")
    return promos
