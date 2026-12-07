-- =============================================================================
-- Initial schema for the AI voice receptionist (docs/system-design.md section 9)
--
-- Why migrations (instead of clicking tables together in the dashboard):
--   * The schema is code: reviewed in PRs, versioned in git, reproducible.
--   * Every environment (your laptop, CI, a fresh Supabase project) is built
--     by replaying the same files in order. No "works on my database".
--   * Never edit a migration that has been applied somewhere. Add a new one.
--
-- Differences from the section 9 sketch (all additive, each one explained inline):
--   clinic_hours, insurers, clinic_insurers   (in the ER diagram, not the DDL sketch)
--   clinic_service_providers                  (which dentist performs which service)
--   a few extra columns that the dataset provides (licence, emergency, KPIs)
--   RLS enabled on every table
-- =============================================================================

-- Supabase keeps extensions in their own schema so `public` stays clean.
create schema if not exists extensions;
create extension if not exists vector with schema extensions;      -- pgvector, for RAG (Phase 3)
create extension if not exists btree_gist with schema extensions;  -- lets a GiST index mix "=" on uuid with "&&" on ranges

-- -----------------------------------------------------------------------------
-- Tenancy root
-- -----------------------------------------------------------------------------
create table public.clinics (
  id                       uuid primary key default gen_random_uuid(),
  external_id              text unique not null,     -- dataset ID, e.g. 'DXB-DC-0001'. The seed loader upserts on it.
  name                     text not null,
  clinic_type              text,
  area                     text,
  address                  text,
  lat                      numeric(9,6),
  lng                      numeric(9,6),
  phone_e164               text,
  price_level              smallint check (price_level between 1 and 4),
  rating                   numeric(2,1) check (rating between 1 and 5),
  review_count             int check (review_count >= 0),
  chairs                   int check (chairs > 0),
  year_opened              int,
  dha_license_no           text,                     -- added: the dataset has it; staff ask for it
  emergency_service        boolean not null default false,  -- added: the agent must know whether to offer emergency slots
  online_booking           boolean not null default false,
  avg_consultation_fee_aed int,
  timezone                 text not null default 'Asia/Dubai',
  languages                text[] not null default '{en}',
  agent_config             jsonb not null default '{}',  -- voice, greeting, feature flags
  created_at               timestamptz not null default now()
);

-- Opening hours. Separate rows per weekday (not a text column like '09:00-21:00')
-- so "is the clinic open right now?" is a query, not string parsing at call time.
create table public.clinic_hours (
  clinic_id   uuid not null references public.clinics(id) on delete cascade,
  weekday     smallint not null check (weekday between 0 and 6),  -- 0 = Sunday ... 6 = Saturday (Postgres extract(dow) convention)
  open_time   time not null,
  close_time  time not null,                                      -- '24:00' is valid in Postgres and means end of day
  primary key (clinic_id, weekday, open_time),   -- open_time in the key: some clinics split the day
  check (close_time > open_time)                  -- (e.g. Friday 09:00-12:00 and 16:00-21:00 around Jumu'ah)
);
-- No row for a weekday = closed that day. Unknown hours are *not* stored as "closed":
-- the loader flags them instead (a wrong "we're closed" loses a patient).

-- -----------------------------------------------------------------------------
-- Catalogue: services and insurers
-- -----------------------------------------------------------------------------
create table public.services (                      -- global catalogue
  id        uuid primary key default gen_random_uuid(),
  code      text unique not null,                    -- stable code from the KB, e.g. 'SV-001'
  name      text not null,
  name_ar   text,
  category  text not null
);

create table public.clinic_services (                -- what a clinic offers, at what price
  id               uuid primary key default gen_random_uuid(),
  clinic_id        uuid not null references public.clinics(id) on delete cascade,
  service_id       uuid not null references public.services(id),
  duration_min     int not null check (duration_min > 0),
  price_min_aed    numeric(10,2) check (price_min_aed >= 0),
  price_max_aed    numeric(10,2),
  price_unit       text,                             -- 'per visit', 'per tooth', ...
  bookable_by_ai   boolean not null default true,    -- false = needs a consultation or a human first
  unique (clinic_id, service_id),
  check (price_max_aed is null or price_min_aed is null or price_max_aed >= price_min_aed)
);

create table public.insurers (
  id    uuid primary key default gen_random_uuid(),
  name  text unique not null
);

create table public.clinic_insurers (
  clinic_id       uuid not null references public.clinics(id) on delete cascade,
  insurer_id      uuid not null references public.insurers(id),
  direct_billing  boolean not null default true,
  primary key (clinic_id, insurer_id)
);

-- -----------------------------------------------------------------------------
-- People: dentists, schedules, patients
-- -----------------------------------------------------------------------------
create table public.dentists (
  id           uuid primary key default gen_random_uuid(),
  clinic_id    uuid not null references public.clinics(id) on delete cascade,
  external_id  text,                                 -- KB id, e.g. 'DR-01'
  full_name    text not null,
  title        text,
  specialty    text,
  gender       text,                                 -- callers do ask for a female dentist
  languages    text[] not null default '{en}',
  active       boolean not null default true,
  unique (clinic_id, external_id)
);

create table public.dentist_schedules (              -- recurring weekly working hours
  id          uuid primary key default gen_random_uuid(),
  dentist_id  uuid not null references public.dentists(id) on delete cascade,
  weekday     smallint not null check (weekday between 0 and 6),  -- 0 = Sunday
  start_time  time not null,
  end_time    time not null,
  unique (dentist_id, weekday, start_time),
  check (end_time > start_time)
);

-- Added: which dentists can perform which service. find_available_slots (Phase 1)
-- needs it to avoid offering a cleaning slot with the oral surgeon.
create table public.clinic_service_providers (
  clinic_service_id  uuid not null references public.clinic_services(id) on delete cascade,
  dentist_id         uuid not null references public.dentists(id) on delete cascade,
  primary key (clinic_service_id, dentist_id)
);

create table public.patients (
  id              uuid primary key default gen_random_uuid(),
  clinic_id       uuid not null references public.clinics(id) on delete cascade,
  full_name       text not null,
  phone_e164      text not null,
  date_of_birth   date,
  preferred_lang  text default 'en',
  created_at      timestamptz not null default now(),
  unique (clinic_id, phone_e164, full_name)
);

-- -----------------------------------------------------------------------------
-- Appointments: the table where correctness matters most
-- -----------------------------------------------------------------------------
create table public.appointments (
  id                 uuid primary key default gen_random_uuid(),
  clinic_id          uuid not null references public.clinics(id),
  patient_id         uuid not null references public.patients(id),
  dentist_id         uuid not null references public.dentists(id),
  clinic_service_id  uuid not null references public.clinic_services(id),
  during             tstzrange not null,
  status             text not null check (status in ('booked','confirmed','cancelled','completed','no_show')),
  source             text not null default 'voice_agent',
  idempotency_key    text unique,                    -- a retried booking returns the first result instead of booking twice (ADR-008)
  call_id            uuid,
  created_at         timestamptz not null default now(),
  check (not isempty(during)),
  -- THE double-booking guarantee: no two active appointments for one dentist overlap.
  -- The database enforces it, so two simultaneous calls can't both win the race.
  constraint appointments_no_overlap
    exclude using gist (dentist_id with =, during with &&)
    where (status in ('booked','confirmed'))
);
create index appointments_patient_idx on public.appointments (patient_id);

-- -----------------------------------------------------------------------------
-- Calls and their timeline (observability + business outcomes)
-- -----------------------------------------------------------------------------
create table public.calls (
  id            uuid primary key default gen_random_uuid(),
  clinic_id     uuid not null references public.clinics(id),
  livekit_room  text,
  channel       text check (channel in ('webrtc','pstn')),
  caller_number text,                                -- masked or hashed in production
  language      text,
  started_at    timestamptz not null default now(),
  ended_at      timestamptz,
  outcome       text,                                -- booked / rescheduled / cancelled / faq / handoff / message / abandoned
  summary       text,
  trace_id      text,                                -- link to the Langfuse trace
  cost_usd      numeric(8,4)
);
create index calls_clinic_started_idx on public.calls (clinic_id, started_at desc);

create table public.call_events (
  id       bigserial primary key,
  call_id  uuid not null references public.calls(id) on delete cascade,
  at       timestamptz not null default now(),
  type     text not null,                            -- user_turn / agent_turn / interruption / tool_call / error
  payload  jsonb not null
);
create index call_events_call_idx on public.call_events (call_id, at);

create table public.tool_invocations (               -- in the ER diagram: calls 1--* tool_invocations
  id           bigserial primary key,
  call_id      uuid not null references public.calls(id) on delete cascade,
  tool         text not null,
  args         jsonb not null,
  result       jsonb,
  error_code   text,
  duration_ms  int,
  at           timestamptz not null default now()
);

create table public.handoffs (
  id               uuid primary key default gen_random_uuid(),
  call_id          uuid not null references public.calls(id),
  kind             text check (kind in ('warm_transfer','message','emergency')),
  reason           text,
  summary          text,
  callback_number  text,
  status           text not null default 'open',
  created_at       timestamptz not null default now()
);

-- -----------------------------------------------------------------------------
-- Knowledge base (filled in Phase 3)
-- -----------------------------------------------------------------------------
create table public.kb_documents (
  id           uuid primary key default gen_random_uuid(),
  clinic_id    uuid references public.clinics(id) on delete cascade,  -- null = shared across clinics
  title        text not null,
  source_path  text,
  language     text not null default 'en',
  version      int not null default 1,
  updated_at   timestamptz not null default now()
);

create table public.kb_chunks (
  id           uuid primary key default gen_random_uuid(),
  document_id  uuid not null references public.kb_documents(id) on delete cascade,
  clinic_id    uuid,
  heading      text,
  content      text not null,
  embedding    extensions.vector(768),               -- dimension depends on the embedding model (chosen in Phase 3)
  fts          tsvector generated always as (to_tsvector('simple', coalesce(heading,'') || ' ' || content)) stored
);
create index kb_chunks_embedding_idx on public.kb_chunks using hnsw (embedding extensions.vector_cosine_ops);
create index kb_chunks_fts_idx on public.kb_chunks using gin (fts);

-- -----------------------------------------------------------------------------
-- Analytics (kept apart from the operational tables on purpose; see section 9 senior note)
-- -----------------------------------------------------------------------------
create table public.clinic_metrics_monthly (
  clinic_id              uuid not null references public.clinics(id) on delete cascade,
  month                  date not null check (extract(day from month) = 1),
  revenue_aed            numeric(12,2),
  operating_cost_aed     numeric(12,2),
  patient_visits         int,
  monthly_inbound_calls  int,              -- added: the business case for the receptionist
  missed_call_rate_pct   numeric(5,2) check (missed_call_rate_pct between 0 and 100),
  no_show_rate_pct       numeric(5,2) check (no_show_rate_pct between 0 and 100),
  primary key (clinic_id, month)
);

-- -----------------------------------------------------------------------------
-- Row Level Security: deny by default
--
-- With RLS on and no policies, the public (publishable/anon) key can read and
-- write *nothing*. Only server-side code using the secret key (which bypasses
-- RLS) gets in. Policies for specific roles get added deliberately, later.
-- Forgetting this is the most common way Supabase apps leak data.
-- -----------------------------------------------------------------------------
alter table public.clinics                  enable row level security;
alter table public.clinic_hours             enable row level security;
alter table public.services                 enable row level security;
alter table public.clinic_services          enable row level security;
alter table public.insurers                 enable row level security;
alter table public.clinic_insurers          enable row level security;
alter table public.dentists                 enable row level security;
alter table public.dentist_schedules        enable row level security;
alter table public.clinic_service_providers enable row level security;
alter table public.patients                 enable row level security;
alter table public.appointments             enable row level security;
alter table public.calls                    enable row level security;
alter table public.call_events              enable row level security;
alter table public.tool_invocations         enable row level security;
alter table public.handoffs                 enable row level security;
alter table public.kb_documents             enable row level security;
alter table public.kb_chunks                enable row level security;
alter table public.clinic_metrics_monthly   enable row level security;
