from collections import defaultdict, deque
from time import monotonic
from typing import Annotated
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from app.core import Fault
from app.deps import admin, get_db, ok
from app.services.auth import AuthService

router = APIRouter(tags=["身份与后台任务"])
Sensitive = Annotated[str, Field(min_length=1, max_length=512)]
_attempts = defaultdict(deque)


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=100)
    password: Sensitive


class Code(BaseModel):
    code: Sensitive


class Password(BaseModel):
    old_password: Sensitive
    new_password: Sensitive


def service(db=Depends(get_db)):
    return AuthService(db)


async def throttle(request: Request):
    host = request.client.host if request.client else "local"
    q = _attempts[(host, request.url.path)]
    now = monotonic()
    while q and q[0] < now - 60:
        q.popleft()
    if len(q) >= 30:
        raise Fault(429, "RATE_LIMITED", "尝试次数过多，一分钟后再试")
    q.append(now)


@router.post("/api/login", dependencies=[Depends(throttle)])
async def login(request: Request, payload: Login, auth=Depends(service)):
    return ok(request, await auth.local(payload.username, payload.password, request.state.request_id))


@router.post("/api/iam-login", dependencies=[Depends(throttle)])
async def admin_iam(request: Request, payload: Code, auth=Depends(service)):
    return ok(request, await auth.iam(payload.code, "ADMIN", request.state.request_id))


@router.post("/api/internal/knowledge/iam-login", dependencies=[Depends(throttle)])
async def student_iam(request: Request, payload: Code, auth=Depends(service)):
    return ok(request, await auth.iam(payload.code, "STUDENT", request.state.request_id))


@router.get("/api/me")
async def me(request: Request, user=Depends(admin()), auth=Depends(service)):
    return ok(request, await auth.me(user))


@router.post("/api/change-password")
async def change(request: Request, payload: Password, user=Depends(admin()), auth=Depends(service)):
    return ok(request, await auth.change(user, payload.old_password, payload.new_password))


@router.get("/api/jobs/{job_id}")
async def status(request: Request, job_id: str, user=Depends(admin()), auth=Depends(service)):
    return ok(request, await auth.status(user, job_id))
