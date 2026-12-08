"""Mail de los lunes: las mejores promos de la semana para la billetera de cada usuario que lo pidió.

Lee de Supabase los perfiles con aviso_semanal=true (con la clave secreta, solo en GitHub Actions),
calcula con el motor las mejores promos de los próximos 7 días para cada billetera y las manda por Brevo.

    python -m tools.mail_semanal --dry-run          # arma los mails y los muestra, no manda nada
    python -m tools.mail_semanal --solo vos@mail    # manda solo a esa dirección (para probar)

Variables: SUPABASE_URL, SUPABASE_SECRET_KEY, BREVO_API_KEY, CODITO_DOMINIO (opcional).
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import httpx

from codito import engine
from codito.alcance import describir
from codito.schema import Perfil, Promo

RAIZ = Path(__file__).resolve().parents[1]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
REMITENTE = {"name": "Codito", "email": "hola@codito.ar"}


def cargar_promos(path: Path = RAIZ / "data" / "promos.json") -> list[Promo]:
    d = json.loads(path.read_text(encoding="utf-8"))
    filas = d if isinstance(d, list) else d.get("promos", [])
    return [Promo.model_validate({k: v for k, v in f.items() if not k.startswith("_")}) for f in filas]


def mejores_de_la_semana(promos: list[Promo], perfil: Perfil, desde: date, n: int = 8) -> list[dict]:
    """Un renglón por comercio: la mejor promo que puede usar y qué días aplica en los próximos 7 días."""
    por_comercio: dict[str, dict] = {}
    for i in range(7):
        dia = desde + timedelta(days=i)
        for p in engine.buscar(promos, fecha=dia, perfil=perfil, solo_mias=True, limite=200):
            c = engine.norm(p.comercio or "")
            if len(c) < 3 or c in engine.GENERICOS or "adherid" in c:
                continue
            valor = (p.porcentaje or 0) + (p.cuotas_sin_interes or 0) * 0.5
            if not describir(p)["destacable"]:
                valor *= 0.3  # suscripciones, primera compra, 2da unidad: no encabezan el mail
            r = por_comercio.get(c)
            if not r or valor > r["valor"]:
                por_comercio[c] = r = {"promo": p, "valor": valor, "dias": (r or {}).get("dias", [])}
            if dia.weekday() not in r["dias"]:
                r["dias"].append(dia.weekday())
    filas = sorted(por_comercio.values(), key=lambda r: -r["valor"])[:n]
    return [{"promo": r["promo"], "dias": sorted(r["dias"])} for r in filas]


def terminan_pronto(promos: list[Promo], perfil: Perfil, desde: date, ya: set[str], n: int = 3) -> list[Promo]:
    """Promos que puede usar y terminan en los próximos 7 días (que no estén ya en el top)."""
    out = []
    for p in engine.buscar(promos, fecha=desde, perfil=perfil, solo_mias=True, limite=300):
        if p.vigencia_hasta and 0 <= (p.vigencia_hasta - desde).days <= 6 and p.id not in ya and describir(p)["destacable"]:
            out.append(p)
    out.sort(key=lambda p: (p.vigencia_hasta, -(p.porcentaje or 0)))
    vistos, res = set(), []
    for p in out:
        c = engine.norm(p.comercio)
        if c not in vistos and c not in engine.GENERICOS and "adherid" not in c:
            vistos.add(c)
            res.append(p)
    return res[:n]


def _dias_txt(dias: list[int]) -> str:
    if len(dias) == 7:
        return "todos los días"
    return ", ".join(DIAS[d] for d in dias)


def armar_html(filas: list[dict], guardadas: list[Promo], base: str, pronto: list[Promo] | None = None) -> str:
    e = html.escape
    items = ""
    for f in filas:
        p: Promo = f["promo"]
        al = describir(p)
        val = f"{p.porcentaje:g}%" if p.porcentaje else (f"{p.cuotas_sin_interes} cuotas" if p.cuotas_sin_interes else "2x1")
        if al["hasta"] and p.porcentaje:
            val = "hasta " + val
        if al["sobre"]:
            val += f" ({al['sobre']})"
        con = " + ".join(engine.NOMBRES.get(x, x) for x in (p.emisores + p.billeteras + p.membresias)) or "cualquier medio"
        tope = f" · tope ${p.tope_monto:,.0f}".replace(",", ".") if p.tope_monto else ""
        items += (f'<tr><td style="padding:10px 0;border-top:1px solid #e8eaed"><b style="color:#1e8e3e">{e(val)}</b> en '
                  f'<b>{e(p.comercio)}</b><br><span style="color:#5f6368;font-size:13px">con {e(con)} · {e(_dias_txt(f["dias"]))}{e(tope)}</span></td></tr>')
    extra = ""
    if pronto:
        extra += ('<p style="font-weight:700;margin:22px 0 6px">⏳ Últimos días</p><p style="margin:0;color:#5f6368">'
                  + " · ".join(f"{e(p.comercio)} ({p.porcentaje:g}%, hasta el {p.vigencia_hasta.strftime('%d/%m')})"
                               if p.porcentaje else f"{e(p.comercio)} (hasta el {p.vigencia_hasta.strftime('%d/%m')})" for p in pronto)
                  + "</p>")
    if guardadas:
        extra += ('<p style="font-weight:700;margin:22px 0 6px">Tus guardadas siguen vigentes</p><p style="margin:0;color:#5f6368">'
                 + " · ".join(e(p.comercio) for p in guardadas[:6]) + "</p>")
    return f"""<div style="font-family:Arial,Helvetica,sans-serif;max-width:520px;margin:0 auto;color:#202124;line-height:1.5">
<p style="font-size:20px;font-weight:700;margin:0">codito</p>
<h2 style="font-size:21px;margin:16px 0 6px">Tus mejores promos de esta semana</h2>
<p style="margin:0 0 8px;color:#5f6368">Calculadas con las tarjetas, billeteras y membresías que cargaste.</p>
<table style="width:100%;border-collapse:collapse">{items}</table>{extra}
<p style="margin:22px 0"><a href="{base}/" style="display:inline-block;background:#202124;color:#fff;padding:12px 22px;border-radius:999px;text-decoration:none;font-weight:600">Ver todas en Codito</a></p>
<p style="color:#5f6368;font-size:13px;margin:0 0 14px">☕ Codito es gratis e independiente. Si te hizo ahorrar, podés <a href="https://cafecito.app/coditoar" style="color:#202124;font-weight:600">invitarnos un cafecito</a>.</p>
<p style="color:#5f6368;font-size:12px">Verificá cada promo en la página oficial antes de pagar.
Para dejar de recibir este mail, entrá a <a href="{base}/?cuenta=1" style="color:#5f6368">tu cuenta</a> y desmarcá el aviso semanal.</p>
</div>"""


def _headers(clave: str) -> dict:
    h = {"apikey": clave}
    if clave.startswith("eyJ"):  # service_role clásico (JWT); las sb_secret_ van solo en apikey
        h["Authorization"] = f"Bearer {clave}"
    return h


def suscriptos(url: str, clave: str) -> list[tuple[str, Perfil]]:
    h = _headers(clave)
    r = httpx.get(f"{url}/rest/v1/perfiles", params={"select": "user_id,perfil", "perfil->>aviso_semanal": "eq.true"},
                  headers=h, timeout=30)
    if r.status_code != 200:
        raise SystemExit(f"Supabase respondió {r.status_code}: {r.text[:300]} "
                         "(¿SUPABASE_SECRET_KEY es la Secret key? ¿se corrió sql/permisos.sql?)")
    out = []
    for fila in r.json():
        u = httpx.get(f"{url}/auth/v1/admin/users/{fila['user_id']}", headers=h, timeout=30)
        if u.status_code != 200 or not u.json().get("email"):
            continue
        out.append((u.json()["email"], Perfil.model_validate(fila.get("perfil") or {})))
    return out


def enviar(brevo_key: str, mail: str, html_txt: str, asunto: str) -> None:
    r = httpx.post("https://api.brevo.com/v3/smtp/email", timeout=30,
                   headers={"api-key": brevo_key, "content-type": "application/json", "accept": "application/json"},
                   json={"sender": REMITENTE, "to": [{"email": mail}], "subject": asunto, "htmlContent": html_txt,
                         "tags": ["semanal"]})
    r.raise_for_status()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--solo", help="mandar solo a esta dirección")
    a = ap.parse_args(argv)
    url, clave = os.environ.get("SUPABASE_URL", ""), os.environ.get("SUPABASE_SECRET_KEY", "")
    brevo = os.environ.get("BREVO_API_KEY", "")
    if not (url and clave) or (not a.dry_run and not brevo):
        print("Faltan SUPABASE_URL / SUPABASE_SECRET_KEY / BREVO_API_KEY (secrets del repo)", file=sys.stderr)
        return 0  # sin configurar no es un error: el workflow queda verde
    dominio = os.environ.get("CODITO_DOMINIO", "codito.ar")
    base = f"https://{dominio}"
    promos = cargar_promos()
    hoy = date.today()
    enviados = 0
    for mail, perfil in suscriptos(url, clave):
        if a.solo and mail.lower() != a.solo.lower():
            continue
        filas = mejores_de_la_semana(promos, perfil, hoy)
        if not filas:
            continue
        ids = {p.id: p for p in promos}
        guardadas = [ids[i] for i in perfil.favoritos if i in ids]
        mejor = filas[0]["promo"]
        val = (("hasta " if describir(mejor)["hasta"] else "") + f"{mejor.porcentaje:g}%") if mejor.porcentaje else "promos"
        asunto = f"Esta semana: {val} en {mejor.comercio} y {len(filas) - 1} más para tu billetera"
        pronto = terminan_pronto(promos, perfil, hoy, {f["promo"].id for f in filas})
        html_txt = armar_html(filas, guardadas, base, pronto)
        if a.dry_run:
            print(f"--- {mail}: {asunto}")
            continue
        enviar(brevo, mail, html_txt, asunto)
        enviados += 1
    print(f"{enviados} mails enviados")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
