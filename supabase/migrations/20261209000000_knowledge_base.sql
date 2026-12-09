-- =============================================================================
-- Phase 3: the knowledge base (design doc §8, docs/adr/016).
--
-- kb_chunks holds the clinic's "paragraph" knowledge (FAQ, policies, aftercare,
-- dentist bios). Facts with one correct value (prices, hours, the insurance
-- list) are NOT here: they stay in tables behind get_clinic_info and
-- list_services, so there is only ever one copy of each (ADR-009).
--
--   search_knowledge_base   hybrid search: meaning (pgvector) + keywords (full
--                           text), merged with Reciprocal Rank Fusion, top 3.
--
-- The tables were created empty in the initial schema. This migration gives
-- each chunk a stable key from the source data, so ingest can upsert and only
-- re-embed what changed (ingest/kb.py).
-- =============================================================================

-- Chunks belong to a clinic; the initial schema had no foreign key for it.
alter table public.kb_chunks
  add constraint kb_chunks_clinic_fk foreign key (clinic_id) references public.clinics(id) on delete cascade;

alter table public.kb_chunks
  add column source_id    text not null,                   -- 'CH-FAQ-012' from the dataset: stable across re-ingests
  add column doc_type     text not null,                   -- faq / policy / aftercare / doctor / service / clinic_info
  add column language     text not null default 'en',
  add column content_hash text not null,                   -- sha256 of what was embedded, and with which model
  add column updated_at   timestamptz not null default now(),
  add constraint kb_chunks_source_key unique (clinic_id, source_id);

alter table public.kb_chunks alter column clinic_id set not null;

-- Keyword search needs a language-aware dictionary. The initial column used
-- 'simple', which would not match "fillings" to "filling". English chunks now
-- get stemming and stop words; anything else keeps 'simple' until Phase 6.
drop index public.kb_chunks_fts_idx;
alter table public.kb_chunks drop column fts;
alter table public.kb_chunks add column fts tsvector generated always as (
  case when language = 'en'
    then to_tsvector('pg_catalog.english'::regconfig, coalesce(heading, '') || ' ' || content)
    else to_tsvector('pg_catalog.simple'::regconfig,  coalesce(heading, '') || ' ' || content)
  end) stored;
create index kb_chunks_fts_idx on public.kb_chunks using gin (fts);
create index kb_chunks_clinic_lang_idx on public.kb_chunks (clinic_id, language);


-- -----------------------------------------------------------------------------
-- search_knowledge_base(p_clinic, p_query, p_embedding)
--
-- Two rankings of the clinic's chunks, then one merged list:
--   * by meaning: cosine distance between the question's embedding and each
--     chunk's (skipped when p_embedding is null: the agent sends null when the
--     embedding service is slow or down, and the call still gets an answer);
--   * by keywords: full-text match of the question's words, ranked by density.
--     How the words combine depends on the mode, and the retrieval eval
--     (evals/retrieval) decided it:
--       hybrid         AND: a passage must contain every content word. OR-ed
--                      common words ("dentist", "braces", "treatment") pulled
--                      wrong passages into both lists, and RRF rewards being in
--                      both: hybrid scored 90% vs 100% for meaning alone. With
--                      AND, keywords only add weight on an exact match.
--       keywords_only  OR: the fallback needs recall, and the ranking still
--                      favours passages that match more words (84% hit@3).
-- Reciprocal Rank Fusion: score = sum over both lists of 1 / (60 + rank). It
-- needs no weights or score normalisation, only ranks, which is why it's the
-- usual first choice for hybrid search. 60 is the constant from the original
-- paper (Cormack et al., 2009); it damps the gap between rank 1 and rank 2.
--
-- Returns facts for the model to word: {results: [{source_id, title, text}]}.
-- similarity and matched_by are there for logs and the retrieval eval.
-- -----------------------------------------------------------------------------
create or replace function public.search_knowledge_base(
  p_clinic    text,
  p_query     text,
  p_embedding extensions.vector(768) default null,
  p_language  text default 'en',
  p_limit     int  default 3
)
returns jsonb
language plpgsql stable
set search_path = ''
-- The HNSW index finds the nearest vectors first and applies the WHERE filter
-- (this clinic, this language) after. With many clinics, the nearest 40 could
-- all belong to others, and the search would return too few. pgvector 0.8's
-- iterative scan keeps searching until the filtered rows are found.
set hnsw.iterative_scan = 'strict_order'
as $$
declare
  v_clinic uuid := internal.clinic_id(p_clinic);
  v_tsq    tsquery;
  v_result jsonb;
begin
  -- 'can I eat after a filling' -> 'eat' & 'fill' (hybrid) or 'eat' | 'fill'
  -- (keywords only). plainto_tsquery never parses the caller's text as syntax.
  v_tsq := plainto_tsquery('pg_catalog.english'::regconfig, coalesce(p_query, ''));
  if p_embedding is null then
    v_tsq := nullif(replace(v_tsq::text, ' & ', ' | '), '')::tsquery;
  end if;
  if numnode(v_tsq) = 0 then
    v_tsq := null;  -- only stop words, e.g. 'what is it?'
  end if;

  with by_meaning as (
    select c.id, row_number() over (order by c.embedding operator(extensions.<=>) p_embedding) as rank,
           1 - (c.embedding operator(extensions.<=>) p_embedding) as similarity
      from public.kb_chunks c
     where p_embedding is not null
       and c.clinic_id = v_clinic and c.language = p_language and c.embedding is not null
     order by c.embedding operator(extensions.<=>) p_embedding
     limit 20
  ),
  by_keyword as (
    select c.id, row_number() over (order by ts_rank_cd(c.fts, v_tsq) desc, c.source_id) as rank
      from public.kb_chunks c
     where v_tsq is not null
       and c.clinic_id = v_clinic and c.language = p_language and c.fts @@ v_tsq
     order by ts_rank_cd(c.fts, v_tsq) desc, c.source_id
     limit 20
  ),
  fused as (
    select coalesce(m.id, k.id) as id,
           coalesce(1.0 / (60 + m.rank), 0) + coalesce(1.0 / (60 + k.rank), 0) as score,
           m.similarity,
           array_remove(array[case when m.id is not null then 'meaning' end,
                              case when k.id is not null then 'keywords' end], null) as matched_by
      from by_meaning m full join by_keyword k on k.id = m.id
  ),
  top as (
    select f.*, c.source_id, c.heading, c.content
      from fused f join public.kb_chunks c on c.id = f.id
     order by f.score desc, c.source_id
     limit greatest(1, least(coalesce(p_limit, 3), 5))
  )
  select jsonb_build_object('results', coalesce(jsonb_agg(jsonb_build_object(
           'source_id',  t.source_id,
           'title',      t.heading,
           'text',       t.content,
           'similarity', round(t.similarity::numeric, 3),
           'matched_by', to_jsonb(t.matched_by))
         order by t.score desc, t.source_id), '[]'::jsonb),
         'search', case when p_embedding is null then 'keywords_only' else 'hybrid' end)
    into v_result
    from top t;

  return v_result;
end $$;

-- -----------------------------------------------------------------------------
-- Who may call what
--
-- A fix to Phase 1. Its last lines,
--   alter default privileges in schema public revoke execute on functions from public, ...
-- were meant to make every later function start closed, but Postgres ignores
-- them: per-schema default privileges can only ADD to the global defaults,
-- never take away (see the ALTER DEFAULT PRIVILEGES docs). So a new function
-- was executable by PUBLIC, which includes anon: anyone holding the browser
-- (publishable) key. The global form below does what was intended, and the
-- per-schema revoke removes the grants Supabase adds for anon/authenticated.
-- tests/db/test_read_api.py now checks every function, so this can't regress.
-- -----------------------------------------------------------------------------
-- (Applies to functions the migration role creates. Extensions added from the
-- Supabase dashboard are created by another role and are unaffected.)
alter default privileges revoke execute on functions from public;
alter default privileges in schema public revoke execute on functions from anon, authenticated;

revoke execute on function public.search_knowledge_base(text, text, extensions.vector, text, int)
  from public, anon, authenticated;
grant execute on function public.search_knowledge_base(text, text, extensions.vector, text, int)
  to service_role;

-- Supabase already lets service_role use the extensions schema (where
-- pgvector's <=> lives); saying so keeps a plain Postgres (CI, the local test
-- database) the same.
grant usage on schema extensions to service_role;
