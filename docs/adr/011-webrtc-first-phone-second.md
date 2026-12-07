# ADR-011: WebRTC first, phone second

- **Status:** Accepted
- **Date:** 2026-12-07
- **Source:** docs/system-design.md v0.2, section 11

- **Decision.** Build and evaluate the full conversation over WebRTC (browser), then add SIP telephony.
- **Consequences.** ➕ Fast iteration, no telecom setup, free. ➖ Phone audio is worse, so we must re-run evals on the PSTN path before calling it done.
