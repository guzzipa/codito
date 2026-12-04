"""Análisis del resumen de tarjeta: "¿qué promos podría haber aprovechado?"

Flujo: documento (PDF/CSV/texto) -> consumos -> para cada consumo, la mejor forma de pago
con la billetera del usuario -> ahorro posible vs. lo que habría dado la tarjeta del resumen.

Privacidad: todo se procesa en memoria; no se guarda el documento ni los consumos.
Aproximación: se usan las promos vigentes HOY, evaluadas en el mismo día de la semana del
consumo (las promos de meses pasados no se guardan con ese detalle). Se aclara en la UI.
"""
from __future__ import annotations

import base64
import io
import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Callable, Optional

from . import engine
from .engine import norm
from .schema import Instrumento, Perfil, Promo


@dataclass
class Consumo:
    fecha: date
    descripcion: str
    comercio: str
    monto: float
    cuotas: Optional[str] = None


# ---------------------------------------------------------------- lectura
def leer_documento(nombre: str, contenido: bytes) -> str:
    if nombre.lower().endswith(".pdf") or contenido[:4] == b"%PDF":
        from pypdf import PdfReader
        return "\n".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(contenido)).pages)
    for enc in ("utf-8", "latin-1"):
        try:
            return contenido.decode(enc)
        except UnicodeDecodeError:
            continue
    return contenido.decode("utf-8", "ignore")


def desde_base64(nombre: str, b64: str) -> str:
    return leer_documento(nombre, base64.b64decode(b64.split(",")[-1]))


# ---------------------------------------------------------------- consumos
IGNORAR = re.compile(r"\b(su pago|pago en|saldo|impuesto|iva|percep|interes|comision|cargo|seguro de vida|"
                     r"db\.? iva|imp\.? de sellos|bonif|devoluc|credito por|ajuste|total|minimo|vencimiento|"
                     r"limite|tasa|cft|tna|tea)\b", re.I)
MESES_CORTOS = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8, "sep": 9,
                "set": 9, "oct": 10, "nov": 11, "dic": 12, "jan": 1, "apr": 4, "aug": 8, "dec": 12}
RE_FECHA = re.compile(r"(?P<d>\d{1,2})[/\-.](?P<m>\d{1,2}|[A-Za-z]{3})[a-z]*[/\-.]?(?P<a>\d{2,4})?")
RE_MONTO = re.compile(r"-?\$?\s?(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2}|\d{1,3}(?:,\d{3})*\.\d{2})\s*$")
RE_CUOTA = re.compile(r"\bC\.?\s?(\d{1,2}/\d{1,2})\b|\bcuota\s+(\d{1,2}/\d{1,2})", re.I)
PREFIJOS = re.compile(r"^(merpago\*|mercadopago\*|mp\*|payu\*|dlo\*|pago\*|modo\*|www\.|cobro\*|sq \*|pp\*)", re.I)


def _monto(txt: str) -> float:
    t = txt.replace("$", "").strip()
    if re.search(r",\d{2}$", t):
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", "")
    return float(t)


def limpiar_comercio(desc: str) -> str:
    d = PREFIJOS.sub("", desc.strip())
    d = RE_CUOTA.sub("", d)
    d = re.sub(r"\b(suc|sucursal|local|loc)\.?\s*\d+\b", "", d, flags=re.I)
    d = re.sub(r"[*#]\S*", " ", d)
    d = re.sub(r"\b\d{3,}\b", "", d)                      # nros de comprobante / sucursal
    d = re.sub(r"\b(s\.?a\.?|s\.?r\.?l\.?|sa|srl|arg|argentina|caba|bs ?as)\b", "", d, flags=re.I)
    return " ".join(d.split()).strip(" -.") or desc.strip()


def parsear_consumos(texto: str, hoy: Optional[date] = None) -> list[Consumo]:
    """Parser por reglas para el formato típico de resúmenes argentinos:
    '04/11/26  COTO SUC 123   45.678,90'  ·  '04-Nov-26 MERPAGO*FARMACITY C.02/06 12.345,00'."""
    hoy = hoy or date.today()
    out = []
    for linea in texto.splitlines():
        l = " ".join(linea.split())
        if len(l) < 8 or IGNORAR.search(l):
            continue
        f = RE_FECHA.match(l)
        mm = RE_MONTO.search(l)
        if not f or not mm:
            continue
        try:
            d = int(f.group("d"))
            m = f.group("m")
            mes = int(m) if m.isdigit() else MESES_CORTOS.get(m.lower()[:3])
            a = f.group("a")
            anio = (2000 + int(a) if a and len(a) == 2 else int(a)) if a else hoy.year
            fecha = date(anio, mes, d)
            if fecha > hoy:
                fecha = date(anio - 1, mes, d)
            monto = _monto(mm.group(1))
        except (TypeError, ValueError):
            continue
        if monto <= 0 or mm.group(0).strip().startswith("-"):
            continue
        desc = l[f.end():mm.start()].strip(" -|;,")
        desc = re.sub(r"^\d{4,}\s+", "", desc)              # nro de cupón al principio
        cu = RE_CUOTA.search(desc)
        if not desc or len(desc) < 2:
            continue
        out.append(Consumo(fecha, desc, limpiar_comercio(desc), monto, (cu.group(1) or cu.group(2)) if cu else None))
    return out


PROMPT = """Del TEXTO de un resumen de tarjeta argentino, extraé SOLO los consumos (compras) como JSON:
{{"consumos": [{{"fecha": "YYYY-MM-DD", "descripcion": "...", "comercio": "nombre limpio del comercio", "monto": número, "cuotas": "2/6" o null}}]}}
Ignorá pagos, saldos, impuestos, intereses, comisiones, seguros y devoluciones. Montos en pesos (para consumos en
dólares, omitilos). Si una compra es en cuotas, monto = valor de la cuota que figura.
TEXTO:
{texto}
"""


def extraer_consumos(texto: str, completion: Optional[Callable[[str], str]] = None,
                     hoy: Optional[date] = None) -> tuple[list[Consumo], str]:
    """Reglas primero; si encuentran poco y hay LLM, usa el LLM. Devuelve (consumos, método)."""
    por_reglas = parsear_consumos(texto, hoy)
    if len(por_reglas) >= 3 or completion is None:
        return por_reglas, "reglas"
    from .ingest.extract import _json_de
    try:
        data = _json_de(completion(PROMPT.format(texto=texto[:30_000])))
    except Exception:
        return por_reglas, "reglas"
    out = []
    for c in (data.get("consumos") if isinstance(data, dict) else None) or []:
        try:
            out.append(Consumo(date.fromisoformat(c["fecha"]), c.get("descripcion") or c["comercio"],
                               c.get("comercio") or limpiar_comercio(c["descripcion"]), float(c["monto"]),
                               c.get("cuotas")))
        except Exception:
            continue
    return (out, "llm") if len(out) > len(por_reglas) else (por_reglas, "reglas")


# ---------------------------------------------------------------- análisis
def _mismo_dia_esta_semana(f: date, hoy: date) -> date:
    """Las promos que tenemos son las de hoy: evaluamos el consumo en el próximo día con el mismo nombre."""
    return hoy + timedelta(days=(f.weekday() - hoy.weekday()) % 7)


GRATIS = {"modo", "mercadopago", "cuentadni", "personalpay", "uala", "naranjax", "brubank"}
NO_SUGERIR = {"osde", "swissmedical", "galeno", "medife", "omint"}  # nadie cambia de prepaga por un 20% en Natura
NOTA_COSTO = {"clarin365": "requiere suscripción a Clarín", "clublanacion": "requiere suscripción a LA NACION",
              "sportclub": "requiere ser socio de SportClub", "aca": "requiere ser socio del ACA",
              "clubpersonal": "para clientes Personal", "movistarclub": "para clientes Movistar",
              "claroclub": "para clientes Claro"}


def _ahorro_total(consumos: list[Consumo], promos: list[Promo], perfil: Perfil, hoy: date) -> float:
    usados: dict[str, float] = defaultdict(float)
    total = 0.0
    for c in consumos:
        recs = engine.mejor_forma_de_pago(promos, comercio=c.comercio, monto=c.monto, perfil=perfil,
                                          fecha=_mismo_dia_esta_semana(c.fecha, hoy), top=1, topes_usados=usados)
        if recs and recs[0].ahorro_total > 0:
            for a in recs[0].detalle:
                usados[a.promo.id] += a.monto
            total += recs[0].ahorro_total
    return total


def sugerir(consumos: list[Consumo], promos: list[Promo], perfil: Perfil, base: float, hoy: date,
            maximo: int = 4) -> list[dict]:
    """Qué tarjeta/billetera/club que NO tenés te hubiera hecho ahorrar más con estos mismos gastos."""
    tengo_e = {i.emisor for i in perfil.instrumentos}
    candidatos = []
    for e in sorted({e for p in promos for e in p.emisores} - tengo_e):
        candidatos.append(("tarjeta", e, perfil.model_copy(update={
            "instrumentos": perfil.instrumentos + [Instrumento(emisor=e, red="visa", tipo="credito")]})))
    for b in sorted({b for p in promos for b in p.billeteras} - set(perfil.billeteras)):
        candidatos.append(("billetera", b, perfil.model_copy(update={"billeteras": perfil.billeteras + [b]})))
    for m in sorted({m for p in promos for m in p.membresias} - set(perfil.membresias) - NO_SUGERIR):
        candidatos.append(("club", m, perfil.model_copy(update={"membresias": perfil.membresias + [m]})))
    out = []
    for tipo, id_, pf in candidatos:
        extra = _ahorro_total(consumos, promos, pf, hoy) - base
        if extra >= 500:
            costo = "gratis" if id_ in GRATIS else NOTA_COSTO.get(id_, "requiere abrir una cuenta" if tipo == "tarjeta" else "")
            out.append({"tipo": tipo, "id": id_, "nombre": engine.NOMBRES.get(id_) or engine.BILLETERA_NOMBRE.get(id_)
                        or id_.title(), "ahorro_extra": round(extra), "costo": costo})
    out.sort(key=lambda d: (-d["ahorro_extra"], d["costo"] != "gratis"))
    return out[:maximo]


def analizar(consumos: list[Consumo], promos: list[Promo], perfil: Perfil,
             tarjeta: Optional[Instrumento] = None, hoy: Optional[date] = None, con_sugerencias: bool = True) -> dict:
    hoy = hoy or date.today()
    filas, por_rubro = [], defaultdict(lambda: {"gasto": 0.0, "ahorro_posible": 0.0, "medios": defaultdict(float)})
    total, posible, con_tarjeta = 0.0, 0.0, 0.0
    usados: dict[str, float] = defaultdict(float)          # tope consumido por promo en el período del resumen
    usados_tarjeta: dict[str, float] = defaultdict(float)
    perfil_tarjeta = Perfil(instrumentos=[tarjeta], billeteras=perfil.billeteras, membresias=perfil.membresias,
                            segmentos=perfil.segmentos) if tarjeta else None
    for c in consumos:
        total += c.monto
        f = _mismo_dia_esta_semana(c.fecha, hoy)
        recs = engine.mejor_forma_de_pago(promos, comercio=c.comercio, monto=c.monto, perfil=perfil, fecha=f, top=1,
                                          topes_usados=usados)
        mejor = recs[0] if recs and recs[0].ahorro_total > 0 else None
        propio = None
        if perfil_tarjeta and mejor:
            r2 = engine.mejor_forma_de_pago(promos, comercio=c.comercio, monto=c.monto, perfil=perfil_tarjeta, fecha=f,
                                            top=1, topes_usados=usados_tarjeta)
            propio = r2[0] if r2 and r2[0].ahorro_total > 0 else None
            if propio:
                for a in propio.detalle:
                    usados_tarjeta[a.promo.id] += a.monto
        rub = (mejor.detalle[0].promo.rubro.value if mejor else
               (engine.rubro_de_comercio(c.comercio).value if engine.rubro_de_comercio(c.comercio) else "otros"))
        fila = {"fecha": c.fecha.isoformat(), "dia": ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"][c.fecha.weekday()],
                "descripcion": c.descripcion, "comercio": c.comercio, "monto": round(c.monto, 2), "cuotas": c.cuotas,
                "rubro": rub, "mejor": None}
        if mejor:
            p = mejor.detalle[0].promo
            ahorro = round(mejor.ahorro_total)
            ahorro_tarjeta = round(propio.ahorro_total) if propio else 0
            fila["mejor"] = {"pagar_con": mejor.etiqueta(), "ahorro": ahorro, "porcentaje": p.porcentaje,
                             "tope": p.tope_monto, "promo": p.titulo, "url": p.url, "verificada": p.verificada,
                             "ahorro_con_tu_tarjeta": ahorro_tarjeta if tarjeta else None}
            for a in mejor.detalle:
                usados[a.promo.id] += a.monto
            posible += ahorro
            con_tarjeta += ahorro_tarjeta
            por_rubro[rub]["ahorro_posible"] += ahorro
            por_rubro[rub]["medios"][mejor.etiqueta()] += ahorro
        por_rubro[rub]["gasto"] += c.monto
        filas.append(fila)
    oportunidades = sorted([f for f in filas if f["mejor"]], key=lambda f: -f["mejor"]["ahorro"])
    rubros = [{"rubro": r, "gasto": round(v["gasto"]), "ahorro_posible": round(v["ahorro_posible"]),
               "conviene": max(v["medios"], key=v["medios"].get) if v["medios"] else None}
              for r, v in sorted(por_rubro.items(), key=lambda t: -t[1]["ahorro_posible"])]
    return {
        "consumos": len(filas), "total_gastado": round(total),
        "ahorro_posible": round(posible),
        "ahorro_con_tu_tarjeta": round(con_tarjeta) if tarjeta else None,
        "porcentaje_posible": round(100 * posible / total, 1) if total else 0,
        "oportunidades": oportunidades[:10], "rubros": rubros, "detalle": filas,
        "sumar": sugerir(consumos, promos, perfil, posible, hoy) if con_sugerencias else [],
        "aclaracion": "Calculado con las promos vigentes hoy, en el mismo día de la semana de cada compra. "
                      "Los topes se descuentan a lo largo del resumen (si una promo tiene tope mensual, "
                      "no se cuenta dos veces).",
    }
