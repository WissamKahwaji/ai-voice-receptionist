# ADR-010: Langfuse + OpenTelemetry for observability

- **Status:** Accepted
- **Date:** 2026-12-07
- **Source:** docs/system-design.md v0.2, section 11

- **Decision.** Emit OpenTelemetry spans from the agent (LiveKit Agents supports OTel tracing) and send them to Langfuse Cloud (EU region). Also use LiveKit Cloud's built-in session view for audio-level debugging.
- **Consequences.** ➕ Vendor-neutral instrumentation (OTel), LLM-aware UI (Langfuse), eval scores attached to traces. ➖ 50K units/month free means we sample traces if we ever do load testing.
