# ADR-001: Cascaded pipeline (STT → LLM → TTS), not speech-to-speech

- **Status:** Accepted
- **Date:** 2026-12-07
- **Source:** docs/system-design.md v0.2, section 11

- **Context.** Speech-to-speech (S2S) models (Gemini Live, OpenAI Realtime) can be faster and more expressive. A receptionist, however, must call tools reliably, never invent prices, and be fully auditable.
- **Decision.** Cascaded pipeline.
- **Alternatives.** S2S model with tools; "half-cascade" (S2S understanding + separate TTS).
- **Consequences.** ➕ We can see and test the exact text at every step, swap any vendor, pick the best STT for UAE accents, and run text-only evals cheaply. ➕ Free tiers exist for every stage. ➖ Slightly higher latency and less natural prosody. ➖ More moving parts. **Revisit** when S2S models offer reliable tool use, transcripts, and free/cheap tiers; the framework lets us swap with modest changes.
