# ADR-002: LiveKit Agents on LiveKit Cloud

- **Status:** Accepted
- **Date:** 2026-12-07
- **Source:** docs/system-design.md v0.2, section 11

- **Context.** We need WebRTC + SIP transport, VAD, turn detection, interruptions, and hosting, without running servers ourselves.
- **Decision.** LiveKit Agents (Python) deployed to LiveKit Cloud on the Build plan.
- **Alternatives.** *Pipecat + Daily*: excellent open-source framework, similar capabilities, more explicit pipeline (good for learning), but we'd need separate hosting for the bot. *Vapi / Retell (managed platforms)*: fastest to a demo, but hide the internals we want to learn, and lock us in.
- **Consequences.** ➕ Transport, agent hosting, a test phone number, a semantic turn detector, and observability in one free plan. ➕ Plugin architecture makes STT/LLM/TTS swappable through config (NFR-10). ➖ Some coupling to LiveKit's session abstractions. Mitigated by keeping business logic in the Clinic API and the prompt/tool definitions in plain modules.
