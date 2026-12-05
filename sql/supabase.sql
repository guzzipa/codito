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
