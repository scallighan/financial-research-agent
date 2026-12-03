from dataclasses import dataclass


@dataclass(frozen=True)
class AgentRole:
    label: str
    source: str


ROLES = {
    "planner": AgentRole("Planner / Orchestrator", "No retrieval tools"),
    "company": AgentRole("Company Agent", "Web IQ"),
    "fundamental": AgentRole("Fundamental & Technical Agent", "Web IQ"),
    "knowledge": AgentRole("Knowledge Agent", "Work IQ"),
    "forecaster": AgentRole("Forecaster Agent", "Supplied evidence + opt-in site-scoped Work IQ"),
    "report": AgentRole("Report Agent", "Supplied evidence only"),
}

STEP_ROLES = {
    "company": "company",
    "earnings": "company",
    "fundamentals": "fundamental",
    "technicals": "fundamental",
    "sec": "fundamental",
    "workplace": "knowledge",
    "knowledge": "knowledge",
    "forecast": "forecaster",
    "report": "report",
}
