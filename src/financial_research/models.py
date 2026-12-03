from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal, Self
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

Kind = Literal[
    "company", "fundamentals", "earnings", "sec", "technicals", "workplace", "knowledge", "forecast", "report"
]


def now() -> str:
    return datetime.now(UTC).isoformat()


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResearchRequest(StrictModel):
    objective: str = Field(min_length=10, max_length=4000)
    tickers: list[str] = Field(default_factory=list, max_length=10)
    include_workplace: bool = False


class WorkIQAuthorizationRequest(StrictModel):
    include_workplace: Literal[True]


class WorkIQAuthorization(StrictModel):
    role: str = Field(pattern=r"^(knowledge|forecaster)$")
    status: Literal["ready", "consent_required"]
    consent_link: str | None = Field(default=None, max_length=8192)

    @model_validator(mode="after")
    def valid_consent(self) -> Self:
        if self.status == "ready":
            if self.consent_link is not None:
                raise ValueError("A ready connection must not include a consent link.")
            return self
        link = self.consent_link or ""
        if not link or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in link):
            raise ValueError("Work IQ returned an invalid consent link.")
        parts = urlsplit(link)
        if (
            parts.scheme != "https"
            or not re.fullmatch(r"logic-apis-[a-z0-9-]+\.consent\.azure-apim\.net", parts.hostname or "")
            or parts.port not in (None, 443)
            or parts.username is not None
            or parts.password is not None
            or parts.fragment
            or parts.path != "/login"
            or not parts.query
        ):
            raise ValueError("Work IQ returned an unsupported consent destination.")
        return self


class PlanStep(StrictModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")
    title: str = Field(min_length=1, max_length=160)
    kind: Kind
    instruction: str = Field(min_length=1, max_length=2000)
    depends_on: list[str] = Field(default_factory=list, max_length=12)


class Plan(StrictModel):
    title: str = Field(min_length=1, max_length=160)
    steps: list[PlanStep] = Field(min_length=2, max_length=12)

    @model_validator(mode="after")
    def valid_graph(self) -> Self:
        seen: set[str] = set()
        for step in self.steps:
            if step.id in seen:
                raise ValueError("Step IDs must be unique.")
            if len(set(step.depends_on)) != len(step.depends_on):
                raise ValueError("Dependencies must be unique.")
            if any(dependency not in seen for dependency in step.depends_on):
                raise ValueError("Steps must follow dependency order without cycles or unknown dependencies.")
            seen.add(step.id)
        if self.steps[-1].kind != "report" or any(s.kind == "report" for s in self.steps[:-1]):
            raise ValueError("Exactly one report must be the final step.")
        if set(self.steps[-1].depends_on) != seen - {self.steps[-1].id}:
            raise ValueError("The final report must depend on every research step.")
        self.check_privacy()
        return self

    def check_privacy(self, *, forecaster_workplace: bool = False) -> None:
        # Workplace evidence must never flow to a public Web IQ-enabled agent.
        private: set[str] = set()
        for step in self.steps:
            if step.kind in (
                "company",
                "fundamentals",
                "earnings",
                "sec",
                "technicals",
            ) and private.intersection(step.depends_on):
                raise ValueError("Public research cannot depend on workplace evidence.")
            if (
                step.kind in ("workplace", "knowledge")
                or forecaster_workplace
                and step.kind == "forecast"
                or private.intersection(step.depends_on)
            ):
                private.add(step.id)


class Activity(StrictModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    kind: Literal["agent", "tool"]
    name: str = Field(min_length=1, max_length=200)
    role: str
    status: Literal["running", "completed", "returned", "failed", "interrupted"] = "running"
    started_at: str = Field(default_factory=now)
    duration_ms: int | None = Field(default=None, ge=0)
    parent_id: str | None = None
    response_id: str | None = None
    demo: bool = False
    input: str | None = None
    output: str | None = None
    input_ref: str | None = None
    output_ref: str | None = None
    payloads: dict[Literal["input", "output"], str] = Field(default_factory=dict, exclude=True, repr=False)


class StepResult(StrictModel):
    status: Literal["pending", "running", "completed", "failed"] = "pending"
    text: str = ""
    error: str | None = None
    activity: list[Activity] = Field(default_factory=list)


class Run(StrictModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    owner: str
    created_at: str = Field(default_factory=now)
    updated_at: str = Field(default_factory=now)
    revision: int = 0
    request: ResearchRequest
    plan: Plan
    status: Literal["awaiting_approval", "approved", "running", "completed", "failed"] = "awaiting_approval"
    results: dict[str, StepResult] = Field(default_factory=dict)
    error: str | None = None
    lease_until: str | None = None
    planning_activity: list[Activity] = Field(default_factory=list)

    def check_workplace(self) -> None:
        if not self.request.include_workplace and any(
            s.kind in ("workplace", "knowledge") for s in self.plan.steps
        ):
            raise ValueError("Workplace research was not authorized for this request.")
        self.plan.check_privacy(forecaster_workplace=self.request.include_workplace)


class Approval(StrictModel):
    revision: int = Field(ge=0)
    plan: Plan
