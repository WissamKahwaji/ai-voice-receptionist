# ADR-008: Booking consistency via DB constraint + idempotency key

- **Status:** Accepted
- **Date:** 2026-12-07
- **Source:** docs/system-design.md v0.2, section 11

- **Context.** Two callers may try to book the same slot at the same moment. LLM frameworks may retry a tool call after a timeout.
- **Decision.** `EXCLUDE USING gist` constraint on `(dentist_id, during)` for active appointments; every `book_appointment` call carries an `idempotency_key` generated once per confirmed booking intent; a duplicate key returns the original result instead of a second booking.
- **Consequences.** ➕ Double-booking is impossible by construction; retries are safe. ➖ The "check slots → caller decides → book" window means a slot can be taken in between; the tool returns `SLOT_TAKEN` + alternatives and the prompt handles it gracefully.
