-- Totales de uso para el tablero codito.ar/estado. Correr una vez en Supabase → SQL Editor.
-- Devuelve SOLO agregados (conteos por día y términos buscados 3+ veces). Nunca eventos sueltos ni sesiones.
create or replace function public.metricas_publicas(dias int default 30)
returns json
language sql
stable
security definer
set search_path = public
as $$
  with ev as (
    select evento, sesion, datos, (creado at time zone 'America/Argentina/Buenos_Aires')::date as dia
    from public.eventos
    where creado > now() - make_interval(days => least(greatest(dias, 1), 90))
  ),
  diario as (
    select dia,
           count(distinct sesion) filter (where evento = 'visita')                as visitantes,
           count(*) filter (where evento = 'pregunta')                             as preguntas,
           count(*) filter (where evento = 'explorar')                             as busquedas,
           count(*) filter (where evento = 'cerca')                                as cerca,
           count(*) filter (where evento = 'billetera')                            as billeteras,
           count(*) filter (where evento = 'login')                                as logins,
           count(*) filter (where evento = 'compartir')                            as compartidas,
           count(*) filter (where evento = 'reporte')                              as reportes,
           count(*) filter (where evento = 'instalar')                             as instalaciones,
           count(*) filter (where evento = 'cafecito_click')                       as cafecito
    from ev group by dia
  ),
  sesiones as (  -- embudo: de las sesiones que visitaron, cuántas preguntaron / guardaron billetera
    select sesion, bool_or(evento = 'pregunta') as pregunto, bool_or(evento = 'billetera') as guardo,
           bool_or(evento = 'explorar') as exploro
    from ev where sesion is not null group by sesion
  ),
  terminos as (
    select lower(trim(datos->>'q')) as termino, count(*) as veces
    from ev where evento = 'explorar' and coalesce(datos->>'q', '') <> ''
    group by 1 having count(*) >= 3 order by 2 desc limit 15
  ),
  origen as (
    select coalesce(datos->>'ref', 'directo') as ref, count(distinct sesion) as sesiones
    from ev where evento = 'visita' group by 1 order by 2 desc limit 8
  )
  select json_build_object(
    'dias', dias,
    'diario', coalesce((select json_agg(d order by d.dia) from diario d), '[]'::json),
    'embudo', (select json_build_object('sesiones', count(*), 'preguntaron', count(*) filter (where pregunto),
                                        'exploraron', count(*) filter (where exploro),
                                        'guardaron_billetera', count(*) filter (where guardo)) from sesiones),
    'terminos', coalesce((select json_agg(t) from terminos t), '[]'::json),
    'origen', coalesce((select json_agg(o) from origen o), '[]'::json),
    'cafecito', (select json_object_agg(lugar, n) from (
                   select coalesce(datos->>'lugar', '?') as lugar, count(*) as n from ev
                   where evento = 'cafecito_click' group by 1) c)
  );
$$;
revoke all on function public.metricas_publicas(int) from public;
grant execute on function public.metricas_publicas(int) to anon, authenticated;
