"""S16/S17、A07/A08；本地答题扩展 X01—X03 由配置独立开启。"""
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response

from app.core import Fault, Principal, settings
from app.deps import admin, get_db, ok, student
from app.schemas.practice import Abandon, ActiveQuery, Answer, Start, StartQuery
from app.services.practice import PracticeService, ScoringService

router = APIRouter(tags=["八问陪练与评分"])
local = APIRouter()
SessionId = Annotated[str, Path(min_length=1, max_length=50)]


def _service(db=Depends(get_db)):
    return PracticeService(db)


def _scoring(db=Depends(get_db)):
    return ScoringService(db)


Practice = Annotated[PracticeService, Depends(_service)]
Student = Annotated[Principal, Depends(student)]


@router.get("/api/sessions/{id}", summary="A07 陪练明细与当前发布版本")
async def detail(
    request: Request, id: SessionId, service: Practice,
    user: Principal = Depends(admin("session.read")),
):
    return ok(request, await service.detail(user, id))


@router.post("/api/sessions/{id}/rescore", summary="A08 发起重评")
async def rescore(
    request: Request, id: SessionId, service: ScoringService = Depends(_scoring),
    user: Principal = Depends(admin("session.rescore")),
):
    return ok(request, await service.request_rescore(user, id, request.headers.get("Idempotency-Key")))


@router.get("/api/internal/practice/active", summary="S16 恢复陪练，工序与通识单元二选一")
async def active(
    request: Request, response: Response, query: Annotated[ActiveQuery, Query()],
    service: Practice, user: Student,
):
    response.headers["Cache-Control"] = "no-store, private"
    return ok(request, await service.find_active(user, query.emp_id, query, khm=query.channel == "khm"))


@router.post("/api/internal/practice/abandon", summary="仅关闭本人指定的未完成知识大脑陪练")
async def abandon(request: Request, body: Abandon, service: Practice, user: Student):
    return ok(request, await service.abandon(user, body, request.headers.get("Idempotency-Key")))


@router.get("/api/internal/practice/start", summary="S17 开始陪练，工序与通识单元二选一")
async def start(
    request: Request, response: Response, query: Annotated[StartQuery, Query()],
    service: Practice, user: Student,
):
    response.headers["Cache-Control"] = "no-store, private"
    if request.headers.get("sec-fetch-site") == "cross-site" or any(
        "prefetch" in request.headers.get(k, "").lower() for k in ("purpose", "sec-purpose")
    ):
        raise Fault(403, "FORBIDDEN", "不允许跨站或预加载启动陪练")
    return ok(request, await service.start(
        user, query.emp_id, query, query.force_new in ("true", "1"),
        request.headers.get("Idempotency-Key"),
    ))


@local.post("/api/internal/practice/start", summary="X03 本地开始或重开陪练")
async def start_local(
    request: Request, response: Response, body: Start, service: Practice, user: Student,
):
    response.headers["Cache-Control"] = "no-store, private"
    return ok(request, await service.start(
        user, user.emp_id, body, body.force_new, request.headers.get("Idempotency-Key"),
        body.previous_session_id,
    ))


@local.post("/api/internal/practice/{session_id}/answers", summary="X01 按顺序提交单题")
async def answer(
    request: Request, session_id: SessionId, body: Answer, service: Practice, user: Student,
):
    return ok(request, await service.answer(user, session_id, body))


@local.get("/api/internal/practice/{session_id}/result", summary="X02 读取本人的当前报告")
async def result(
    request: Request, response: Response, session_id: SessionId, service: Practice, user: Student,
):
    response.headers["Cache-Control"] = "no-store, private"
    return ok(request, await service.result(user, session_id))


if settings.local_practice:
    router.include_router(local)
