import json
from datetime import date
from pathlib import Path

import pytest

from codito import engine
from codito.chat import interpretar, responder_offline, tool_mejor_forma_de_pago
from codito.ingest.adapters.modo import parse_llms_txt
from codito.ingest.extract import extraer
from codito.schema import Instrumento, Perfil, Promo

ROOT = Path(__file__).resolve().parents[1]
MIE = date(2026, 12, 9)   # miércoles
JUE = date(2026, 12, 10)  # jueves


@pytest.fixture(scope="module")
def demo():
    data = json.loads((ROOT / "data" / "demo_promos.json").read_text())
    return [Promo.model_validate(p) for p in data["promos"]]


@pytest.fixture(scope="module")
def modo():
    snap = sorted((ROOT / "data" / "snapshots").glob("modo_llms_*.md"))[-1]
    return parse_llms_txt(snap.read_text())


def perfil(*ins, billeteras=(), membresias=()):
    return Perfil(instrumentos=[Instrumento(emisor=e, red=r, tipo=t) for e, r, t in ins],
                  billeteras=list(billeteras), membresias=list(membresias))


# ------------------------------------------------------------ adapter MODO
def test_modo_parsea_50(modo):
    assert len(modo) == 50
    assert all(p.billeteras == ["modo"] and not p.verificada for p in modo)


def test_modo_campos(modo):
    by = {p.id: p for p in modo}
    coto = by["modo:coto-noviembre26"]
    assert coto.porcentaje == 25 and coto.rubro.value == "supermercados" and str(coto.vigencia_hasta) == "2027-02-28"
    fravega = by["modo:9-fravega-icbc-jul26"]
    assert fravega.tipo.value == "cuotas" and fravega.cuotas_sin_interes == 9 and fravega.emisores == ["icbc"]
    assert by["modo:3-farmacity-bna-dic26"].emisores == ["nacion"]
    assert by["modo:30-corrientes-supermercados-ene26"].zonas == ["corrientes"]
    assert by["modo:combustibles-wico-nov26"].rubro.value == "combustible"


# ------------------------------------------------------------ motor
def test_vencida_no_aparece(demo):
    assert "demo:vencida" not in {p.id for p in engine.buscar(demo, comercio="coto", fecha=MIE)}


def test_dias(demo):
    ids_mie = {p.id for p in engine.buscar(demo, comercio="coto", fecha=MIE)}
    ids_jue = {p.id for p in engine.buscar(demo, comercio="coto", fecha=JUE)}
    assert "demo:galicia-coto-mie" in ids_mie and "demo:galicia-coto-mie" not in ids_jue


def test_tope_aplica(demo):
    p = next(x for x in demo if x.id == "demo:galicia-coto-mie")
    assert engine.ahorro_de(p, 100_000).monto == 20_000      # 30% = 30k, topeado a 20k
    assert engine.ahorro_de(p, 50_000).monto == 15_000
    assert engine.ahorro_de(p, 100_000, tope_usado=15_000).monto == 5_000


def test_compra_minima(demo):
    p = next(x for x in demo if x.id == "demo:uala-dia-min")
    assert engine.ahorro_de(p, 20_000).monto == 0
    assert engine.ahorro_de(p, 30_000).monto == 6_000


def test_requisitos_emisor_y_tipo(demo):
    # Galicia débito no califica para promo que pide crédito
    recs = engine.mejor_forma_de_pago(demo, comercio="coto", monto=100_000, fecha=MIE,
                                      perfil=perfil(("galicia", "visa", "debito")))
    assert all("demo:galicia-coto-mie" not in [a.promo.id for a in r.detalle] for r in recs)


def test_acumulables_se_suman(demo):
    # Santander vía MODO miércoles: 20% (tope 10k) + 15% (tope 8k), ambas acumulables = 18k
    recs = engine.mejor_forma_de_pago(demo, comercio="coto", monto=100_000, fecha=MIE,
                                      perfil=perfil(("santander", "visa", "debito"), billeteras=["modo"]))
    assert recs[0].ahorro_total == 18_000
    assert {a.promo.id for a in recs[0].detalle} == {"demo:santander-modo-coto", "demo:modo-coto"}
    assert "MODO" in recs[0].opcion.etiqueta()


def test_ranking_elige_mejor(demo):
    p = perfil(("galicia", "visa", "credito"), ("santander", "visa", "debito"), billeteras=["modo"])
    recs = engine.mejor_forma_de_pago(demo, comercio="coto", monto=100_000, fecha=MIE, perfil=p)
    assert recs[0].ahorro_total == 20_000 and recs[0].opcion.instrumento.emisor == "galicia"
    assert recs[0].opcion.billetera is None  # directo, no hace falta MODO


def test_membresia_generica(demo):
    # Clarín 365 en "Supermercados" los martes aplica a Coto como promo genérica
    martes = date(2026, 12, 8)
    recs = engine.mejor_forma_de_pago(demo, comercio="coto", monto=20_000, fecha=martes,
                                      perfil=perfil(membresias=["clarin365"]))
    assert recs and recs[0].ahorro_total == 3_000 and recs[0].genericas


def test_sin_membresia_no_aplica(demo):
    recs = engine.mejor_forma_de_pago(demo, comercio="showsport", monto=10_000, fecha=MIE, perfil=perfil())
    assert recs == []


def test_zona_excluye_otra_provincia(modo):
    p = perfil(("galicia", "visa", "credito"), billeteras=["modo"])
    recs = engine.mejor_forma_de_pago(modo, comercio="coto", monto=100_000, fecha=MIE, perfil=p)
    assert recs[0].detalle[0].promo.id == "modo:coto-noviembre26"   # no la de Corrientes
    assert recs[0].datos_incompletos


def test_cuotas_sin_ahorro(demo):
    recs = engine.mejor_forma_de_pago(demo, comercio="jumbo", monto=100_000, fecha=MIE,
                                      perfil=perfil(("galicia", "visa", "credito")))
    assert recs[0].ahorro_total == 0 and recs[0].cuotas == 6


# ------------------------------------------------------------ chat offline
def test_interpretar(demo):
    q = interpretar("cuánto me ahorro en Coto el miércoles con 80 mil", demo, date(2026, 12, 4))
    assert q["comercio"] == "coto" and q["monto"] == 80_000 and q["fecha"] == MIE
    q = interpretar("Jumbo mañana $120.000", demo, date(2026, 12, 4))
    assert q["comercio"] == "jumbo" and q["monto"] == 120_000 and q["fecha"] == date(2026, 12, 5)


def test_responder_offline(demo):
    r = responder_offline("Coto el miércoles 100 mil", demo,
                          perfil(("galicia", "visa", "credito")), date(2026, 12, 4))
    assert "Galicia" in r["respuesta"] and "$20.000" in r["respuesta"]


def test_tool_json_serializable(demo):
    out = tool_mejor_forma_de_pago(demo, perfil(("galicia", "visa", "credito")), "coto", 100_000, "2026-12-09")
    json.dumps(out)


# ------------------------------------------------------------ extractor LLM (con LLM falso)
def test_extractor_valida_y_mezcla_defaults():
    falso = lambda prompt: json.dumps({"promos": [
        {"titulo": "20% en Café X", "comercio": "Café X", "rubro": "gastronomia", "tipo": "descuento",
         "porcentaje": 20, "dias": [0, 1], "tope_monto": None},
        {"titulo": "roto", "comercio": "Y", "porcentaje": 250},  # inválida -> error, no rompe
    ]})
    promos, errores = extraer("texto", fuente="clarin365", url="https://x", defaults={"membresias": ["clarin365"]},
                              completion=falso)
    assert len(promos) == 1 and promos[0].membresias == ["clarin365"] and promos[0].id.startswith("clarin365:")
    assert len(errores) == 1


# ------------------------------------------------------------ loop de tool calling (LLM simulado)
def test_loop_llm_con_herramientas(demo, monkeypatch):
    """Pregunta abierta (sin comercio ni rubro claros): la IA usa herramientas en el loop."""
    import types
    import litellm
    from codito import chat
    chat._CACHE.clear()
    llamadas = []

    def fake_completion(model, messages, tools=None, **kw):  # noqa: ARG001
        llamadas.append(messages)
        if len(llamadas) == 1:
            tc = types.SimpleNamespace(id="t1", function=types.SimpleNamespace(
                name="mejor_forma_de_pago", arguments='{"comercio":"coto","monto":100000,"fecha":"2026-12-09"}'))
            msg = types.SimpleNamespace(tool_calls=[tc], content=None,
                                        model_dump=lambda: {"role": "assistant", "content": None, "tool_calls": []})
        else:
            assert messages[-1]["role"] == "tool" and '"ahorro": 20000' in messages[-1]["content"]
            msg = types.SimpleNamespace(tool_calls=None, content="Pagá con Galicia crédito: ahorrás $20.000.")
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("CODITO_MODEL", "anthropic/claude-sonnet-5-5")
    monkeypatch.setattr(litellm, "completion", fake_completion)
    r = chat.responder([{"role": "user", "content": "necesito gastar 100 mil el miércoles, qué me recomendás"}], demo,
                       perfil(("galicia", "visa", "credito")), date(2026, 12, 4))
    assert r["modo"] == "llm" and "Galicia" in r["respuesta"] and r["herramientas"][0]["nombre"] == "mejor_forma_de_pago"
    assert "miércoles" not in llamadas[0][0]["content"] and "viernes" in llamadas[0][0]["content"]


def test_camino_rapido_una_sola_llamada_y_fallback(demo, monkeypatch):
    import types
    import litellm
    from codito import chat
    chat._CACHE.clear()
    llamadas = []

    def fake_completion(model, messages, tools=None, **kw):  # noqa: ARG001
        llamadas.append(tools)
        assert tools is None and '"ahorro": 20000' in messages[-1]["content"]  # datos del motor ya incluidos
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(
            tool_calls=None, content="Pagá con Galicia crédito: ahorrás $20.000."))])

    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("CODITO_MODEL", "anthropic/claude-sonnet-5-5")
    monkeypatch.setattr(litellm, "completion", fake_completion)
    p = perfil(("galicia", "visa", "credito"))
    r = chat.responder([{"role": "user", "content": "Coto el miércoles 100 mil"}], demo, p, date(2026, 12, 4))
    assert r["modo"] == "llm-rapido" and len(llamadas) == 1 and r["datos"]["opciones"]
    chat.responder([{"role": "user", "content": "Coto el miércoles 100 mil"}], demo, p, date(2026, 12, 4))
    assert len(llamadas) == 1  # la segunda vez sale de la caché

    def roto(*a, **k):
        raise RuntimeError("Todos los modelos fallaron")
    monkeypatch.setattr(litellm, "completion", roto)
    chat._CACHE.clear()
    r = chat.responder([{"role": "user", "content": "Coto el miércoles 100 mil"}], demo, p, date(2026, 12, 4))
    assert r["modo"] == "offline" and "Coto" in r["respuesta"] or "COTO" in r["respuesta"]


# ------------------------------------------------------------ guardas del crawler
def test_guardas_crawler(tmp_path, monkeypatch, modo):
    from codito import store
    from codito.ingest import run

    con = store.connect(tmp_path / "t.db")
    store.upsert_fuente(con, "modo", modo)  # corrida anterior: 50
    f = {"id": "modo", "metodo": "llms_txt"}

    monkeypatch.setattr(run, "correr_fuente", lambda f, offline=False: modo[:10])   # cae 80%
    fila = run.correr(con, [f])[0]
    assert fila["estado"] == "conservada" and len(store.cargar(con)) == 50

    monkeypatch.setattr(run, "correr_fuente", lambda f, offline=False: [])          # 0 promos
    assert run.correr(con, [f])[0]["estado"] == "conservada"

    def roto(f, offline=False):
        raise TimeoutError("sitio caído")
    monkeypatch.setattr(run, "correr_fuente", roto)
    assert run.correr(con, [f])[0]["estado"] == "conservada" and len(store.cargar(con)) == 50

    monkeypatch.setattr(run, "correr_fuente", lambda f, offline=False: modo[:45])   # faltan 5
    fila = run.correr(con, [f])[0]
    assert fila["estado"] == "ok" and "-0" in fila["detalle"] and "5 en gracia" in fila["detalle"]
    assert len(store.cargar(con)) == 50          # primera falta: siguen activas
    fila = run.correr(con, [f])[0]               # segunda corrida sin ellas: baja
    assert "-5" in fila["detalle"] and len(store.cargar(con)) == 45


def test_exportar_importar_sin_demo(tmp_path, demo, modo):
    from codito import store
    from codito.ingest import run

    con = store.connect(tmp_path / "a.db")
    store.upsert_fuente(con, "modo", modo)
    store.upsert_fuente(con, "demo", demo)
    assert run.exportar(con, tmp_path / "p.json") == 50          # los sintéticos no se publican
    con2 = store.connect(tmp_path / "b.db")
    assert run.importar(con2, tmp_path / "p.json") == 50
    assert {p.id for p in store.cargar(con2)} == {p.id for p in modo}


def test_fallback_entre_proveedores(monkeypatch):
    import litellm
    from codito import llm
    probados = []

    def fake(model, **kw):
        probados.append(model)
        if model.startswith("gemini/"):
            raise Exception("429 RESOURCE_EXHAUSTED")
        return "ok"

    monkeypatch.setenv("CODITO_MODEL", "gemini/flash, groq/openai/gpt-oss-120b")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("GROQ_API_KEY", "x")
    monkeypatch.setattr(litellm, "completion", fake)
    assert llm.completion(messages=[]) == "ok" and probados == ["gemini/flash", "groq/openai/gpt-oss-120b"]


def test_modo_jsonld_y_bullets():
    from codito.ingest.adapters.modo import parse_jsonld, parse_llms_txt
    feed = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebSite", "name": "MODO"},
        {"@type": "ItemList", "numberOfItems": 2, "itemListElement": [
            {"@type": "ListItem", "position": 1, "item": {
                "@type": "Offer", "@id": "https://www.modo.com.ar/promos/jumbo-noviembre26",
                "url": "https://www.modo.com.ar/promos/jumbo-noviembre26", "name": "20% en Jumbo",
                "description": "20% de reintegro en Jumbo", "validFrom": "2026-10-23T03:00:00.000Z",
                "validThrough": "2027-03-29T02:59:59.999Z",
                "availableAtOrFrom": {"@type": "Place", "name": "Jumbo"}}},
            {"@type": "ListItem", "position": 2, "item": {
                "@type": "Offer", "url": "https://www.modo.com.ar/promos/9-fravega-icbc-jul26",
                "name": "9 CSI en Frávega", "description": "9 cuotas sin interés",
                "availableAtOrFrom": {"@type": "Place", "name": "Frávega"}}}]}]}
    ps = parse_jsonld(json.dumps(feed))
    assert [p.id for p in ps] == ["modo:jumbo-noviembre26", "modo:9-fravega-icbc-jul26"]
    assert ps[0].porcentaje == 20 and ps[0].tipo.value == "reintegro"
    assert str(ps[0].vigencia_hasta) == "2027-03-28" and str(ps[0].vigencia_desde) == "2026-10-23"  # hora AR
    assert ps[1].cuotas_sin_interes == 9 and ps[1].emisores == ["icbc"]

    txt = ("# MODO Promociones\n## Promociones destacadas\n"
           "- [25% en COTO](https://www.modo.com.ar/promos/coto-noviembre26): 25% reintegro · COTO · vigente hasta 2027-02-28\n")
    (p,) = parse_llms_txt(txt)
    assert p.comercio == "COTO" and p.porcentaje == 25 and str(p.vigencia_hasta) == "2027-02-28"


def test_falta_clave_se_reporta(monkeypatch):
    from codito import llm
    monkeypatch.setenv("CODITO_MODEL", "gemini/flash,groq/x")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "")
    with pytest.raises(RuntimeError, match="falta GEMINI_API_KEY.*falta GROQ_API_KEY"):
        llm.completion(messages=[])


def test_extractor_rescata_json_truncado_y_filtra():
    truncado = ('{"promos":[{"titulo":"Hasta 18 cuotas sin interés en COTO","comercio":"COTO","rubro":"supermercados"},'
                '{"titulo":"Tarjeta de crédito 100% gratis","comercio":"Banco","porcentaje":100},'
                '{"titulo":"20% en Café","comercio":"Café","porcen')
    promos, _ = extraer("x", fuente="galicia", url="u", completion=lambda p: truncado)
    assert [(p.comercio, p.cuotas_sin_interes) for p in promos] == [("COTO", 18)]


def test_dos_por_uno_cuenta_como_ahorro():
    p = Promo(id="x:cine", fuente="x", titulo="2x1 en Cinemark", comercio="Cinemark", tipo="2x1", emisores=["naranjax"])
    recs = engine.mejor_forma_de_pago([p], comercio="cinemark", monto=30_000, fecha=MIE,
                                      perfil=perfil(("naranjax", "visa", "credito")))
    assert recs and recs[0].ahorro_total == 15_000 and "2x1" in recs[0].detalle[0].nota


# ------------------------------------------------------------ regresiones de la batería de preguntas reales
def _p(**kw):
    base = dict(id="x:" + kw.get("comercio", "c").lower().replace(" ", ""), fuente="x", titulo=kw.get("comercio", "c"))
    return Promo(**{**base, **kw})


def test_match_comercio_tolerante():
    p = _p(comercio="Mc Donald's", porcentaje=20)
    for q in ("mc donalds", "McDonalds", "mcdonald's", "Mc Donald’s"):
        assert engine.match_comercio(p, q)[0], q
    assert engine.match_comercio(_p(comercio="ChangoMás", porcentaje=20), "chango mas")[0]
    assert not engine.match_comercio(_p(comercio="Dia", porcentaje=20), "diarco")[0]


def test_interpretar_clubes_y_365():
    ps = [_p(comercio="SportClub", porcentaje=10), _p(comercio="Garmin", porcentaje=35, membresias=["sportclub"])]
    q = interpretar("con clarin 365 donde tengo descuento", ps, date(2026, 12, 4))
    assert q["monto"] is None and q["membresia"] == "clarin365"
    q = interpretar("tengo sportclub que descuentos tengo", ps, date(2026, 12, 4))
    assert q["membresia"] == "sportclub" and q["comercio"] == ""
    q = interpretar("cine el sabado", ps, date(2026, 12, 4))
    assert q["rubro"] == "entretenimiento"


def test_listado_por_club_y_cuotas_sin_pesos_cero():
    ps = [_p(comercio="Garmin", porcentaje=35, membresias=["sportclub"]),
          _p(comercio="Megatone", tipo="cuotas", cuotas_sin_interes=18, emisores=["naranjax"])]
    r = responder_offline("tengo sportclub que descuentos tengo", ps, perfil(), date(2026, 12, 4))
    assert "Garmin" in r["respuesta"]
    r = responder_offline("Megatone 500000", ps, perfil(("naranjax", "visa", "credito")), date(2026, 12, 4))
    assert "18 cuotas" in r["respuesta"] and "$0" not in r["respuesta"]


def test_segmento_a_nivel_perfil():
    p = _p(comercio="Vea", porcentaje=25, emisores=["supervielle"], segmentos=["plan sueldo"])
    base = Perfil(instrumentos=[Instrumento(emisor="supervielle", red="visa", tipo="debito")])
    assert not engine.opciones_para(p, base)
    assert engine.opciones_para(p, base.model_copy(update={"segmentos": ["plan sueldo"]}))


def test_id_estable_aunque_cambie_el_titulo():
    a = lambda p: json.dumps({"promos": [{"titulo": "20% OFF en Garmin", "comercio": "Garmin", "porcentaje": 20}]})
    b = lambda p: json.dumps({"promos": [{"titulo": "Beneficio en Garmin: 20% de descuento", "comercio": "Garmin",
                                          "porcentaje": 20.0}]})
    (pa,), _ = extraer("x", fuente="sportclub", url="u", completion=a)
    (pb,), _ = extraer("x", fuente="sportclub", url="u", completion=b)
    assert pa.id == pb.id


def test_gracia_sobrevive_export_import_y_partes(tmp_path, monkeypatch, modo):
    from codito import store
    from codito.ingest import run
    monkeypatch.setattr(run, "fuentes", lambda: [{"id": "modo", "metodo": "llms_txt", "prioridad": "P0"}])
    con = store.connect(tmp_path / "a.db")
    store.upsert_fuente(con, "modo", modo)
    monkeypatch.setattr(run, "correr_fuente", lambda f, offline=False: modo[:45])
    run.correr(con, run.fuentes())                       # 5 en gracia
    run.exportar(con, tmp_path / "p.json")
    data = json.loads((tmp_path / "p.json").read_text())
    assert sum(1 for p in data["promos"] if p.get("_faltas") == 1) == 5

    # día siguiente, crawl paralelo: una parte por fuente y combinar
    run.guardar_parte(tmp_path / "partes" / "modo.json", run.fuentes()[0])
    con2 = store.connect(tmp_path / "b.db")
    run.importar(con2, tmp_path / "p.json")
    assert len(store.cargar(con2)) == 50
    (fila,) = run.combinar(con2, tmp_path / "partes")
    assert fila["estado"] == "ok" and len(store.cargar(con2)) == 45   # segunda falta -> baja

    # parte con error -> se conserva lo anterior
    (tmp_path / "partes" / "modo.json").write_text(json.dumps({"fuente": "modo", "ok": False, "error": "timeout", "promos": []}))
    (fila,) = run.combinar(con2, tmp_path / "partes")
    assert fila["estado"] == "conservada" and len(store.cargar(con2)) == 45


def test_detalle_enriquece_y_cachea(tmp_path, monkeypatch, modo):
    from codito.ingest import detalle
    monkeypatch.setattr(detalle, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(detalle, "PAUSA", 0)
    base = [p for p in modo if p.id == "modo:coto-noviembre26"]
    texto = "Coto 25% de reintegro los miércoles con tarjetas de crédito Galicia y BBVA. Tope $15.000 por mes. " * 5
    llamadas = []

    def llm(prompt):
        llamadas.append(prompt)
        return json.dumps({"emisores": ["galicia", "bbva"], "tipos_tarjeta": ["credito"], "dias": [2],
                           "tope_monto": 15000, "tope_periodo": "mes"})

    (p,), st = detalle.enriquecer(base, "modo", completion=llm, fetcher=lambda urls: {u: texto for u in urls})
    assert p.emisores == ["bbva", "galicia"] and p.dias == [2] and p.tope_monto == 15000 and p.verificada
    assert p.dias_texto() == "miércoles" and st["llm"] == 1
    (p2,), st2 = detalle.enriquecer(base, "modo", completion=llm, fetcher=lambda urls: {u: texto for u in urls})
    assert st2["cache_fresca"] == 1 and len(llamadas) == 1 and p2.tope_monto == 15000   # fresca -> ni abre la página


def test_sin_monto_no_inventa_y_explica_tope(demo):
    r = responder_offline("¿qué hay en Coto el miércoles?", demo, perfil(("galicia", "visa", "credito")), date(2026, 12, 4))
    t = r["respuesta"]
    assert "50.000" not in t and "30%" in t and "tope $20.000" in t and "rinde hasta compras de $66.667" in t
    assert r["datos"]["monto"] is None and r["datos"]["opciones"][0]["ahorro"] is None


def test_dedupe_y_membresia_circular():
    a = _p(comercio="Coto", porcentaje=25, billeteras=["modo"])
    b = Promo(**{**a.model_dump(), "id": "y:coto", "fuente": "y", "tope_monto": 15000, "verificada": True})
    res = engine.buscar([a, b], comercio="coto", fecha=MIE)
    assert len(res) == 1 and res[0].tope_monto == 15000      # se queda la más completa
    falso = lambda prompt: json.dumps({"promos": [{"titulo": "50% en SportClub", "comercio": "SportClub",
                                                     "porcentaje": 50, "membresias": ["aca", "sportclub"]}]})
    (p,), _ = extraer("x", fuente="aca", url="u", defaults={"membresias": ["aca"]}, completion=falso)
    assert p.membresias == ["aca"]


def test_detalle_completa_esqueletos_del_sitemap(tmp_path, monkeypatch):
    from codito.ingest import detalle
    from codito.ingest.adapters.modo import PLACEHOLDER, candidatos_sitemap
    monkeypatch.setattr(detalle, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(detalle, "PAUSA", 0)
    xml = "<url><loc>https://www.modo.com.ar/promos/25-bbva-jumbo-nov26</loc></url>"
    (esq,) = candidatos_sitemap(xml, set(), hoy=date(2026, 12, 4))
    assert esq.comercio == PLACEHOLDER and esq.emisores == ["bbva"]
    llm = lambda prompt: json.dumps({"titulo": "25% en Jumbo con BBVA", "comercio": "Jumbo", "rubro": "supermercados",
                                     "tipo": "reintegro", "porcentaje": 25, "dias": [1], "tope_monto": 20000,
                                     "tope_periodo": "mes"})
    (p,), st = detalle.enriquecer([esq], "modo", completion=llm, fetcher=lambda urls: {u: "x" * 300 for u in urls},
                                  completar_base=True)
    assert p.comercio == "Jumbo" and p.porcentaje == 25 and p.dias == [1] and p.emisores == ["bbva"] and p.verificada


# ------------------------------------------------------------ resumen de tarjeta
RESUMEN = """BANCO GALICIA - RESUMEN VISA
SALDO ANTERIOR                                   150.000,00
SU PAGO EN PESOS                                -150.000,00
02/12/26 004512 COTO SUC 045                      80.000,00
02/12/26 004513 MERPAGO*FARMACITY                 12.500,50
03-Dic-26 KIOSCO EL TANO                            2.300,00
03/12/26 FRAVEGA C.01/06                          50.000,00
IMPUESTO DE SELLOS                                 1.200,00
TOTAL A PAGAR                                    145.000,00
"""


def test_parsear_resumen():
    from codito.resumen import parsear_consumos
    cs = parsear_consumos(RESUMEN, hoy=date(2026, 12, 4))
    assert [(c.comercio, c.monto) for c in cs] == [("COTO", 80000.0), ("FARMACITY", 12500.5),
                                                    ("KIOSCO EL TANO", 2300.0), ("FRAVEGA", 50000.0)]
    assert cs[3].cuotas == "01/06" and cs[0].fecha == date(2026, 12, 2)


def test_analizar_resumen_con_topes(demo):
    from codito.resumen import Consumo, analizar
    p = perfil(("galicia", "visa", "credito"), ("santander", "visa", "debito"), billeteras=["modo"])
    mie = date(2026, 12, 2)  # miércoles
    cs = [Consumo(mie, "COTO", "Coto", 50_000), Consumo(mie, "COTO", "Coto", 50_000), Consumo(mie, "KIOSCO", "Kiosco", 2_000)]
    out = analizar(cs, demo, p, tarjeta=p.instrumentos[1], hoy=date(2026, 12, 4))
    # 1ra compra: Santander+MODO apilan 10.000+7.500; 2da: quedan topes -> el tope mensual no se cuenta dos veces
    assert out["consumos"] == 3 and out["total_gastado"] == 102_000
    assert out["oportunidades"][0]["mejor"]["ahorro"] == 17_500
    assert out["ahorro_posible"] < 35_000
    assert out["detalle"][2]["mejor"] is None


def test_match_comercio_con_sucursal():
    assert engine.match_comercio(_p(comercio="Jumbo", porcentaje=20), "JUMBO UNICENTER")[0]
    assert engine.match_comercio(_p(comercio="Dia", porcentaje=20), "DIA TIENDA 456")[0]
    assert not engine.match_comercio(_p(comercio="Coto", porcentaje=20), "DIA TIENDA 456")[0]


# ------------------------------------------------------------ cerca tuyo / sugerencias
def test_cerca_con_overpass_simulado(demo, monkeypatch):
    from codito import cerca as _c
    monkeypatch.setattr(_c, "_SUC", [])
    from codito import cerca
    cerca._cache.clear()
    osm = {"elements": [
        {"type": "node", "lat": -34.5500, "lon": -58.4900, "tags": {"name": "Coto", "shop": "supermarket", "brand": "Coto"}},
        {"type": "way", "center": {"lat": -34.5520, "lon": -58.4920}, "tags": {"name": "Farmacity", "amenity": "pharmacy"}},
        {"type": "node", "lat": -34.5510, "lon": -58.4910, "tags": {"name": "Almacén Don Pepe", "shop": "convenience"}},
    ]}
    p = perfil(("galicia", "visa", "credito"))
    res = cerca.cerca(demo, p, -34.5505, -58.4905, fecha=MIE, fetch=lambda q: osm)
    assert [r["lugar"] for r in res] == ["Coto"]          # Farmacity es jueves; el almacén no tiene promo
    assert res[0]["distancia_m"] < 100 and res[0]["promo"].id == "demo:galicia-coto-mie"


def test_sugerencias_de_que_sumar(demo):
    from codito.resumen import Consumo, analizar
    p = perfil(("santander", "visa", "debito"))
    out = analizar([Consumo(date(2026, 12, 2), "COTO", "Coto", 80_000)], demo, p, hoy=date(2026, 12, 4))
    ids = [s["id"] for s in out["sumar"]]
    assert ids[0] == "galicia" and "modo" in ids
    assert next(s for s in out["sumar"] if s["id"] == "modo")["costo"] == "gratis"


def test_config_login(monkeypatch):
    from fastapi.testclient import TestClient
    from codito.api import app
    c = TestClient(app)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    assert c.get("/api/config").json()["login"] is False
    monkeypatch.setenv("SUPABASE_URL", "https://x.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    j = c.get("/api/config").json()
    assert j["login"] is True and j["supabase_url"] == "https://x.supabase.co"


def test_detalle_leido_completa_dias_y_tope():
    from codito.ingest.detalle import mezclar
    from codito.schema import Promo
    base = Promo(id="x:1", fuente="x", titulo="20% en Coto", comercio="Coto", porcentaje=20, url="https://x/1")
    assert base.dias_texto() == "días a confirmar"
    leida = mezclar(base, {"comercio": "Coto", "porcentaje": 20, "dias": [], "tope_monto": None})
    assert leida.verificada and leida.dias_texto() == "todos los días" and leida.tope_monto is None
    # página basura (nada reconocible): no se da por completa
    assert mezclar(base, {"dias": [], "tope_monto": None}).verificada is False


def test_cadena_llm_github_models_y_descanso(monkeypatch):
    import litellm
    from codito import llm
    monkeypatch.setenv("CODITO_MODEL", "gemini/a,ghm/openai/gpt-4.1-mini,cerebras/b")
    monkeypatch.setenv("GEMINI_API_KEY", "k"); monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    llm._descansando.clear()
    llamadas = []

    def falso(**kw):
        llamadas.append(kw["model"])
        if kw["model"] == "gemini/a":
            raise litellm.RateLimitError("429 quota", llm_provider="gemini", model="a")
        assert kw["api_base"] == llm.GHM_BASE and kw["api_key"] == "t"
        return "ok"
    monkeypatch.setattr(litellm, "completion", falso)
    assert llm.completion(messages=[]) == "ok"
    assert llm.completion(messages=[]) == "ok"
    assert llamadas == ["gemini/a", "openai/openai/gpt-4.1-mini", "openai/openai/gpt-4.1-mini"]  # gemini queda en pausa


def test_cerca_con_lugares_del_navegador():
    from codito import cerca
    from codito.schema import Perfil
    from codito.ingest.extract import _es_promo_util  # noqa: F401 (import de humo)
    osm = {"elements": [{"type": "node", "lat": -34.549, "lon": -58.49, "tags": {"name": "Sin Promo SRL", "shop": "clothes"}}]}
    lugares = cerca.parsear_osm(osm)
    assert lugares[0]["nombre"] == "Sin Promo SRL"
    assert cerca.cerca([], Perfil(), -34.548, -58.492, lugares=lugares) == []


def test_cerca_usa_sucursales_precalculadas(monkeypatch):
    from datetime import date
    from codito import cerca
    from codito.schema import Perfil, Promo
    monkeypatch.setattr(cerca, "_SUC", [
        {"n": "Coto", "b": "", "la": -34.549, "lo": -58.490, "t": "supermarket", "d": ""},
        {"n": "Coto", "b": "", "la": -34.700, "lo": -58.490, "t": "supermarket", "d": ""},  # lejos
    ])
    p = Promo(id="t:coto", fuente="t", titulo="20% Coto", comercio="Coto", porcentaje=20)
    res = cerca.cerca([p], Perfil(), -34.548, -58.492, radio=1500, fecha=date(2026, 12, 7),
                      fetch=lambda q: (_ for _ in ()).throw(AssertionError("no debe ir al mapa en vivo")))
    assert [r["lugar"] for r in res] == ["Coto"] and res[0]["distancia_m"] < 400


def test_toca_hoy_por_frecuencia():
    from datetime import date
    from codito.ingest.run import toca_hoy
    lunes, martes, primero = date(2026, 12, 7), date(2026, 12, 8), date(2027, 1, 1)
    assert toca_hoy({"frecuencia": "diaria"}, martes)
    assert toca_hoy({"frecuencia": "semanal"}, lunes) and not toca_hoy({"frecuencia": "semanal"}, martes)
    assert toca_hoy({"frecuencia": "mensual"}, primero) and not toca_hoy({"frecuencia": "mensual"}, lunes)


def test_seguridad_limites_y_headers():
    from fastapi.testclient import TestClient
    from codito import seguridad
    from codito.api import app
    seguridad._hits.clear()
    ok = [seguridad.permitido("1.2.3.4", "/api/resumen", 1000.0 + i)[0] for i in range(6)]
    assert ok == [True, True, True, True, False, False]
    assert seguridad.permitido("5.6.7.8", "/api/resumen", 1003.0)[0]  # otra IP no se ve afectada
    seguridad._hits.clear()
    c = TestClient(app)
    r = c.get("/api/salud")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert c.post("/api/chat", content=b"x" * 300_000, headers={"content-type": "application/json"}).status_code == 413
    assert c.get("/docs").status_code == 404


def test_privacidad(monkeypatch):
    from fastapi.testclient import TestClient
    from codito.api import app
    monkeypatch.setenv("CODITO_CONTACTO", "x@y.com")
    r = TestClient(app).get("/privacidad")
    assert r.status_code == 200 and "Ley 25.326" in r.text and "mailto:x@y.com" in r.text and "__CONTACTO__" not in r.text


def test_alertas_fallas_seguidas():
    import importlib.util, pathlib
    spec = importlib.util.spec_from_file_location("alertas", pathlib.Path(__file__).parents[1] / "tools" / "alertas.py")
    al = importlib.util.module_from_spec(spec); spec.loader.exec_module(al)
    promos = [{"fuente": "x"}] * 300
    partes = {"a": {"ok": False, "error": "timeout", "promos": []}, "b": {"ok": True, "promos": [{}]}}
    est = {}
    for _ in range(2):
        alertas, est = al.evaluar(partes, promos, est)
        assert alertas == []
    alertas, est = al.evaluar(partes, promos, est)
    assert len(alertas) == 1 and alertas[0].startswith("a: 3 corridas")
    alertas, _ = al.evaluar({"b": {"ok": True, "promos": [{}]}}, promos[:10], {})
    assert "Solo 10 promos" in alertas[0]


def test_paginas_seo():
    from fastapi.testclient import TestClient
    from codito.api import app, _cache
    from codito.schema import Promo
    _cache.clear()
    _cache["promos"] = [Promo(id="t:coto", fuente="galicia", titulo="20% en Coto", comercio="Coto", porcentaje=20,
                              emisores=["galicia"], url="https://x/1")]
    c = TestClient(app)
    sm = c.get("/sitemap.xml")
    assert sm.status_code == 200 and "/comercios" in sm.text
    import re
    slugs = re.findall(r"/c/([a-z0-9-]+)<", sm.text)
    assert slugs, "debería haber páginas por comercio"
    r = c.get(f"/c/{slugs[0]}")
    assert r.status_code == 200 and "<h1>Descuentos en" in r.text and 'rel="canonical"' in r.text
    assert c.get("/c/no-existe-xyz").status_code == 404
    assert "Sitemap:" in c.get("/robots.txt").text
    assert c.get("/manifest.webmanifest").json()["short_name"] == "Codito"
    _cache.clear()


def test_verificacion_google(monkeypatch):
    from fastapi.testclient import TestClient
    from codito.api import app
    c = TestClient(app)
    monkeypatch.delenv("CODITO_GOOGLE_VERIFICACION", raising=False)
    assert "__VERIFICACION__" not in c.get("/").text
    monkeypatch.setenv("CODITO_GOOGLE_VERIFICACION", "abc123")
    assert '<meta name="google-site-verification" content="abc123">' in c.get("/").text


def test_dominio_propio(monkeypatch):
    from fastapi.testclient import TestClient
    from codito.api import app
    c = TestClient(app)
    monkeypatch.setenv("CODITO_DOMINIO", "codito.ar")
    r = c.get("/c/coto?x=1", headers={"host": "codito.onrender.com"}, follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "https://codito.ar/c/coto?x=1"
    assert c.get("/api/salud", headers={"host": "codito.onrender.com"}).status_code == 200
    assert "https://codito.ar/sitemap.xml" in c.get("/robots.txt", headers={"host": "codito.ar"}).text
    monkeypatch.delenv("CODITO_DOMINIO")
    assert c.get("/robots.txt", headers={"host": "codito.onrender.com"}, follow_redirects=False).status_code == 200


def test_crawl_marca_visto_sin_contar_como_cambio(tmp_path):
    from codito import store
    from codito.ingest.run import correr
    from codito.schema import Promo
    con = store.connect(tmp_path / "t.db")
    p = Promo(id="f:x", fuente="f", titulo="10% X", comercio="X", porcentaje=10)
    fila = correr(con, [{"id": "f"}], obtener=lambda f: [p])[0]
    assert fila["estado"] == "ok"
    guardada = [x for x in store.cargar(con) if x.id == "f:x"][0]
    assert guardada.visto is not None
    s2 = store.upsert_fuente(con, "f", [p.model_copy(update={"visto": None})])
    assert s2["cambios"] == 0


def test_busqueda_tolerante_y_guardadas():
    from fastapi.testclient import TestClient
    from codito.api import app, _cache
    from codito.chat import interpretar
    from codito.schema import Promo
    from datetime import date
    assert interpretar("qué hay en el chino hoy", [], date(2026, 12, 7))["rubro"] == "supermercados"
    assert interpretar("donde cargo gnc", [], date(2026, 12, 7))["rubro"] == "combustible"
    _cache.clear()
    _cache["promos"] = [Promo(id="t:a", fuente="t", titulo="10% A", comercio="Alfa", porcentaje=10)]
    j = TestClient(app).get("/api/promos/ids?ids=t:a,t:vencida").json()
    assert [p["id"] for p in j["promos"]] == ["t:a"]
    _cache.clear()


def test_mail_semanal_arma_promos_de_la_billetera():
    from datetime import date
    from tools.mail_semanal import armar_html, mejores_de_la_semana
    from codito.schema import Instrumento, Perfil, Promo
    promos = [
        Promo(id="g:coto", fuente="galicia", titulo="20% Coto", comercio="Coto", porcentaje=20, emisores=["galicia"], dias=[2]),
        Promo(id="g:dia", fuente="galicia", titulo="10% Dia", comercio="Dia", porcentaje=10, emisores=["galicia"]),
        Promo(id="b:x", fuente="bbva", titulo="50% X", comercio="Xmarket", porcentaje=50, emisores=["bbva"]),
    ]
    perfil = Perfil(instrumentos=[Instrumento(emisor="galicia", red="visa", tipo="credito")])
    filas = mejores_de_la_semana(promos, perfil, date(2026, 12, 7))
    assert [f["promo"].comercio for f in filas] == ["Coto", "Dia"]       # nada de BBVA
    assert filas[0]["dias"] == [2] and len(filas[1]["dias"]) == 7
    h = armar_html(filas, [promos[0]], "https://codito.ar")
    assert "20%" in h and "miércoles" in h and "todos los días" in h and "?cuenta=1" in h


def test_alcance_no_vende_humo():
    from codito.alcance import describir
    from codito.engine import relevancia
    from codito.schema import Promo
    rappi = Promo(id="u:rappi", fuente="uala", titulo="90% de descuento en tus primeros 3 meses de RappiPro",
                  comercio="Rappi", porcentaje=90)
    coto = Promo(id="g:coto", fuente="galicia", titulo="20% en Coto", comercio="Coto", porcentaje=20, rubro="supermercados")
    plan_z = Promo(id="n:dia", fuente="naranjax", titulo="20% off y Plan Zeta cero interés en Día", comercio="Día", porcentaje=20)
    army = Promo(id="c:army", fuente="clarin365", titulo="Hasta 30% en Army", comercio="Army", porcentaje=30)
    d = describir(rappi)
    assert d["sobre"] == "en la suscripción · 3 meses" and d["destacable"] is False
    assert describir(plan_z)["sobre"] is None          # Plan Z es financiación, no suscripción
    assert describir(army)["hasta"] is True
    assert relevancia(coto) > relevancia(rappi)          # 20% en el súper va antes que el 90% de la suscripción


def test_ultimos_dias_en_mail():
    from datetime import date
    from tools.mail_semanal import armar_html, mejores_de_la_semana, terminan_pronto
    from codito.schema import Instrumento, Perfil, Promo
    hoy = date(2026, 12, 7)
    promos = [Promo(id="g:a", fuente="galicia", titulo="30% A", comercio="Alfa", porcentaje=30, emisores=["galicia"]),
              Promo(id="g:b", fuente="galicia", titulo="15% B", comercio="Beta", porcentaje=15, emisores=["galicia"],
                    vigencia_hasta=date(2026, 12, 9))]
    perfil = Perfil(instrumentos=[Instrumento(emisor="galicia", red="visa", tipo="credito")])
    pronto = terminan_pronto(promos, perfil, hoy, {"g:a"})
    assert [p.comercio for p in pronto] == ["Beta"]
    h = armar_html(mejores_de_la_semana(promos, perfil, hoy, n=1), [], "https://codito.ar", pronto)
    assert "Últimos días" in h and "hasta el 09/12" in h


def test_ypf_lubricantes_no_es_nafta():
    from datetime import date
    from codito import engine
    from codito.alcance import describir
    from codito.schema import Instrumento, Perfil, Promo
    lub = Promo(id="cln:ypf", fuente="clublanacion", titulo="Descuento en YPF", comercio="YPF", porcentaje=30,
                membresias=["clublanacion"], rubro="combustible",
                condiciones="Aplica 30% en lubricante BOXES (App YPF), 15% en YPF Full y 10% en Infinia pagando con dinero en cuenta.")
    nafta = Promo(id="m:ypf", fuente="macro", titulo="30% de reintegro en YPF", comercio="YPF", porcentaje=20,
                  emisores=["macro"], rubro="combustible", condiciones="Cargá combustible con tu Visa Macro.")
    assert describir(lub)["sobre"] == "en lubricantes · combustible 10%"
    assert describir(nafta)["sobre"] is None
    perfil = Perfil(instrumentos=[Instrumento(emisor="macro", red="visa", tipo="credito")], membresias=["clublanacion"])
    recs = engine.mejor_forma_de_pago([lub, nafta], comercio="YPF", monto=None, perfil=perfil, fecha=date(2026, 12, 9))
    assert recs[0].detalle[0].promo.id == "m:ypf"   # la nafta va primero aunque el 30% de lubricantes "suene" más


def test_galicia_api_mapea_listado_y_detalle():
    from datetime import date
    from codito.ingest.adapters.galicia import desde_item, dias_de_leyenda
    item = {"id": 193716, "promocion": "25% de ahorro", "titulo": "SushiClub", "subtitulo": "Gastronomía",
            "leyendaDiasAplicacion": "Todos los días", "mediosDePago": ["Visa_Black.png"],
            "modeloAtencion": {"nombre": "Eminent Black", "exclusivo": False}, "proximamente": False,
            "fechaHasta": "2027-03-31T00:00:00"}
    det = {"financiero": {"porcentajeAhorro": 25, "topeReintegro": 15000, "tipoTope": "Mensual",
                          "cuotasSinInteres": {"desde": None, "hasta": None}, "compra": {"minimo": None}},
           "vigencia": {"fechaDesde": "01/12/2026", "fechaHasta": "31/03/2027", "diasAplicacion": ["Mi"]},
           "tarjetas": {"debito": [], "credito": ["Visa_Black.png"]}, "leyendas": {"compra": "En <b>locales</b> adheridos."}}
    p = desde_item(item, det)
    assert p.id == "galicia:193716" and p.comercio == "SushiClub" and p.porcentaje == 25
    assert p.rubro.value == "gastronomia" and p.redes == ["visa"] and p.segmentos == ["eminent"]
    assert p.tope_monto == 15000 and p.tope_periodo.value == "mes" and p.dias == [2] and p.tipos_tarjeta == ["credito"]
    assert p.vigencia_hasta == date(2027, 3, 31) and "<b>" not in p.condiciones and p.verificada
    sin = desde_item({**item, "id": 1, "modeloAtencion": {"nombre": "Cross"}, "promocion": "Hasta 9 cuotas sin interés"})
    assert sin.segmentos == [] and sin.cuotas_sin_interes == 9
    assert desde_item({**item, "proximamente": True}) is None
    assert dias_de_leyenda("Lunes a viernes") == [0, 1, 2, 3, 4] and dias_de_leyenda("Miércoles y jueves") == [2, 3]


def test_chat_pregunta_por_club_o_banco_no_responde_sobre_otra_billetera():
    from datetime import date
    from codito.chat import interpretar, responder_offline
    from codito.schema import Perfil, Promo
    hoy = date(2026, 12, 8)
    ps = [Promo(id="osde:1", fuente="osde", comercio="Farmacity", titulo="30% en Farmacity", tipo="descuento",
                porcentaje=30, membresias=["osde"]),
          Promo(id="galicia:1", fuente="galicia", comercio="Coto", titulo="25% en Coto", tipo="descuento",
                porcentaje=25, emisores=["galicia"]),
          Promo(id="icbc:1", fuente="icbc", comercio="Jumbo", titulo="20% en Jumbo", tipo="descuento",
                porcentaje=20, emisores=["icbc"])]
    perfil = Perfil(instrumentos=[{"emisor": "icbc", "red": "visa", "tipo": "credito"}])
    for q in ("¿Qué descuentos tengo con OSDE?", "que descuento tengo con osde"):
        r = responder_offline(q, ps, perfil, hoy)
        assert "OSDE" in r["respuesta"] and "ICBC" not in r["respuesta"]
        assert [p["id"] for p in r["datos"]["promos"]] == ["osde:1"]
    r = responder_offline("qué hay con Galicia en Coto", ps, perfil, hoy)
    assert [p["id"] for p in r["datos"]["promos"]] == ["galicia:1"]
    # palabras comunes no se confunden con clubes ni comercios
    assert interpretar("qué hay por acá", ps, hoy)["membresia"] is None
    assert interpretar("claro que quiero ir al super", ps, hoy)["comercio"] == ""
    assert interpretar("descuentos con Banco Nación", ps, hoy)["emisor"] == "nacion"
    assert interpretar("tengo Club La Nación", ps, hoy)["membresia"] == "clublanacion"


def test_tablero_estado_detecta_caidas_y_fallas():
    from datetime import datetime, timezone
    from codito.estado import analizar
    ahora = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    hist = []
    for i, (modo, nacion, est_nac) in enumerate([(200, 70, "ok"), (210, 72, "ok"), (205, 71, "ok"),
                                                  (60, 71, "conservada"), ]):
        hist.append({"fecha": f"2026-12-0{4 + i}T09:00:00+00:00", "origen": "github", "total": modo + nacion,
                     "publicadas": {"modo": modo, "nacion": nacion},
                     "fuentes": {"modo": {"estado": "ok", "despues": modo}, "nacion": {"estado": est_nac, "despues": nacion}}})
    a = {f["id"]: f for f in analizar(hist, ahora)["fuentes"]}
    assert a["modo"]["nivel"] == "critico" and "cayó" in a["modo"]["motivos"][0]   # 60 vs. mediana 205
    assert a["nacion"]["nivel"] == "alerta" and a["nacion"]["fallas_seguidas"] == 1  # conservó datos
    assert a["bbva"]["nivel"] == "critico"                                          # P0 en 0


def test_bbva_api_mapea_listado_y_detalle():
    from codito.ingest.adapters.bbva import comercio_de, desde_item
    assert comercio_de("Somos Los Juguetes 20% y 3 cuotas") == "Somos Los Juguetes"
    assert comercio_de("Supermercados Hasta 25% de reintegro") == "Supermercados"
    item = {"id": "88216", "cabecera": "Ypf 10%", "fechaDesde": "2026-09-28", "fechaHasta": "2099-12-31",
            "diasPromo": None, "montoTope": "6000", "grupoTarjeta": "Tarjetas de crédito BBVA"}
    det = {"beneficios": [{"cuota": 0, "tope": "6000", "tipoTope": "Usuario", "frecuenciaTope": " ",
                           "requisitos": ["Todos los lunes\nPagando con Mastercard a través de la App YPF para compras mayores a $35.000"]}],
           "basesCondiciones": "LA PROMOCIÓN CONSTA DE 10% DE reintegro CON TOPE DE $6.000 POR USUARIO POR SEMANA. TARJETAS DE CRÉDITO MASTERCARD EMITIDAS POR BBVA."}
    p = desde_item(item, det)
    assert p.id == "bbva:88216" and p.comercio == "Ypf" and p.porcentaje == 10 and p.dias == [0]
    assert p.tope_monto == 6000 and p.tope_periodo.value == "semana" and p.redes == ["mastercard"]
    assert p.tipos_tarjeta == ["credito"] and p.tipo.value == "reintegro" and p.verificada
    q = desde_item({"id": "1", "cabecera": "Puppis 20%", "fechaHasta": "2099-12-31", "diasPromo": "0,1,0,0,0,0,0",
                    "grupoTarjeta": "Tarjetas de crédito y débito BBVA"},
                   {"beneficios": [{"requisitos": ["Pagando desde APP BBVA con QR MODO."]}], "basesCondiciones": ""})
    assert q.dias == [1] and q.billeteras == ["modo"] and q.tipos_tarjeta == []
    assert desde_item({"id": "2", "cabecera": "Futbol Lo mejores beneficios en River y Boca"}) is None


def test_santander_api_mapea_publicacion():
    from datetime import date
    from codito.ingest.adapters.santander import desde_publicacion
    marca = {"id": 60, "name": "Café Martínez", "benefitDescription": "20%"}
    pub = {"id": 8158, "startDatePublication": "2026-11-01T00:00:00", "endDatePublication": "2099-12-31T00:00:00",
           "monday": False, "tuesday": False, "wednesday": True, "thursday": False, "friday": False, "saturday": False,
           "sunday": False, "fullWeek": False, "customerDiscount": 20, "topAmount": 20000, "interestFreeFees": False,
           "finalQuote": 0, "paymentType": {"description": "QR + NFC - Modo"}, "frecuency": {"description": "Mensual"},
           "categories": [{"code": "GAS", "description": "Gastronomía"}, {"code": "MOD", "description": "Modo"},
                          {"code": "EXV", "description": "Exclusiva Visa"}, {"code": "SOR", "description": "Sorpresa"}],
           "texts": {"title": "20% de ahorro"}, "additionalText": "<p>Pagando con <strong>QR</strong></p>"}
    p = desde_publicacion(marca, pub, hoy=date(2026, 12, 8))
    assert p.id == "santander:8158:60" and p.comercio == "Café Martínez" and p.porcentaje == 20 and p.dias == [2]
    assert p.tope_monto == 20000 and p.tope_periodo.value == "mes" and p.redes == ["visa"]
    assert p.segmentos == ["sorpresa"] and p.rubro.value == "gastronomia" and "<" not in (p.condiciones or "")
    cuotas = desde_publicacion(marca, {**pub, "id": 1, "customerDiscount": 0, "interestFreeFees": True, "finalQuote": 6,
                                       "fullWeek": True}, hoy=date(2026, 12, 8))
    assert cuotas.cuotas_sin_interes == 6 and cuotas.dias == [] and cuotas.tipo.value == "cuotas"


def test_hub_modo_macro_mapea_card():
    from datetime import date
    from codito.ingest.adapters.modohub import desde_card
    c = {"slug": "supermercadosmayoristas-hergo-nov26", "title": "10% en Mayoristas Hergo",
         "short_description": "2611-Supermercados-Mayoristas-Hergo-Presencial-10off", "days_of_week": "X",
         "start_date": "2026-11-04T03:00:00.000Z", "stop_date": "2099-12-31T02:59:59.999Z", "payment_flow": "instore",
         "where": "Consultá los locales adheridos", "credit_list": ["visa", "master"], "debit_list": [],
         "content": {"row": [{"text": "Mayorista Hergo"}, {"text": "10% de reintegro"}, {"text": None}, {"text": None},
                             {"text": "15000"}, {"text": "Bancos adheridos"}]}}
    p = desde_card(c, "macro", "https://www.macro.com.ar/beneficios", hoy=date(2026, 12, 8))
    assert p.id == "macro:supermercadosmayoristas-hergo-nov26" and p.comercio == "Mayorista Hergo"
    assert p.porcentaje == 10 and p.dias == [2] and p.tope_monto == 15000 and p.billeteras == ["modo"]
    assert p.tipos_tarjeta == ["credito"] and p.redes == ["mastercard", "visa"] and p.tipo.value == "reintegro"
    sin_tope = desde_card({**c, "days_of_week": "LMXJVSD", "content": {"row": [{"text": "COTO"}, {"text": "25% de reintegro"},
                           {"text": None}, {"text": None}, {"text": "0"}]}}, "macro", "u", hoy=date(2026, 12, 8))
    assert sin_tope.dias == [] and sin_tope.tope_monto is None


def test_deduplicar_une_solo_ofertas_identicas():
    from codito.ingest.normalize import deduplicar
    from codito.schema import Promo
    base = dict(fuente="bbva", comercio="Kevingston", titulo="30% y 6 cuotas", tipo="descuento", porcentaje=30,
                cuotas_sin_interes=6, tope_monto=18000, emisores=["bbva"], redes=["visa"])
    a = Promo(id="bbva:1", condiciones="En locales.", **base)
    b = Promo(id="bbva:2", condiciones="Online también.", **{**base, "titulo": "Kevingston 30%"})
    c = Promo(id="bbva:3", condiciones="Con NFC.", **{**base, "tope_monto": 20000})   # otra oferta: otro tope
    out = deduplicar([a, b, c])
    assert [p.id for p in out] == ["bbva:1", "bbva:3"]
    assert "Online también." in out[0].condiciones and "En locales." in out[0].condiciones


def test_chat_explica_requisito_si_la_promo_no_es_para_tu_billetera():
    from datetime import date
    from codito.chat import responder_offline
    from codito.schema import Perfil, Promo
    ps = [Promo(id="galicia:1", fuente="galicia", comercio="Norimoto", titulo="25% de ahorro en Norimoto", tipo="descuento",
                porcentaje=25, emisores=["galicia"], redes=["visa"], tipos_tarjeta=["credito"], segmentos=["eminent"])]
    perfil = Perfil(instrumentos=[{"emisor": "galicia", "red": "visa", "tipo": "credito"}])
    r = responder_offline("Descuento norimoto", ps, perfil, date(2026, 12, 8))
    assert "Norimoto" in r["respuesta"] and "Éminent" in r["respuesta"]
    assert r["datos"]["otras"][0]["requisito"] == "Galicia Éminent, Visa crédito"


def test_caida_sostenida_se_acepta_despues_de_3_corridas(tmp_path):
    import json
    from codito.ingest.run import caida_sostenida
    h = tmp_path / "h.json"
    corrida = lambda est, n: {"fuentes": {"nacion": {"estado": est, "encontradas": n}}}
    h.write_text(json.dumps([corrida("ok", 85), corrida("conservada", 8), corrida("conservada", 7)]))
    assert not caida_sostenida("nacion", 8, h)            # recién 2 corridas con la baja
    h.write_text(json.dumps([corrida("conservada", 8), corrida("conservada", 7), corrida("conservada", 9)]))
    assert caida_sostenida("nacion", 8, h)
    h.write_text(json.dumps([corrida("conservada", 0), corrida("conservada", 0), corrida("conservada", 0)]))
    assert not caida_sostenida("nacion", 8, h)            # páginas caídas (0) no cuentan
    h.write_text(json.dumps([corrida("conservada", 40), corrida("conservada", 8), corrida("conservada", 9)]))
    assert not caida_sostenida("nacion", 8, h)            # números que saltan: no es estable


def test_asignar_urls_toma_el_link_de_cada_promo_del_listado():
    from codito.ingest.run import asignar_urls
    from codito.schema import Promo
    txt = ("...\n\nLINKS:\nlogo YPF+MC 10% de reintegro en combustible | https://www.uala.com.ar/promociones/ypf\n"
           "Grimoldi + MC 25% de reintegro en tus compras | https://www.uala.com.ar/promociones/grimoldi\n"
           "Promociones | https://www.uala.com.ar/promociones")
    lst = "https://www.uala.com.ar/promociones"
    ps = [Promo(id="u:1", fuente="uala", comercio="Comercios adheridos", titulo="10% de reintegro en combustible",
                tipo="reintegro", porcentaje=10, url=lst),
          Promo(id="u:2", fuente="uala", comercio="Grimoldi", titulo="25% en Grimoldi", tipo="reintegro", porcentaje=25, url=lst)]
    assert [p.url for p in asignar_urls(ps, txt, lst)] == [lst + "/ypf", lst + "/grimoldi"]


def test_chat_repite_la_pregunta_si_actualizo_la_billetera_y_habla_en_criollo():
    from datetime import date
    from codito.chat import _pregunta_a_repetir, perfil_legible
    from codito.schema import Perfil
    msgs = [{"role": "user", "content": "Cuando y con que me conviene cargar en ypf"},
            {"role": "assistant", "content": "..."},
            {"role": "user", "content": "Actualicé mi billetera. Devuelta"}]
    assert _pregunta_a_repetir(msgs, [], date(2026, 12, 20)) == "Cuando y con que me conviene cargar en ypf"
    assert _pregunta_a_repetir(msgs[:1], [], date(2026, 12, 20)) is None
    txt = perfil_legible(Perfil(instrumentos=[{"emisor": "uala", "red": "mastercard", "tipo": "credito"}],
                                billeteras=["personalpay", "mercadopago"], membresias=["clublanacion"]))
    assert "Personal Pay" in txt and "Mercado Pago" in txt and "personalpay" not in txt and "Ualá Mastercard crédito" in txt


def test_tope_de_antiguedad_acepta_lo_nuevo_tras_una_semana(tmp_path):
    import json
    from codito.ingest.run import caida_sostenida
    h = tmp_path / "h.json"
    h.write_text(json.dumps([{"fuentes": {"naranjax": {"estado": "conservada", "encontradas": n}}} for n in (0, 11, 38, 5, 11, 20, 11)]))
    assert caida_sostenida("naranjax", 11, h)        # 7 corridas conservando: vale lo que trae hoy
    assert not caida_sostenida("naranjax", 0, h)     # pero nunca una página vacía
