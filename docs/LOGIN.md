# Login de usuarios (opcional)

Codito funciona sin cuentas (la billetera queda en el navegador y se pasa con un link).
Para que cada usuario tenga su billetera guardada en cualquier dispositivo, se usa **Supabase** (plan gratis):
login con **mail verificado** (link mágico, sin contraseñas) y opcional **Google**.

## Pasos (10 minutos)
1. Crear un proyecto en https://supabase.com (región São Paulo).
2. **SQL Editor** → pegar y correr `sql/supabase.sql` (crea la tabla `perfiles` con seguridad por fila:
   cada usuario solo puede leer/escribir lo suyo).
3. **Authentication → URL Configuration**:
   - Site URL: `https://codito.onrender.com`
   - Redirect URLs: `https://codito.onrender.com/*`
4. **Authentication → Providers**: Email queda activo (confirmación por mail incluida).
   Opcional: activar Google (necesita un OAuth client de Google Cloud) y poner `CODITO_LOGIN_GOOGLE=1` en Render.
5. **Project Settings → API**: copiar `Project URL` y la `anon public key`.
6. En Render → codito → Environment: `SUPABASE_URL` y `SUPABASE_ANON_KEY` con esos valores. Redeploy.

Aparece el botón **Ingresar** arriba a la derecha. La primera vez que alguien entra, la billetera que ya tenía
en el navegador se sube a su cuenta; después se sincroniza sola en cada cambio.

## Seguridad
- La anon key es pública por diseño: lo que protege los datos es Row Level Security (políticas en `sql/supabase.sql`).
- Solo se guarda la billetera (bancos, red, tipo, billeteras, clubes, segmentos). Nunca números de tarjeta.
- El resumen de tarjeta y la ubicación **no** se guardan en ningún lado.
- Mails de verificación: Supabase gratis manda pocos por hora; para producción conviene configurar un SMTP
  propio (Resend/Brevo tienen plan gratis) en Authentication → Emails.
