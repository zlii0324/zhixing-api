"""Read the local SSO snapshot and apply employee batches without taking ownership of it."""
from sqlalchemy import String, cast, select, update

from app.entities import (
    AiSession, Employee, EmployeeProcess, Module, ModuleScope, PracticeSession,
    Process, SsoEmployee, utc_now,
)
from app.repositories.admin import OrganizationRepo


class EmployeeSyncRepository(OrganizationRepo):
    async def source_page(self, after, limit):
        s = SsoEmployee
        # Validate dates per row. A malformed legacy DATE must not break result decoding
        # for every other employee on the page.
        stmt = select(
            s.emp_num, s.name, s.rank, s.one_lvl_org_short, s.tw_lvl_org_short,
            s.one_lvl_prg_cn_name, s.org_perso_scope_txt, s.dir_org_resp_ppl_name,
            cast(s.ent_date, String(32)).label("ent_date"),
        ).order_by(s.emp_num).limit(limit)
        if after is not None:
            stmt = stmt.where(s.emp_num > after)
        return (await self.db.execute(stmt)).mappings().all()

    async def employee_rows(self, ids, *, lock=False):
        if not ids:
            return {}
        stmt = (select(Employee).where(Employee.emp_id.in_(ids)).order_by(Employee.emp_id)
                .execution_options(populate_existing=True))
        if lock:
            stmt = stmt.with_for_update()
        return {row.emp_id: row for row in await self.rows(stmt)}

    async def lock_employee(self, emp_id):
        return (await self.employee_rows([emp_id], lock=True)).get(emp_id)

    async def write_rows(self, inserts, updates):
        if inserts:
            # Let the primary key abort the caller's transaction on an insert race.
            self.db.add_all(Employee(**row) for row in inserts)
            await self.flush()
        if updates:
            # Equal column sets in the SSO batch allow executemany even on mixed changes.
            await self.db.execute(update(Employee), updates)

    async def disable_unavailable(self, transferred):
        links = EmployeeProcess
        allowed = (select(ModuleScope.module_id)
                   .join(Module, ModuleScope.module_id == Module.id)
                   .join(Process, Module.process == Process.code)
                   .join(Employee, ModuleScope.dept_id == Employee.dept_id)
                   .where(Employee.emp_id == links.emp_id, Process.code == links.process,
                          Process.is_leaf == 1, Process.status == 1, Module.is_enabled == 1,
                          Module.category == "PROCESS")
                   .correlate(links).exists())
        await self.db.execute(
            update(links).where(links.emp_id.in_(transferred), links.is_enabled == 1, ~allowed)
            .values(is_enabled=0).execution_options(synchronize_session="fetch")
        )

    async def revoke_many(self, ids):
        await self.db.execute(
            update(PracticeSession)
            .where(PracticeSession.emp_id.in_(ids), PracticeSession.status == "IN_PROGRESS")
            .values(status="CANCELLED", cancelled_at=utc_now(), version=PracticeSession.version + 1)
        )
        await self.db.execute(
            update(AiSession).where(AiSession.emp_id.in_(ids), AiSession.status == "OPEN")
            .values(status="CLOSED")
        )
