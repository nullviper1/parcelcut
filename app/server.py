"""Scoped projections over HTTP. No arbitrary remote lookups or credentials in the order body."""

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi import Request as HTTP
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.site import read_config
from app.store import Forbidden, Offline, Store
from parcelcut_sdk.codec import MAX_BYTES, decode
from parcelcut_sdk.identity import Challenge, Intent, Request, Retire, Scope, Signed


class Invalid(Exception):
    def __init__(self, status):
        self.status = status


async def parse(req, model):
    if req.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise Invalid(415)
    buf = bytearray()
    async for chunk in req.stream():
        if len(chunk) + len(buf) > MAX_BYTES:
            raise Invalid(413)
        buf.extend(chunk)
    try:
        return model.model_validate(decode(bytes(buf)))
    except (ValueError, TypeError, RecursionError):
        raise Invalid(422) from None


def make(plan, store):
    if plan.revision != store.roster.revision:
        raise Offline()

    @asynccontextmanager
    async def lifecycle(app):
        await run_in_threadpool(store.ready)
        try:
            yield
        finally:
            store.close()

    api = FastAPI(
        title="Parcelcut",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifecycle,
    )

    @api.middleware("http")
    async def headers(req, call_next):
        res = await call_next(req)
        res.headers["Cache-Control"] = "no-store"
        res.headers["X-Content-Type-Options"] = "nosniff"
        res.headers["X-Parcelcut-Revision"] = plan.revision
        return res

    @api.exception_handler(Forbidden)
    @api.exception_handler(Invalid)
    @api.exception_handler(Offline)
    @api.exception_handler(SQLAlchemyError)
    async def error(req, exc):
        code = (
            exc.status if isinstance(exc, Invalid) else 403 if isinstance(exc, Forbidden) else 503
        )
        return JSONResponse(
            {"error": "request_refused" if code < 500 else "service_unavailable"}, status_code=code
        )

    @api.get("/live")
    def live():
        return {"live": True}

    @api.get("/ready")
    def ready():
        store.ready()
        return {"ready": True}

    @api.post("/v1/challenge")
    async def challenge(req: HTTP):
        return await run_in_threadpool(store.issue, await parse(req, Intent))

    @api.post("/v1/exchange")
    async def exchange(req: HTTP):
        return await run_in_threadpool(store.exchange, await parse(req, Signed[Challenge]))

    @api.post("/v1/project")
    @api.post("/v1/retire")
    @api.post("/v1/metrics")
    @api.post("/v1/audit")
    async def apply(req: HTTP):
        label = req.scope["route"].path.rsplit("/", 1)[1]
        data = await parse(req, {"project": Request, "retire": Retire}.get(label, Scope))
        auth = req.headers.getlist("authorization")
        token = (
            auth[0][7:]
            if len(auth) == 1 and auth[0].startswith("Bearer ") and len(auth[0]) == 50
            else ""
        )
        action = data.purpose if label == "project" else label
        result = await run_in_threadpool(store.invoke, token, action, data, plan)
        if label == "project":
            if not result.accepted:
                return JSONResponse(
                    {"error": "human_review", "rules": sorted(result.gaps)}, status_code=409
                )
            return JSONResponse(
                result.data,
                headers={
                    "X-Parcelcut-Unclassified": str(result.unclassified),
                    "X-Parcelcut-Risk": str(result.risk),
                },
            )
        return result

    return api


def configured():
    plan, roster = read_config(Path(os.environ["PC_CONFIG"]), os.environ["PC_PIN"])
    url = Path(os.environ["PC_DATABASE_FILE"]).read_text(encoding="utf8").strip()
    return plan, Store(url, roster)


def factory():
    return make(*configured())


if __name__ == "__main__":
    plan, store = configured()
    try:
        store.initialize()
        store.ready()
        print("Ledger initialized", plan.revision)
    finally:
        store.close()
