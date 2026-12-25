import asyncio
import json
import os
import secrets
import socket
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from pydantic import BaseModel

from ..application.catalog import Unavailable
from ..application.feedback import FeedbackConflict
from ..application.scheduling import Busy
from ..contracts.storage import JobError, PartialPublication
from . import candidates, dashboard, documents, evaluations, feedback, questions
from .jobs import Import, Job, Jobs, Management, Publish, Retry, Submitted
from .stdio import INTERFACE_VERSION, identity

MAX_UPLOAD_MIB = 17


class UploadRequest(Request):
    async def stream(self):
        size = 0
        async for chunk in super().stream():
            size += len(chunk)
            if size > MAX_UPLOAD_MIB * 1024 * 1024:
                raise HTTPException(413, "UPLOAD_TOO_LARGE")
            yield chunk

    async def json(self):
        try:
            return await asyncio.to_thread(json.loads, await self.body())
        except (ValueError, RecursionError) as exc:
            raise HTTPException(422, "INVALID_ARGUMENT") from exc


class UploadRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def upload(request: Request):
            return await handle(UploadRequest(request.scope, request.receive))

        return upload


class Error(BaseModel):
    code: str


class Session(BaseModel):
    workspace_id: str
    interface_version: str


class Diagnostics(Session):
    pid: int
    agent: bool
    rerank: bool


def management(lifespan=None):
    app = Management(
        responses={
            status: {"model": Error} for status in (401, 403, 404, 409, 422, 429, 500)
        },
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
        version=INTERFACE_VERSION,
    )

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"code": "INVALID_ARGUMENT"}, 422)

    @app.exception_handler(Busy)
    async def busy(request, exc):
        return JSONResponse({"code": "CORE_BUSY"}, 429)

    @app.exception_handler(PermissionError)
    async def denied(request, exc):
        return JSONResponse({"code": "ACCESS_DENIED"}, 403)

    @app.exception_handler(Exception)
    async def failed(request, exc):
        return JSONResponse({"code": "EXECUTION_FAILED"}, 500)

    @app.exception_handler(HTTPException)
    async def failure(request, exc):
        return JSONResponse({"code": exc.detail}, exc.status_code)

    @app.get("/api/v1/session")
    def session(response: Response) -> Session:
        response.set_cookie(
            app.cookie, app.credential, httponly=True, samesite="strict", path="/api/v1"
        )
        return Session(
            workspace_id=identity(app.jobs.config), interface_version=INTERFACE_VERSION
        )

    uploads = APIRouter(
        route_class=UploadRoute,
        responses={
            413: {
                "model": Error,
                "description": f"JSON body exceeds {MAX_UPLOAD_MIB} MiB",
            }
        },
    )

    @uploads.post("/api/v1/ingestions", status_code=202)
    def ingest(batch: Import) -> Submitted:
        return app.jobs.submit(batch)

    @uploads.post("/api/v1/jobs/{id}/retry", status_code=202)
    def retry(id: str, batch: Retry) -> Submitted:
        return app.jobs.submit(batch, id)

    app.include_router(uploads)
    documents.routes(app)
    feedback.routes(app)
    candidates.routes(app)
    questions.routes(app)

    @app.exception_handler(Unavailable)
    async def missing(request, exc):
        return JSONResponse({"code": "EVIDENCE_UNAVAILABLE"}, 404)

    @app.exception_handler(FeedbackConflict)
    async def feedback_conflict(request, exc):
        return JSONResponse({"code": str(exc)}, 409)

    @app.exception_handler(JobError)
    async def conflict(request, exc):
        return JSONResponse({"code": "VERSION_CONFLICT"}, 409)

    @app.get("/api/v1/ingestions/{id}/preview")
    def preview(id: str) -> PartialPublication:
        return app.jobs.preview(id)

    @app.post("/api/v1/ingestions/{id}/publish", status_code=202)
    def publish(id: str, batch: Publish) -> Submitted:
        return app.jobs.submit(batch, id)

    @app.post("/api/v1/jobs/{id}/cancel", status_code=202)
    def cancel(id: str) -> Submitted:
        app.jobs.get(id).cancel()
        return Submitted(job_id=id)

    @app.get("/api/v1/jobs/{id}")
    def job(id: str) -> Job:
        return app.jobs.get(id)

    @app.get("/api/v1/diagnostics")
    def diagnostics() -> Diagnostics:
        return Diagnostics(
            workspace_id=identity(app.jobs.config),
            interface_version=INTERFACE_VERSION,
            pid=os.getpid(),
            agent=app.jobs.config.features.agent,
            rerank=app.jobs.config.retrieval.reranker.enabled,
        )

    dashboard.routes(app)
    evaluations.routes(app)

    return app


def application(jobs: Jobs, url: str, server, options):
    manager = StreamableHTTPSessionManager(server, stateless=True, json_response=True)
    token = options["token"] if jobs.config.features.mcp else ""

    @asynccontextmanager
    async def lifespan(app):
        async with manager.run():
            yield

    credential = secrets.token_urlsafe()
    cookie = "hub_" + url.split(":")[-1]

    app = management(lifespan)
    app.jobs = jobs
    app.cookie = cookie
    app.credential = credential
    static = Path(__file__).with_name("static")
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True))

    def reject(request: Request):
        headers = request.headers
        path = request.url.path
        if (
            "http://" + headers.get("host", "") != url
            or headers.get("origin", url) != url
            or headers.get("sec-fetch-site", "none") not in ("none", "same-origin")
        ):
            return JSONResponse({"code": "INVALID_ORIGIN"}, 403)
        if headers.get("x-workspace-id", identity(jobs.config)) != identity(
            jobs.config
        ):
            return JSONResponse({"code": "WORKSPACE_MISMATCH"}, 409)
        if headers.get("x-interface-version", INTERFACE_VERSION) != INTERFACE_VERSION:
            return JSONResponse({"code": "INTERFACE_MISMATCH"}, 409)
        if path == "/mcp":
            if not token or not secrets.compare_digest(
                headers.get("authorization", "").encode(), f"Bearer {token}".encode()
            ):
                return JSONResponse({"code": "UNAUTHORIZED"}, 401)
        elif options["command"] != "start":
            return JSONResponse({"code": "NOT_FOUND"}, 404)
        elif request.method != "GET" and "origin" not in headers:
            return JSONResponse({"code": "INVALID_ORIGIN"}, 403)
        elif path == "/api/v1/session":
            if headers.get("x-hub-session") != "1":
                return JSONResponse({"code": "SESSION_REQUIRED"}, 401)
        elif path.startswith("/api/") and request.cookies.get(cookie) != credential:
            return JSONResponse({"code": "SESSION_REQUIRED"}, 401)
        return None

    async def dispatch(scope, receive, send):
        if scope["type"] == "http":
            error = reject(Request(scope))
            if error:
                return await error(scope, receive, send)
            if scope["path"] == "/mcp":
                return await manager.handle_request(scope, receive, send)
        return await app(scope, receive, send)

    return dispatch


async def listen(jobs, server, options, reader, writer):
    port = options["port"]
    host = "127.0.0.1"
    if not 1 <= port <= 65535 or jobs.config.mcp.host != host:
        writer.write(b'{"error":"INVALID_LISTENER"}\n')
        return
    url = f"http://{host}:{port}"
    with socket.socket() as listener:
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            bind = "0.0.0.0" if options.get("container") is True else host
            listener.bind((bind, port))
            listener.listen()
        except OSError:
            writer.write(b'{"error":"PORT_IN_USE"}\n')
            return
        if options["command"] == "mcp" and not options["token"]:
            writer.write(b'{"error":"MCP_TOKEN_REQUIRED"}\n')
            return
        app = application(jobs, url, server, options)
        http = uvicorn.Server(
            uvicorn.Config(app, proxy_headers=False, access_log=False, ws="none")
        )
        serving = asyncio.create_task(http.serve(sockets=[listener]))
        try:
            while not http.started and not serving.done():
                await asyncio.sleep(0.01)
            if not serving.done():
                writer.write(json.dumps({"url": url}).encode() + b"\n")
                await reader.read(1)
        finally:
            http.should_exit = True
            await serving


if __name__ == "__main__":
    print(json.dumps(management().openapi(), sort_keys=True))
