"""Chat de Codito.

El LLM interpreta la pregunta y llama herramientas del motor; nunca calcula
ahorros por su cuenta. Si no hay API key configurada, cae a un intérprete
por reglas (modo offline) para poder demoear y testear sin costo.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta
from typing import Optional

from . import engine
from .engine import norm
from .schema import DIAS, Perfil, Promo, Rubro


SYSTEM = """Sos Codito, un asistente argentino que ayuda a ahorrar con promociones de bancos,
billeteras y clubes de beneficios (Clarín 365, Club La Nación, SportClub, etc.).
Hoy es {hoy} ({dia}). Hablás en español rioplatense, breve y concreto.

Reglas:
- Si no encontrás una promo, decí "no encontré en lo que relevamos" y sugerí verificar en la app del banco: NUNCA afirmes que un banco no tiene descuentos (nuestra cobertura no es total).
- Si una promo trae "sobre" (p.ej. "en la suscripción · 3 meses", "en productos seleccionados", "solo primera compra") o "hasta": true, decilo SIEMPRE junto al porcentaje ("90% en la suscripción a Rappi Pro por 3 meses", "hasta 30%"): nunca lo presentes como un descuento en todas las compras.
- Para cualquier dato de promos o ahorro, USÁ las herramientas. No inventes promos, topes ni porcentajes.
- Si el usuario nombra un comercio, usá mejor_forma_de_pago. Si no dice cuánto gasta, NO inventes un monto:
  respondé con el % y el tope, y explicá hasta qué compra rinde ("tope $15.000: conviene hasta compras de $75.000").
- Convertí "hoy", "mañana", "el jueves" a fecha ISO.
- Siempre decí con qué pagar, el beneficio, el tope (o que no está informado), los días y el link de la promo.
- Formato: frases cortas, **negrita** solo para el medio de pago y el %; listas con "- ". Sin títulos ni tablas.
- La app muestra debajo de tu respuesta tarjetas con el detalle de cada promo (días, tope, link). No repitas
  listas largas: respondé en 2 a 4 líneas con la recomendación principal y la letra chica que importa.
- Si una promo dice "tope no informado" o es genérica ("supermercados adheridos"), avisá que hay que verificar.
- Si una promo es demo=true, aclarás que es un dato de prueba.
- Si no hay promos para el perfil, decilo y sugerí qué tarjeta/club sí tendría beneficio.
- No des consejos financieros generales (inflación, inversiones, endeudamiento): solo promos y cuotas.
- No inventes filtros: usá "emisor", "billetera" o "membresia" solo si el usuario los nombró.
- Si el usuario nombra un club, prepaga, banco o billetera ("¿qué descuentos tengo con OSDE?", "¿qué hay con Galicia?"),
  la pregunta es sobre ESE: buscá con ese filtro aunque no esté en su billetera, y NUNCA respondas sobre otras tarjetas suyas.
- Si "opciones" viene vacío pero hay "otras", NO digas solo "no encontré": decí que con sus medios de pago no hay,
  y contá qué promo existe y qué necesita para usarla (campo "requisito"), p. ej. "25% en Norimoto, solo Galicia Éminent".
- Si no está claro de qué club, banco o comercio habla, hacé UNA pregunta corta para confirmar antes de responder.
- Usá SOLO los datos de cada promo. Si "dias" dice "días a confirmar", no digas "todos los días"; si no hay tope, decí
  "tope no informado" (no expliques cómo se aplica). Si hay "compra_minima" o "condiciones" relevantes (app, NFC, online),
  decilas en una línea.
- "visto" es cuándo CONFIRMAMOS la promo, no desde cuándo vale: no lo presentes como vigencia. Fechas en formato 20/12.
- Si preguntan "cuándo", empezá por el día que conviene ("Los lunes, con Ualá Mastercard: 10%...").
- Nunca muestres ids internos (personalpay, clublanacion): usá el nombre (Personal Pay, Club La Nación).
Perfil del usuario: {perfil}
"""

TOOLS = [
    {"type": "function", "function": {
        "name": "mejor_forma_de_pago",
        "description": "Ranking de con qué tarjeta/billetera del usuario conviene pagar una compra concreta.",
        "parameters": {"type": "object", "properties": {
            "comercio": {"type": "string", "description": "Ej: Coto, YPF, Farmacity"},
            "monto": {"type": "number", "description": "Monto de la compra en ARS. Omitilo si el usuario no lo dijo."},
            "fecha": {"type": "string", "description": "YYYY-MM-DD"},
            "rubro": {"type": "string", "enum": [r.value for r in Rubro]}},
            "required": ["comercio"]}}},
    {"type": "function", "function": {
        "name": "buscar_promos",
        "description": "Lista promos vigentes por comercio y/o rubro para una fecha.",
        "parameters": {"type": "object", "properties": {
            "comercio": {"type": "string"},
            "rubro": {"type": "string", "enum": [r.value for r in Rubro],
                      "description": "Rubro exacto. Cine/teatro -> entretenimiento; nafta -> combustible; ropa -> indumentaria."},
            "fecha": {"type": "string", "description": "YYYY-MM-DD"},
            "solo_mias": {"type": "boolean", "description": "Solo las que el usuario puede usar con su perfil"},
            "membresia": {"type": "string", "description": "Filtrar por club: clarin365, clublanacion, sportclub, osde, swissmedical, aca, ..."},
            "emisor": {"type": "string", "description": "Filtrar por banco: galicia, nacion, naranjax, ..."},
            "billetera": {"type": "string", "description": "Filtrar por billetera: modo, mercadopago, cuentadni"}}}}},
]


# ---------------------------------------------------------------- herramientas
def _fecha(s: Optional[str]) -> date:
    try:
        return date.fromisoformat(s) if s else date.today()
    except ValueError:
        return date.today()


def _slug(comercio: str) -> Optional[str]:
    from .ingest.normalize import slugify
    n = engine.norm(comercio or "")
    return None if (len(n) < 3 or n in engine.GENERICOS or "adherid" in n or len(n) > 40) else (slugify(comercio) or None)


def _alcance(p: Promo) -> dict:
    from .alcance import describir
    return describir(p)


def promo_a_dict(p: Promo) -> dict:
    return {"id": p.id, "titulo": p.titulo, "comercio": p.comercio, "rubro": p.rubro.value,
            "tipo": p.tipo.value, "porcentaje": p.porcentaje, "cuotas": p.cuotas_sin_interes,
            "dias": p.dias_texto(), "tope": p.tope_monto, "tope_periodo": p.tope_periodo.value if p.tope_periodo else None,
            "requiere": {k: v for k, v in {"bancos": p.emisores, "redes": p.redes, "tipo_tarjeta": p.tipos_tarjeta,
                                           "billetera": p.billeteras, "membresia": p.membresias,
                                           "zonas": p.zonas}.items() if v},
            "vigencia_hasta": str(p.vigencia_hasta) if p.vigencia_hasta else None,
            "rinde_hasta": round(engine.rinde_hasta(p)) if engine.rinde_hasta(p) else None,
            **_alcance(p),
            "compra_minima": p.compra_minima,
            "condiciones": (p.condiciones or "")[:220] or None,
            "fuente": p.fuente, "slug": _slug(p.comercio), "visto": str(p.visto) if p.visto else None,
            "url": p.url, "verificada": p.verificada, "demo": p.demo}


def tool_mejor_forma_de_pago(promos, perfil: Perfil, comercio: str, monto: Optional[float] = None,
                             fecha: Optional[str] = None, rubro: Optional[str] = None) -> dict:
    if rubro and rubro not in {r.value for r in Rubro}:
        rubro = None
    m = float(monto) if monto else None
    recs = engine.mejor_forma_de_pago(promos, comercio=comercio, monto=m, perfil=perfil,
                                      fecha=_fecha(fecha), rubro=rubro)
    return {"tipo": "pago", "comercio": comercio, "monto": m, "fecha": str(_fecha(fecha)), "opciones": [{
        "pagar_con": r.etiqueta(),
        "ahorro": round(r.ahorro_total) if m else None,
        "porcentaje_efectivo": round(r.porcentaje_efectivo(m), 1) if m else round(r.ahorro_total, 1),
        "cuotas_sin_interes": r.cuotas or None,
        "verificar_adhesion_del_local": r.genericas,
        "datos_incompletos": r.datos_incompletos,
        "promos": [{**promo_a_dict(a.promo), "ahorro": round(a.monto) if m else None,
                    "nota": a.nota if m else ("" if a.promo.tope_monto or a.promo.verificada else "tope no informado")}
                   for a in r.detalle],
    } for r in recs]}


def tool_buscar_promos(promos, perfil: Perfil, comercio: str = "", rubro: Optional[str] = None,
                       fecha: Optional[str] = None, solo_mias: bool = False,
                       membresia: Optional[str] = None, emisor: Optional[str] = None,
                       billetera: Optional[str] = None) -> dict:
    if rubro and rubro not in {r.value for r in Rubro}:
        rubro = RUBRO_ALIAS.get(norm(rubro).rstrip("s"), RUBRO_ALIAS.get(norm(rubro)))
    if membresia or emisor or billetera:
        m, e, b = (norm(x or "").replace(" ", "") for x in (membresia, emisor, billetera))
        promos = [p for p in promos if (not m or m in p.membresias) and (not e or e in p.emisores + p.billeteras)
                  and (not b or b in p.billeteras)]
    res = engine.buscar(promos, comercio=comercio, rubro=rubro, fecha=_fecha(fecha), perfil=perfil,
                        solo_mias=solo_mias, limite=15)
    tiene = bool(perfil.instrumentos or perfil.billeteras or perfil.membresias)
    out = []
    for p in res:
        d = promo_a_dict(p)
        if tiene:  # con billetera cargada, cada promo dice si la puede usar (y van primero las que sí)
            d["para_vos"] = bool(engine.opciones_para(p, perfil))
        out.append(d)
    out.sort(key=lambda d: not d.get("para_vos", True))
    return {"tipo": "lista", "fecha": str(_fecha(fecha)), "promos": out}


def ejecutar_tool(nombre: str, args: dict, promos, perfil: Perfil) -> dict:
    if nombre == "mejor_forma_de_pago":
        return tool_mejor_forma_de_pago(promos, perfil, **args)
    if nombre == "buscar_promos":
        return tool_buscar_promos(promos, perfil, **args)
    return {"error": f"herramienta desconocida {nombre}"}


# ---------------------------------------------------------------- chat con LLM
def hay_llm() -> bool:
    return any(os.environ.get(k) for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY",
                                           "GROQ_API_KEY", "OPENROUTER_API_KEY", "VERTEXAI_PROJECT",
                                           "LITELLM_PROXY_API_BASE", "OPENAI_API_BASE"))


_CACHE: dict[str, tuple[float, dict]] = {}
CACHE_SEG = 600


NOMBRE_BILLETERA = {"modo": "MODO", "mercadopago": "Mercado Pago", "cuentadni": "Cuenta DNI", "personalpay": "Personal Pay",
                    "naranjax": "Naranja X", "uala": "Ualá", "yoy": "YOY"}


def _nombre(x: str) -> str:
    return NOMBRE_BILLETERA.get(x) or engine.NOMBRES.get(x) or x.replace("_", " ").title()


def perfil_legible(perfil: Perfil) -> str:
    """La billetera del usuario en criollo ("Galicia Visa crédito; Mercado Pago; Club: SportClub"), sin ids internos."""
    tarjetas = [" ".join(x for x in (_nombre(i.emisor), (i.red or "").title(),
                                     {"credito": "crédito", "debito": "débito"}.get(i.tipo or "", i.tipo or "")) if x)
                for i in perfil.instrumentos]
    partes = [("Tarjetas: " + "; ".join(tarjetas)) if tarjetas else "",
              ("Billeteras: " + ", ".join(_nombre(b) for b in perfil.billeteras)) if perfil.billeteras else "",
              ("Clubes y membresías: " + ", ".join(_nombre(m) for m in perfil.membresias)) if perfil.membresias else "",
              ("Segmentos: " + ", ".join(perfil.segmentos)) if getattr(perfil, "segmentos", None) else ""]
    return ". ".join(x for x in partes if x) or "sin cargar (no sabemos qué tarjetas tiene)"


# "ya actualicé la billetera, corré de nuevo": repetir la última pregunta con la billetera nueva
_REPETIR = re.compile(r"\b(de nuevo|devuelta|de vuelta|otra vez|nuevamente|volv[eé] a (preguntar|correr|buscar)|"
                      r"corr[eéi]\w* (de nuevo|devuelta|de vuelta|otra vez|la consulta)|repet[ií]\w*|actualic[eé])\b", re.I)


def _pregunta_a_repetir(mensajes: list[dict], promos, hoy) -> Optional[str]:
    ultimo = mensajes[-1]["content"]
    if len(mensajes) < 2 or not _REPETIR.search(norm(ultimo) + " " + ultimo.lower()):
        return None
    q = interpretar(ultimo, promos, hoy)
    if q["comercio"] or q["rubro"]:
        return None  # trae una pregunta nueva
    for m in reversed(mensajes[:-1]):
        if m.get("role") == "user" and not _REPETIR.search(m["content"].lower()):
            return m["content"]
    return None


def responder(mensajes: list[dict], promos: list[Promo], perfil: Perfil, hoy: Optional[date] = None) -> dict:
    """mensajes: historial [{role, content}]. Devuelve {respuesta, herramientas, modo, datos}.

    Velocidad: si la pregunta es directa (un comercio o un rubro), el motor arma la respuesta sin IA y la IA solo
    la redacta en UNA llamada (antes eran 2-3). Si la IA falla o tarda, se responde igual con el motor: nunca 500.
    Las preguntas idénticas (misma billetera, mismo día) se sirven de una caché de 10 minutos.
    """
    import hashlib
    import time
    hoy = hoy or date.today()
    if (previa := _pregunta_a_repetir(mensajes, promos, hoy)):
        mensajes = [{"role": "user", "content": previa}]  # misma pregunta, billetera actualizada
    ultimo = mensajes[-1]["content"]
    clave = None
    if len(mensajes) == 1:
        clave = hashlib.sha1(f"{hoy}|{norm(ultimo)}|{perfil.model_dump_json(exclude={'favoritos', 'aviso_semanal'})}"
                             .encode()).hexdigest()
        hit = _CACHE.get(clave)
        if hit and time.time() - hit[0] < CACHE_SEG:
            return hit[1]
    offline = None
    q = interpretar(ultimo, promos, hoy)
    if q["comercio"] or q["rubro"] or q.get("membresia") or q.get("emisor"):
        offline = responder_offline(ultimo, promos, perfil, hoy)
    if not hay_llm():
        res = offline or responder_offline(ultimo, promos, perfil, hoy)
    else:
        try:
            res = _con_llm(mensajes, promos, perfil, hoy, offline)
        except Exception as e:  # cuota, red, timeout: la respuesta del motor alcanza
            print(f"chat: IA no disponible, respondo con el motor ({str(e)[:160]})", flush=True)
            res = offline or responder_offline(ultimo, promos, perfil, hoy)
    if clave:
        if len(_CACHE) > 500:
            _CACHE.clear()
        _CACHE[clave] = (time.time(), res)
    return res


def _con_llm(mensajes, promos, perfil, hoy, offline: Optional[dict]) -> dict:
    from .llm import completion
    sistema = {"role": "system", "content": SYSTEM.format(hoy=hoy.isoformat(), dia=DIAS[hoy.weekday()],
                                                          perfil=perfil_legible(perfil))}
    if offline and offline.get("datos") is not None and len(mensajes) <= 2:
        # camino rápido: los datos ya los calculó el motor; la IA solo redacta (1 llamada, sin herramientas)
        foco = offline["herramientas"][0]["args"]
        ent = foco.get("membresia") or foco.get("emisor") or foco.get("billetera")
        nota = (f" La pregunta es sobre {engine.NOMBRES.get(ent, ent)}: respondé sobre esas promos, no sobre la billetera del usuario."
                if ent else "")
        contexto = {"role": "system", "content": "Resultado de la herramienta " + offline["herramientas"][0]["nombre"]
                    + " (usalo; no inventes nada fuera de esto)." + nota + "\n" + json.dumps(offline["datos"], ensure_ascii=False)[:12000]}
        r = completion("CODITO_CHAT_MODEL", messages=[sistema] + mensajes + [contexto], temperature=0.2,
                       max_tokens=500, timeout=6)
        txt = (r.choices[0].message.content or "").strip()
        if txt:
            return {"respuesta": txt, "herramientas": offline["herramientas"], "modo": "llm-rapido", "datos": offline["datos"]}
    msgs = [sistema] + mensajes
    usadas, datos = [], None
    for _ in range(4):
        r = completion("CODITO_CHAT_MODEL", messages=msgs, tools=TOOLS, temperature=0.2, max_tokens=1200, timeout=15)
        m = r.choices[0].message
        if not m.tool_calls:
            return {"respuesta": m.content, "herramientas": usadas, "modo": "llm", "datos": datos}
        msgs.append(m.model_dump())
        for tc in m.tool_calls:
            args = json.loads(tc.function.arguments or "{}")
            out = ejecutar_tool(tc.function.name, args, promos, perfil)
            if out.get("opciones") or out.get("promos") or datos is None:
                datos = out
            usadas.append({"nombre": tc.function.name, "args": args})
            msgs.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(out, ensure_ascii=False)})
    if offline:
        return offline
    return {"respuesta": "No pude cerrar la respuesta, probá reformular.", "herramientas": usadas, "modo": "llm"}


# ---------------------------------------------------------------- modo offline
DIA_ALIAS = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6}
RUBRO_ALIAS = {"super": "supermercados", "supermercado": "supermercados", "mayorista": "supermercados",
               "nafta": "combustible", "combustible": "combustible", "cargar": "combustible", "gasoil": "combustible",
               "farmacia": "farmacias", "perfumeria": "farmacias", "resto": "gastronomia", "restaurante": "gastronomia",
               "restaurant": "gastronomia", "comer": "gastronomia", "cafe": "gastronomia", "helado": "gastronomia",
               "delivery": "gastronomia", "cine": "entretenimiento", "teatro": "entretenimiento", "recital": "entretenimiento",
               "entradas": "entretenimiento", "zapatillas": "deportes", "gimnasio": "deportes", "gym": "deportes",
               "ropa": "indumentaria", "remera": "indumentaria", "jean": "indumentaria", "viaje": "turismo",
               "hotel": "turismo", "vuelo": "turismo", "pasaje": "turismo", "electro": "electro", "celular": "electro",
               "heladera": "electro", "tele": "electro", "juguete": "jugueterias_librerias", "libro": "jugueterias_librerias",
               "libreria": "jugueterias_librerias", "mascota": "mascotas", "veterinaria": "mascotas",
               "colectivo": "transporte", "subte": "transporte", "peaje": "transporte", "chino": "supermercados", "almacen": "supermercados", "verduleria": "supermercados", "carniceria": "supermercados",
               "dietetica": "supermercados", "hiper": "supermercados", "changuito": "supermercados", "compras": "supermercados",
               "estacion": "combustible", "servicio": "combustible", "gnc": "combustible", "ypf": "combustible",
               "remedios": "farmacias", "medicamentos": "farmacias", "maquillaje": "farmacias",
               "cena": "gastronomia", "almuerzo": "gastronomia", "pizza": "gastronomia", "hamburguesa": "gastronomia", "birra": "gastronomia",
               "cerveza": "gastronomia", "bar": "gastronomia", "parrilla": "gastronomia", "sushi": "gastronomia", "merienda": "gastronomia",
               "pedidosya": "gastronomia", "rappi": "gastronomia", "show": "entretenimiento", "streaming": "entretenimiento",
               "zapatilla": "deportes", "running": "deportes", "bici": "deportes", "zapato": "indumentaria", "campera": "indumentaria",
               "vacaciones": "turismo", "hospedaje": "turismo", "micro": "turismo", "auto": "transporte", "uber": "transporte",
               "cabify": "transporte", "taxi": "transporte", "notebook": "electro", "compu": "electro", "aire": "electro",
               "lavarropas": "electro", "colegio": "jugueterias_librerias", "utiles": "jugueterias_librerias", "regalo": "jugueterias_librerias",
               "perro": "mascotas", "gato": "mascotas", "alimento balanceado": "mascotas"}
MEMBRESIA_ALIAS = {"clarin": "clarin365", "365": "clarin365", "la nacion": "clublanacion", "club lanacion": "clublanacion",
                   "sportclub": "sportclub", "sport club": "sportclub", "osde": "osde", "swiss medical": "swissmedical",
                   "swiss": "swissmedical", "galeno": "galeno", "medife": "medife", "omint": "omint", "aca": "aca",
                   "automovil club": "aca", "personal": "clubpersonal", "movistar": "movistarclub", "claro": "claroclub"}


EMISOR_ALIAS = {"galicia": "galicia", "santander": "santander", "bbva": "bbva", "frances": "bbva", "macro": "macro",
                "banco nacion": "nacion", "bna": "nacion", "nacion": "nacion", "banco provincia": "provincia", "bapro": "provincia",
                "icbc": "icbc", "supervielle": "supervielle", "patagonia": "patagonia", "credicoop": "credicoop",
                "banco ciudad": "ciudad", "comafi": "comafi", "hipotecario": "hipotecario", "brubank": "brubank",
                "uala": "uala", "naranja x": "naranjax", "naranjax": "naranjax", "naranja": "naranjax", "columbia": "columbia",
                "mercado pago": "mercadopago", "mercadopago": "mercadopago", "modo": "modo", "cuenta dni": "cuentadni",
                "yoy": "yoy"}
BILLETERAS = {"mercadopago", "modo", "cuentadni"}
# palabras que también son de uso común: solo cuentan como club/banco con contexto ("club personal", "con ACA")
AMBIGUAS = {"aca": r"\b(automovil club|club aca|con (el )?aca|del aca|socio del aca)\b",
            "personal": r"\b(club personal|con personal|de personal|personal pay)\b",
            "claro": r"\b(claro club|club claro|con claro|de claro)\b",
            "nacion": r"\b(banco( de la)? nacion|con nacion|tarjeta nacion|semana nacion)\b",
            "naranja": r"\b(con naranja|tarjeta naranja|naranja x)\b",
            "modo": r"\b(con modo|app modo|en modo|pagando con modo|de modo|modo\s*$)\b",
            "macro": r"\b(con macro|banco macro|de macro|tarjeta macro|macro\s*$)\b"}


def _menciona(alias: str, t: str) -> bool:
    if not re.search(rf"\b{alias}\b", t):
        return False
    guarda = AMBIGUAS.get(alias)
    return bool(re.search(guarda, t)) if guarda else True


def interpretar(texto: str, promos: list[Promo], hoy: date) -> dict:
    t = norm(texto)
    fecha = hoy
    if "manana" in t:
        fecha = hoy + timedelta(days=1)
    for nombre, wd in DIA_ALIAS.items():
        if re.search(rf"\b{nombre}\b", t):
            fecha = hoy + timedelta(days=(wd - hoy.weekday()) % 7)
    monto = None
    t_monto = re.sub(r"\b(clarin\s*)?365\b", " ", t)  # "Clarín 365" no es un monto
    m = re.search(r"\$?\s*(\d{1,3}(?:[.\s]\d{3})+|\d+)\s*(k|mil|lucas)?\b", t_monto)
    if m:
        monto = float(re.sub(r"[.\s]", "", m.group(1))) * (1000 if m.group(2) else 1)
        if monto < 100:  # "en 3 cuotas", etc.
            monto = None
    t_ent = re.sub(r"\bclub (la )?nacion\b|\bla nacion\b(?! banco)", "club lanacion", t) if "banco" not in t else t
    membresia = next((v for k, v in MEMBRESIA_ALIAS.items() if _menciona(k, t_ent)), None)
    emisor = None if membresia == "clublanacion" and "banco" not in t else \
        next((v for k, v in sorted(EMISOR_ALIAS.items(), key=lambda kv: -len(kv[0])) if _menciona(k, t)), None)
    conocidos = {norm(p.comercio) for p in promos} | set(engine.COMERCIO_RUBRO)
    conocidos -= engine.GENERICOS
    if membresia or emisor:  # "tengo sportclub / qué hay con Galicia" -> el club o banco no es el comercio
        conocidos = {c for c in conocidos if c.replace(" ", "") not in (membresia, emisor, "sportclub", "clarin365")
                     and c not in EMISOR_ALIAS and c not in MEMBRESIA_ALIAS}
    conocidos = {c for c in conocidos if c not in AMBIGUAS or _menciona(c, t)}  # "por acá", "claro que…"
    tc = " " + t + " "
    comercio = next((c for c in sorted(conocidos, key=len, reverse=True)
                     if len(c) >= 3 and (re.search(rf"\b{re.escape(c)}\b", t)
                                         or (len(c) >= 6 and c.replace(" ", "") in tc.replace(" ", "")))), "")
    rubro = next((v for k, v in RUBRO_ALIAS.items() if re.search(rf"\b{k}(s|es)?\b", t)), None)
    return {"fecha": fecha, "monto": monto, "comercio": comercio, "rubro": None if comercio else rubro,
            "membresia": membresia, "emisor": emisor}


def _pesos(x: float) -> str:
    return "$" + f"{x:,.0f}".replace(",", ".")


SEGMENTO_NOMBRE = {"eminent": "Éminent", "sorpresa": "Sorpresa Santander", "select": "Select", "selecta": "Selecta",
                   "black": "Black", "plus": "Plus"}


def requisito(p: Promo) -> str:
    """Qué hace falta para usar una promo, en criollo: 'Galicia Éminent, Visa crédito'."""
    quien = [engine.NOMBRES.get(x, x.title()) for x in p.emisores + p.membresias]
    quien += [SEGMENTO_NOMBRE.get(s, s.title()) for s in p.segmentos]
    tarjeta = " ".join(x for x in (" o ".join(r.title() for r in p.redes),
                                    " o ".join({"credito": "crédito", "debito": "débito"}.get(t, t) for t in p.tipos_tarjeta)) if x)
    pago = ("pagando con " + " o ".join({"modo": "MODO", "mercadopago": "Mercado Pago", "cuentadni": "Cuenta DNI"}.get(b, b)
                                        for b in p.billeteras)) if p.billeteras else ""
    return ", ".join(x for x in (" ".join(quien), tarjeta, pago) if x) or "ver condiciones"


def responder_offline(texto: str, promos: list[Promo], perfil: Perfil, hoy: date) -> dict:
    q = interpretar(texto, promos, hoy)
    dia = DIAS[q["fecha"].weekday()]
    ent = q.get("membresia") or q.get("emisor")
    if q["comercio"] and not ent:
        monto = q["monto"]
        out = tool_mejor_forma_de_pago(promos, perfil, q["comercio"], monto, str(q["fecha"]))
        tool = {"nombre": "mejor_forma_de_pago", "args": {"comercio": q["comercio"], "monto": monto, "fecha": str(q["fecha"])}}
        if not out["opciones"]:
            otras = [p for p in engine.buscar(promos, comercio=q["comercio"], fecha=q["fecha"], limite=10)
                     if not p.zonas or "caba" in p.zonas or "buenos aires" in p.zonas][:3]
            nombre = otras[0].comercio if otras else q["comercio"].title()
            out["otras"] = [{**promo_a_dict(p), "requisito": requisito(p)} for p in otras]
            if otras:
                txt = (f"Con tus medios de pago no hay promo en **{nombre}** el {dia}, pero existe: "
                       + "; ".join(f"**{p.titulo}** (necesitás {requisito(p)})" for p in otras) + ".")
            else:
                txt = f"No encontré promos en {nombre} el {dia} en lo que relevamos."
            return {"respuesta": txt, "herramientas": [tool], "modo": "offline", "datos": out}
        nombre = next((pr["comercio"] for o in out["opciones"] for pr in o["promos"]
                       if norm(pr["comercio"]) == q["comercio"]),
                      q["comercio"].upper() if len(q["comercio"]) <= 4 else q["comercio"].title())
        lineas = [f"Para {_pesos(monto)} en **{nombre}** el {dia}:" if monto else f"En **{nombre}** el {dia}:"]
        for i, o in enumerate(out["opciones"], 1):
            extra = []
            if o["cuotas_sin_interes"]:
                extra.append(f"{o['cuotas_sin_interes']} cuotas sin interés")
            for pr in o["promos"]:
                if pr["nota"]:
                    extra.append(pr["nota"])
            if o["verificar_adhesion_del_local"]:
                extra.append("promo genérica: verificá que el local adhiera")
            if any(pr["demo"] for pr in o["promos"]):
                extra.append("dato de prueba")
            if monto and o["ahorro"] > 0:
                cab = f"ahorrás **{_pesos(o['ahorro'])}** ({o['porcentaje_efectivo']:g}%)"
            elif not monto and o["porcentaje_efectivo"] > 0:
                cab = f"**{o['porcentaje_efectivo']:g}%**"
                for pr in o["promos"]:
                    if pr.get("tope"):
                        extra.insert(0, f"tope {_pesos(pr['tope'])}"
                                        + (f" por {pr['tope_periodo']}" if pr.get("tope_periodo") else "")
                                        + (f", rinde hasta compras de {_pesos(pr['rinde_hasta'])}" if pr.get("rinde_hasta") else ""))
                    if pr["dias"] not in ("todos los días", "días a confirmar"):
                        extra.insert(0, pr["dias"])
            else:
                cab = extra.pop(0) if extra else "beneficio sin descuento directo"
            lineas.append(f"{i}. **{o['pagar_con']}**: {cab}" + (f" — {'; '.join(extra)}" if extra else ""))
        return {"respuesta": "\n".join(lineas), "herramientas": [tool], "modo": "offline", "datos": out}
    args = {"comercio": q["comercio"], "rubro": q["rubro"], "fecha": str(q["fecha"]), "solo_mias": not ent,
            "membresia": q.get("membresia"),
            "emisor": q.get("emisor") if q.get("emisor") not in BILLETERAS else None,
            "billetera": q.get("emisor") if q.get("emisor") in BILLETERAS else None}
    args = {k: v for k, v in args.items() if v not in (None, "")} | {"solo_mias": not ent}
    out = tool_buscar_promos(promos, perfil, **args)
    tool = {"nombre": "buscar_promos", "args": args}
    if not out["promos"]:
        if ent:
            nom = engine.NOMBRES.get(ent, {"modo": "MODO", "mercadopago": "Mercado Pago", "cuentadni": "Cuenta DNI"}.get(ent, ent))
            return {"respuesta": f"No encontré promos de **{nom}**{' en ' + q['comercio'].title() if q['comercio'] else ''} "
                                 f"el {dia} en lo que relevamos. Verificá en su app: nuestra cobertura no es total.",
                    "herramientas": [tool], "modo": "offline", "datos": out}
        return {"respuesta": f"No encontré promos para eso el {dia}. Probá con el nombre de un comercio, por ejemplo: ¿qué hay en Coto?",
                "herramientas": [tool], "modo": "offline", "datos": out}
    club = engine.NOMBRES.get(ent or "", {"modo": "MODO", "mercadopago": "Mercado Pago", "cuentadni": "Cuenta DNI"}.get(ent or "", ""))
    rub = (" en " + q["rubro"].replace("_", " ")) if q["rubro"] else (" en " + q["comercio"].title() if q["comercio"] else "")
    top = out["promos"][0]
    ben0 = f"{top['porcentaje']:.0f}%" if top["porcentaje"] else (f"{top['cuotas']} cuotas sin interés" if top["cuotas"] else top["tipo"])
    resumen = (f"Encontré **{len(out['promos'])} promo{'s' if len(out['promos']) != 1 else ''}** {'con ' + club if club else 'para vos'}{rub} el {dia}. "
               f"La más alta: **{ben0} en {top['comercio']}**. Te las dejo abajo; tocá *Preguntar* en cualquiera para ver con qué pagar.")
    return {"respuesta": resumen, "herramientas": [tool], "modo": "offline", "datos": out}
