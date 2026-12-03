from __future__ import annotations

import atexit
import logging
import os
from threading import Lock

from agent_framework.observability import enable_instrumentation
from azure.identity import DefaultAzureCredential
from microsoft.opentelemetry import use_microsoft_opentelemetry
from opentelemetry._logs import get_logger_provider
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.sdk.resources import Resource

from .config import TelemetrySettings

_lock = Lock()
_configuration: tuple[str, str, bool, float] | None = None
_payload_logger = logging.getLogger("financial_research.payload")
_payload_logger.addHandler(logging.NullHandler())
_payload_logger.propagate = False
_usage_logger = logging.getLogger("financial_research.usage")


def configure_telemetry(settings: TelemetrySettings, service_name: str) -> None:
    global _configuration
    capture = settings.enable_sensitive_data
    configuration = (
        settings.applicationinsights_connection_string,
        settings.otel_service_name or service_name,
        capture,
        settings.telemetry_sampling_ratio,
    )
    with _lock:
        if _configuration is not None:
            if _configuration != configuration:
                raise RuntimeError("Telemetry is already configured differently in this process.")
            return
        if capture and not settings.applicationinsights_connection_string:
            raise ValueError("ENABLE_SENSITIVE_DATA requires APPLICATIONINSIGHTS_CONNECTION_STRING.")
        os.environ["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] = str(capture).lower()
        if not settings.applicationinsights_connection_string:
            enable_instrumentation(enable_sensitive_data=False)
            return
        credential = DefaultAzureCredential(
            managed_identity_client_id=os.getenv("FOUNDRY_AGENT_INSTANCE_CLIENT_ID")
            or os.getenv("AZURE_CLIENT_ID"),
        )
        atexit.register(credential.close)
        use_microsoft_opentelemetry(
            enable_azure_monitor=True,
            azure_monitor_connection_string=configuration[0],
            azure_monitor_exporter_credential=credential,
            azure_monitor_exporter_disable_offline_storage=True,
            enable_sensitive_data=capture,
            sampling_ratio=settings.telemetry_sampling_ratio,
            resource=Resource.create({"service.name": configuration[1]}),
            logger_name="financial_research",
            instrumentation_options={"fastapi": {"enabled": False}},
        )
        # Payloads go only to the telemetry destination, never the console logger.
        _payload_logger.addHandler(LoggingHandler(logger_provider=get_logger_provider()))
        _payload_logger.setLevel(logging.INFO)
        framework_logger = logging.getLogger("agent_framework")
        framework_logger.addHandler(LoggingHandler(logger_provider=get_logger_provider()))
        framework_logger.setLevel(logging.INFO)
        framework_logger.propagate = False
        enable_instrumentation(enable_sensitive_data=capture)
        _configuration = configuration


def record_usage(event: str, run_id: str, status: str, *, step_id: str = "", step_kind: str = "") -> None:
    _usage_logger.info(
        event,
        extra={
            "event.name": event,
            "research.run.id": run_id,
            "research.run.status": status,
            "research.step.id": step_id,
            "research.step.kind": step_kind,
        },
    )


def record_payload(event: str, text: str, attributes: dict[str, str], *, enabled: bool) -> None:
    if not enabled:
        return
    # Each part stays below Azure Monitor's property-size limit, including UTF-8 text.
    part_size = 4_000
    parts = max(1, (len(text) + part_size - 1) // part_size)
    for index in range(parts):
        _payload_logger.info(
            event,
            extra={
                **attributes,
                "event.name": event,
                "payload.part": index + 1,
                "payload.parts": parts,
                "payload.length": len(text),
                "payload.text": text[index * part_size : (index + 1) * part_size],
            },
        )
