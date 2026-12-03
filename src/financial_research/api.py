import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated

import httpx
import uvicorn
from azure.cosmos.aio import CosmosClient
from azure.identity.aio import DefaultAzureCredential
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from .auth import Identity, Principal
from .config import Settings
from .models import Approval, ResearchRequest, Run, WorkIQAuthorization, WorkIQAuthorizationRequest
from .pdf import build_report_pdf
from .research import DemoGateway, FoundryGateway, ResearchError, ResearchService
from .roles import ROLES, STEP_ROLES
from .store import Conflict, CosmosStore, SQLiteStore
from .telemetry import configure_telemetry


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    configure_telemetry(config, "financial-research-web")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with httpx.AsyncClient() as http:
            credential = None
            identity = None
            if config.demo_mode:
                store = SQLiteStore(config.sqlite_path)
                gateway = DemoGateway()
            else:
                credential = DefaultAzureCredential()
                store = CosmosStore(
                    CosmosClient(config.cosmos_endpoint, credential=credential),
                    config.cosmos_database,
                    config.cosmos_container,
                )
                identity = Identity(config)
                gateway = FoundryGateway(config, http)
            app.state.service = ResearchService(store, gateway)
            app.state.identity = identity
            try:
                yield
            finally:
                await store.close()
                if identity:
                    identity.close()
                if credential:
                    await credential.close()

    app = FastAPI(title="Financial Research Agent", lifespan=lifespan)

    @app.exception_handler(Conflict)
    async def conflict_handler(request: Request, error: Conflict):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.exception_handler(ResearchError)
    async def research_error_handler(request: Request, error: ResearchError):
        return JSONResponse(status_code=502, content={"detail": str(error)})

    @app.middleware("http")
    async def private_responses(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    async def principal(request: Request) -> Principal:
        if config.demo_mode:
            return Principal("demo", "")
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401, "Sign in to access research.", headers={"WWW-Authenticate": "Bearer"})
        return await asyncio.to_thread(request.app.state.identity.validate, token)

    async def token_for(request: Request, user: Principal) -> str:
        return "" if config.demo_mode else await request.app.state.identity.foundry_token(user)

    async def load_run(request: Request, user: Principal, run_id: str) -> Run:
        run = await request.app.state.service.store.get(user.owner, run_id)
        if run is None:
            raise HTTPException(404, "Research run not found.")
        return run

    @app.get("/healthz")
    async def health():
        return {"status": "ok"}

    @app.get("/api/config")
    async def browser_config():
        return {
            "demo": config.demo_mode,
            "tenantId": config.azure_tenant_id,
            "clientId": config.browser_client_id,
            "scope": f"api://{config.api_client_id}/access_as_user",
            "agents": {
                role: {"name": getattr(config, f"agent_{role}"), "label": spec.label, "source": spec.source}
                for role, spec in ROLES.items()
            },
            "routing": STEP_ROLES,
        }

    @app.get("/api/runs")
    async def list_runs(request: Request, user: Annotated[Principal, Depends(principal)]):
        runs = await request.app.state.service.store.list(user.owner)
        return [
            {"id": r.id, "title": r.plan.title, "status": r.status, "updated_at": r.updated_at} for r in runs
        ]

    @app.post("/api/workiq/authorization")
    async def authorize_workiq(
        body: WorkIQAuthorizationRequest,
        request: Request,
        user: Annotated[Principal, Depends(principal)],
    ) -> list[WorkIQAuthorization]:
        token = await token_for(request, user)
        gateway = request.app.state.service.gateway
        return list(
            await asyncio.gather(
                gateway.authorize_workiq("knowledge", token),
                gateway.authorize_workiq("forecaster", token),
            )
        )

    @app.post("/api/runs", status_code=201)
    async def create_run(
        body: ResearchRequest, request: Request, user: Annotated[Principal, Depends(principal)]
    ):
        return await request.app.state.service.create(user.owner, body, await token_for(request, user))

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str, request: Request, user: Annotated[Principal, Depends(principal)]):
        return await load_run(request, user, run_id)

    @app.get("/api/runs/{run_id}/activities/{activity_id}/payload")
    async def activity_payload(
        run_id: str, activity_id: str, request: Request, user: Annotated[Principal, Depends(principal)]
    ):
        run = await load_run(request, user, run_id)
        activities = run.planning_activity + [
            item for result in run.results.values() for item in result.activity
        ]
        activity = next((item for item in activities if item.id == activity_id), None)
        if activity is None:
            raise HTTPException(404, "X-ray call not found.")
        values: dict[str, str | None] = {}
        for field in ("input", "output"):
            reference = getattr(activity, f"{field}_ref")
            text = getattr(activity, field)
            if reference is not None:
                text = await request.app.state.service.store.get_payload(
                    user.owner, run_id, activity_id, reference
                )
                if text is None:
                    raise ResearchError("The saved X-ray payload is unavailable. Retry or check server logs.")
            values[field] = text
            values[f"{field}_ref"] = reference
        return values

    @app.put("/api/runs/{run_id}/approval")
    async def approve(
        run_id: str, body: Approval, request: Request, user: Annotated[Principal, Depends(principal)]
    ):
        run = await load_run(request, user, run_id)
        try:
            return await request.app.state.service.approve(run, body.revision, body.plan)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/runs/{run_id}/advance")
    async def advance(run_id: str, request: Request, user: Annotated[Principal, Depends(principal)]):
        run = await load_run(request, user, run_id)
        token = await token_for(request, user)
        if "application/x-ndjson" not in request.headers.get("accept", ""):
            return await request.app.state.service.advance(run, token)

        async def events():
            queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=16)

            async def update(observed: Run) -> None:
                frame = '{"type":"run","run":' + observed.model_dump_json() + "}\n"
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(frame)

            async def execute() -> None:
                try:
                    finished = await request.app.state.service.advance(run, token, on_update=update)
                    await queue.put('{"type":"complete","run":' + finished.model_dump_json() + "}\n")
                except asyncio.CancelledError:
                    raise
                except (Conflict, ResearchError) as error:
                    await queue.put(json.dumps({"type": "error", "detail": str(error)}) + "\n")
                except Exception:
                    logging.getLogger(__name__).exception("Research stream failed for run %s", run_id)
                    await queue.put(
                        json.dumps(
                            {
                                "type": "error",
                                "detail": "Research streaming failed. Refresh the run and retry.",
                            }
                        )
                        + "\n"
                    )
                await queue.put(None)

            task = asyncio.create_task(execute())
            try:
                while True:
                    try:
                        frame = await asyncio.wait_for(queue.get(), timeout=15)
                    except TimeoutError:
                        yield '{"type":"heartbeat"}\n'
                        continue
                    if frame is None:
                        break
                    yield frame
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

        return StreamingResponse(
            events(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/runs/{run_id}/report", response_class=PlainTextResponse)
    async def report(run_id: str, request: Request, user: Annotated[Principal, Depends(principal)]):
        run = await load_run(request, user, run_id)
        if run.status != "completed":
            raise HTTPException(409, "The report is not complete.")
        return run.results[run.plan.steps[-1].id].text

    @app.get("/api/runs/{run_id}/report.pdf")
    async def report_pdf(run_id: str, request: Request, user: Annotated[Principal, Depends(principal)]):
        run = await load_run(request, user, run_id)
        if run.status != "completed":
            raise HTTPException(409, "The report is not complete.")
        return Response(
            await asyncio.to_thread(build_report_pdf, run),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="research-{run.id}.pdf"'},
        )

    static = Path(config.static_dir)
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True), name="dashboard")
    if config.applicationinsights_connection_string:
        FastAPIInstrumentor.instrument_app(app, excluded_urls=".*/healthz$")
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = Settings()
    uvicorn.run(create_app(settings), host="127.0.0.1" if settings.demo_mode else "0.0.0.0", port=8000)
