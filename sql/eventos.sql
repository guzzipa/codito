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
