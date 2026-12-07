# ADR-007: No Redis (yet)

- **Status:** Accepted
- **Date:** 2026-12-07
- **Source:** docs/system-design.md v0.2, section 11

- **Context.** Redis is commonly added for session state, caching, and slot "holds".
- **Decision.** Not in the MVP. Conversation state lives in the agent worker's memory for the life of the call (calls are sticky to one worker). Slot consistency is guaranteed by Postgres (ADR-008).
- **Consequences.** ➕ One fewer service. ➖ If we add short "hold this slot for 2 minutes" semantics at scale, or cross-worker state, we'll add Redis (e.g. Upstash free tier). The trigger to revisit is written down, which is the senior part.
