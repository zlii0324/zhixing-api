from sqlalchemy import delete, select
from app.entities import Account, AccountGrant, AuthTicket, Audit, Department, Employee, Job, utc_now


class AuthRepository:
    def __init__(self, db):
        self.db = db

    async def account(self, *, username=None, subject=None, lock=False):
        stmt = select(Account).where(Account.id == subject if subject else Account.username == username)
        return await self.db.scalar(stmt.with_for_update() if lock else stmt)

    async def grants(self, subject):
        return (await self.db.scalars(select(AccountGrant).filter_by(account_id=subject))).all()

    async def department_ids(self):
        return (await self.db.scalars(select(Department.id).where(Department.status == 1))).all()

    async def employee(self, emp_id):
        return await self.db.get(Employee, emp_id)

    async def issue(self, **fields):
        self.db.add(AuthTicket(**fields))
        await self.db.flush()

    async def ticket(self, digest, audience, *, consume=False):
        stmt = select(AuthTicket).where(
            AuthTicket.digest == digest, AuthTicket.audience == audience,
            AuthTicket.expires_at > utc_now(),
            AuthTicket.kind == "CODE" if consume else AuthTicket.kind != "CODE",
        )
        row = await self.db.scalar(stmt.with_for_update() if consume else stmt)
        if consume and row:
            await self.db.delete(row)
            await self.db.flush()
        return row

    async def cleanup(self):
        await self.db.execute(delete(AuthTicket).where(AuthTicket.expires_at <= utc_now()))

    def log(self, request_id, action, subject, success):
        self.db.add(Audit(request_id=request_id, actor_id=subject, action=action,
                          outcome="SUCCESS" if success else "FAILED", target="account"))

    async def job(self, job_id):
        return await self.db.get(Job, job_id)
