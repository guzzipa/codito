-- Los proyectos nuevos de Supabase no le dan permisos a la API sobre tablas creadas por SQL:
-- sin estos GRANT, la app recibe "permission denied" (401) aunque las políticas RLS estén bien.
-- Las políticas RLS siguen decidiendo QUÉ filas puede tocar cada uno.
grant usage on schema public to anon, authenticated;
grant select, insert, update, delete on public.perfiles to authenticated;
grant insert on public.reportes to anon, authenticated;
grant insert on public.eventos to anon, authenticated;
grant usage on schema public to service_role;
grant select on public.perfiles to service_role;  -- mail semanal (GitHub Actions)
