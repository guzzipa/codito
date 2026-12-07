"""Motor de consulta: filtra promos y calcula con qué conviene pagar.

Determinístico a propósito: el LLM del chat NO calcula ahorros, llama a
estas funciones. Así las respuestas son auditables y testeables.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, Optional

from .schema import Instrumento, Perfil, Promo, Rubro, TipoBeneficio

# Comercios conocidos -> rubro. Sirve para matchear promos genéricas
# ("30% en supermercados") cuando el usuario nombra un comercio puntual.
COMERCIO_RUBRO: dict[str, Rubro] = {
    **{k: Rubro.supermercados for k in [
        "coto", "jumbo", "disco", "vea", "carrefour", "dia", "changomas", "la anonima",
        "makro", "vital", "diarco", "chango mas", "walmart", "la gallega", "mayorista nini",
        "maxiconsumo", "yaguar", "cordiez", "libertad", "toledo", "josimar"]},
    **{k: Rubro.combustible for k in ["ypf", "shell", "axion", "puma", "gulf", "wico"]},
    **{k: Rubro.farmacias for k in ["farmacity", "farmaplus", "farmavip", "openfarma", "simplicity", "dr ahorro"]},
    **{k: Rubro.electro for k in ["fravega", "musimundo", "megatone", "cetrogar", "on city", "naldo"]},
    **{k: Rubro.deportes for k in ["sportclub", "showsport", "dexter", "moov", "stock center", "megatlon"]},
}
NOMBRES = {"galicia": "Galicia", "santander": "Santander", "bbva": "BBVA", "macro": "Macro", "nacion": "Banco Nación",
           "provincia": "Banco Provincia", "icbc": "ICBC", "supervielle": "Supervielle", "patagonia": "Patagonia",
           "credicoop": "Credicoop", "ciudad": "Banco Ciudad", "comafi": "Comafi", "hipotecario": "Hipotecario",
           "brubank": "Brubank", "uala": "Ualá", "naranjax": "Naranja X", "columbia": "Columbia",
           "clarin365": "Clarín 365", "clublanacion": "Club LA NACION", "sportclub": "SportClub",
           "clubpersonal": "Club Personal", "movistarclub": "Movistar Club", "serviclub": "YPF Serviclub",
           "osde": "MÁS OSDE", "swissmedical": "Swiss Medical", "galeno": "Galeno", "medife": "Medifé",
           "omint": "OMINT", "aca": "ACA", "claroclub": "Claro Club"}
BILLETERA_NOMBRE = {"modo": "MODO", "mercadopago": "Mercado Pago", "cuentadni": "Cuenta DNI",
                    "personalpay": "Personal Pay", "naranjax": "Naranja X", "googlepay": "Google Pay"}
GENERICOS = {"comercios adheridos", "supermercados", "combustibles", "farmacias", "transporte",
             "estaciones de servicio", "gastronomia"}


def norm(s: Optional[str]) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9& ]+", " ", s.replace("'", ""))  # "Mc Donald's" -> "mc donalds"
    return " ".join(s.split())


def compacto(s: Optional[str]) -> str:
    return norm(s).replace(" ", "")  # "mc donalds" == "mcdonalds"


def pesos(x: float) -> str:
    return "$" + f"{x:,.0f}".replace(",", ".")


def vigente(p: Promo, d: date) -> bool:
    if p.vigencia_desde and d < p.vigencia_desde:
        return False
    if p.vigencia_hasta and d > p.vigencia_hasta:
        return False
    return not p.dias or d.weekday() in p.dias


def rubro_de_comercio(comercio: str) -> Optional[Rubro]:
    return COMERCIO_RUBRO.get(norm(comercio))


PALABRAS_GENERICAS = {"farmacia", "supermercado", "heladeria", "kiosco", "panaderia", "almacen", "perfumeria",
                      "libreria", "express", "shop", "market", "cafe", "bar", "restaurante", "estacion", "servicio",
                      "argentina", "norte", "sur", "centro", "oil", "parrilla", "pizzeria", "optica", "farmacias"}


def coincide_lugar(promo_comercio: str, lugar: str) -> bool:
    """Match estricto para el mapa: el nombre del local tiene que SER el comercio de la promo (o el comercio + sucursal).
    Evita que un local llamado "Perfumería" o "Express" se tome por "Perfumerías Rouge" / "Carrefour Express"."""
    pc, c = norm(promo_comercio), norm(lugar)
    if pc in GENERICOS:
        return False
    # "Supermercados Almacor" ~ "Almacor": sacar el rubro de adelante
    pal = pc.split()
    while len(pal) > 1 and (pal[0] in PALABRAS_GENERICAS or pal[0] in {"supermercados", "la", "el", "los", "las"}):
        pal = pal[1:]
    pc = " ".join(pal)
    pcc, cc = pc.replace(" ", ""), c.replace(" ", "")
    if len(pcc) < 3:
        return False
    if pcc == cc:
        return True
    if re.search(rf"(^| ){re.escape(pc)}( |$)", c) or cc.startswith(pcc):   # "Jumbo Unicenter", "Coto 123"
        return True
    palabras = pc.split()
    if c not in PALABRAS_GENERICAS and len(cc) >= 4:
        if palabras and c == palabras[0]:                          # "Yenny" ~ "Yenny El Ateneo"
            return True
        if pc.endswith(" " + c) and len(cc) >= 0.6 * len(pcc):    # "Cooperativa Obrera" ~ "La Cooperativa Obrera"
            return True
    return len(cc) >= 5 and SequenceMatcher(None, cc, pcc).ratio() >= 0.9


def match_comercio(p: Promo, comercio: str) -> tuple[bool, bool]:
    """Devuelve (matchea, es_generica)."""
    c, pc = norm(comercio), norm(p.comercio)
    if not c:
        return True, False
    cc, pcc = compacto(comercio), compacto(p.comercio)
    if pcc == cc or (len(c) >= 3 and (c in pc.split() or pcc.startswith(cc) or (len(pcc) >= 4 and cc.startswith(pcc)))):
        return True, False
    # el comercio del ticket trae sucursal: "JUMBO UNICENTER", "DIA TIENDA 456", "CINEMARK PALERMO"
    if len(pc) >= 3 and pc not in GENERICOS and re.search(rf"(^| ){re.escape(pc)}( |$)", c):
        return True, False
    if len(cc) >= 5 and SequenceMatcher(None, cc, pcc).ratio() >= 0.88:  # typos: "changomas"/"chango mas"
        return True, False
    rub = rubro_de_comercio(comercio)
    if pc in GENERICOS and rub is not None and p.rubro == rub:
        return True, True
    return False, False


# ---------------------------------------------------------------- búsqueda
def buscar(promos: Iterable[Promo], *, comercio: str = "", rubro: Optional[str] = None,
           fecha: Optional[date] = None, perfil: Optional[Perfil] = None,
           solo_mias: bool = False, limite: int = 30) -> list[Promo]:
    fecha = fecha or date.today()
    out: list[tuple[float, Promo]] = []
    for p in promos:
        if not vigente(p, fecha):
            continue
        if rubro and p.rubro.value != norm(rubro).replace(" ", "_"):
            continue
        ok, _ = match_comercio(p, comercio)
        if not ok:
            continue
        if solo_mias and perfil is not None and not opciones_para(p, perfil):
            continue
        out.append((relevancia(p), p))
    out.sort(key=lambda t: (-t[0], t[1].comercio))
    return [p for _, p in deduplicar(out)][:limite]


def clave_promo(p: Promo) -> tuple:
    """Misma promo publicada por dos fuentes (MODO y el banco, ACA y SportClub...)."""
    return (compacto(p.comercio), p.porcentaje, p.cuotas_sin_interes, p.tipo.value, tuple(p.dias),
            tuple(sorted(set(p.emisores))), tuple(sorted(set(p.membresias))), tuple(sorted(set(p.billeteras))))


def deduplicar(items: list[tuple[float, Promo]]) -> list[tuple[float, Promo]]:
    """Se queda con una por clave: la más completa (verificada, con días y tope)."""
    mejor: dict[tuple, tuple[float, Promo]] = {}
    orden: list[tuple] = []
    def completitud(p: Promo) -> int:
        return 4 * p.verificada + 2 * bool(p.tope_monto) + bool(p.dias) + bool(p.vigencia_hasta)
    for r, p in items:
        k = clave_promo(p)
        if k not in mejor:
            orden.append(k)
            mejor[k] = (r, p)
        elif completitud(p) > completitud(mejor[k][1]):
            mejor[k] = (r, p)
    return [mejor[k] for k in orden]


RUBROS_COTIDIANOS = {"supermercados", "combustible", "farmacias", "gastronomia", "transporte"}


def relevancia(p: Promo) -> float:
    """Orden para listados: primero lo cotidiano y con datos completos; lo raro al final."""
    r = (p.porcentaje or 0) + (p.cuotas_sin_interes or 0) * 1.5 + (25 if p.tipo.value == "2x1" else 0)
    if p.porcentaje and p.porcentaje >= 80:
        r -= 60  # "85% en Open English" no es lo que la gente busca primero
    if p.rubro.value in RUBROS_COTIDIANOS:
        r += 15
    if p.rubro.value in ("otros", "educacion"):
        r -= 15
    if p.dias:
        r += 8   # datos completos primero: "miércoles, tope $15.000" sirve más que "días a confirmar"
    if p.tope_monto:
        r += 8
    from .alcance import describir
    if not describir(p)["destacable"]:
        r -= 40  # 90% en la suscripción a Rappi Pro no es "90% en Rappi": no la ponemos arriba
    return r


# ------------------------------------------------- elegibilidad por medio de pago
@dataclass(frozen=True)
class OpcionPago:
    instrumento: Optional[Instrumento]
    billetera: Optional[str]

    def etiqueta(self) -> str:
        if self.instrumento and self.billetera:
            return f"{self.instrumento.etiqueta()} vía {BILLETERA_NOMBRE.get(self.billetera, self.billetera.title())}"
        if self.instrumento:
            return self.instrumento.etiqueta()
        return BILLETERA_NOMBRE.get(self.billetera, (self.billetera or "cualquier medio").title())


# Billeteras que operan con tarjetas/cuentas bancarias del usuario.
BILLETERAS_CON_TARJETA = {"modo", "mercadopago", "googlepay", "naranjax"}


def opciones_de_perfil(perfil: Perfil) -> list[OpcionPago]:
    ops: list[OpcionPago] = []
    for ins in perfil.instrumentos:
        ops.append(OpcionPago(ins, None))
        for b in perfil.billeteras:
            if b in BILLETERAS_CON_TARJETA:
                ops.append(OpcionPago(ins, b))
    for b in perfil.billeteras:
        ops.append(OpcionPago(None, b))  # saldo en cuenta / QR propio
    if not ops:
        ops.append(OpcionPago(None, None))
    return ops


def aplica(p: Promo, op: OpcionPago, perfil: Perfil) -> bool:
    if p.membresias and not set(p.membresias) & set(perfil.membresias):
        return False
    if p.billeteras and op.billetera not in p.billeteras:
        return False
    ins = op.instrumento
    if p.emisores and (ins is None or ins.emisor not in p.emisores):
        return False
    if p.redes and (ins is None or (ins.red or "") not in p.redes):
        return False
    if p.tipos_tarjeta and (ins is None or (ins.tipo or "") not in p.tipos_tarjeta):
        return False
    if p.segmentos:
        tiene = set(perfil.segmentos) | (set(ins.segmentos) if ins else set())
        if not set(p.segmentos) & tiene:
            return False
    if p.zonas and norm(perfil.zona or "caba") not in {norm(z) for z in p.zonas}:
        return False
    return True


def opciones_para(p: Promo, perfil: Perfil) -> list[OpcionPago]:
    return [op for op in opciones_de_perfil(perfil) if aplica(p, op, perfil)]


# ---------------------------------------------------------------- cálculo
@dataclass
class Ahorro:
    promo: Promo
    monto: float
    topeado: bool
    nota: str = ""


def rinde_hasta(p: Promo) -> Optional[float]:
    """Monto de compra a partir del cual se llega al tope (de ahí para arriba el % efectivo baja)."""
    if p.tope_monto and p.porcentaje:
        return p.tope_monto * 100 / p.porcentaje
    return None


def ahorro_de(p: Promo, monto: float, tope_usado: float = 0.0, ignorar_minimo: bool = False) -> Ahorro:
    if p.compra_minima and monto < p.compra_minima and not ignorar_minimo:
        return Ahorro(p, 0.0, False, f"compra mínima {pesos(p.compra_minima)}")
    if p.tipo == TipoBeneficio.dos_por_uno and not p.porcentaje:
        return Ahorro(p, monto / 2, False, "2x1: el ahorro es la mitad si llevás 2 unidades")
    if p.tipo in (TipoBeneficio.cuotas,) or not p.porcentaje:
        return Ahorro(p, 0.0, False, f"{p.cuotas_sin_interes} cuotas sin interés" if p.cuotas_sin_interes else "")
    bruto = monto * p.porcentaje / 100
    if p.tope_monto is not None:
        disponible = max(p.tope_monto - tope_usado, 0)
        if bruto > disponible:
            return Ahorro(p, disponible, True, f"tope {pesos(p.tope_monto)} por {p.tope_periodo.value if p.tope_periodo else 'período'}")
        return Ahorro(p, bruto, False)
    return Ahorro(p, bruto, False, "" if p.verificada or p.demo else "tope no informado: el ahorro real puede ser menor")


@dataclass
class Recomendacion:
    opcion: OpcionPago
    ahorro_total: float
    detalle: list[Ahorro] = field(default_factory=list)
    cuotas: int = 0
    genericas: bool = False  # incluye promos genéricas: verificar adhesión del local
    promo_cuotas: Optional[Promo] = None

    def etiqueta(self) -> str:
        """Describe el medio de pago según lo que las promos realmente exigen."""
        exigentes = [a.promo for a in self.detalle] + ([self.promo_cuotas] if self.promo_cuotas else [])
        exige_tarjeta = any(p.emisores or p.redes or p.tipos_tarjeta or p.segmentos for p in exigentes)
        bill = self.opcion.billetera
        clubes = sorted({m for a in self.detalle for m in a.promo.membresias})
        if exige_tarjeta:
            base = self.opcion.etiqueta()
        elif bill:
            base = BILLETERA_NOMBRE.get(bill, bill.title())
            if bill == "modo":
                base += " (cualquier banco adherido)"
        else:
            base = "cualquier medio de pago"
        if clubes:
            base += " + credencial " + " o ".join(NOMBRES.get(c, c) for c in clubes)
        return base

    @property
    def datos_incompletos(self) -> bool:
        return any(not (a.promo.verificada or a.promo.demo) for a in self.detalle)

    def porcentaje_efectivo(self, monto: float) -> float:
        return 100 * self.ahorro_total / monto if monto else 0.0


def mejor_forma_de_pago(promos: Iterable[Promo], *, comercio: str, monto: Optional[float], perfil: Perfil,
                        fecha: Optional[date] = None, rubro: Optional[str] = None,
                        topes_usados: Optional[dict[str, float]] = None, top: int = 3) -> list[Recomendacion]:
    """Ranking de medios de pago del usuario para una compra concreta.

    Regla de combinación (conservadora): se toma lo mejor entre
      A) la mejor promo individual, y
      B) la suma de las promos marcadas explícitamente como acumulables.
    Si `acumulable` no está informado, se asume que NO acumula.
    Sin `monto` (el usuario no dijo cuánto gasta) se rankea por % y `ahorro_total` es ese %.
    """
    sin_monto = monto is None
    monto = 100.0 if sin_monto else monto
    fecha = fecha or date.today()
    topes_usados = topes_usados or {}
    candidatas = buscar(promos, comercio=comercio, rubro=rubro, fecha=fecha, limite=10_000)
    recs: list[Recomendacion] = []
    for op in opciones_de_perfil(perfil):
        aplicables = [p for p in candidatas if aplica(p, op, perfil)]
        if not aplicables:
            continue
        ahorros = [ahorro_de(p, monto, 0.0 if sin_monto else topes_usados.get(p.id, 0.0), ignorar_minimo=sin_monto)
                   for p in aplicables]
        from .alcance import describir
        # entre promos del mismo medio, primero las que valen para la compra en general (no "30% en lubricantes")
        mejor = max(ahorros, key=lambda a: (describir(a.promo)["destacable"], a.monto))
        acum = [a for a in ahorros if a.promo.acumulable is True and a.monto > 0]
        if sum(a.monto for a in acum) > mejor.monto:
            elegidas, total = acum, sum(a.monto for a in acum)
        else:
            elegidas, total = ([mejor] if mejor.monto > 0 else []), mejor.monto
        p_cuotas = max(aplicables, key=lambda p: p.cuotas_sin_interes or 0)
        cuotas = p_cuotas.cuotas_sin_interes or 0
        if not elegidas and cuotas == 0:
            continue
        genericas = any(match_comercio(a.promo, comercio)[1] for a in elegidas)
        recs.append(Recomendacion(op, total, elegidas, cuotas, genericas, p_cuotas if cuotas else None))
    # dedupe: si pagar "directo" y "vía billetera" dan lo mismo, preferir directo
    from .alcance import describir as _d
    recs.sort(key=lambda r: (not all(_d(a.promo)["destacable"] for a in r.detalle),
                             -round(r.ahorro_total, 2), -r.cuotas, r.opcion.billetera is not None))
    vistos, unicas = set(), []
    for r in recs:
        clave = (round(r.ahorro_total, 2), r.cuotas, tuple(sorted(a.promo.id for a in r.detalle)))
        # misma tarjeta, mismo ahorro y mismas cuotas: pagar directo o vía billetera es indistinto -> mostrar una
        clave_tarjeta = (r.opcion.instrumento.etiqueta() if r.opcion.instrumento else r.etiqueta(),
                         round(r.ahorro_total, 2), r.cuotas)
        if clave in vistos or clave_tarjeta in vistos:
            continue
        vistos.update({clave, clave_tarjeta})
        unicas.append(r)
    return unicas[:top]
