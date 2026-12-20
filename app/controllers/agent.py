"""Agent gateway preserves /training-api. The prompt expects top-level JSON fields."""
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import HTMLResponse

from app.core import Fault
from app.deps import get_db
from app.schemas.agent import (
    AgentInfo, AgentOpening, AgentQuestion, AgentRecorded, AgentResult, AgentStart, AgentSummary, EmployeeId,
)
from app.services.agent import AgentService
from app.services.agent_access import AgentAccess


router = APIRouter(prefix="/training-api", tags=["外部八问陪练"])


def authenticated(request: Request, key: str | None = Header(None, alias="X-Training-Agent-Key"), db=Depends(get_db)):
    access = AgentAccess.load()
    access.authenticate(key)
    return AgentService(db, access, request.state.request_id)


Agent = Annotated[AgentService, Depends(authenticated)]


@router.get("/api/internal/user-info", response_model=AgentInfo, summary="获取本员工已分配的陪练工序")
async def user_info(emp_id: Annotated[EmployeeId, Query()], service: Agent):
    return await service.info(emp_id)


@router.get("/api/internal/practice/start", response_model=AgentOpening, summary="按工序名或通识 kmN|章节名开始或恢复外部陪练")
async def start(request: Request, query: Annotated[AgentStart, Query()], service: Agent):
    if request.headers.get("sec-fetch-site") == "cross-site" or any(
        "prefetch" in request.headers.get(k, "").lower() for k in ("purpose", "sec-purpose")
    ):
        raise Fault(403, "FORBIDDEN", "不允许跨站或预加载启动陪练")
    return await service.start(query)


@router.post("/api/internal/question-record", response_model=AgentRecorded, summary="按题号写入作答、逐题评分和检索来源")
async def question_record(body: AgentQuestion, service: Agent):
    return await service.record(body)


@router.post("/api/internal/session-summary", response_model=AgentResult, summary="结束外部陪练并返回本场报告链接")
async def session_summary(body: AgentSummary, service: Agent):
    return await service.finish(body)


@router.get("/embed/report/{token}", response_class=HTMLResponse, summary="查看短期有效的单场陪练报告")
async def report(request: Request, token: Annotated[str, Path(max_length=200)], db=Depends(get_db)):
    service = AgentService(db, AgentAccess.load(), request.state.request_id)
    return HTMLResponse(await service.report(token), headers={
        "Cache-Control": "no-store, private", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'self'",
        "X-Robots-Tag": "noindex, nofollow",
    })
