"""Galicia: el portal público beneficios.galicia.ar consume una API JSON (loyalty.bff.bancogalicia.com.ar).

- /promociones/catalogo?page=N&pageSize=100  -> listado completo (~3.000 promos): comercio, "25% de ahorro y
  hasta 9 cuotas", días, tarjetas (Visa/Master/Amex), segmento (Cross = cualquier cliente, Éminent…), vencimiento.
- /promociones/idPromocion/<id>               -> detalle estructurado: % exacto, tope y su período, crédito/débito,
  días como códigos. Se pide solo para lo nuevo o lo que cambió (caché en data/cache/galicia_detalle.json).

Sin LLM: todo viene estructurado. Pausa entre pedidos para no cargar el servicio.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional

from ...schema import PeriodoTope, Promo, TipoBeneficio
from ..normalize import inferir_rubro, parse_beneficio

API = "https://loyalty.bff.bancogalicia.com.ar/api/portal/personalizacion/v1/promociones"
WEB = "https://beneficios.galicia.ar/promocion/{id}"
CACHE = Path(__file__).resolve().parents[3] / "data" / "cache" / "galicia_detalle.json"  # mismo patrón que el resto: lo sube el workflow
HEADERS = {"Origin": "https://beneficios.galicia.ar", "Referer": "https://beneficios.galicia.ar/",
           "Accept": "application/json", "User-Agent": "Mozilla/5.0 (Codito; +https://codito.ar)"}
DIAS_COD = {"Lu": 0, "Ma": 1, "Mi": 2, "Ju": 3, "Vi": 4, "Sa": 5, "Do": 6}
DIAS_TXT = {"lunes": 0, "martes": 1, "miercoles": 2, "miércoles": 2, "jueves": 3, "viernes": 4, "sabado": 5,
            "sábado": 5, "domingo": 6}
PERIODO = {"mensual": PeriodoTope.mes, "semanal": PeriodoTope.semana, "diario": PeriodoTope.dia,
           "por transaccion": PeriodoTope.compra, "por transacción": PeriodoTope.compra, "por compra": PeriodoTope.compra}


def _redes(imagenes: list[str]) -> list[str]:
    out = []
    for im in imagenes or []:
        t = im.lower()
        red = "mastercard" if "master" in t else "amex" if ("american" in t or "amex" in t) else "visa" if "visa" in t else None
        if red and red not in out:
            out.append(red)
    return out


def dias_de_leyenda(txt: str) -> list[int]:
    t = (txt or "").lower()
    if not t or "todos los d" in t:
        return []
    m = re.search(r"(lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)\s+a\s+(lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)", t)
    if m:
        a, b = DIAS_TXT[m.group(1)], DIAS_TXT[m.group(2)]
        return list(range(a, b + 1)) if a <= b else []
    return sorted({v for k, v in DIAS_TXT.items() if k in t})


def _segmentos(item: dict) -> list[str]:
    nombre = ((item.get("modeloAtencion") or {}).get("nombre") or "").lower()
    if not nombre or nombre == "cross":
        return []
    return ["eminent"] if "eminent" in nombre else [re.sub(r"\s+", "_", nombre)]


def desde_item(item: dict, detalle: Optional[dict] = None) -> Optional[Promo]:
    if item.get("proximamente"):
        return None
    texto = item.get("promocion") or ""
    tipo, pct, cuotas = parse_beneficio(texto)
    comercio = (item.get("titulo") or "").strip()
    if not comercio or not (pct or cuotas):
        return None
    vence = None
    if item.get("fechaHasta"):
        try:
            vence = datetime.fromisoformat(item["fechaHasta"]).date()
        except ValueError:
            pass
    datos = dict(id=f"galicia:{item['id']}", fuente="galicia", titulo=f"{texto} en {comercio}", comercio=comercio,
                 rubro=inferir_rubro(item.get("subtitulo") or "", comercio), tipo=tipo, porcentaje=pct,
                 cuotas_sin_interes=cuotas, dias=dias_de_leyenda(item.get("leyendaDiasAplicacion")),
                 vigencia_hasta=vence, emisores=["galicia"], redes=_redes(item.get("mediosDePago")),
                 segmentos=_segmentos(item), url=WEB.format(id=item["id"]))
    if detalle:
        fin = detalle.get("financiero") or {}
        if fin.get("porcentajeAhorro"):
            datos["porcentaje"] = float(fin["porcentajeAhorro"])
        hasta = ((fin.get("cuotasSinInteres") or {}).get("hasta"))
        if hasta:
            datos["cuotas_sin_interes"] = int(hasta)
        if fin.get("topeReintegro"):
            datos["tope_monto"] = float(fin["topeReintegro"])
            datos["tipo"] = TipoBeneficio.reintegro
            per = (fin.get("tipoTope") or "").lower()
            datos["tope_periodo"] = next((v for k, v in PERIODO.items() if k in per), None)
        if (fin.get("compra") or {}).get("minimo"):
            datos["compra_minima"] = float(fin["compra"]["minimo"])
        vig = detalle.get("vigencia") or {}
        cods = [DIAS_COD[c] for c in vig.get("diasAplicacion") or [] if c in DIAS_COD]
        if cods:
            datos["dias"] = [] if len(cods) == 7 else sorted(cods)
        try:
            if vig.get("fechaDesde"):
                datos["vigencia_desde"] = datetime.strptime(vig["fechaDesde"], "%d/%m/%Y").date()
            if vig.get("fechaHasta"):
                datos["vigencia_hasta"] = datetime.strptime(vig["fechaHasta"], "%d/%m/%Y").date()
        except ValueError:
            pass
        tj = detalle.get("tarjetas") or {}
        cred, deb = bool(tj.get("credito")), bool(tj.get("debito"))
        if cred != deb:
            datos["tipos_tarjeta"] = ["credito"] if cred else ["debito"]
        redes = _redes((tj.get("credito") or []) + (tj.get("debito") or []))
        if redes:
            datos["redes"] = redes
        if (leg := detalle.get("leyendas") or {}):
            datos["condiciones"] = re.sub(r"<[^>]+>", "", " ".join(str(v) for v in leg.values() if v))[:400]
        datos["verificada"] = True
    datos["rubro"] = datos["rubro"]
    return Promo(**datos)


def _get(url: str, client) -> dict:
    r = client.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json().get("data") or {}


def listar(client, pausa: float = 0.5, max_paginas: int = 60) -> list[dict]:
    items = []
    for page in range(1, max_paginas + 1):
        data = _get(f"{API}/catalogo?criterioDeOrden=buscador&page={page}&pageSize=100", client)
        lote = data.get("list") or []
        items += lote
        if len(lote) < 100:
            break
        time.sleep(pausa)
    return items


def obtener(client=None, detalle_max: int = 400, pausa: float = 0.5,
            reloj: Callable[[], float] = time.time, presupuesto_seg: float = 900) -> list[Promo]:
    import httpx
    client = client or httpx.Client(follow_redirects=True)
    items = listar(client, pausa)
    try:
        cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    except ValueError:
        cache = {}
    inicio, nuevos = reloj(), 0
    promos, ids = [], set()
    for it in items:
        clave = str(it.get("id"))
        firma = f"{it.get('promocion')}|{it.get('fechaHasta')}|{it.get('leyendaDiasAplicacion')}"
        det = (cache.get(clave) or {}).get("d") if (cache.get(clave) or {}).get("f") == firma else None
        if det is None and not it.get("proximamente") and nuevos < detalle_max and reloj() - inicio < presupuesto_seg:
            try:
                det = _get(f"{API}/idPromocion/{clave}", client)
                cache[clave] = {"f": firma, "d": det}
                nuevos += 1
                time.sleep(pausa)
            except Exception as e:  # el detalle es un plus: la promo sale igual con el dato del listado
                print(f"  ! galicia detalle {clave}: {str(e)[:100]}")
        p = desde_item(it, det)
        if p and p.id not in ids:
            ids.add(p.id)
            promos.append(p)
    vivos = {str(it.get("id")) for it in items}
    cache = {k: v for k, v in cache.items() if k in vivos}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, separators=(",", ":")))
    print(f"  galicia api: {len(items)} en catálogo, {len(promos)} promos, {nuevos} detalles nuevos")
    return promos
