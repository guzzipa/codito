"""BBVA: el portal público bbva.com.ar/beneficios consume una API JSON (go.bbva.com.ar/willgo/fgo/API/v3).
Uso conversado con el banco (dic-2026).

- /communications?pager=N        -> listado (~1.350 promos, 20 por página): título ("Ypf 10%", "Zara 3 cuotas"),
  vigencia, días como 7 banderas Lu..Do, tope y grupo de tarjetas.
- /communication/<id>            -> detalle: tope y su período, requisitos (MODO, NFC, Visa/Master…) y legales.
  Se pide solo para lo nuevo o lo que cambió (caché en data/cache/bbva_detalle.json).

Sin LLM: todo viene estructurado. Pausa entre pedidos para no cargar el servicio.
"""
from __future__ import annotations

import html
import json
import re
import time
from datetime import date
from pathlib import Path
from typing import Callable, Optional

from ...schema import PeriodoTope, Promo, TipoBeneficio
from ..normalize import inferir_rubro, parse_beneficio
from .galicia import dias_de_leyenda

API = "https://go.bbva.com.ar/willgo/fgo/API/v3"
WEB = "https://www.bbva.com.ar/beneficios/"
CACHE = Path(__file__).resolve().parents[3] / "data" / "cache" / "bbva_detalle.json"
HEADERS = {"Origin": "https://www.bbva.com.ar", "Referer": "https://www.bbva.com.ar/beneficios/",
           "Accept": "application/json", "User-Agent": "Mozilla/5.0 (Codito; +https://codito.ar)"}
PERIODO = {"mes": PeriodoTope.mes, "mensual": PeriodoTope.mes, "semana": PeriodoTope.semana, "semanal": PeriodoTope.semana,
           "dia": PeriodoTope.dia, "día": PeriodoTope.dia, "diario": PeriodoTope.dia,
           "transacci": PeriodoTope.compra, "compra": PeriodoTope.compra}
# donde termina el nombre del comercio en el título: "Somos Los Juguetes 20% y 3 cuotas" -> "Somos Los Juguetes"
_CORTE = re.compile(r"\s+(?:hasta\s+)?(?:\d{1,3}\s?%|\d{1,2}\s+cuotas|2x1|todos los d|lo mejor|los mejores)", re.I)


def comercio_de(cabecera: str) -> str:
    c = html.unescape(cabecera or "").strip()
    m = _CORTE.search(c)
    return (c[:m.start()] if m else c).strip(" -·|")


def _dias(flags: Optional[str], textos: str) -> list[int]:
    if flags and re.fullmatch(r"[01](,[01]){6}", flags):
        d = [i for i, f in enumerate(flags.split(",")) if f == "1"]
        return [] if len(d) == 7 else d
    return dias_de_leyenda(textos)


def _periodo(txt: str) -> Optional[PeriodoTope]:
    t = (txt or "").lower()
    return next((v for k, v in PERIODO.items() if k in t), None)


def desde_item(item: dict, detalle: Optional[dict] = None) -> Optional[Promo]:
    cab = html.unescape(item.get("cabecera") or "").strip()
    tipo, pct, cuotas = parse_beneficio(cab)
    comercio = comercio_de(cab)
    if not comercio or not (pct or cuotas):
        return None
    reqs = " ".join(r for b in (detalle or {}).get("beneficios") or [] for r in (b.get("requisitos") or []))
    reqs = html.unescape(reqs)
    bases = html.unescape(str((detalle or {}).get("basesCondiciones") or ""))
    texto = f"{reqs} {bases}"
    hoy = date.today()

    def fecha(s):
        try:
            return date.fromisoformat(s) if s else None
        except ValueError:
            return None
    datos = dict(id=f"bbva:{item['id']}", fuente="bbva", titulo=f"{cab} con BBVA", comercio=comercio,
                 rubro=inferir_rubro(cab, comercio), tipo=tipo, porcentaje=pct, cuotas_sin_interes=cuotas,
                 dias=_dias(item.get("diasPromo") or (detalle or {}).get("diasPromo"), texto),
                 vigencia_desde=fecha(item.get("fechaDesde")), vigencia_hasta=fecha(item.get("fechaHasta")),
                 emisores=["bbva"], url=WEB)
    grupo = (item.get("grupoTarjeta") or "").lower()
    if "débito" not in grupo and "debito" not in grupo and "crédito" in grupo:
        datos["tipos_tarjeta"] = ["credito"]
    t = texto.upper()
    redes = [r for r, k in (("visa", "VISA"), ("mastercard", "MASTERCARD"), ("amex", "AMERICAN EXPRESS")) if k in t]
    if redes and len(redes) < 3:
        datos["redes"] = redes
    if re.search(r"QR\s+MODO|CON MODO|APP MODO", t) and not re.search(r"F[IÍ]SICAS|NFC|PLASTICO|PLÁSTICO", t):
        datos["billeteras"] = ["modo"]
    tope = item.get("montoTope")
    det_b = ((detalle or {}).get("beneficios") or [{}])[0]
    tope = det_b.get("tope") or tope
    try:
        if tope and float(tope) > 0:
            datos["tope_monto"] = float(tope)
            datos["tope_periodo"] = _periodo(det_b.get("frecuenciaTope") or "") or _periodo(
                (re.search(r"TOPE.{0,80}", t) or [""])[0])
    except ValueError:
        pass
    if "REINTEGRO" in t:
        datos["tipo"] = TipoBeneficio.reintegro
    if (m := re.search(r"(?:SUPERIORES|MAYORES) A \$\s?([\d.]+)", t)):
        datos["compra_minima"] = float(m.group(1).replace(".", ""))
    if reqs:
        datos["condiciones"] = re.sub(r"\s+", " ", reqs)[:400]
    if detalle:
        datos["verificada"] = True
    if datos.get("vigencia_hasta") and datos["vigencia_hasta"] < hoy:
        return None
    return Promo(**datos)


def _get(url: str, client) -> dict | list:
    r = client.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json().get("data") or []


def listar(client, pausa: float = 0.4, max_paginas: int = 120) -> list[dict]:
    items, vistos = [], set()
    for p in range(max_paginas):
        lote = _get(f"{API}/communications?pager={p}", client)
        nuevos = [x for x in lote if x.get("id") not in vistos]
        if not nuevos:
            break
        vistos |= {x["id"] for x in nuevos}
        items += nuevos
        time.sleep(pausa)
    return items


def obtener(client=None, detalle_max: int = 600, pausa: float = 0.4,
            reloj: Callable[[], float] = time.time, presupuesto_seg: float = 900) -> list[Promo]:
    import httpx
    client = client or httpx.Client(follow_redirects=True)
    items = listar(client, pausa)
    try:
        cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    except ValueError:
        cache = {}
    inicio, nuevos, promos, ids = reloj(), 0, [], set()
    for it in items:
        clave = str(it.get("id"))
        firma = f"{it.get('cabecera')}|{it.get('fechaHasta')}|{it.get('diasPromo')}|{it.get('montoTope')}"
        det = (cache.get(clave) or {}).get("d") if (cache.get(clave) or {}).get("f") == firma else None
        if det is None and nuevos < detalle_max and reloj() - inicio < presupuesto_seg:
            try:
                det = _get(f"{API}/communication/{clave}", client)
                det = {k: det.get(k) for k in ("beneficios", "basesCondiciones", "diasPromo")} if isinstance(det, dict) else None
                cache[clave] = {"f": firma, "d": det}
                nuevos += 1
                time.sleep(pausa)
            except Exception as e:  # el detalle es un plus: la promo sale igual con el dato del listado
                print(f"  ! bbva detalle {clave}: {str(e)[:100]}")
        p = desde_item(it, det)
        if p and p.id not in ids:
            ids.add(p.id)
            promos.append(p)
    vivos = {str(it.get("id")) for it in items}
    cache = {k: v for k, v in cache.items() if k in vivos}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, separators=(",", ":")))
    print(f"  bbva api: {len(items)} en listado, {len(promos)} promos, {nuevos} detalles nuevos")
    return promos
