# ADR-012: Multi-tenant (`clinic_id`) from day one

- **Status:** Accepted
- **Date:** 2026-12-07
- **Source:** docs/system-design.md v0.2, section 11

- **Decision.** Every table and every tool call is scoped by `clinic_id`; per-clinic config lives in `clinics.agent_config`.
- **Consequences.** ➕ Matches the multi-clinic dataset, makes a SaaS version possible, and forces good authorization habits early. ➖ Slightly more work in every query. Retrofitting tenancy later is far more expensive.
