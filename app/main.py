import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.exceptions import HTTPException
from app.core import Fault, uid
from app.db import Session, connect
from app.entities import Department, PracticeSession, ScoringPeriod
from app.controllers import admin, agent, analytics, auth, learning, practice

log = logging.getLogger(__name__)


def failure(r, status, code, message, errors=None):
    body = dict(code=code, message=message, data=None, request_id=r.state.request_id)
    if errors:
        body["errors"] = errors
    return JSONResponse(body, status_code=status, headers={"Retry-After":"60"} if status==429 else None)


def create_app():
    @asynccontextmanager
    async def lifespan(app):
        engine = connect()
        try:
            yield
        finally:
            await engine.dispose()

    api = FastAPI(title="知行 · 智能陪练", version="1.0.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    @api.middleware("http")
    async def trace(request: Request, call_next):
        request.state.request_id = uid("req-")
        if request.method == "GET" and request.url.path == "/api/internal/practice/start" and any(
            "prefetch" in request.headers.get(k, "").lower() for k in ("purpose","sec-purpose")
        ):
            return failure(request, 403, "FORBIDDEN", "预加载不能创建陪练")
        try:
            response = await call_next(request)
        except Exception as exc:
            log.error("request_id=%s error=%s", request.state.request_id, type(exc).__name__)
            return failure(request, 500, "INTERNAL_ERROR", "服务异常，请联系管理员并提供请求编号")
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers.setdefault("Cache-Control", "no-store, private")
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @api.exception_handler(Fault)
    async def fault(r, exc):
        return failure(r, exc.status, exc.code, exc.message, exc.errors)

    @api.exception_handler(RequestValidationError)
    async def invalid(r, exc):
        issues = [{"field":".".join(map(str, x["loc"][1:])), "reason":x["type"]} for x in exc.errors()]
        return failure(r, 422, "VALIDATION_ERROR", "请检查输入字段和取值范围", issues)

    @api.exception_handler(IntegrityError)
    async def conflict(r, exc):
        return failure(r, 409, "DUPLICATE", "数据已存在或关联约束冲突")

    @api.exception_handler(OperationalError)
    async def unavailable(r, exc):
        return failure(r, 503, "DEPENDENCY_UNAVAILABLE", "数据库暂时不可用")

    @api.exception_handler(HTTPException)
    async def http_error(r, exc):
        return failure(r, exc.status_code, "NOT_FOUND" if exc.status_code==404 else "BAD_REQUEST",
                       "请求路径或格式无效")

    @api.get("/health/live", include_in_schema=False)
    async def live():
        return {"status":"ok"}

    @api.get("/health/ready", include_in_schema=False)
    async def ready():
        async with Session() as db:
            await db.execute(select(Department.id).limit(1))
            # A pre-0005 database must not serve obsolete pass/fail results.
            await db.execute(select(PracticeSession.rolling_score, PracticeSession.rolling_count).limit(0))
            await db.execute(select(ScoringPeriod.period, ScoringPeriod.version).limit(0))
        return {"status":"ready"}

    for module in (auth, admin, analytics, learning, practice, agent):
        api.include_router(module.router)
    return api


app = create_app()
