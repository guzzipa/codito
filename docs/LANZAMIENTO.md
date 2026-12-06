# Checklist de lanzamiento

## Ya está en el producto
- Login con mail verificado y Google; billetera sincronizada (Supabase, RLS).
- "Cerca tuyo" con ~10.000 sucursales precalculadas (semanal, Geofabrik).
- Botón "¿Está mal?" en cada promo → tabla `reportes`.
- Métricas anónimas sin cookies → tabla `eventos`, vistas `metricas_diarias` y `busquedas_top`.
- Alertas: el crawl queda en rojo (y GitHub manda mail) si una fuente falla 3 corridas seguidas o el total cae.
- Seguridad: límite por IP, tope de tamaño, CSP/HSTS, sin /docs público.
- App instalable (PWA) con íconos propios y atajos.
- Páginas por comercio `/c/<slug>`, índice `/comercios`, `sitemap.xml`, `robots.txt` y botón Compartir (WhatsApp).
- `/privacidad` con política y condiciones de uso.

## Para hacer vos (una vez)
1. Supabase → SQL Editor: correr `sql/eventos.sql` (métricas). `sql/reportes.sql` ya corrido.
2. Render → Environment: `CODITO_CONTACTO` con un mail de contacto.
3. Google Search Console: agregar el sitio y enviar `https://<dominio>/sitemap.xml`.
4. Dominio propio (NIC Argentina o .app) → Render → Settings → Custom Domain; después actualizar en Supabase
   (Auth → URL Configuration) y en Google Cloud (orígenes y redirect) la URL nueva, y `BASE` en `codito/paginas.py`.
5. SMTP propio en Supabase (Resend/Brevo) antes de abrirlo a mucha gente.
6. Legal (con abogado): inscripción de la base de datos en la AAIP, uso de marcas/logos, revisar condiciones.
7. INPI: chequear disponibilidad de "Codito".

## Beta cerrada (1–2 semanas)
- 20–50 personas de distintos bancos/billeteras. Mandarles el link y pedir que instalen la app.
- Mirar cada día: `select * from metricas_diarias limit 14;`, `select * from busquedas_top;`, `select * from reportes order by creado desc;`
- Señales para abrirlo: pocos reportes por día, gente que vuelve, búsquedas que encuentran resultados.

## Escala (cuando se abra)
- Render Starter (sin dormirse, más CPU) y clave paga de Gemini como respaldo del free tier.
- Si el crawl pasa los 2.000 min/mes de Actions: repo público o plan pago.
