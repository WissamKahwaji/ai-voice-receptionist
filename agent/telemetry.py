"""Traces to Langfuse over OpenTelemetry (design doc §12, ADR-010, ADR-017).

LiveKit Agents already records a span for every turn, LLM call, tool call and
TTS request: the same spans LiveKit Cloud's Agent insights shows. We don't
instrument anything by hand; we only give the SDK a second place to send them.
OpenTelemetry (OTel) is the vendor-neutral format, so swapping Langfuse for
another backend later is a change of endpoint, not of code.

One call = one Langfuse session (`langfuse.session.id` = our call id), so a
trace in Langfuse and a row in the `calls` table point at each other.

Content (what the caller and the agent said, tool arguments and results) is
NOT exported unless TRACE_CONTENT=true. Langfuse's servers are outside the
UAE, and a caller's name, number and date of birth are health-adjacent
personal data (design §14). With content off, the SDK strips every content
attribute before export and keeps the timings, token counts and model names,
which is what latency and cost work needs. This only affects what *we* send to
Langfuse; LiveKit Cloud's own copy follows the project's redaction setting.
"""

from __future__ import annotations

import base64
import logging

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.util.types import AttributeValue

from agent.config import Settings

logger = logging.getLogger("receptionist.telemetry")


def langfuse_target(settings: Settings) -> tuple[str, dict[str, str]] | None:
    """Langfuse's OTLP endpoint and auth headers, or None without keys."""
    if settings.langfuse_public_key is None or settings.langfuse_secret_key is None:
        return None
    pair = (
        f"{settings.langfuse_public_key.get_secret_value()}:"
        f"{settings.langfuse_secret_key.get_secret_value()}"
    )
    # The exporter uses the endpoint as given, so it includes /v1/traces.
    endpoint = str(settings.langfuse_base_url).rstrip("/") + "/api/public/otel/v1/traces"
    headers = {
        "Authorization": "Basic " + base64.b64encode(pair.encode()).decode(),
        # Realtime ingestion: spans show up in seconds, not up to 10 minutes.
        "x-langfuse-ingestion-version": "4",
    }
    return endpoint, headers


def setup_tracing(settings: Settings, metadata: dict[str, AttributeValue]) -> TracerProvider | None:
    """Route this call's spans to Langfuse. Returns the provider so the caller can
    flush it when the call ends (a batch processor holds spans in memory)."""
    from livekit.agents.telemetry import set_tracer_provider

    target = langfuse_target(settings)
    if target is None:
        logger.info("LANGFUSE keys not set: traces go to LiveKit Cloud only")
        return None
    endpoint, headers = target
    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint, headers=headers)))
    set_tracer_provider(provider, metadata=metadata, allow_pii=settings.trace_content)
    return provider


def call_metadata(
    *, call_id: str | None, room: str, clinic: str, prompt_version: str, environment: str
) -> dict[str, AttributeValue]:
    """Attributes stamped on every span of the call. No personal data here."""
    return {
        # Groups the call's traces into one Langfuse session. The room name is
        # the fallback when the Clinic API was down and there's no call id.
        "langfuse.session.id": call_id or room,
        "langfuse.trace.metadata.clinic": clinic,
        "langfuse.trace.metadata.prompt_version": prompt_version,
        "langfuse.environment": environment,
    }
