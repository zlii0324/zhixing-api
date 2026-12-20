"""Admin command validation, audit metadata and idempotent replay."""
from functools import wraps
from pydantic import BaseModel

from app.core import Fault
from app.repositories.common import audit, recall, remember


def check(condition, code, message, status=422):
    if not condition:
        raise Fault(status, code, message)


def found(row, code="NOT_FOUND", message="记录不存在或当前不可见"):
    check(row is not None, code, message, 404)
    return row


def version(row, value, field="version"):
    check(value is None or value == getattr(row, field), "STALE_VERSION", "数据已变更，请刷新后重试", 409)


def update_row(row, fields):
    for key, value in fields.items():
        setattr(row, key, value)
    row.version += 1


def pick(row, names):
    return {key: getattr(row, key) for key in names.split()}


def paged(items, total, page, page_size):
    return dict(items=items, total=total, page=page, page_size=page_size, has_more=page * page_size < total)


def mutation(name, *, audit_target=None):
    """Replay only within the same operation, subject and authorized data scope."""
    def decorate(method):
        @wraps(method)
        async def invoke(self, *args, **kw):
            def dump(arg):
                return arg.model_dump(exclude_unset=True, mode="json") if isinstance(arg, BaseModel) else arg
            digest = {"args": [dump(arg) for arg in args], "kw": {k: dump(v) for k, v in kw.items()},
                      "scope": "*" if self.user.global_access else sorted(self.user.allowed_depts)}
            cached = await recall(self.db, self.user, name, self.key, digest)
            if cached is not None:
                return cached
            result = await method(self, *args, **kw)
            target = (audit_target or result.get("id") or result.get("emp_id") or result.get("job_id") or
                      result.get("dim_id") or f"{result.get('dept_code')}/{result.get('job_rank')}")
            changed = {k for item in args if isinstance(item, BaseModel) for k in item.model_fields_set}
            if result.get("changed", True):
                audit(self.db, self.user, name, str(target), {"fields": sorted(changed - {"credential_alias"})})
            await self.repo.flush()
            await remember(self.db, self.user, name, self.key, digest, result)
            return result
        return invoke
    return decorate


class AdminContext:
    def __init__(self, db, user, key=None):
        self.db, self.user, self.key = db, user, key

    def require_global(self):
        check(self.user.global_access, "FORBIDDEN", "需要全局配置权限", 403)

    def check_dept(self, dept_id):
        check(self.user.global_access or dept_id in self.user.allowed_depts,
              "FORBIDDEN", "无权访问此部门", 403)
