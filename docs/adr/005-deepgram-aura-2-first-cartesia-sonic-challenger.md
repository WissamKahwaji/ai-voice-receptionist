# ADR-005: Deepgram Aura-2 first, Cartesia Sonic as quality challenger

- **Status:** Accepted
- **Date:** 2026-12-07
- **Source:** docs/system-design.md v0.2, section 11

- **Context.** TTS is what the caller *hears*; voice quality strongly drives perceived quality. Cartesia Sonic is among the lowest-latency, most natural options, but its free plan is 20K characters per month and non-commercial.
- **Decision.** Develop on Aura-2 (covered by the Deepgram credit, effectively unlimited for us). Run a blind A/B with Cartesia on 20 sample replies and switch if it's clearly better.
- **Consequences.** ➕ We never run out of TTS during development. ➕ A/B test teaches how to evaluate voices properly. ➖ Possible voice change mid-project (cheap: it's a config value).
