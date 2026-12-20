"""Student learning endpoints and POST/event-stream framing."""
import json
from contextlib import aclosing
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from app.core import Principal
from app.deps import get_db, ok, student
from app.schemas.learning import ChatBody, ProgressBody, StudentCommand
from app.services.learning import CatalogService, ProgressService, StudentService
from app.services.learning_ai import DailyCardService, TeachingService


router = APIRouter(prefix="/api/internal", tags=["学员学习"])
User = Annotated[Principal, Depends(student)]
EmpId = Annotated[str, Query(min_length=1, max_length=20)]
ProcessCode = Annotated[str, Query(min_length=1, max_length=50)]
Department = Annotated[str | None, Query(min_length=1, max_length=50)]
Key = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


@router.post("/knowledge/ai-session", summary="S01 建立教学会话")
async def ai_session(request: Request, user: User, body: StudentCommand, key: Key = None, db=Depends(get_db)):
    return ok(request, await TeachingService(db).create_session(user, body, key))


class TeachingStream(StreamingResponse):
    """Close even when the peer disconnects while ASGI is sending a frame."""

    def __init__(self, service, turn):
        self.service = service
        self.turn = turn
        self.finished = False
        super().__init__(self.frames(), media_type="text/event-stream", headers={
            "Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no",
        })

    async def frames(self):
        seq = 0
        async with aclosing(self.service.stream_answer(self.turn)) as stream:
            async for event in stream:
                seq += 1
                if event["type"] in {"done", "error"}:
                    self.finished = True
                payload = json.dumps(dict(event, seq=seq), ensure_ascii=False, separators=(",", ":"))
                yield f"event: {event['type']}\ndata: {payload}\n\n"

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            if not self.finished:
                with anyio.move_on_after(3, shield=True):
                    await self.body_iterator.aclose()
                    await self.service.finish(self.turn, "INTERRUPTED", code="CLIENT_DISCONNECTED")


@router.post(
    "/knowledge/ai-chat", summary="S02 流式教学问答", response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
async def ai_chat(user: User, body: ChatBody, db=Depends(get_db)):
    service = TeachingService(db)
    turn = await service.prepare_turn(user, body)
    return TeachingStream(service, turn)


@router.get("/user-info", summary="S04 学员基本信息")
async def user_info(request: Request, user: User, emp_id: EmpId, db=Depends(get_db)):
    return ok(request, await StudentService(db).info(user, emp_id))


@router.get("/knowledge/employee-process", summary="S05 已分配工序")
async def student_processes(request: Request, user: User, emp_id: EmpId, db=Depends(get_db)):
    return ok(request, await StudentService(db).processes(user, emp_id))


@router.get("/knowledge/training-standard", summary="S06 培养标准")
async def training_standard(request: Request, user: User, emp_id: EmpId, db=Depends(get_db)):
    return ok(request, await StudentService(db).standards(user, emp_id))


@router.get("/knowledge/mastery", summary="S07 工序学习点亮状态")
async def mastery(request: Request, user: User, emp_id: EmpId, process: ProcessCode, db=Depends(get_db)):
    return ok(request, await ProgressService(db).mastery(user, emp_id, process))


@router.get("/knowledge/progress-summary", summary="S08 工序学习进度汇总")
async def progress_summary(request: Request, user: User, emp_id: EmpId, db=Depends(get_db)):
    return ok(request, await ProgressService(db).summary(user, emp_id))


@router.get("/knowledge-catalog", summary="S09 工序 Wiki 目录与正文")
async def knowledge_catalog(request: Request, user: User, emp_id: EmpId, process: ProcessCode, db=Depends(get_db)):
    return ok(request, await CatalogService(db).catalog(user, emp_id, process))


@router.post("/knowledge-catalog/progress", summary="S10 记录工序进度")
async def process_progress(request: Request, user: User, body: ProgressBody, key: Key = None, db=Depends(get_db)):
    return ok(request, await ProgressService(db).record(user, body, "PROCESS", key))


@router.get("/knowledge/general-map", summary="S11 通识知识地图")
async def general_map(request: Request, user: User, emp_id: EmpId, dept: Department = None, db=Depends(get_db)):
    return ok(request, await CatalogService(db).general(user, emp_id, dept))


@router.get("/knowledge/general-files", summary="S12 通识 Wiki 目录与正文")
async def general_files(
    request: Request, user: User, emp_id: EmpId,
    dim_id: Annotated[str, Query(min_length=1, max_length=10)],
    dept: Department = None, db=Depends(get_db),
):
    return ok(request, await CatalogService(db).general(user, emp_id, dept, dim_id))


@router.post("/knowledge/general-progress", summary="S13 记录通识进度")
async def general_progress(request: Request, user: User, body: ProgressBody, key: Key = None, db=Depends(get_db)):
    return ok(request, await ProgressService(db).record(user, body, "GENERAL", key))


@router.get("/knowledge/daily-card", summary="S14 每日学习卡片")
async def daily_card(request: Request, user: User, emp_id: EmpId, db=Depends(get_db)):
    return ok(request, await DailyCardService(db).get_or_generate(user, emp_id))
