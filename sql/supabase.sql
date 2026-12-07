-- Codito: cuentas de usuario en Supabase (Auth + Postgres).
-- Correr una vez en Supabase -> SQL Editor. Ver docs/LOGIN.md.

create table if not exists public.perfiles (
  user_id     uuid primary key references auth.users (id) on delete cascade,
  perfil      jsonb not null default '{}'::jsonb,   -- {instrumentos, billeteras, membresias, segmentos}
  creado      timestamptz not null default now(),
  actualizado timestamptz not null default now()
);

-- Seguridad por fila: cada usuario lee y escribe SOLO su billetera.
alter table public.perfiles enable row level security;

drop policy if exists "leer mi perfil" on public.perfiles;
create policy "leer mi perfil" on public.perfiles
  for select using (auth.uid() = user_id);

drop policy if exists "crear mi perfil" on public.perfiles;
create policy "crear mi perfil" on public.perfiles
  for insert with check (auth.uid() = user_id);

drop policy if exists "actualizar mi perfil" on public.perfiles;
create policy "actualizar mi perfil" on public.perfiles
  for update using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "borrar mi perfil" on public.perfiles;
create policy "borrar mi perfil" on public.perfiles
  for delete using (auth.uid() = user_id);

create or replace function public.tocar_actualizado() returns trigger language plpgsql as $$
begin new.actualizado = now(); return new; end $$;
drop trigger if exists perfiles_actualizado on public.perfiles;
create trigger perfiles_actualizado before update on public.perfiles
  for each row execute function public.tocar_actualizado();
-- Reportes de promos mal cargadas ("Esta promo está mal"). Correr una vez en Supabase → SQL Editor.
create table if not exists public.reportes (
  id bigint generated always as identity primary key,
  promo_id text not null check (length(promo_id) <= 200),
  motivo text not null check (motivo in ('no_existe','porcentaje','dias_tope','medio_pago','otro')),
  detalle text check (length(detalle) <= 500),
  user_id uuid default auth.uid() references auth.users (id) on delete set null,
  creado timestamptz not null default now()
);
alter table public.reportes enable row level security;
-- cualquiera (logueado o no) puede reportar; nadie puede leer desde la app (se miran en el dashboard)
drop policy if exists "reportar" on public.reportes;
create policy "reportar" on public.reportes for insert to anon, authenticated
  with check (user_id is null or user_id = auth.uid());
-- Métricas de uso anónimas (sin cookies, sin usuario, sin IP). Correr una vez en Supabase → SQL Editor.
create table if not exists public.eventos (
  id bigint generated always as identity primary key,
  evento text not null check (evento ~ '^[a-z_]{2,30}$'),
  sesion text check (length(sesion) <= 40),       -- id al azar por pestaña (sessionStorage), no persiste
  datos jsonb not null default '{}'::jsonb check (pg_column_size(datos) <= 2000),
  creado timestamptz not null default now()
);
alter table public.eventos enable row level security;
drop policy if exists "registrar evento" on public.eventos;
create policy "registrar evento" on public.eventos for insert to anon, authenticated with check (true);
create index if not exists eventos_creado on public.eventos (creado);

-- Tablero: Supabase → Table Editor → metricas_diarias (o SQL: select * from metricas_diarias limit 30)
create or replace view public.metricas_diarias with (security_invoker = true) as
select date_trunc('day', creado at time zone 'America/Argentina/Buenos_Aires')::date as dia,
       count(distinct sesion) filter (where evento = 'visita') as visitantes,
       count(*) filter (where evento = 'pregunta') as preguntas,
       count(*) filter (where evento = 'explorar') as busquedas,
       count(*) filter (where evento = 'cerca') as cerca,
       count(*) filter (where evento = 'resumen') as resumenes,
       count(*) filter (where evento = 'billetera') as billeteras_guardadas,
       count(*) filter (where evento = 'compartir') as compartidas,
       count(*) filter (where evento = 'reporte') as reportes,
       count(*) filter (where evento = 'login') as logins,
       count(*) filter (where evento = 'instalar') as instalaciones
from public.eventos group by 1 order by 1 desc;
revoke all on public.metricas_diarias from anon, authenticated;

-- Lo más buscado en Explorar (últimos 7 días)
create or replace view public.busquedas_top with (security_invoker = true) as
select lower(datos->>'q') as termino, count(*) as veces from public.eventos
where evento = 'explorar' and datos ? 'q' and creado > now() - interval '7 days'
group by 1 order by 2 desc limit 50;
revoke all on public.busquedas_top from anon, authenticated;
-- Los proyectos nuevos de Supabase no le dan permisos a la API sobre tablas creadas por SQL:
-- sin estos GRANT, la app recibe "permission denied" (401) aunque las políticas RLS estén bien.
-- Las políticas RLS siguen decidiendo QUÉ filas puede tocar cada uno.
grant usage on schema public to anon, authenticated;
grant select, insert, update, delete on public.perfiles to authenticated;
grant insert on public.reportes to anon, authenticated;
grant insert on public.eventos to anon, authenticated;
grant usage on schema public to service_role;
grant select on public.perfiles to service_role;  -- mail semanal (GitHub Actions)
