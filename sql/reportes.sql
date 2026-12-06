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
