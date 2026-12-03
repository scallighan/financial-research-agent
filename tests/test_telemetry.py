import json
import logging
from unittest.mock import Mock

import httpx
import pytest
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from financial_research import research, telemetry
from financial_research.config import Settings, TelemetrySettings
from financial_research.research import FoundryGateway, ResearchError


def test_hosted_destination_uses_app_owned_environment_name(monkeypatch):
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    monkeypatch.setenv("RESEARCH_APPLICATIONINSIGHTS_CONNECTION_STRING", "hosted-destination")
    assert TelemetrySettings().applicationinsights_connection_string == "hosted-destination"
    monkeypatch.setenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "platform-destination")
    assert TelemetrySettings().applicationinsights_connection_string == "platform-destination"


@pytest.fixture
def destination(monkeypatch):
    logs = InMemoryLogRecordExporter()
    provider = LoggerProvider()
    provider.add_log_record_processor(SimpleLogRecordProcessor(logs))
    configure = Mock()
    credential_factory = Mock()
    monkeypatch.setattr(telemetry, "_configuration", None)
    monkeypatch.setattr(telemetry, "use_microsoft_opentelemetry", configure)
    monkeypatch.setattr(telemetry, "DefaultAzureCredential", credential_factory)
    monkeypatch.setattr(telemetry, "get_logger_provider", lambda: provider)
    monkeypatch.setattr(telemetry.atexit, "register", Mock())
    monkeypatch.setenv("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT", "false")
    for name in ("financial_research.payload", "agent_framework"):
        logger = logging.getLogger(name)
        monkeypatch.setattr(logger, "handlers", [])
        monkeypatch.setattr(logger, "level", logging.NOTSET)
        monkeypatch.setattr(logger, "propagate", True)
    yield logs, configure, credential_factory
    provider.shutdown()


def test_setup_is_once_with_keyless_ingestion_and_no_sensitive_console(destination, monkeypatch, capsys):
    logs, configure, credential_factory = destination
    monkeypatch.setenv("FOUNDRY_AGENT_INSTANCE_CLIENT_ID", "hosted-identity")
    settings = TelemetrySettings(
        applicationinsights_connection_string="test-connection",
        enable_sensitive_data=True,
    )
    telemetry.configure_telemetry(settings, "financial-public")
    telemetry.configure_telemetry(settings, "financial-public")
    assert configure.call_count == 1
    options = configure.call_args.kwargs
    assert options["azure_monitor_exporter_credential"] is credential_factory.return_value
    assert options["azure_monitor_exporter_disable_offline_storage"] is True
    assert options["enable_sensitive_data"] is True
    assert options["sampling_ratio"] == 1
    assert options["resource"].attributes["service.name"] == "financial-public"
    assert credential_factory.call_args.kwargs == {"managed_identity_client_id": "hosted-identity"}
    telemetry.record_payload("research.prompt", "Private workplace content", {}, enabled=True)
    assert len(logs.get_finished_logs()) == 1
    assert "Private workplace content" not in str(capsys.readouterr())
    with pytest.raises(RuntimeError, match="already configured"):
        telemetry.configure_telemetry(TelemetrySettings(), "different")


def test_no_destination_does_not_initialize_console_exporter(destination):
    _, configure, _ = destination
    telemetry.configure_telemetry(TelemetrySettings(), "local-demo")
    configure.assert_not_called()
    with pytest.raises(ValueError, match="requires APPLICATIONINSIGHTS"):
        telemetry.configure_telemetry(TelemetrySettings(enable_sensitive_data=True), "local-demo")


@pytest.mark.parametrize("capture", [False, True])
async def test_gateway_content_capture_is_complete_correlated_and_excludes_auth(
    destination, capture, monkeypatch
):
    logs, _, _ = destination
    telemetry.configure_telemetry(
        TelemetrySettings(
            applicationinsights_connection_string="test-connection",
            enable_sensitive_data=capture,
        ),
        "financial-research-web",
    )
    spans = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    monkeypatch.setattr(research, "tracer", provider.get_tracer("test"))
    artifact = "Workplace evidence \U0001f4c8 " * 900
    payload = {
        "operation": "research",
        "run_id": "run-123",
        "step": {"id": "internal"},
        "request": {"objective": "Private earnings question"},
    }
    body = {
        "status": "completed",
        "output": [{"type": "message", "content": [{"type": "output_text", "text": artifact}]}],
    }
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    ) as client:
        gateway = FoundryGateway(
            Settings(
                demo_mode=True,
                foundry_project_endpoint="https://foundry",
                enable_sensitive_data=capture,
            ),
            client,
        )
        assert await gateway.respond("knowledge", payload, "secret-delegated-token") == artifact
    records = [item.log_record for item in logs.get_finished_logs()]
    if capture:
        for event, expected in (("research.prompt", json.dumps(payload)), ("research.response", artifact)):
            parts = [r for r in records if r.body == event]
            assert "".join(r.attributes["payload.text"] for r in parts) == expected
            assert [r.attributes["payload.part"] for r in parts] == list(range(1, len(parts) + 1))
            assert all(r.attributes["payload.parts"] == len(parts) for r in parts)
        assert all(r.attributes["research.run.id"] == "run-123" for r in records)
        context = spans.get_finished_spans()[0].get_span_context()
        assert context is not None
        assert all(r.trace_id == context.trace_id for r in records)
        assert "secret-delegated-token" not in str([dict(r.attributes) for r in records])
        assert "Authorization" not in str([dict(r.attributes) for r in records])
    else:
        assert records == []
    provider.shutdown()


async def test_failed_gateway_call_emits_error_span_but_not_raw_upstream_body(destination, monkeypatch):
    logs, _, _ = destination
    telemetry.configure_telemetry(
        TelemetrySettings(
            applicationinsights_connection_string="test-connection", enable_sensitive_data=True
        ),
        "financial-research-web",
    )
    spans = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    monkeypatch.setattr(research, "tracer", provider.get_tracer("test"))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(403, text="raw-secret-from-provider"))
    ) as client:
        gateway = FoundryGateway(
            Settings(demo_mode=True, foundry_project_endpoint="https://foundry", enable_sensitive_data=True),
            client,
        )
        with pytest.raises(ResearchError, match="HTTP 403"):
            await gateway.respond("company", {"operation": "research"}, "private-token")
    assert spans.get_finished_spans()[0].status.is_ok is False
    assert [r.log_record.body for r in logs.get_finished_logs()] == ["research.prompt"]
    assert "raw-secret-from-provider" not in str(spans.get_finished_spans()[0].events)
    provider.shutdown()
