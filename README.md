# codito

Chat que te dice **con qué pagar** para ahorrar más, cruzando las promos de bancos, billeteras
y clubes (Clarín 365, Club LA NACION, SportClub...) con tus tarjetas.

> "Coto el miércoles 100 mil" → *Galicia Visa crédito: ahorrás $20.000 (tope $20.000/mes)*

## Qué hace

- **Preguntar**: "¿qué hay hoy en Jumbo?" → con qué tarjeta/billetera/club pagar, %, tope y hasta qué compra rinde.
- **Explorar**: todas las promos por día y rubro, solo las tuyas o todas.
- **Mi resumen**: subís el PDF/CSV del resumen de tu tarjeta y te dice compra por compra cuánto te podrías haber
  ahorrado, con qué te conviene pagar cada rubro y qué tarjeta/billetera/club te convendría sumar. Se procesa en memoria.
- **Cerca tuyo**: con permiso de ubicación, comercios a ~1,5 km (OpenStreetMap) con promo hoy para tu billetera.
- **Mi billetera**: buscador de bancos, billeteras y clubes; se guarda en el navegador y se lleva a otro dispositivo con un link.

## Arrancar

```bash
pip install -r requirements.txt
playwright install chromium            # solo para scrapear
python -m codito.ingest.run --importar data/promos.json --demo   # datos reales + sintéticos
uvicorn codito.api:app --reload        # http://localhost:8000
pytest -q && python eval/run_eval.py
```

Sin API key el chat responde con un intérprete por reglas. Con `ANTHROPIC_API_KEY`
(u otra, ver `.env.example`) usa el LLM con tool calling. Funciona también con un proxy LiteLLM propio.

## Ponerlo online gratis

**Render (recomendado para la demo):** New → Blueprint → elegí este repo. Usa `render.yaml` y el `Dockerfile`.
Plan free: se duerme a los 15 min sin tráfico y tarda ~1 min en despertar. Cargá `ANTHROPIC_API_KEY` en
Environment si querés el chat con IA (sin key responde por reglas).

**Cloud Run:** `gcloud run deploy codito --source . --region southamerica-east1 --allow-unauthenticated`.
Escala a cero; el free tier mensual alcanza de sobra para una beta.

## Crawler automático

Corre todos los días en GitHub Actions (`.github/workflows/crawl.yml`) con Playwright, actualiza
`data/promos.json` y la web se redeploya sola. Detalle en [`docs/CRAWLER.md`](docs/CRAWLER.md).

## Estructura

```
codito/
  schema.py        Promo y Perfil (el contrato de todo el sistema)
  engine.py        filtros, topes, acumulables, ranking de medios de pago
  chat.py          LLM + herramientas; modo offline por reglas
  api.py           FastAPI: /api/chat, /api/mejor, /api/promos, /api/salud
  store.py         SQLite con historia de altas/cambios/bajas
  ingest/
    fetch.py       Playwright / httpx / PDF, guarda snapshots en data/raw
    extract.py     extractor LLM genérico → Promo validada
    adapters/      parsers específicos (modo.py)
    run.py         CLI de ingesta
sources.yaml       registro de fuentes (prioridad, método, URL)
sql/schema.sql     DDL Postgres
web/index.html     web app mobile-first
eval/              preguntas de evaluación del chat
docs/PLAN.md       plan de trabajo, estado y próximos pasos
```

## Ingesta

```bash
python -m codito.ingest.run --listar            # estado por fuente
python -m codito.ingest.run --fuente modo       # MODO en vivo
python -m codito.ingest.run --prioridad P0      # todas las P0
```

Fuente nueva: agregarla en `sources.yaml` con `metodo: render_llm` y `defaults`
(p.ej. `membresias: [clarin365]`). Si tiene API JSON, escribir un adapter en `ingest/adapters/`.

## Datos
- `data/promos.json`: promos reales publicadas (lo escribe el crawler; nunca incluye datos sintéticos).
- `data/snapshots/modo_llms_2026-12-02.md`: 50 promos reales de MODO (índice público para IAs). Sin bancos/días/tope todavía, por eso salen como "tope no informado".
- `data/demo_promos.json`: **sintéticos**, marcados `demo=true`. El chat avisa "dato de prueba".
