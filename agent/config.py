"""Typed application settings, loaded from environment variables (and `.env` locally).

Why pydantic-settings instead of `os.getenv` scattered around the code:
  * One place lists every setting the app uses, so `.env.example` can't drift
    silently: a test checks the two match (tests/test_config.py).
  * Values are validated and typed at startup ("fail fast"), not at minute 3
    of a live call when the code first touches a missing key.
  * Secrets are `SecretStr`: they print as '**********' in logs and tracebacks.

The variable names follow each vendor's own convention (LIVEKIT_URL,
DEEPGRAM_API_KEY, GROQ_API_KEY, GOOGLE_API_KEY, ...) because the LiveKit
plugins read those names directly from the environment.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    DEV = "dev"
    CI = "ci"
    PROD = "prod"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # the shell has many unrelated variables; ignore them
        env_ignore_empty=True,  # `KEY=` (blank) means "not set yet", not "set to ''"
    )

    # --- App -----------------------------------------------------------------
    environment: Environment = Environment.DEV
    log_level: str = "INFO"
    # Which clinic this worker answers for. Multi-tenant from day one (ADR-012).
    clinic_external_id: str = "DXB-DC-0001"

    # --- LiveKit Cloud (media + agent hosting) --------------------------------
    livekit_url: str | None = Field(default=None, description="wss://<project>.livekit.cloud")
    livekit_api_key: SecretStr | None = None
    livekit_api_secret: SecretStr | None = None

    # --- Speech: Deepgram (STT Nova-3 / Flux, TTS Aura-2) ---------------------
    deepgram_api_key: SecretStr | None = None
    deepgram_stt_model: str = "nova-3"
    deepgram_stt_language: str = "en"
    # Aura-2 voices are named aura-2-<voice>-<lang>. Athena: smooth, professional.
    deepgram_tts_model: str = "aura-2-athena-en"
    # Arabic (Phase 6, ADR-019): Deepgram Nova-3 hears Gulf Arabic (ar-AE), but Aura-2
    # has no Arabic voice, so Arabic speech comes from LiveKit Inference (needs
    # LIVEKIT_API_KEY/SECRET). Empty arabic_tts_model = no Arabic on this line.
    arabic_stt_language: str = "ar-AE"
    arabic_tts_model: str = "xai/tts-1"
    arabic_tts_voice: str = "ara"
    arabic_tts_language: str = "ar-AE"
    # Backups (Phase 6, plan D6), through LiveKit Inference: a different provider
    # than Deepgram where one exists, so one outage or an exhausted Deepgram
    # credit doesn't silence the call. Empty = no backup.
    backup_stt_model: str = "assemblyai/universal-streaming"
    backup_arabic_stt_model: str = "deepgram/nova-3"  # LiveKit's own Deepgram account
    backup_tts: str = "inworld/inworld-tts-2-flash:Ashley"
    backup_arabic_tts: str = "inworld/inworld-tts-2:Nour"

    # --- LLM: LiveKit Inference, then Groq, then Gemini (ADR-004, ADR-015) ----
    # LiveKit Inference runs on the free Build plan's monthly credit and has no
    # per-minute token cap, which Groq's free tier (8K tokens/min) can't match
    # in a live call. Needs LIVEKIT_API_KEY/SECRET. Empty string = Groq first.
    inference_llm_model: str = "openai/gpt-oss-120b"
    groq_api_key: SecretStr | None = None
    groq_model: str = "openai/gpt-oss-20b"
    # Second Groq model: free-tier limits are per model, so it has its own
    # daily budget. Empty string = no second Groq model.
    groq_fallback_model: str = "openai/gpt-oss-120b"
    google_api_key: SecretStr | None = None  # Gemini (AI Studio) key
    gemini_model: str = "gemini-3.8-flash"
    # Knowledge-base embeddings (ADR-016), same Google key, separate free quota.
    # The database stores 768 numbers per passage: a model change needs a re-ingest.
    embedding_model: str = "gemini-embedding-001"

    # --- Staff alerts (Phase 6): email when a caller leaves a message ----------
    # Resend free tier. Without a verified domain, the recipient must be the
    # Resend account's own email. Both empty = no alerts (messages still saved).
    resend_api_key: SecretStr | None = None
    staff_alert_email: str | None = None

    # --- Supabase (Postgres + Clinic API) ------------------------------------
    supabase_url: AnyHttpUrl | None = None
    supabase_secret_key: SecretStr | None = None  # sb_secret_... server-side only
    supabase_db_url: SecretStr | None = None  # session pooler string (has the DB password)

    # --- Langfuse (observability, EU region) ---------------------------------
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: AnyHttpUrl = AnyHttpUrl("https://cloud.langfuse.com")
    # Send what was said (transcripts, tool arguments) to Langfuse too. Off: it's
    # personal data and Langfuse is outside the UAE (design §14). Timings and
    # token counts are always sent.
    trace_content: bool = False
    # Key for hashing caller numbers before they're stored (agent/telephony.py).
    # Without it, phone calls are stored with no caller id at all.
    caller_hash_key: SecretStr | None = None
    # Warm transfer to a person (agent/handoff.py). Both empty (the free setup):
    # no transfer tool, and the agent takes a message instead.
    staff_transfer_number: str | None = None
    sip_outbound_trunk_id: str | None = None

    def missing(self, *names: str) -> list[str]:
        """Return the env var names (upper case) among `names` that are unset.

        Each phase asks only for what it needs, so Phase 0 can run before
        every account exists, and the error names exactly what to fix.
        """
        return [n.upper() for n in names if getattr(self, n) in (None, "")]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached accessor, so we parse the environment once per process."""
    return Settings()
