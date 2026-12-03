from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class TelemetrySettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    applicationinsights_connection_string: str = Field(
        default="",
        validation_alias=AliasChoices(
            "applicationinsights_connection_string", "research_applicationinsights_connection_string"
        ),
    )
    enable_sensitive_data: bool = False
    otel_service_name: str = ""
    telemetry_sampling_ratio: float = Field(default=1.0, ge=0, le=1)


class Settings(TelemetrySettings):
    azure_tenant_id: str = ""
    api_client_id: str = ""
    browser_client_id: str = ""
    azure_client_id: str = ""
    foundry_project_endpoint: str = ""
    agent_planner: str = "financial-planner"
    agent_company: str = "financial-company"
    agent_fundamental: str = "financial-fundamental"
    agent_knowledge: str = "financial-knowledge"
    agent_forecaster: str = "financial-forecaster"
    agent_report: str = "financial-report"
    cosmos_endpoint: str = ""
    cosmos_database: str = "research"
    cosmos_container: str = "runs"
    sqlite_path: str = "research.db"
    demo_mode: bool = False
    static_dir: str = "frontend/dist"

    @model_validator(mode="after")
    def production_config(self):
        if not self.demo_mode:
            for name in (
                "azure_tenant_id",
                "api_client_id",
                "browser_client_id",
                "azure_client_id",
                "foundry_project_endpoint",
                "cosmos_endpoint",
            ):
                if not getattr(self, name):
                    raise ValueError(f"{name.upper()} is required outside demo mode.")
            if not self.foundry_project_endpoint.startswith("https://"):
                raise ValueError("FOUNDRY_PROJECT_ENDPOINT must use HTTPS.")
        return self
