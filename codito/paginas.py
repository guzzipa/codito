"""Páginas públicas por comercio (/c/<slug>) para que Google las indexe y para compartir por WhatsApp.

HTML server-side, liviano, sin JS: título "Descuentos en Coto hoy", lista de promos vigentes con quién la da,
días, tope y link a la promo oficial; botón para abrir Codito con la pregunta ya hecha.
"""
from __future__ import annotations

import html
from datetime import date, timedelta
from typing import Optional
from urllib.parse import quote

from . import engine
from .ingest.normalize import slugify
from .schema import Promo

def base() -> str:
    """URL pública canónica: CODITO_DOMINIO (ej. codito.ar) cuando está configurado; si no, la de Render."""
    import os
    d = os.environ.get("CODITO_DOMINIO", "").strip().rstrip("/")
    return f"https://{d}" if d else "https://codito.onrender.com"
NOMBRE_FUENTE = {**engine.NOMBRES}


def _nombre(fid: str) -> str:
    return NOMBRE_FUENTE.get(fid) or engine.BILLETERA_NOMBRE.get(fid) or fid.replace("_", " ").title()


def vigentes(promos: list[Promo], hoy: Optional[date] = None) -> list[Promo]:
    hoy = hoy or date.today()
    return [p for p in promos if not p.demo and (not p.vigencia_hasta or p.vigencia_hasta >= hoy)
            and (not p.vigencia_desde or p.vigencia_desde <= hoy + timedelta(days=7))]


def comercios(promos: list[Promo], hoy: Optional[date] = None) -> dict[str, dict]:
    """slug -> {"nombre", "promos"}; sin genéricos ("comercios adheridos") ni nombres raros."""
    out: dict[str, dict] = {}
    for p in vigentes(promos, hoy):
        n = engine.norm(p.comercio or "")
        if len(n) < 3 or n in engine.GENERICOS or "adherid" in n or len(n) > 40:
            continue
        s = slugify(p.comercio)
        if not s:
            continue
        d = out.setdefault(s, {"nombre": p.comercio.strip(), "promos": []})
        d["promos"].append(p)
    for d in out.values():
        d["promos"] = [p for _, p in engine.deduplicar([(0.0, p) for p in d["promos"]])]
        d["promos"].sort(key=lambda p: (-(p.porcentaje or 0), -(p.cuotas_sin_interes or 0)))
    return out


def _quien(p: Promo) -> str:
    partes = [_nombre(x) for x in (p.emisores + p.billeteras + p.membresias)]
    if p.redes:
        partes.append(" / ".join(r.title() for r in p.redes))
    if p.tipos_tarjeta:
        partes.append(" / ".join({"credito": "crédito", "debito": "débito"}.get(t, t) for t in p.tipos_tarjeta))
    return " · ".join(dict.fromkeys(partes)) or _nombre(p.fuente)


def _beneficio(p: Promo) -> str:
    if p.porcentaje:
        tipo = {"reintegro": "de reintegro", "descuento": "de descuento"}.get(p.tipo.value, "off")
        txt = f"{p.porcentaje:g}% {tipo}"
        if p.cuotas_sin_interes:
            txt += f" + {p.cuotas_sin_interes} cuotas sin interés"
        return txt
    if p.cuotas_sin_interes:
        return f"{p.cuotas_sin_interes} cuotas sin interés"
    return "2x1" if p.tipo.value == "2x1" else (p.titulo or "Beneficio")


def _pesos(x: float) -> str:
    return "$" + f"{x:,.0f}".replace(",", ".")


def _fila(p: Promo) -> str:
    e = html.escape
    det = []
    dias = p.dias_texto()
    if dias != "días a confirmar":
        det.append(dias)
    if p.tope_monto:
        det.append(f"tope {_pesos(p.tope_monto)}" + (f" por {p.tope_periodo.value}" if p.tope_periodo else ""))
    elif p.verificada:
        det.append("sin tope")
    if p.vigencia_hasta:
        det.append(f"hasta el {p.vigencia_hasta.strftime('%d/%m')}")
    if p.visto:
        dias_v = (date.today() - p.visto).days
        det.append("✓ confirmada hoy" if dias_v <= 0 else "✓ confirmada ayer" if dias_v == 1 else f"confirmada hace {dias_v} días")
    link = f'<a href="{e(p.url)}" rel="nofollow noopener" target="_blank">Ver promo oficial ↗</a>' if p.url else ""
    titulo = f'<div class="t">{e(p.titulo)}</div>' if p.titulo and engine.norm(p.titulo) != engine.norm(p.comercio) else ""
    return (f'<li id="{e(p.id)}"><div class="b">{e(_beneficio(p))}</div><div class="q">{e(_quien(p))}</div>{titulo}'
            f'<div class="d">{e(" · ".join(det) or "Días y tope en las condiciones de la promo")}</div>{link}</li>')


CSS = """body{font:16px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:720px;margin:0 auto;padding:20px 18px 60px;
color:#202124;background:#fbfaf7}a{color:#1a73e8}header a{color:#202124;text-decoration:none;font-weight:700;font-size:20px}
h1{font-size:26px;line-height:1.2;margin:18px 0 6px}.sub{color:#5f6368;margin:0 0 18px}
ul{list-style:none;padding:0;margin:0;display:grid;gap:10px}li{background:#fff;border:1px solid #e8eaed;border-radius:16px;padding:14px 16px}
.b{font-size:20px;font-weight:700}.q{font-weight:600;margin:2px 0}.t,.d{color:#5f6368;font-size:14px}li a{font-size:14px}
.cta{display:block;text-align:center;background:#202124;color:#fff;border-radius:999px;padding:12px 18px;margin:22px 0;text-decoration:none;font-weight:600}
.legal{font-size:12px;color:#5f6368;margin-top:26px}.otros a{display:inline-block;margin:4px 8px 4px 0}"""


def _pagina(titulo: str, descripcion: str, canonico: str, cuerpo: str) -> str:
    e = html.escape
    return f"""<!doctype html><html lang="es-AR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(titulo)}</title><meta name="description" content="{e(descripcion)}">
<link rel="canonical" href="{base()}{canonico}"><link rel="icon" type="image/png" href="/static/favicon.png">
<meta property="og:title" content="{e(titulo)}"><meta property="og:description" content="{e(descripcion)}">
<meta property="og:image" content="{base()}/static/icon-512.png"><meta property="og:url" content="{base()}{canonico}">
<meta name="theme-color" content="#fbfaf7"><style>{CSS}</style></head><body>
<header><a href="/">codito</a></header>{cuerpo}
<p class="legal">Info orientativa: cada promo la define su emisor y puede cambiar; manda lo que diga su página oficial.
Codito no tiene relación con los comercios ni emisores mencionados. <a href="/privacidad">Privacidad y condiciones</a></p>
</body></html>"""


def pagina_comercio(slug: str, promos: list[Promo], hoy: Optional[date] = None) -> Optional[str]:
    todos = comercios(promos, hoy)
    d = todos.get(slug)
    if not d:
        return None
    nombre, ps = d["nombre"], d["promos"]
    mejor = max((p.porcentaje or 0) for p in ps)
    titulo = f"Descuentos en {nombre} hoy: {len(ps)} promo{'s' if len(ps) != 1 else ''}" + (f" hasta {mejor:g}%" if mejor else "")
    desc = f"Con qué tarjeta, billetera o club pagar en {nombre}: {len(ps)} promociones vigentes de bancos y billeteras de Argentina."
    pregunta = quote(f"¿Con qué me conviene pagar en {nombre}?")
    # otros comercios del mismo rubro, para navegar (y para que Google descubra más páginas)
    rubro = ps[0].rubro
    otros = [(s, x["nombre"]) for s, x in todos.items() if s != slug and x["promos"][0].rubro == rubro][:12]
    cuerpo = (f"<h1>Descuentos en {html.escape(nombre)}</h1>"
              f'<p class="sub">{len(ps)} promo{"s" if len(ps) != 1 else ""} vigente{"s" if len(ps) != 1 else ""} · actualizado {(hoy or date.today()).strftime("%d/%m/%Y")}</p>'
              f"<ul>{''.join(_fila(p) for p in ps[:40])}</ul>"
              f'<a class="cta" href="/?q={pregunta}">¿Cuál me conviene con mis tarjetas? Preguntale a Codito →</a>')
    if otros:
        cuerpo += '<h2>Otros comercios con promo</h2><p class="otros">' + "".join(
            f'<a href="/c/{s}">{html.escape(n)}</a>' for s, n in otros) + "</p>"
    return _pagina(titulo, desc, f"/c/{slug}", cuerpo)


def pagina_indice(promos: list[Promo], hoy: Optional[date] = None) -> str:
    todos = comercios(promos, hoy)
    por_rubro: dict[str, list] = {}
    for s, d in sorted(todos.items(), key=lambda kv: kv[1]["nombre"].lower()):
        por_rubro.setdefault(d["promos"][0].rubro.value, []).append((s, d))
    cuerpo = f"<h1>Comercios con descuentos hoy</h1><p class='sub'>{len(todos)} comercios con promos de bancos, billeteras y clubes.</p>"
    for rubro, items in sorted(por_rubro.items()):
        cuerpo += f"<h2>{html.escape(rubro.replace('_', ' ').capitalize())}</h2><p class='otros'>" + "".join(
            f'<a href="/c/{s}">{html.escape(d["nombre"])}</a>' for s, d in items) + "</p>"
    return _pagina("Comercios con descuentos y promociones bancarias hoy · Codito",
                   "Todos los comercios con promociones de bancos, billeteras y clubes de Argentina.", "/comercios", cuerpo)


def sitemap(promos: list[Promo], hoy: Optional[date] = None) -> str:
    hoy = hoy or date.today()
    urls = ["/", "/comercios"] + [f"/c/{s}" for s in sorted(comercios(promos, hoy))]
    items = "".join(f"<url><loc>{base()}{u}</loc><lastmod>{hoy}</lastmod><changefreq>daily</changefreq></url>" for u in urls)
    return f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{items}</urlset>'
