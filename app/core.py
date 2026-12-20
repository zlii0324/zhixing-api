"""服务运行配置。"""
import os
from dataclasses import dataclass
from uuid import uuid4


def uid(prefix: str = "") -> str:
    return prefix + uuid4().hex


class Fault(Exception):
    def __init__(self, status: int, code: str, message: str, errors: list | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.errors = status, code, message, errors


@dataclass(frozen=True)
class Principal:
    subject_id: str
    account_id: str | None
    emp_id: str | None
    audience: str
    permissions: frozenset[str]
    allowed_depts: frozenset[int]
    global_access: bool
    login_kind: str
    auth_version: int
    request_id: str


@dataclass
class Settings:
    local_practice: bool = os.getenv("LOCAL_PRACTICE") == "1"
    employee_source: str = os.getenv("EMPLOYEE_SOURCE", "sso").strip().lower()
    session_ttl: int = int(os.getenv("SESSION_TTL_SECONDS", "3600"))

    def __post_init__(self):
        if self.session_ttl <= 0:
            raise ValueError("SESSION_TTL_SECONDS 需要正整数秒")
        if self.employee_source not in {"local", "sso"}:
            raise ValueError("EMPLOYEE_SOURCE 仅支持 local 或 sso")


settings = Settings()
