# ADR-003: Deepgram for STT

- **Status:** Accepted
- **Date:** 2026-12-07
- **Source:** docs/system-design.md v0.2, section 11

- **Context.** We need streaming STT with low latency, good accuracy on accented English (UAE callers are extremely diverse), Arabic support, and vocabulary boosting.
- **Decision.** Deepgram Nova-3 streaming with keyterm prompting; evaluate Deepgram Flux (which builds end-of-turn detection into the STT model) against Nova-3 + LiveKit turn detector.
- **Alternatives.** AssemblyAI Universal-Streaming, Speechmatics (strong Arabic), Cartesia STT, Groq Whisper (fast but not true streaming).
- **Consequences.** ➕ $200 credit covers the whole project, and one vendor pays for both STT and TTS. ➖ Arabic quality must be verified with real samples before Phase 6; Speechmatics is the backup for Arabic.
