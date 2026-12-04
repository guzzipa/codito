# Codito: plan de trabajo

**Tesis:** listar promos ya existe (Mundo Descuento, Clash, Promos, Bankos, Rebuscate, el hub de MODO).
Lo que nadie resuelve bien es la pregunta del momento de pagar: *"estoy en Coto, es miércoles, gasto 100 mil, ¿con qué pago?"*,
cruzando **mis** tarjetas, billeteras y clubes, con topes, mínimos y acumulables. Ese es el producto.

**Principio de diseño:** el LLM interpreta y conversa; el **motor determinístico** filtra y calcula.
Ningún ahorro sale de la cabeza del modelo, así que todo es auditable y testeable.

---

## Estado (4-dic-2026)

| Pieza | Estado |
|---|---|
| Esquema canónico `Promo` + `Perfil` | ✅ `codito/schema.py`, `sql/schema.sql` |
| Registro de 26 fuentes (15 P0) | ✅ `sources.yaml` — solo MODO y Galicia con URL verificada |
| Adapter MODO (`llms.txt`) | ✅ 50 promos reales, sin bancos/días/tope (están en el detalle, render JS) |
| Fetch Playwright + PDF + snapshots | ✅ código listo, **no probado contra sitios reales** (el entorno de dev no tiene salida) |
| Extractor LLM genérico | ✅ con validación Pydantic, defaults por fuente y test con LLM simulado |
| Store con detección de altas/cambios/bajas | ✅ SQLite; DDL Postgres listo |
| Motor: vigencia, días, requisitos, topes, mínimos, acumulables, zonas, segmentos | ✅ 18 tests |
| Chat con tool calling (LiteLLM) + modo offline por reglas | ✅ loop testeado con LLM simulado; **falta probar con modelo real** |
| Web app mobile-first con perfil | ✅ `web/index.html` |
| Set de evaluación | ✅ 7 casos, 100% en modo reglas |

---

## Fases

### Fase 0: validación y esquema (semana 1) — *casi cerrada*
- [x] Esquema y reglas de combinación.
- [x] Lista de 15 fuentes P0.
- [ ] **Encontrar la URL/API exacta de cada P0.** Abrir cada sitio con DevTools → Network y buscar el JSON que consume el front. Una API interna es 10 veces más estable que scrapear el DOM.
- [ ] 10 entrevistas cortas: ¿cómo deciden hoy con qué pagar? ¿Qué app usan? ¿Pagarían?

### Fase 1: ingesta (semanas 2–5)
- [ ] MODO nivel 2: recorrer `/promos/sitemap.xml` + detalle con Playwright → bancos, días, tope (`verificada=True`).
- [ ] Adapters P0 restantes (preferir API JSON; si no, `render_llm`).
- [ ] Bases y condiciones en PDF → extractor (topes y exclusiones viven ahí).
- [x] Crawler diario en GitHub Actions con guardas (0 promos / caída >50% → conserva el dato anterior) y reporte por corrida. Ver `docs/CRAWLER.md`.
- [ ] **QA de precisión:** muestreo semanal de 50 promos vs. fuente. Objetivo ≥ 95% de campos clave correctos.
- [ ] Mapa de comercios → rubro y alias ("Chango Más" = "ChangoMás" = "Changomas").

### Fase 2: chat y web (semanas 4–7, en paralelo)
- [ ] Probar con modelo real (Claude / Gemini vía LiteLLM) y correr `eval/run_eval.py --llm`.
- [ ] Ampliar el eval a 100 preguntas reales.
- [ ] Topes consumidos por el usuario ("ya usé el 30% de Coto este mes").
- [ ] Login liviano (magic link) y guardado del perfil en servidor.
- [ ] Botón 👍/👎 → tabla `feedback` → nuevos casos de eval.

### Fase 3: beta cerrada (semanas 8–10)
- 50–100 usuarios. KPIs: **precisión de respuesta**, **ahorro estimado por usuario/mes**, **retención semanal (W4)**, preguntas/usuario/semana.

### Fase 4: escala
- **WhatsApp** como canal principal (es donde vive la gente en Argentina).
- Alertas proactivas: "mañana 30% en Jumbo con tu Galicia".
- Geolocalización y cola larga de fuentes (bancos provinciales, cadenas regionales, clubes de fútbol).

---

## Riesgos y mitigación
| Riesgo | Mitigación |
|---|---|
| Datos desactualizados o mal extraídos (la promesa se rompe con una sola respuesta mala) | `verificada`, avisos de "tope no informado", QA semanal, link a la fuente siempre |
| Sitios que bloquean scraping (Clarín 365 ya bloquea fetch simple) | APIs internas, rate limit bajo, User-Agent identificable, snapshots; y acuerdos B2B |
| Términos de uso y marcas | Revisión legal por fuente, sin logos sin permiso, datos de usuario mínimos (Ley 25.326) |
| Costo de LLM en extracción | Extraer solo lo que cambió (hash), modelo barato para extracción, caro solo para chat |

## Monetización
1. **B2B, inteligencia competitiva:** bancos y billeteras quieren ver las promos de la competencia en tiempo real y su historia. Es el negocio más grande y el que mejor calza con el perfil del fundador.
2. Afiliados y comercios destacados (marcados como tales).
3. Freemium B2C: alertas personalizadas y WhatsApp como premium.
