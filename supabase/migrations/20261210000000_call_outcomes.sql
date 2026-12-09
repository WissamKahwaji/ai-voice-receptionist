-- =============================================================================
-- Phase 4: every call records how it ended and what it cost (design doc §12).
--
--   end_call       written once by the agent when the call ends: outcome,
--                  turns, usage totals and an estimated cost. Idempotent.
--   call_metrics   one row per clinic per day: calls, outcomes, containment,
--                  booking conversion, duration, cost. For dashboards and SQL.
--
-- Langfuse answers "why was this call slow?"; these answer "how many calls
-- booked?". Business numbers live next to the business data, where they can be
-- joined with appointments.
-- =============================================================================

alter table public.calls
  add column turns          int,                -- caller turns: how much talking the call took
  add column usage          jsonb,              -- tokens, STT seconds, TTS characters, models
  add column prompt_version text,
  add constraint calls_outcome_check check (outcome in
    ('booked', 'rescheduled', 'cancelled', 'faq', 'handoff', 'message', 'abandoned'));

-- -----------------------------------------------------------------------------
-- end_call: the outcome is decided by the agent's code from what happened
-- (a confirmed booking, a message ticket...), not judged by a model.
-- Only the first call counts: ended_at is set once, so a retry or a second
-- shutdown hook can't overwrite the record.
-- -----------------------------------------------------------------------------
create or replace function public.end_call(
  p_clinic         text,
  p_call_id        uuid,
  p_outcome        text,
  p_turns          int,
  p_usage          jsonb   default null,
  p_cost_usd       numeric default null,
  p_prompt_version text    default null
)
returns jsonb
language plpgsql volatile
set search_path = ''
as $$
declare
  v_updated int;
begin
  update public.calls
     set ended_at = now(), outcome = p_outcome, turns = p_turns, usage = p_usage,
         cost_usd = p_cost_usd, prompt_version = p_prompt_version
   where id = p_call_id and clinic_id = internal.clinic_id(p_clinic) and ended_at is null;
  get diagnostics v_updated = row_count;
  return jsonb_build_object('result', case when v_updated = 1 then 'ENDED' else 'ALREADY_ENDED' end);
end $$;

revoke execute on function public.end_call(text, uuid, text, int, jsonb, numeric, text)
  from public, anon, authenticated;
grant execute on function public.end_call(text, uuid, text, int, jsonb, numeric, text)
  to service_role;

-- -----------------------------------------------------------------------------
-- call_metrics: the first dashboard, as a view (design §12).
--   containment        share of finished calls handled without a person: not a
--                      message, a handoff or an abandoned call
--   booking_conversion share of calls that changed the diary (booked,
--                      rescheduled or cancelled) among calls that weren't
--                      abandoned
-- Days are Dubai days. security_invoker: the view runs with the reader's
-- rights, so it can never show more than the reader could read from calls
-- itself (a definer view would bypass row-level security).
-- -----------------------------------------------------------------------------
create or replace view public.call_metrics
with (security_invoker = true) as
select c.clinic_id,
       (c.started_at at time zone 'Asia/Dubai')::date                         as day,
       count(*)                                                               as calls,
       count(*) filter (where c.ended_at is not null)                         as finished,
       count(*) filter (where c.outcome = 'booked')                           as booked,
       count(*) filter (where c.outcome = 'rescheduled')                      as rescheduled,
       count(*) filter (where c.outcome = 'cancelled')                        as cancelled,
       count(*) filter (where c.outcome = 'faq')                              as faq,
       count(*) filter (where c.outcome in ('message', 'handoff'))            as to_staff,
       count(*) filter (where c.outcome = 'abandoned')                        as abandoned,
       round(avg(case when c.outcome is null then null
                      when c.outcome in ('message', 'handoff', 'abandoned') then 0 else 1 end), 3)
                                                                              as containment,
       round(avg(case when c.outcome is null or c.outcome = 'abandoned' then null
                      when c.outcome in ('booked', 'rescheduled', 'cancelled') then 1 else 0 end), 3)
                                                                              as booking_conversion,
       round(avg(extract(epoch from c.ended_at - c.started_at))::numeric, 1)  as avg_seconds,
       round(avg(c.turns), 1)                                                 as avg_turns,
       round(avg(c.cost_usd), 4)                                              as avg_cost_usd,
       round(sum(c.cost_usd), 4)                                              as total_cost_usd
  from public.calls c
 group by c.clinic_id, day;

-- Supabase grants new tables and views to the browser roles by default.
revoke all on public.call_metrics from public, anon, authenticated;
grant select on public.call_metrics to service_role;
