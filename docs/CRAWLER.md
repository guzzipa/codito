# Crawler en la nube

```
 GitHub Actions (cron 06:17 ART)                     Render / Cloud Run (web)
 ┌───────────────────────────────────┐   git push   ┌──────────────────────────┐
 │ 1. lee data/promos.json (ayer)    │ ───────────▶ │ build: importa           │
 │ 2. Playwright + extractor LLM     │  promos.json │ data/promos.json → SQLite│
 │ 3. guardas (0 promos, caída >50%) │              │ uvicorn codito.api       │
 │ 4. tests                          │              └──────────────────────────┘
 │ 5. commit data/promos.json        │
 └───────────────────────────────────┘
```

**Por qué así:** cero infraestructura y gratis. El repo es la base de datos (`data/promos.json`)
y el historial de git es la historia de cada promo: `git log -p data/promos.json` muestra qué cambió y cuándo.

## Puesta en marcha (una vez)
1. En el repo: Settings → Secrets and variables → Actions → secrets `GEMINI_API_KEY` y `GROQ_API_KEY`
   (free tiers; los usa el extractor LLM en las fuentes `render_llm`; MODO no necesita LLM).
2. Variable del repo `CODITO_MODEL`, ej. `gemini/<flash vigente>,groq/openai/gpt-oss-120b` (fallback en orden).
3. Actions → crawl → *Run workflow* para la primera corrida. Después corre solo todos los días.
4. En Render, dejar *Auto-Deploy* activado: cada commit del bot redeploya la web con los datos nuevos.

## Qué mirar
- El resumen de cada corrida (pestaña Actions) trae una tabla por fuente: ✅ ok, ⚠️ se conservó el dato anterior, ❌ error sin dato previo.
- Si **todas** las fuentes fallan, el job falla y GitHub te manda un mail.
- Los HTML/texto crudos quedan 14 días como artifact para auditar extracciones.

## Costos
- MODO: solo HTTP, sin LLM.
- Fuentes `render_llm`: una llamada LLM por cada bloque de ~24k caracteres de texto. Con 15 fuentes diarias son unos centavos de dólar por día con un modelo chico.
- Minutos de Actions: una corrida de P0 debería andar por los 10–15 minutos. Con eso, una corrida por día entra en lo incluido en GitHub Free.

## Cuándo migrar
Cuando haya usuarios reales o haga falta actualizar más de una vez por día:
- **Datos:** Postgres (`sql/schema.sql`) en Supabase o Neon, y la web lee de ahí en vez del JSON.
- **Crawler:** `Dockerfile.crawler` como Cloud Run Job + Cloud Scheduler. Es un esqueleto: hoy escribe en `/tmp`, así que falta que suba a GCS o escriba directo en Postgres.
- **Paralelismo:** una job por fuente, para que una fuente lenta no frene al resto.

## Límites conocidos
- Los sitios pueden bloquear IPs de datacenter (Clarín 365 ya bloquea el fetch simple). Si pasa, el plan es buscar su API interna, usar un proxy residencial o firmar un acuerdo con la fuente.
- Las fuentes `render_llm` todavía apuntan a la home de cada sitio: hay que cargar la URL exacta de promos en `sources.yaml` (Fase 0).
