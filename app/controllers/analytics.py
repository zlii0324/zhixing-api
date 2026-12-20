"""A05, A06, A09–A11 and S15, loaded before the variable session ID route."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request

from app.core import Fault, Principal
from app.deps import admin, get_db, ok, student
from app.schemas.analytics import Code, PeriodQuery, RosterQuery, SessionQuery, SummaryQuery
from app.services.analytics import AnalyticsService


router = APIRouter(tags=["驾驶舱与学员画像"])


def _service(db=Depends(get_db)) -> AnalyticsService:
    return AnalyticsService(db)


Reports = Annotated[AnalyticsService, Depends(_service)]
EmployeePath = Annotated[str, Path(min_length=1, max_length=20, pattern=r"^[^\x00-\x1f\x7f]+$")]


@router.get("/api/dashboard", summary="A05 培训驾驶舱")
async def dashboard(
    request: Request, query: Annotated[PeriodQuery, Query()], service: Reports,
    user: Principal = Depends(admin("dashboard.read")),
):
    return ok(request, await service.overview(user, query))


@router.get("/api/dashboard/untrained", summary="培训跟进名单（未练习、未达标、未配置）")
async def untrained(
    request: Request, query: Annotated[RosterQuery, Query()], service: Reports,
    user: Principal = Depends(admin("dashboard.read")),
):
    return ok(request, await service.untrained(user, query))


@router.get("/api/sessions", summary="A06 陪练记录")
async def sessions(
    request: Request, query: Annotated[SessionQuery, Query()], service: Reports,
    user: Principal = Depends(admin("session.read")),
):
    return ok(request, await service.list_sessions(user, query))


@router.get("/api/sessions/student-summary", summary="A09 学员画像汇总")
async def student_summary(
    request: Request, query: Annotated[SummaryQuery, Query()], service: Reports,
    user: Principal = Depends(admin("profile.read")),
):
    return ok(request, await service.list_profiles(user, query))


@router.get("/api/sessions/student-profile/{empId}", summary="A10 查看学员画像")
async def student_profile(
    request: Request, empId: EmployeePath, service: Reports,
    user: Principal = Depends(admin("profile.read")),
    process: Annotated[Code | None, Query(description="学员已分配的小工序编码。省略时返回个人画像。")] = None,
):
    if process is not None:
        return ok(request, await service.get_process_profile(user, empId, process, self_only=False))
    return ok(request, await service.get_profile(user, empId, self_only=False))


@router.post("/api/sessions/student-summary/refresh", summary="A11 提交画像刷新任务")
async def refresh(
    request: Request, service: Reports,
    backfill: Literal["true", "false", "1", "0"] = "false",
    user: Principal = Depends(admin("profile.refresh")),
):
    return ok(request, await service.request_refresh(
        user, backfill in {"true", "1"}, request.headers.get("Idempotency-Key"),
    ))


@router.get("/api/internal/student-profile/{emp_id}", summary="S15 我的能力画像")
async def my_profile(
    request: Request, emp_id: EmployeePath, service: Reports,
    user: Principal = Depends(student),
    process: Annotated[Code | None, Query(description="已分配的小工序编码，与 dim_id 互斥。")] = None,
    dim_id: Annotated[Code | None, Query(description="通识方向编号。省略两个范围参数时返回个人画像。")] = None,
):
    if dim_id is not None:
        if process is not None:
            raise Fault(422, "VALIDATION_ERROR", "工序与通识方向只能选择一项")
        return ok(request, await service.get_direction_profile(user, emp_id, dim_id))
    if process is not None:
        return ok(request, await service.get_process_profile(user, emp_id, process))
    return ok(request, await service.get_profile(user, emp_id, self_only=True))
