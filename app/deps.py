from datetime import UTC, datetime
from fastapi import Depends, Request
from fastapi.encoders import jsonable_encoder
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.core import Fault
from app.db import Session
from app.services.auth import AuthService

bearer = HTTPBearer(auto_error=False)


async def get_db():
    async with Session() as db:
        try:
            yield db
            await db.commit()
        except Exception:
            await db.rollback()
            raise


def _require(audience, permission):
    async def identify(request: Request, credential: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if not credential:
            raise Fault(401, "AUTH_REQUIRED", "请登录后继续")
        async with Session() as db:
            return await AuthService(db).authenticate(
                credential.credentials, audience, permission, request.state.request_id)
    return identify


def admin(permission=None):
    return _require("ADMIN", permission)


student = _require("STUDENT", None)


def _iso(dt):
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).isoformat().replace("+00:00", "Z")


def ok(request, data):
    return {"code": 0, "message": "ok", "data": jsonable_encoder(data, custom_encoder={datetime: _iso}),
            "request_id": request.state.request_id}
