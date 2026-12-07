# ADR-004: Groq as primary LLM, Gemini Flash as fallback

- **Status:** Accepted
- **Date:** 2026-12-07
- **Source:** docs/system-design.md v0.2, section 11

- **Context.** Voice needs very low time-to-first-token and reliable tool calling. Budget is $0.
- **Decision.** Groq-hosted open-weight model with tool calling as primary; Gemini Flash as automatic fallback via the framework's fallback adapter.
- **Alternatives.** Gemini only (generous free tier, good multilingual, slightly higher TTFT); LiveKit Inference gateway (one key, but only $2.50 free credit).
- **Consequences.** ➕ Fast, free, and resilient to one provider's outage or rate limit. ➖ Two providers behave slightly differently, so the eval suite must run against both. ➖ Free-tier rate limits cap concurrency (section 10.1).
