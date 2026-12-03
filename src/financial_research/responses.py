from __future__ import annotations

import json
import re
import time
from collections.abc import Awaitable, Callable
from hashlib import sha256
from typing import Literal

import httpx

from .models import Activity, WorkIQAuthorization

type ActivityCallback = Callable[[Activity], Awaitable[None]]
type TextCallback = Callable[[str], Awaitable[None]]


def redact_payload(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: "[REDACTED]"
            if re.sub(r"[^a-z]", "", str(key).lower())
            in {
                "authorization",
                "proxyauthorization",
                "cookie",
                "setcookie",
                "password",
                "apikey",
                "subscriptionkey",
                "ocpapimsubscriptionkey",
                "accesstoken",
                "refreshtoken",
                "idtoken",
                "clientsecret",
                "secret",
                "token",
            }
            else redact_payload(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_payload(item) for item in value]
    if isinstance(value, str):
        if value.lstrip().startswith(("{", "[")):
            try:
                return redact_payload(json.loads(value))
            except json.JSONDecodeError:
                pass
        value = re.sub(r"(?i)\bBearer\s+[a-z0-9._~+/-]+=*", "Bearer [REDACTED]", value)
        return re.sub(
            r"(?i)([?&](?:access_token|refresh_token|id_token|api[_-]?key|sig|code|state)=)[^&\s\"<>]+",
            r"\1[REDACTED]",
            value,
        )
    return value


class ResearchError(Exception):
    pass


class WorkIQConsentRequired(ResearchError):
    def __init__(self, authorization: WorkIQAuthorization):
        super().__init__("Work IQ authorization is required. Use Connect Work IQ in the app, then retry.")
        self.authorization = authorization


def update_activity(items: list[Activity], activity: Activity) -> None:
    for index, item in enumerate(items):
        if item.id == activity.id:
            items[index] = activity.model_copy()
            return
    items.append(activity.model_copy())


class HostedResponse:
    def __init__(
        self,
        agent: Activity,
        callback: ActivityCallback | None,
        on_text: TextCallback | None = None,
    ):
        self.agent = agent
        self.callback = callback
        self.calls: dict[str, Activity] = {}
        self.started: dict[str, float] = {}
        self.terminal: dict | None = None
        self.on_text = on_text
        self.preview_bytes = 0
        self.text_length = 0

    def capture(self, activity: Activity, field: Literal["input", "output"], value: object) -> None:
        if value is None:
            return
        cleaned = redact_payload(value)
        text = cleaned if isinstance(cleaned, str) else json.dumps(cleaned, ensure_ascii=False)
        encoded = text.encode("utf-8")
        reference = sha256(encoded).hexdigest()
        if getattr(activity, f"{field}_ref") == reference:
            return
        activity.payloads = {**activity.payloads, field: text}
        setattr(activity, f"{field}_ref", reference)
        previous = (getattr(activity, field) or "").encode("utf-8")
        limit = min(2000, max(0, 32_000 - self.preview_bytes + len(previous)))
        preview = encoded[:limit].decode("utf-8", errors="ignore")
        marker = "\n[Preview; expand Input / output to load the full payload]"
        if len(encoded) > limit:
            preview = (
                encoded[: limit - len(marker)].decode("utf-8", errors="ignore") + marker
                if limit >= len(marker)
                else ""
            )
        self.preview_bytes += len(preview.encode("utf-8")) - len(previous)
        setattr(activity, field, preview)

    async def emit(self, activity: Activity) -> None:
        if self.callback:
            await self.callback(activity)

    async def item(self, item: dict) -> None:
        kind = item.get("type")
        if kind == "oauth_consent_request":
            if self.agent.role not in ("knowledge", "forecaster"):
                raise ResearchError("Unexpected OAuth consent request from a public research agent.")
            try:
                authorization = WorkIQAuthorization(
                    role=self.agent.role,
                    status="consent_required",
                    consent_link=item.get("consent_link"),
                )
            except ValueError as error:
                raise ResearchError(
                    "Work IQ returned an invalid consent link. Check the connection."
                ) from error
            raise WorkIQConsentRequired(authorization)
        if kind in ("mcp_approval_request", "function_approval_request"):
            raise ResearchError("Tool consent or approval is required in Foundry before continuing.")
        if kind == "function_call":
            identifier, name = item.get("call_id"), item.get("name")
            if not isinstance(identifier, str) or not isinstance(name, str) or not name or len(name) > 200:
                raise ResearchError("Foundry returned an invalid tool call.")
            created = identifier not in self.calls
            if created:
                if len(self.calls) >= 256:
                    raise ResearchError("The step exceeded 256 tool calls; narrow its scope.")
                activity = Activity(
                    kind="tool",
                    name=name,
                    role=self.agent.role,
                    parent_id=self.agent.id,
                    response_id=self.agent.response_id,
                )
                self.calls[identifier] = activity
                self.started[identifier] = time.monotonic()
            activity = self.calls[identifier]
            previous_input = activity.input_ref
            if item.get("arguments"):
                self.capture(activity, "input", item["arguments"])
            if created or previous_input != activity.input_ref:
                await self.emit(activity)
        elif kind == "function_call_output":
            identifier = item.get("call_id")
            if not isinstance(identifier, str) or identifier not in self.calls:
                raise ResearchError("Foundry returned a result for an unknown tool call.")
            activity = self.calls[identifier]
            if activity.status != "running":
                return
            result = item.get("output")
            self.capture(activity, "output", result)
            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except json.JSONDecodeError:
                    result = None
            failed = isinstance(result, dict) and (
                result.get("isError") is True or result.get("is_error") is True
            )
            activity.status = "failed" if failed else "returned"
            activity.duration_ms = max(0, int((time.monotonic() - self.started[identifier]) * 1000))
            await self.emit(activity)

    async def consume(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "response.created":
            identifier = event.get("response", {}).get("id")
            if isinstance(identifier, str):
                self.agent.response_id = identifier
                await self.emit(self.agent)
        elif kind in ("response.output_item.added", "response.output_item.done"):
            await self.item(event["item"])
        elif kind == "response.output_text.delta":
            delta = event.get("delta")
            if not isinstance(delta, str):
                raise ResearchError("Foundry returned an invalid text delta.")
            self.text_length += len(delta)
            if self.text_length > 40_000:
                raise ResearchError("The research artifact exceeded 40,000 characters; narrow this step.")
            if self.on_text:
                await self.on_text(delta)
        elif kind in ("response.completed", "response.failed", "response.incomplete"):
            body = event["response"]
            for item in body.get("output", []):
                await self.item(item)
            self.terminal = body
        elif kind == "error":
            raise ResearchError("Foundry returned a streaming error. Check agent access and logs.")

    async def read(self, response: httpx.Response) -> str:
        try:
            if response.headers.get("content-type", "").split(";")[0] != "text/event-stream":
                body = await response.aread()
                if len(body) > 4_000_000:
                    raise ResearchError("Foundry returned an oversized response; narrow this step.")
                await self.consume({"type": "response.completed", "response": json.loads(body)})
            else:
                data: list[str] = []
                size = 0
                async for line in response.aiter_lines():
                    if not line:
                        if data:
                            await self.event("\n".join(data))
                            data, size = [], 0
                            if self.terminal is not None:
                                break
                    elif line.startswith("data:"):
                        value = line[5:].lstrip(" ")
                        size += len(value)
                        if size > 2_000_000:
                            raise ResearchError("Foundry returned an oversized event; narrow this step.")
                        data.append(value)
                if data and self.terminal is None:
                    await self.event("\n".join(data))
            body = self.terminal
            if not body or body.get("status") != "completed":
                raise ResearchError("Foundry did not complete the response. Check tool consent and logs.")
            text = "\n".join(
                content["text"]
                for item in body.get("output", [])
                if item.get("type") == "message"
                for content in item.get("content", [])
                if content.get("type") == "output_text" and isinstance(content.get("text"), str)
            )
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise ResearchError("Foundry returned an invalid response or activity stream.") from error
        finally:
            for activity in self.calls.values():
                if activity.status == "running":
                    activity.status = "interrupted"
                    await self.emit(activity)
        if not text.strip():
            raise ResearchError("Foundry returned no research artifact. Check tool access and consent.")
        if len(text) > 40_000:
            raise ResearchError("The research artifact exceeded 40,000 characters; narrow this step.")
        self.capture(self.agent, "output", text)
        return text

    async def event(self, data: str) -> None:
        if data != "[DONE]":
            await self.consume(json.loads(data))
