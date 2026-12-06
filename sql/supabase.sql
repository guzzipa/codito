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
