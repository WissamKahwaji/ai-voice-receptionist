# Architecture Decision Records

One file per decision, so each one has its own git history. Format:
*Context, Decision, Alternatives, Consequences*.

Rules:
- An accepted ADR is never edited to change the decision. To change course,
  write a new ADR that says "Supersedes ADR-00X" and set the old one's status to
  "Superseded by ADR-00Y". The history of *why* we changed our mind is the value.
- Copy `000-template.md` for a new decision. Number sequentially.

| ADR | Decision |
|---|---|
| [001](001-cascaded-pipeline-stt-llm-tts-not-speech-to-speech.md) | Cascaded pipeline (STT → LLM → TTS), not speech-to-speech |
| [002](002-livekit-agents-on-livekit-cloud.md) | LiveKit Agents on LiveKit Cloud |
| [003](003-deepgram-for-stt.md) | Deepgram for STT |
| [004](004-groq-as-primary-llm-gemini-flash-as-fallback.md) | Groq as primary LLM, Gemini Flash as fallback |
| [005](005-deepgram-aura-2-first-cartesia-sonic-challenger.md) | Deepgram Aura-2 first, Cartesia Sonic as quality challenger |
| [006](006-postgres-supabase-for-everything-including-vectors.md) | Postgres (Supabase) for everything, including vectors |
| [007](007-no-redis-yet.md) | No Redis (yet) |
| [008](008-booking-consistency-via-db-constraint-idempotency.md) | Booking consistency via DB constraint + idempotency key |
| [009](009-structured-facts-via-tools-unstructured-via-rag.md) | Structured facts via tools, unstructured via RAG |
| [010](010-langfuse-opentelemetry-for-observability.md) | Langfuse + OpenTelemetry for observability |
| [011](011-webrtc-first-phone-second.md) | WebRTC first, phone second |
| [012](012-multi-tenant-clinic-id-from-day-one.md) | Multi-tenant (`clinic_id`) from day one |
| [013](013-repo-tooling-and-layout.md) | Repo tooling and layout (uv, ruff, mypy, pytest, Supabase CLI conventions) |
| [014](014-clinic-api-as-postgres-functions.md) | Clinic API as Postgres functions, called over Supabase's Data API |
