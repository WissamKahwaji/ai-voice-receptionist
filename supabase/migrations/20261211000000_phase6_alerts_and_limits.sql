-- =============================================================================
-- Phase 6: messages staff can close, and limits a fooled model can't skip.
--
--   * handoffs.closed_at + close_handoff(ticket): staff mark a message done.
--     The staff email (agent/notify.py) prints the exact line to run.
--   * open_handoffs: the front desk's to-do list, oldest first.
--   * start_call: one caller (by scrambled caller ID) may start at most 5 calls
--     an hour. The 6th is still recorded, marked over_limit, and the agent says
--     so and hangs up (agent/limits.py).
--   * book_appointment: at most 2 new bookings a day for one mobile number.
--     The original function becomes internal.book_appointment_core, and the
--     public one checks the limit first. A retried request (same idempotency
--     key) is never limited: it returns the original booking.
--
-- Why in the database: these rules must hold however the model is talked into
-- things, and whichever client calls the API.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- Messages: open -> done
-- -----------------------------------------------------------------------------
alter table public.handoffs add column closed_at timestamptz;
update public.handoffs set status = 'open' where status is null;
alter table public.handoffs
  add constraint handoffs_status_check check (status in ('open', 'done'));

-- The ticket a caller hears and staff see is the first 6 hex characters of the
-- id (public.take_message). 16 million values per clinic, so a clash among
-- *open* messages is very unlikely; if it happens, we refuse instead of guessing.
create or replace function internal.handoff_ticket(p_id uuid)
returns text
language sql immutable
set search_path = ''
as $$ select upper(left(replace(p_id::text, '-', ''), 6)) $$;

create or replace function public.close_handoff(p_ticket text, p_clinic text default 'DXB-DC-0001')
returns jsonb
language plpgsql volatile
set search_path = ''
as $$
declare
  v_ids uuid[];
begin
  select array_agg(h.id) into v_ids
    from public.handoffs h
   where h.clinic_id = internal.clinic_id(p_clinic)
     and internal.handoff_ticket(h.id) = upper(trim(p_ticket))
     and h.status = 'open';
  if v_ids is null then
    return jsonb_build_object('error', 'NO_OPEN_MESSAGE', 'ticket', upper(trim(p_ticket)));
  end if;
  if array_length(v_ids, 1) > 1 then
    return jsonb_build_object('error', 'AMBIGUOUS_TICKET', 'count', array_length(v_ids, 1));
  end if;
  update public.handoffs set status = 'done', closed_at = now() where id = v_ids[1];
  return jsonb_build_object('result', 'CLOSED', 'ticket', upper(trim(p_ticket)));
end $$;

create view public.open_handoffs with (security_invoker = true) as
select internal.handoff_ticket(h.id) as ticket,
       h.kind,
       h.created_at at time zone c.timezone as left_at_local,
       h.callback_number,
       h.reason,
       h.summary
  from public.handoffs h
  join public.clinics c on c.id = h.clinic_id
 where h.status = 'open'
 order by (h.kind = 'emergency') desc, h.created_at;

revoke all on public.open_handoffs from public, anon, authenticated;
grant select on public.open_handoffs to service_role;

-- -----------------------------------------------------------------------------
-- Calls: at most 5 an hour from one caller ID
-- -----------------------------------------------------------------------------
alter table public.calls add column over_limit boolean not null default false;
create index calls_caller_recent_idx on public.calls (clinic_id, caller_number, started_at desc)
  where caller_number is not null;

-- Same signature as before, so the agent's call doesn't change; plpgsql now.
create or replace function public.start_call(
  p_clinic        text,
  p_channel       text,
  p_caller_number text default null,
  p_room          text default null
)
returns jsonb
language plpgsql volatile
set search_path = ''
as $$
declare
  v_clinic uuid := internal.clinic_id(p_clinic);
  v_recent int := 0;
  v_id     uuid;
begin
  -- Browser calls have no caller ID: no per-caller limit (the plan's 5 concurrent
  -- sessions still apply). Serialised per caller so two calls at once count right.
  if p_caller_number is not null then
    perform pg_advisory_xact_lock(hashtextextended('caller:' || p_caller_number, 0));
    select count(*) into v_recent
      from public.calls
     where clinic_id = v_clinic and caller_number = p_caller_number
       and started_at > now() - interval '1 hour';
  end if;
  insert into public.calls (clinic_id, channel, caller_number, livekit_room, over_limit)
  values (v_clinic, p_channel, p_caller_number, p_room, v_recent >= 5)
  returning id into v_id;
  return jsonb_build_object('call_id', v_id, 'over_limit', v_recent >= 5);
end $$;

-- -----------------------------------------------------------------------------
-- Bookings: at most 2 new ones a day for one mobile number
-- -----------------------------------------------------------------------------
alter function public.book_appointment(text, text, text, text, text, date, text, uuid)
  rename to book_appointment_core;
alter function public.book_appointment_core(text, text, text, text, text, date, text, uuid)
  set schema internal;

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
  v_clinic uuid := internal.clinic_id(p_clinic);
  v_phone  text := internal.normalize_uae_phone(p_patient_phone);
  v_today  int;
begin
  if v_phone is not null
     and not exists (select 1 from public.appointments where idempotency_key = p_idempotency_key) then
    select count(*) into v_today
      from public.appointments a
      join public.patients p on p.id = a.patient_id
     where a.clinic_id = v_clinic and p.phone_e164 = v_phone
       and a.created_at > now() - interval '1 day'
       and a.status in ('booked', 'confirmed');
    if v_today >= 2 then
      return jsonb_build_object('error', 'BOOKING_LIMIT',
        'hint', 'Nothing was booked: this mobile number already has 2 new bookings today, the daily limit for one number. Offer to take a message.');
    end if;
  end if;
  return internal.book_appointment_core(p_clinic, p_slot_id, p_service_code, p_patient_name,
                                        p_patient_phone, p_date_of_birth, p_idempotency_key, p_call_id);
end $$;

-- New functions start closed (default privileges); open them to the agent only.
revoke execute on function public.close_handoff(text, text) from public, anon, authenticated;
grant  execute on function public.close_handoff(text, text) to service_role;
revoke execute on function public.book_appointment(text, text, text, text, text, date, text, uuid)
  from public, anon, authenticated;
grant  execute on function public.book_appointment(text, text, text, text, text, date, text, uuid)
  to service_role;
grant  execute on function internal.book_appointment_core(text, text, text, text, text, date, text, uuid)
  to service_role;
grant  execute on function internal.handoff_ticket(uuid) to service_role;
