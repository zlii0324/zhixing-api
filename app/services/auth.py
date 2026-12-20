import asyncio
import hashlib
import secrets
from datetime import timedelta
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from app.core import Principal, Fault, settings
from app.entities import utc_now
from app.repositories.auth import AuthRepository

passwords = PasswordHasher()
DUMMY = passwords.hash(secrets.token_urlsafe(24))
UNAUTHORIZED = "登录已失效，请重新登录"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _verify(hashed, password):
    try:
        return passwords.verify(hashed or DUMMY, password)
    except (VerificationError, InvalidHashError):
        return False


async def load_admin(db, account_id, permission, request_id, login_kind="LOCAL"):
    repo = AuthRepository(db)
    account = await repo.account(subject=account_id)
    if not account or not account.status:
        raise Fault(401, "AUTH_REQUIRED", UNAUTHORIZED)
    grants = await repo.grants(account_id)
    perms = frozenset(g.permission for g in grants)
    if not grants or (permission and permission not in perms):
        raise Fault(403, "FORBIDDEN", "当前账号没有此权限")
    scopes = {g.scope_key for g in grants if not permission or g.permission == permission}
    all_depts = "GLOBAL" in scopes
    allowed = {key for key in await repo.department_ids()
               if all_depts or f"D:{key}" in scopes or f"DEPT:{key}" in scopes}
    return Principal(account.id, account.id, account.emp_id, "ADMIN", perms, frozenset(allowed),
                     all_depts, login_kind, account.auth_version, request_id)


class AuthService:
    def __init__(self, db):
        self.db, self.repo = db, AuthRepository(db)

    async def _issue(self, audience, subject, version, kind):
        token = secrets.token_urlsafe(32)
        ttl = 60 if kind == "CODE" else settings.session_ttl
        await self.repo.issue(digest=digest(token), subject=subject, auth_version=version,
                              audience=audience, kind=kind, expires_at=utc_now()+timedelta(seconds=ttl))
        return token

    async def issue_iam_code(self, subject: str, audience: str):
        """For a trusted, server-side IAM adapter after identity verification only."""
        if audience == "STUDENT":
            user = await self._student(subject, "iam")
        elif audience == "ADMIN":
            user = await load_admin(self.db, subject, None, "iam", "IAM")
        else:
            raise ValueError("Invalid IAM audience")
        await self.repo.cleanup()
        return await self._issue(audience, user.subject_id, user.auth_version, "CODE")

    async def _student(self, subject, rid):
        employee = await self.repo.employee(subject)
        if not employee or not employee.status:
            raise Fault(403, "EMPLOYEE_DISABLED", "员工账号不可用")
        return Principal(employee.emp_id, None, employee.emp_id, "STUDENT", frozenset({"STUDENT"}),
                         frozenset({employee.dept_id}), False, "IAM", employee.version, rid)

    async def authenticate(self, token, audience, permission, rid):
        ticket = await self.repo.ticket(digest(token), audience)
        if not ticket:
            raise Fault(401, "AUTH_REQUIRED", UNAUTHORIZED)
        if audience == "ADMIN":
            user = await load_admin(self.db, ticket.subject, permission, rid, ticket.kind)
        else:
            user = await self._student(ticket.subject, rid)
        if user.auth_version != ticket.auth_version:
            raise Fault(401, "AUTH_REQUIRED", UNAUTHORIZED)
        return user

    async def _failure(self, rid, code, message):
        self.repo.log(rid, "login", "anonymous", False)
        await self.db.commit()
        raise Fault(401, code, message)

    async def local(self, username, password, rid):
        row = await self.repo.account(username=username.strip())
        valid = await asyncio.to_thread(_verify, row.password_hash if row else None, password)
        if not valid or not row or not row.status:
            await self._failure(rid, "AUTH_FAILED", "账号或密码错误")
        return await self._login(await load_admin(self.db, row.id, None, rid))

    async def iam(self, code, audience, rid):
        ticket = await self.repo.ticket(digest(code), audience, consume=True)
        if not ticket:
            await self._failure(rid, "IAM_CODE_INVALID", "授权码无效或已使用")
        if audience == "ADMIN":
            user = await load_admin(self.db, ticket.subject, None, rid, "IAM")
        else:
            user = await self._student(ticket.subject, rid)
        if ticket.auth_version != user.auth_version:
            await self._failure(rid, "IAM_CODE_INVALID", "身份已变更，请重新授权")
        return await self._login(user)

    async def _login(self, user):
        data = await self.me(user)
        data.update(token=await self._issue(user.audience, user.subject_id, user.auth_version,
                                            user.login_kind), expires_in=settings.session_ttl)
        self.repo.log(user.request_id, "login", user.subject_id, True)
        return data

    async def me(self, user):
        if user.audience == "ADMIN":
            account = await self.repo.account(subject=user.account_id)
            return dict(account_id=user.account_id, username=account.username, emp_id=user.emp_id,
                        permissions=sorted(user.permissions), dept_ids=list(map(str, sorted(user.allowed_depts))),
                        login_kind=user.login_kind)
        return {"emp_id": user.emp_id, "name": (await self.repo.employee(user.emp_id)).name}

    async def change(self, user, old, new):
        row = await self.repo.account(subject=user.account_id, lock=True)
        if not row.password_hash:
            raise Fault(409, "IAM_MANAGED_ACCOUNT", "请从企业 IAM 修改密码")
        if user.auth_version != row.auth_version or not await asyncio.to_thread(_verify, row.password_hash, old):
            raise Fault(403, "OLD_PASSWORD_INVALID", "原密码不正确")
        if new == old or len(new) < 10 or not any(c.isdigit() for c in new) or not any(c.isalpha() for c in new):
            raise Fault(422, "PASSWORD_POLICY", "新密码至少 10 位，包含字母和数字，且与原密码不同")
        row.password_hash = await asyncio.to_thread(passwords.hash, new)
        row.auth_version += 1
        self.repo.log(user.request_id, "change_password", user.subject_id, True)
        return {"changed": True, "reauth_required": True}

    async def status(self, user, job_id):
        job = await self.repo.job(job_id)
        if not job or job.payload.get("_actor") != user.subject_id:
            raise Fault(404, "NOT_FOUND", "找不到该任务")
        needed = {"PROFILE_REFRESH":"profile.refresh", "DOCUMENT_SYNC":"tag.sync",
                  "QUESTION_GENERATE":"question.generate", "SCORE":"session.rescore"}
        if needed.get(job.job_type) not in user.permissions:
            raise Fault(403, "FORBIDDEN", "任务访问权限已撤销")
        actor = await load_admin(self.db, user.account_id, needed[job.job_type], user.request_id)
        if job.job_type == "PROFILE_REFRESH" and not set(job.payload["depts"]) <= actor.allowed_depts:
            raise Fault(403, "FORBIDDEN", "任务涉及当前无权访问的部门")
        if job.job_type == "SCORE":
            from app.repositories.practice import PracticeRepository
            if not await PracticeRepository(self.db).allowed_session(job.payload["session_id"], actor.allowed_depts):
                raise Fault(404, "NOT_FOUND", "找不到该任务")
        if job.job_type in ("DOCUMENT_SYNC", "QUESTION_GENERATE") and not actor.global_access:
            raise Fault(403, "FORBIDDEN", "任务访问权限已撤销")
        payload = job.result if isinstance(job.result, dict) else {}
        return dict(job_id=job.id, status=job.status, result=job.result, error_code=job.error_code,
                    updated_at=job.updated_at, **{k:payload.get(k) for k in ("total","succeeded","failed")})
