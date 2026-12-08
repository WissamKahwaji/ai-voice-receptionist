-- =============================================================================
-- Phase 1: the Clinic API, as Postgres functions (docs/adr/014).
--
-- The agent never touches tables. It calls these functions over HTTPS
-- (PostgREST: POST /rest/v1/rpc/<name>) with the server-side secret key.
-- Every business rule lives here, next to the data, inside a transaction:
--
--   get_call_context        what the prompt needs at call start (date, open now)
--   get_clinic_info         exact facts: hours, location, insurance, policies...
--   list_services           services with duration and price range
--   find_available_slots    <= 5 bookable slots, already spread out for voice
--   book_appointment        atomic + idempotent; SLOT_TAKEN comes with alternatives
--   verify_caller           phone + date of birth -> short-lived patient token
--   lookup_appointments     needs a token
--   reschedule_appointment  needs a token
--   cancel_appointment      needs a token
--   take_message            a callback ticket for staff
--   start_call              one row per conversation, links bookings to calls
--   keepalive               trivial, for the GitHub Actions ping (anon may call it)
--
-- Conventions used throughout:
--   * Callers pass the clinic's *external* id ('DXB-DC-0001'), services by code
--     ('SV-010'), dentists by external id ('DR-01'). The model never sees uuids
--     it could mistype, except appointment ids, which the agent maps to short refs.
--   * Expected problems come back as data, {"error": "SLOT_TAKEN", ...}, so the
--     model can act on them. Exceptions are reserved for programmer errors
--     (unknown clinic), which should fail loudly in tests, not be talked around.
--   * `set search_path = ''` on every function and fully qualified names inside.
--     This stops anyone who can create objects from hijacking a function by
--     shadowing a table name (Supabase's linter flags functions without it).
--   * Helpers live in schema `internal`, which the HTTP API does not expose.
-- =============================================================================

create schema if not exists internal;

-- -----------------------------------------------------------------------------
-- New tables
-- -----------------------------------------------------------------------------

-- Exact, single-valued facts a caller asks about (parking, payment methods,
-- cancellation policy...). One jsonb document per (clinic, topic). They have
-- one correct answer each, so they belong in a table behind a tool, not in RAG
-- (ADR-009). Hours and insurers already have real tables; their topic rows here
-- only hold the free-text notes that go with them.
create table public.clinic_facts (
  clinic_id   uuid not null references public.clinics(id) on delete cascade,
  topic       text not null,
  facts       jsonb not null,
  updated_at  timestamptz not null default now(),
  primary key (clinic_id, topic)
);

-- A verified caller gets a random token. Only its SHA-256 is stored, like a
-- password: a database leak does not hand out live sessions.
create table public.patient_sessions (
  token_hash   text primary key,
  clinic_id    uuid not null references public.clinics(id) on delete cascade,
  patient_ids  uuid[] not null,          -- a shared family phone can match several patients
  created_at   timestamptz not null default now(),
  expires_at   timestamptz not null
);

-- Every verification attempt, so we can rate-limit guessing (3 failures per
-- phone per 15 minutes). Counted per phone, not per call: an attacker can hang
-- up and call again, but cannot change which patient they are guessing at.
create table public.verification_attempts (
  id          bigserial primary key,
  clinic_id   uuid not null references public.clinics(id) on delete cascade,
  phone_e164  text not null,
  succeeded   boolean not null,
  at          timestamptz not null default now()
);
create index verification_attempts_lookup_idx
  on public.verification_attempts (clinic_id, phone_e164, at desc);

-- Handoffs were keyed only by call; staff screens list them per clinic.
alter table public.handoffs add column clinic_id uuid references public.clinics(id);
-- A message can be taken before a call row exists (e.g. the API was down at call start).
alter table public.handoffs alter column call_id drop not null;

-- Phase 1 conversations happen in a text chat.
alter table public.calls drop constraint calls_channel_check;
alter table public.calls add constraint calls_channel_check
  check (channel in ('webrtc', 'pstn', 'text'));

alter table public.clinic_facts          enable row level security;
alter table public.patient_sessions      enable row level security;
alter table public.verification_attempts enable row level security;

-- -----------------------------------------------------------------------------
-- Internal helpers (not reachable over HTTP)
-- -----------------------------------------------------------------------------

create or replace function internal.clinic_id(p_clinic text)
returns uuid
language plpgsql stable
set search_path = ''
as $$
declare v_id uuid;
begin
  select id into v_id from public.clinics where external_id = p_clinic;
  if v_id is null then
    -- A wrong clinic id is a deployment bug, never something the model caused.
    raise exception 'unknown clinic %', p_clinic using errcode = 'P0002';
  end if;
  return v_id;
end $$;

-- UAE numbers as callers say them -> E.164. Returns null when it isn't one.
--   '050 123 4567' -> '+971501234567'    '04 555 0142' -> '+97145550142'
--   '00971 50...'  -> '+97150...'         '+971 50...'  -> '+97150...'
create or replace function internal.normalize_uae_phone(p_raw text)
returns text
language sql immutable
set search_path = ''
as $$
  select case
    when d ~ '^971[0-9]{8,9}$'   then '+' || d
    when d ~ '^00971[0-9]{8,9}$' then '+' || substr(d, 3)
    when d ~ '^0[0-9]{8,9}$'     then '+971' || substr(d, 2)
    else null
  end
  from (select regexp_replace(coalesce(p_raw, ''), '[^0-9]', '', 'g') as d) s
$$;

create or replace function internal.hash_token(p_token text)
returns text
language sql immutable
set search_path = ''
as $$ select encode(sha256(convert_to(p_token, 'UTF8')), 'hex') $$;

-- How the model sees a point in time: local date, weekday and clock time,
-- precomputed. LLMs are unreliable at "what weekday is 2026-12-09?"; the
-- database is not, so we never ask the model to do that arithmetic.
create or replace function internal.when_json(p_at timestamptz, p_tz text)
returns jsonb
language sql stable
set search_path = ''
as $$
  select jsonb_build_object(
    'date',    to_char(p_at at time zone p_tz, 'YYYY-MM-DD'),
    'weekday', trim(to_char(p_at at time zone p_tz, 'FMDay')),
    'time',    to_char(p_at at time zone p_tz, 'HH24:MI')
  )
$$;

-- Slot ids are readable on purpose: '<dentist>_<local YYYYMMDD>T<HHMM>'.
-- They carry no authority; book_appointment re-validates everything.
create or replace function internal.slot_id(p_dentist_ext text, p_at timestamptz, p_tz text)
returns text
language sql stable
set search_path = ''
as $$ select p_dentist_ext || '_' || to_char(p_at at time zone p_tz, 'YYYYMMDD"T"HH24MI') $$;

-- Every slot a service *could* use (ignoring existing bookings): inside the
-- dentist's schedule AND the clinic's hours, on a 15-minute grid, at least an
-- hour from now, and starting no later than the clinic's last-booking cutoff.
create or replace function internal.candidate_slots(
  p_clinic_id         uuid,
  p_clinic_service_id uuid,
  p_from              date,
  p_to                date,
  p_dentist_id        uuid default null
)
returns table (dentist_id uuid, starts timestamptz, ends timestamptz)
language sql stable
set search_path = ''
as $$
  with c as (
    select timezone as tz,
           -- "Last appointment is booked 30 minutes before closing" (clinic notes).
           make_interval(mins => coalesce((agent_config ->> 'last_booking_min_before_close')::int, 30)) as cutoff
    from public.clinics where id = p_clinic_id
  ),
  cs as (
    select make_interval(mins => duration_min) as dur
    from public.clinic_services where id = p_clinic_service_id
  ),
  spans as (
    select dn.id as dentist_id, d::date as day,
           greatest(ds.start_time, ch.open_time) as span_start,
           least(ds.end_time, ch.close_time)     as span_end,
           ch.close_time
    from generate_series(p_from, p_to, interval '1 day') d
    join public.dentist_schedules ds on ds.weekday = extract(dow from d)
    join public.dentists dn on dn.id = ds.dentist_id and dn.active and dn.clinic_id = p_clinic_id
    join public.clinic_service_providers csp
      on csp.dentist_id = dn.id and csp.clinic_service_id = p_clinic_service_id
    join public.clinic_hours ch
      on ch.clinic_id = p_clinic_id and ch.weekday = ds.weekday
     and ch.open_time < ds.end_time and ch.close_time > ds.start_time
    where p_dentist_id is null or dn.id = p_dentist_id
  )
  select s.dentist_id,
         g.local_start at time zone c.tz,
         (g.local_start + cs.dur) at time zone c.tz
  from spans s
  cross join c
  cross join cs
  cross join lateral generate_series(
    s.day + s.span_start,
    s.day + s.span_end - cs.dur,
    interval '15 minutes'
  ) as g(local_start)
  where g.local_start <= s.day + s.close_time - c.cutoff
    and g.local_start at time zone c.tz >= now() + interval '1 hour'
$$;

-- Candidate slots minus the ones that overlap an active appointment.
-- The NOT EXISTS uses the GiST index behind the no-overlap constraint.
create or replace function internal.free_slots(
  p_clinic_id         uuid,
  p_clinic_service_id uuid,
  p_from              date,
  p_to                date,
  p_dentist_id        uuid default null
)
returns table (dentist_id uuid, starts timestamptz, ends timestamptz)
language sql stable
set search_path = ''
as $$
  select c.dentist_id, c.starts, c.ends
  from internal.candidate_slots(p_clinic_id, p_clinic_service_id, p_from, p_to, p_dentist_id) c
  where not exists (
    select 1 from public.appointments a
    where a.dentist_id = c.dentist_id
      and a.status in ('booked', 'confirmed')
      and a.during && tstzrange(c.starts, c.ends)
  )
$$;

-- At most p_limit free slots, spread out for voice. "9:00, 9:15 or 9:30?" is
-- useless on a call; "9 or 10 tomorrow, or Thursday at 4?" is a real choice. So:
--   * one slot per clock hour per day (the first free one, any provider), and
--   * a per-day cap of ceil(limit / days searched), so a 3-day search shows
--     2 + 2 + 1 slots across the days instead of 5 slots on the first morning.
create or replace function internal.offer_slots(
  p_clinic_id         uuid,
  p_clinic_service_id uuid,
  p_from              date,
  p_to                date,
  p_dentist_id        uuid default null,
  p_time_of_day       text default null,
  p_limit             int default 5
)
returns jsonb
language sql stable
set search_path = ''
as $$
  with c as (select timezone as tz from public.clinics where id = p_clinic_id),
  free as (
    select f.*, (f.starts at time zone c.tz) as local_start
    from internal.free_slots(p_clinic_id, p_clinic_service_id, p_from, p_to, p_dentist_id) f
    cross join c
  ),
  filtered as (
    select * from free
    where p_time_of_day is null
       or (p_time_of_day = 'morning'   and local_start::time <  '12:00')
       or (p_time_of_day = 'afternoon' and local_start::time >= '12:00' and local_start::time < '17:00')
       or (p_time_of_day = 'evening'   and local_start::time >= '17:00')
  ),
  hourly as (
    select distinct on (local_start::date, extract(hour from local_start)) *
    from filtered
    order by local_start::date, extract(hour from local_start), starts, dentist_id
  ),
  ranked as (
    select *, row_number() over (partition by local_start::date order by starts) as nth_in_day
    from hourly
  ),
  picked as (
    select * from ranked
    where nth_in_day <= ceil(p_limit::numeric / (p_to - p_from + 1))
    order by starts, dentist_id
    limit p_limit
  )
  select coalesce(jsonb_agg(
           jsonb_build_object(
             'slot_id',   internal.slot_id(dn.external_id, p.starts, c.tz),
             'dentist',   dn.full_name,
             'dentist_id', dn.external_id
           ) || internal.when_json(p.starts, c.tz)
           order by p.starts, dn.external_id),
         '[]'::jsonb)
  from picked p
  join public.dentists dn on dn.id = p.dentist_id
  cross join c
$$;

-- Resolve a service code for this clinic.
create or replace function internal.clinic_service(p_clinic_id uuid, p_service_code text)
returns table (id uuid, code text, name text, duration_min int, bookable_by_ai boolean)
language sql stable
set search_path = ''
as $$
  select cs.id, s.code, s.name, cs.duration_min, cs.bookable_by_ai
  from public.clinic_services cs
  join public.services s on s.id = cs.service_id
  where cs.clinic_id = p_clinic_id and s.code = upper(trim(p_service_code))
$$;

-- Parse a slot id back into (dentist, start). Null when it is malformed,
-- names a dentist of another clinic, or is not a real local time.
create or replace function internal.parse_slot(p_clinic_id uuid, p_slot_id text)
returns table (dentist_id uuid, starts timestamptz)
language plpgsql stable
set search_path = ''
as $$
declare
  m text[];
  v_tz text;
begin
  m := regexp_match(coalesce(p_slot_id, ''), '^(.+)_([0-9]{8}T[0-9]{4})$');
  if m is null then
    return;
  end if;
  select timezone into v_tz from public.clinics where id = p_clinic_id;
  return query
    select dn.id, to_timestamp(m[2], 'YYYYMMDD"T"HH24MI')::timestamp at time zone v_tz
    from public.dentists dn
    where dn.clinic_id = p_clinic_id and dn.external_id = m[1] and dn.active;
exception when others then
  return;  -- e.g. '20261332T9999': an invented slot is "invalid", not a crash
end $$;

-- The late-change fee a caller must be told about before they confirm.
-- Values from policy POL-CANCEL. Kept as constants until a second clinic needs
-- different ones; then they move to clinics.agent_config (not before: YAGNI).
create or replace function internal.late_change_fee(p_starts timestamptz, p_duration_min int)
returns int
language sql stable
set search_path = ''
as $$
  select case
    when p_starts - now() >= interval '24 hours' then null
    when p_duration_min >= 60 then 300
    else 150
  end
$$;

-- Patients a token stands for, or null if the token is unknown or expired.
create or replace function internal.token_patients(p_clinic_id uuid, p_token text)
returns uuid[]
language sql stable
set search_path = ''
as $$
  select patient_ids from public.patient_sessions
  where token_hash = internal.hash_token(p_token)
    and clinic_id = p_clinic_id
    and expires_at > now()
$$;

create or replace function internal.appointment_json(p_appointment_id uuid)
returns jsonb
language sql stable
set search_path = ''
as $$
  select jsonb_build_object(
           'appointment_id', a.id,
           'status',         a.status,
           'service',        s.name,
           'service_code',   s.code,
           'dentist',        dn.full_name,
           'dentist_id',     dn.external_id,
           'patient_name',   p.full_name,
           'late_change_fee_aed', case when a.status in ('booked', 'confirmed')
                               then internal.late_change_fee(lower(a.during), cs.duration_min) end
         ) || internal.when_json(lower(a.during), c.timezone)
  from public.appointments a
  join public.clinics c          on c.id = a.clinic_id
  join public.clinic_services cs on cs.id = a.clinic_service_id
  join public.services s         on s.id = cs.service_id
  join public.dentists dn        on dn.id = a.dentist_id
  join public.patients p         on p.id = a.patient_id
  where a.id = p_appointment_id
$$;

-- -----------------------------------------------------------------------------
-- Public API
-- -----------------------------------------------------------------------------

create or replace function public.keepalive()
returns text
language sql stable
set search_path = ''
as $$ select 'ok' $$;

create or replace function public.get_call_context(p_clinic text)
returns jsonb
language sql stable
set search_path = ''
as $$
  with c as (select * from public.clinics where id = internal.clinic_id(p_clinic)),
  now_local as (select (now() at time zone c.timezone) as ts, c.id, c.timezone from c)
  select jsonb_build_object(
    'clinic_name',       c.name,
    'timezone',          c.timezone,
    'now',               to_char(n.ts, 'YYYY-MM-DD HH24:MI'),
    'today',             to_char(n.ts, 'YYYY-MM-DD'),
    'weekday',           trim(to_char(n.ts, 'FMDay')),
    'open_now',          exists (
                           select 1 from public.clinic_hours h
                           where h.clinic_id = c.id and h.weekday = extract(dow from n.ts)
                             and n.ts::time >= h.open_time and n.ts::time < h.close_time),
    'today_hours',       coalesce((
                           select jsonb_agg(jsonb_build_object('open', to_char(h.open_time, 'HH24:MI'),
                                                               'close', to_char(h.close_time, 'HH24:MI'))
                                            order by h.open_time)
                           from public.clinic_hours h
                           where h.clinic_id = c.id and h.weekday = extract(dow from n.ts)), '[]'::jsonb),
    'emergency_service', c.emergency_service
  )
  from c join now_local n on n.id = c.id
$$;

create or replace function public.get_clinic_info(p_clinic text, p_topic text)
returns jsonb
language plpgsql stable
set search_path = ''
as $$
declare
  v_clinic uuid := internal.clinic_id(p_clinic);
  v_topic  text := lower(trim(p_topic));
  v_notes  jsonb;
  v_result jsonb;
begin
  select facts into v_notes from public.clinic_facts where clinic_id = v_clinic and topic = v_topic;

  if v_topic = 'hours' then
    select jsonb_build_object(
             'weekly', coalesce(jsonb_agg(jsonb_build_object(
                         'weekday', trim(to_char(date '2026-01-04' + h.weekday, 'FMDay')),  -- 2026-01-04 is a Sunday
                         'open',  to_char(h.open_time, 'HH24:MI'),
                         'close', to_char(h.close_time, 'HH24:MI'))
                       order by h.weekday, h.open_time), '[]'::jsonb),
             'closed_days_note', 'A weekday missing from the list means the clinic is closed that day.')
      into v_result
      from public.clinic_hours h where h.clinic_id = v_clinic;
    v_result := v_result || (public.get_call_context(p_clinic) - 'clinic_name' - 'emergency_service');

  elsif v_topic = 'insurance' then
    select jsonb_build_object(
             'direct_billing',     coalesce(jsonb_agg(i.name order by i.name) filter (where ci.direct_billing), '[]'::jsonb),
             'not_direct_billing', coalesce(jsonb_agg(i.name order by i.name) filter (where not ci.direct_billing), '[]'::jsonb))
      into v_result
      from public.clinic_insurers ci join public.insurers i on i.id = ci.insurer_id
     where ci.clinic_id = v_clinic;

  elsif v_topic = 'dentists' then
    select jsonb_build_object('dentists', coalesce(jsonb_agg(jsonb_build_object(
             'dentist_id', dn.external_id,
             'name',       dn.full_name,
             'specialty',  dn.specialty,
             'gender',     dn.gender,
             'languages',  dn.languages,
             'works_on',   (select jsonb_agg(trim(to_char(date '2026-01-04' + w.weekday, 'FMDay')) order by w.weekday)
                              from (select distinct ds.weekday from public.dentist_schedules ds
                                    where ds.dentist_id = dn.id) w))
           order by dn.external_id), '[]'::jsonb))
      into v_result
      from public.dentists dn where dn.clinic_id = v_clinic and dn.active;

  elsif v_notes is not null then
    return jsonb_build_object('topic', v_topic, 'facts', v_notes);

  else
    return jsonb_build_object(
      'error', 'UNKNOWN_TOPIC',
      'available_topics', (select jsonb_agg(t order by t) from (
          select unnest(array['hours', 'insurance', 'dentists']) as t
          union select topic from public.clinic_facts where clinic_id = v_clinic) x));
  end if;

  -- Topic rows for computed topics hold only free-text notes; merge them in.
  return jsonb_build_object('topic', v_topic, 'facts', v_result || coalesce(v_notes, '{}'::jsonb));
end $$;

create or replace function public.list_services(p_clinic text, p_category text default null)
returns jsonb
language sql stable
set search_path = ''
as $$
  select jsonb_build_object(
    'services', coalesce(jsonb_agg(jsonb_build_object(
        'code',              s.code,
        'name',              s.name,
        'category',          s.category,
        'duration_min',      cs.duration_min,
        'price_min_aed',     cs.price_min_aed,
        'price_max_aed',     cs.price_max_aed,
        'price_unit',        cs.price_unit,
        'bookable_by_phone', cs.bookable_by_ai)
      order by s.category, s.code) filter (where p_category is null or s.category ilike p_category), '[]'::jsonb),
    'categories', coalesce(jsonb_agg(distinct s.category), '[]'::jsonb),
    'price_note', 'Prices are ranges in AED and exclude 5% VAT where it applies. '
                  'The exact price is confirmed after the dentist examines the patient.'
  )
  from public.clinic_services cs
  join public.services s on s.id = cs.service_id
  where cs.clinic_id = internal.clinic_id(p_clinic)
$$;

create or replace function public.find_available_slots(
  p_clinic       text,
  p_service_code text,
  p_date_from    date,
  p_date_to      date default null,
  p_dentist_id   text default null,
  p_time_of_day  text default null,
  p_limit        int  default 5
)
returns jsonb
language plpgsql stable
set search_path = ''
as $$
declare
  v_clinic  uuid := internal.clinic_id(p_clinic);
  v_tz      text;
  v_today   date;
  v_from    date;
  v_to      date;
  v_service record;
  v_dentist uuid;
  v_slots   jsonb;
begin
  select timezone into v_tz from public.clinics where id = v_clinic;
  v_today := (now() at time zone v_tz)::date;

  select * into v_service from internal.clinic_service(v_clinic, p_service_code);
  if v_service.id is null then
    return jsonb_build_object('error', 'UNKNOWN_SERVICE',
      'hint', 'Call list_services to get valid service codes.');
  end if;
  if not v_service.bookable_by_ai then
    return jsonb_build_object('error', 'NOT_BOOKABLE_BY_PHONE', 'service', v_service.name,
      'hint', 'This service needs a consultation first. Offer a consultation (SV-001 or SV-002) or take a message.');
  end if;

  if p_dentist_id is not null then
    select id into v_dentist from public.dentists
     where clinic_id = v_clinic and external_id = upper(trim(p_dentist_id)) and active;
    if v_dentist is null then
      return jsonb_build_object('error', 'UNKNOWN_DENTIST',
        'hint', 'Call get_clinic_info with topic "dentists" for valid dentist ids.');
    end if;
  end if;

  if p_time_of_day is not null and p_time_of_day not in ('morning', 'afternoon', 'evening') then
    return jsonb_build_object('error', 'INVALID_TIME_OF_DAY', 'allowed', jsonb_build_array('morning', 'afternoon', 'evening'));
  end if;

  -- Normalise the date window instead of failing on it: a past start becomes
  -- today, a missing end means "that one day", and a window is at most 14 days.
  v_from := greatest(p_date_from, v_today);
  v_to   := least(coalesce(p_date_to, p_date_from), v_from + 13);
  if v_to < v_from then
    v_to := v_from;
  end if;
  if v_from > v_today + 90 then
    return jsonb_build_object('error', 'DATE_TOO_FAR', 'hint', 'Bookings open up to 90 days ahead.');
  end if;

  v_slots := internal.offer_slots(v_clinic, v_service.id, v_from, v_to, v_dentist, p_time_of_day,
                                  least(greatest(coalesce(p_limit, 5), 1), 5));

  return jsonb_build_object(
    'service', jsonb_build_object('code', v_service.code, 'name', v_service.name, 'duration_min', v_service.duration_min),
    'searched', jsonb_build_object('from', v_from, 'to', v_to),
    'slots', v_slots,
    'result', case when jsonb_array_length(v_slots) = 0 then 'NO_AVAILABILITY' else 'OK' end
  );
end $$;

create or replace function public.book_appointment(
  p_clinic          text,
  p_slot_id         text,
  p_service_code    text,
  p_patient_name    text,
  p_patient_phone   text,
  p_date_of_birth   date,
  p_idempotency_key text,
  p_call_id         uuid default null
)
returns jsonb
language plpgsql volatile
set search_path = ''
as $$
declare
  v_clinic   uuid := internal.clinic_id(p_clinic);
  v_tz       text;
  v_existing uuid;
  v_service  record;
  v_slot     record;
  v_phone    text := internal.normalize_uae_phone(p_patient_phone);
  v_name     text := regexp_replace(trim(coalesce(p_patient_name, '')), '\s+', ' ', 'g');
  v_patient  uuid;
  v_appt     uuid;
begin
  if coalesce(trim(p_idempotency_key), '') = '' then
    raise exception 'idempotency key is required' using errcode = '22023';
  end if;

  -- 1. Idempotency first: a retried call returns the original booking, even
  --    if that slot is now "taken" (by this very booking).
  select id into v_existing from public.appointments where idempotency_key = p_idempotency_key;
  if v_existing is not null then
    return jsonb_build_object('result', 'BOOKED', 'replayed', true) || internal.appointment_json(v_existing);
  end if;

  -- 2. Validate what the model sent. Never trust it, even when the prompt says it's right.
  if length(v_name) < 2 or length(v_name) > 100 then
    return jsonb_build_object('error', 'INVALID_NAME', 'hint', 'Ask for the patient''s full name.');
  end if;
  if v_phone is null then
    return jsonb_build_object('error', 'INVALID_PHONE', 'hint', 'Ask for a UAE mobile or landline number.');
  end if;
  if p_date_of_birth is null or p_date_of_birth >= current_date or p_date_of_birth < current_date - interval '120 years' then
    return jsonb_build_object('error', 'INVALID_DATE_OF_BIRTH', 'hint', 'Ask for the patient''s date of birth again.');
  end if;

  select * into v_service from internal.clinic_service(v_clinic, p_service_code);
  if v_service.id is null then
    return jsonb_build_object('error', 'UNKNOWN_SERVICE');
  end if;
  if not v_service.bookable_by_ai then
    return jsonb_build_object('error', 'NOT_BOOKABLE_BY_PHONE', 'service', v_service.name);
  end if;

  select * into v_slot from internal.parse_slot(v_clinic, p_slot_id);
  select timezone into v_tz from public.clinics where id = v_clinic;
  -- The slot must be one we would actually offer for this service (right
  -- dentist, inside hours, on the grid, in the future). An invented slot fails here.
  if v_slot.dentist_id is null or not exists (
       select 1 from internal.candidate_slots(v_clinic, v_service.id,
                                              (v_slot.starts at time zone v_tz)::date,
                                              (v_slot.starts at time zone v_tz)::date,
                                              v_slot.dentist_id) c
       where c.starts = v_slot.starts) then
    return jsonb_build_object('error', 'INVALID_SLOT',
      'hint', 'Only book a slot_id returned by find_available_slots for this service.');
  end if;

  -- 3. Serialise bookings per dentist. Without this, two transactions that
  --    insert overlapping rows at the same instant each wait for the other to
  --    finish its constraint check, and Postgres kills one with "deadlock
  --    detected" (our 20-caller test found exactly that). A transaction-scoped
  --    advisory lock makes them queue instead; it is released at commit. The
  --    exclusion constraint stays as the guarantee; the lock just makes losing
  --    the race a clean SLOT_TAKEN instead of an error.
  perform pg_advisory_xact_lock(hashtextextended('dentist:' || v_slot.dentist_id::text, 0));

  -- We may have waited for a concurrent retry of this same booking: check again.
  select id into v_existing from public.appointments where idempotency_key = p_idempotency_key;
  if v_existing is not null then
    return jsonb_build_object('result', 'BOOKED', 'replayed', true) || internal.appointment_json(v_existing);
  end if;

  -- 4. Write. The inner block is a savepoint: if the insert fails, the patient
  --    upsert is rolled back with it, and we answer with data, not a 500.
  begin
    insert into public.patients (clinic_id, full_name, phone_e164, date_of_birth)
    values (v_clinic, v_name, v_phone, p_date_of_birth)
    on conflict (clinic_id, phone_e164, full_name)
      do update set date_of_birth = coalesce(public.patients.date_of_birth, excluded.date_of_birth)
    returning id into v_patient;

    insert into public.appointments
      (clinic_id, patient_id, dentist_id, clinic_service_id, during, status, idempotency_key, call_id)
    values
      (v_clinic, v_patient, v_slot.dentist_id, v_service.id,
       tstzrange(v_slot.starts, v_slot.starts + make_interval(mins => v_service.duration_min)),
       'booked', p_idempotency_key, p_call_id)
    returning id into v_appt;
  exception
    when exclusion_violation then
      -- The slot is taken. But by whom? If a concurrent retry of THIS booking
      -- (same key) got there first, Postgres may report the overlap before the
      -- duplicate key. That is a success, not a conflict.
      select id into v_existing from public.appointments where idempotency_key = p_idempotency_key;
      if v_existing is not null then
        return jsonb_build_object('result', 'BOOKED', 'replayed', true) || internal.appointment_json(v_existing);
      end if;
      -- Someone else won the race (ADR-008). Offer what is still free that day and the next.
      return jsonb_build_object(
        'error', 'SLOT_TAKEN',
        'alternatives', internal.offer_slots(v_clinic, v_service.id,
                          (v_slot.starts at time zone v_tz)::date,
                          (v_slot.starts at time zone v_tz)::date + 1, null, null, 3));
    when unique_violation then
      -- Two concurrent retries with the same key: the other one committed first.
      select id into v_existing from public.appointments where idempotency_key = p_idempotency_key;
      if v_existing is null then
        raise;
      end if;
      return jsonb_build_object('result', 'BOOKED', 'replayed', true) || internal.appointment_json(v_existing);
  end;

  return jsonb_build_object('result', 'BOOKED', 'replayed', false) || internal.appointment_json(v_appt);
end $$;

create or replace function public.verify_caller(p_clinic text, p_phone text, p_date_of_birth date)
returns jsonb
language plpgsql volatile
set search_path = ''
as $$
declare
  v_clinic   uuid := internal.clinic_id(p_clinic);
  v_phone    text := internal.normalize_uae_phone(p_phone);
  v_failures int;
  v_patients uuid[];
  v_names    jsonb;
  v_token    text;
begin
  if v_phone is null then
    return jsonb_build_object('verified', false, 'reason', 'INVALID_PHONE');
  end if;

  select count(*) into v_failures from public.verification_attempts
   where clinic_id = v_clinic and phone_e164 = v_phone and not succeeded
     and at > now() - interval '15 minutes';
  if v_failures >= 3 then
    return jsonb_build_object('verified', false, 'reason', 'LOCKED',
      'hint', 'Too many failed attempts. Do not try again; offer to take a message for staff.');
  end if;

  select array_agg(id order by full_name), jsonb_agg(split_part(full_name, ' ', 1) order by full_name)
    into v_patients, v_names
    from public.patients
   where clinic_id = v_clinic and phone_e164 = v_phone and date_of_birth = p_date_of_birth;

  insert into public.verification_attempts (clinic_id, phone_e164, succeeded)
  values (v_clinic, v_phone, v_patients is not null);

  if v_patients is null then
    -- Same answer whether the phone is unknown or the birth date is wrong,
    -- so the tool can't be used to discover who is a patient here.
    return jsonb_build_object('verified', false, 'reason', 'NO_MATCH', 'attempts_left', 2 - v_failures);
  end if;

  v_token := replace(gen_random_uuid()::text, '-', '') || replace(gen_random_uuid()::text, '-', '');
  insert into public.patient_sessions (token_hash, clinic_id, patient_ids, expires_at)
  values (internal.hash_token(v_token), v_clinic, v_patients, now() + interval '30 minutes');

  return jsonb_build_object('verified', true, 'patient_token', v_token, 'first_names', v_names);
end $$;

create or replace function public.lookup_appointments(p_clinic text, p_patient_token text)
returns jsonb
language plpgsql stable
set search_path = ''
as $$
declare
  v_clinic   uuid := internal.clinic_id(p_clinic);
  v_patients uuid[] := internal.token_patients(v_clinic, p_patient_token);
begin
  if v_patients is null then
    return jsonb_build_object('error', 'NOT_VERIFIED');
  end if;
  return jsonb_build_object('appointments', coalesce((
    select jsonb_agg(internal.appointment_json(a.id) order by lower(a.during))
    from public.appointments a
    where a.clinic_id = v_clinic and a.patient_id = any(v_patients)
      and a.status in ('booked', 'confirmed') and lower(a.during) > now()), '[]'::jsonb));
end $$;

create or replace function public.cancel_appointment(p_clinic text, p_patient_token text, p_appointment_id uuid)
returns jsonb
language plpgsql volatile
set search_path = ''
as $$
declare
  v_clinic   uuid := internal.clinic_id(p_clinic);
  v_patients uuid[] := internal.token_patients(v_clinic, p_patient_token);
  v_appt     record;
  v_fee      int;
begin
  if v_patients is null then
    return jsonb_build_object('error', 'NOT_VERIFIED');
  end if;
  -- FOR UPDATE: lock the row so a concurrent reschedule can't interleave.
  select a.*, cs.duration_min into v_appt
    from public.appointments a join public.clinic_services cs on cs.id = a.clinic_service_id
   where a.id = p_appointment_id and a.clinic_id = v_clinic and a.patient_id = any(v_patients)
   for update of a;
  if v_appt.id is null then
    -- Not found and "belongs to someone else" look identical on purpose.
    return jsonb_build_object('error', 'APPOINTMENT_NOT_FOUND');
  end if;
  if v_appt.status = 'cancelled' then
    return jsonb_build_object('result', 'CANCELLED', 'already_cancelled', true) || internal.appointment_json(v_appt.id);
  end if;
  if v_appt.status not in ('booked', 'confirmed') or lower(v_appt.during) <= now() then
    return jsonb_build_object('error', 'APPOINTMENT_NOT_CHANGEABLE', 'status', v_appt.status);
  end if;

  v_fee := internal.late_change_fee(lower(v_appt.during), v_appt.duration_min);
  update public.appointments set status = 'cancelled' where id = v_appt.id;
  return jsonb_build_object('result', 'CANCELLED', 'already_cancelled', false)
         || internal.appointment_json(v_appt.id)
         || jsonb_build_object('late_change_fee_aed', v_fee);
end $$;

create or replace function public.reschedule_appointment(
  p_clinic         text,
  p_patient_token  text,
  p_appointment_id uuid,
  p_new_slot_id    text
)
returns jsonb
language plpgsql volatile
set search_path = ''
as $$
declare
  v_clinic   uuid := internal.clinic_id(p_clinic);
  v_patients uuid[] := internal.token_patients(v_clinic, p_patient_token);
  v_tz       text;
  v_appt     record;
  v_slot     record;
  v_fee      int;
begin
  if v_patients is null then
    return jsonb_build_object('error', 'NOT_VERIFIED');
  end if;
  select timezone into v_tz from public.clinics where id = v_clinic;

  select a.*, cs.duration_min into v_appt
    from public.appointments a join public.clinic_services cs on cs.id = a.clinic_service_id
   where a.id = p_appointment_id and a.clinic_id = v_clinic and a.patient_id = any(v_patients)
   for update of a;
  if v_appt.id is null then
    return jsonb_build_object('error', 'APPOINTMENT_NOT_FOUND');
  end if;
  if v_appt.status not in ('booked', 'confirmed') or lower(v_appt.during) <= now() then
    return jsonb_build_object('error', 'APPOINTMENT_NOT_CHANGEABLE', 'status', v_appt.status);
  end if;

  select * into v_slot from internal.parse_slot(v_clinic, p_new_slot_id);
  -- Moving to the slot it already has is a no-op, not an error (a retry is safe).
  if v_slot.dentist_id = v_appt.dentist_id and v_slot.starts = lower(v_appt.during) then
    return jsonb_build_object('result', 'RESCHEDULED', 'unchanged', true) || internal.appointment_json(v_appt.id);
  end if;
  if v_slot.dentist_id is null or not exists (
       select 1 from internal.candidate_slots(v_clinic, v_appt.clinic_service_id,
                                              (v_slot.starts at time zone v_tz)::date,
                                              (v_slot.starts at time zone v_tz)::date,
                                              v_slot.dentist_id) c
       where c.starts = v_slot.starts) then
    return jsonb_build_object('error', 'INVALID_SLOT',
      'hint', 'Only use a slot_id returned by find_available_slots for this appointment''s service.');
  end if;

  v_fee := internal.late_change_fee(lower(v_appt.during), v_appt.duration_min);
  -- Same per-dentist queue as book_appointment (see the deadlock note there).
  perform pg_advisory_xact_lock(hashtextextended('dentist:' || v_slot.dentist_id::text, 0));
  begin
    update public.appointments
       set dentist_id = v_slot.dentist_id,
           during = tstzrange(v_slot.starts, v_slot.starts + make_interval(mins => v_appt.duration_min))
     where id = v_appt.id;
  exception when exclusion_violation then
    return jsonb_build_object(
      'error', 'SLOT_TAKEN',
      'alternatives', internal.offer_slots(v_clinic, v_appt.clinic_service_id,
                        (v_slot.starts at time zone v_tz)::date,
                        (v_slot.starts at time zone v_tz)::date + 1, null, null, 3));
  end;

  return jsonb_build_object('result', 'RESCHEDULED', 'unchanged', false)
         || internal.appointment_json(v_appt.id)
         || jsonb_build_object('late_change_fee_aed', v_fee);
end $$;

create or replace function public.take_message(
  p_clinic          text,
  p_kind            text,
  p_reason          text,
  p_summary         text,
  p_callback_number text,
  p_call_id         uuid default null
)
returns jsonb
language plpgsql volatile
set search_path = ''
as $$
declare
  v_clinic uuid := internal.clinic_id(p_clinic);
  v_phone  text := internal.normalize_uae_phone(p_callback_number);
  v_id     uuid;
begin
  if p_kind not in ('message', 'emergency') then
    return jsonb_build_object('error', 'INVALID_KIND', 'allowed', jsonb_build_array('message', 'emergency'));
  end if;
  if v_phone is null then
    return jsonb_build_object('error', 'INVALID_PHONE', 'hint', 'Ask for a UAE number staff can call back.');
  end if;
  insert into public.handoffs (clinic_id, call_id, kind, reason, summary, callback_number)
  values (v_clinic, p_call_id, p_kind, left(p_reason, 500), left(p_summary, 2000), v_phone)
  returning id into v_id;
  return jsonb_build_object('result', 'MESSAGE_RECORDED', 'ticket', upper(left(replace(v_id::text, '-', ''), 6)));
end $$;

create or replace function public.start_call(
  p_clinic        text,
  p_channel       text,
  p_caller_number text default null,
  p_room          text default null
)
returns jsonb
language sql volatile
set search_path = ''
as $$
  insert into public.calls (clinic_id, channel, caller_number, livekit_room)
  values (internal.clinic_id(p_clinic), p_channel, p_caller_number, p_room)
  returning jsonb_build_object('call_id', id)
$$;

-- -----------------------------------------------------------------------------
-- Who may call what (least privilege)
--
-- Postgres lets PUBLIC execute every new function by default, and Supabase
-- also grants anon/authenticated. We revoke all of that and grant back only
-- what each role needs. Without this, anyone holding the *publishable* key
-- (it ships in browsers) could call book_appointment.
-- -----------------------------------------------------------------------------
revoke all on schema internal from public;
grant usage on schema internal to service_role;

revoke execute on all functions in schema internal from public, anon, authenticated;
revoke execute on all functions in schema public   from public, anon, authenticated;
grant  execute on all functions in schema internal to service_role;
grant  execute on all functions in schema public   to service_role;

-- The keep-alive ping uses the publishable key, so anon may call exactly this.
grant execute on function public.keepalive() to anon;

-- Functions added by later migrations start closed too.
alter default privileges in schema public   revoke execute on functions from public, anon, authenticated;
alter default privileges in schema internal revoke execute on functions from public, anon, authenticated;
