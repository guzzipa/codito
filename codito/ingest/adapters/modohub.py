"""Bancos cuyo portal de beneficios es el "hub" web de MODO (Play Digital), p. ej. macro.com.ar/beneficios.
Uso conversado con MODO y con cada banco (dic-2026).

El portal consulta rewards-handler.playdigital.com.ar/slots/ filtrando por el id del banco. Cada tarjeta trae
comercio y beneficio ("25% de reintegro"), tope, días ("LMXJVSD"), vigencia, si es presencial u online y las
redes de crédito/débito. Sin LLM y sin detalle: un pedido por página de 100.
"""
from __future__ import annotations

import time
from datetime import date, datetime
from typing import Optional

from ...schema import Promo, TipoBeneficio
from ..normalize import inferir_rubro, parse_beneficio

API = "https://rewards-handler.playdigital.com.ar/slots/"
BANCOS = {  # id del banco en MODO -> (fuente/emisor, portal)
    "macro": ("6a089c91-a7d3-4199-a578-2132a3733f69", "https://www.macro.com.ar/beneficios"),
}
DIAS = {"L": 0, "M": 1, "X": 2, "J": 3, "V": 4, "S": 5, "D": 6}
REDES = {"visa": "visa", "master": "mastercard", "american_express": "amex", "cabal": "cabal", "maestro": "mastercard"}


def _fecha(s: Optional[str]) -> Optional[date]:
    try:  # vienen en UTC (03:00Z = 00:00 en Argentina)
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().date() if s else None
    except ValueError:
        return None


def desde_card(c: dict, banco: str, portal: str, hoy: Optional[date] = None) -> Optional[Promo]:
    hoy = hoy or date.today()
    row = [(r or {}).get("text") for r in (c.get("content") or {}).get("row") or []]
    comercio = (row[0] if row else "") or ""
    beneficio = (row[1] if len(row) > 1 else "") or c.get("title") or ""
    tipo, pct, cuotas = parse_beneficio(f"{beneficio} {c.get('title') or ''}")
    if not comercio.strip() or not (pct or cuotas):
        return None
    hasta = _fecha(c.get("stop_date"))
    if hasta and hasta < hoy:
        return None
    dias = sorted({DIAS[d] for d in (c.get("days_of_week") or "") if d in DIAS})
    credito = {REDES[x] for x in c.get("credit_list") or [] if x in REDES}
    debito = {REDES[x] for x in c.get("debit_list") or [] if x in REDES}
    datos = dict(id=f"{banco}:{c.get('slug') or c.get('promo_id') or c.get('id')}", fuente=banco,
                 titulo=f"{beneficio} en {comercio.strip()} con {banco.title()} y MODO", comercio=comercio.strip(),
                 rubro=inferir_rubro(c.get("short_description") or "", comercio, c.get("title") or ""),
                 tipo=TipoBeneficio.reintegro if "reintegro" in beneficio.lower() else tipo,
                 porcentaje=pct, cuotas_sin_interes=cuotas, dias=[] if len(dias) == 7 else dias,
                 vigencia_desde=_fecha(c.get("start_date")), vigencia_hasta=hasta,
                 emisores=[banco], billeteras=["modo"], url=portal, verificada=True)
    try:
        tope = float(row[4]) if len(row) > 4 and row[4] else 0
    except ValueError:
        tope = 0
    if tope > 0:
        datos["tope_monto"] = tope
    redes = sorted(credito | debito)
    if redes and len(redes) < 4:
        datos["redes"] = redes
    if credito and not debito:
        datos["tipos_tarjeta"] = ["credito"]
    elif debito and not credito:
        datos["tipos_tarjeta"] = ["debito"]
    flujo = c.get("payment_flow") or ""
    donde = c.get("where") or ""
    cond = []
    if flujo:
        cond.append("Online" if flujo == "online" else ("Presencial" if "online" not in flujo else "Presencial y online"))
    if donde:
        cond.append(donde)
    if cond:
        datos["condiciones"] = ". ".join(cond)[:400]
    return Promo(**datos)


def obtener_banco(banco: str, client=None, pausa: float = 0.5, max_paginas: int = 80) -> list[Promo]:
    import httpx
    client = client or httpx.Client(follow_redirects=True)
    uid, portal = BANCOS[banco]
    params = {"slots": "web-banco-hub-promos_corriendo", "source": "web_bank", "origin": "web_bank",
              "slot_info": "false", "fcalcstatus": "running", "limit": "100", "banks": uid}
    headers = {"Origin": portal.split("/beneficios")[0], "Referer": portal, "Accept": "application/json",
               "User-Agent": "Mozilla/5.0 (Codito; +https://codito.ar)"}
    promos, ids, total = [], set(), None
    for page in range(1, max_paginas + 1):
        r = client.get(API, params={**params, "page": str(page)}, headers=headers, timeout=30)
        r.raise_for_status()
        j = r.json()
        cards = (j.get("data") or {}).get("cards") or []
        total = ((j.get("metadata") or {}).get("pagination") or {}).get("total_pages", total)
        for c in cards:
            p = desde_card(c, banco, portal)
            if p and p.id not in ids:
                ids.add(p.id)
                promos.append(p)
        if not cards or (total and page >= total):
            break
        time.sleep(pausa)
    print(f"  {banco} (hub MODO): {len(promos)} promos")
    return promos
