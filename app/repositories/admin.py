"""ORM operations used by the organization and configuration services."""
from sqlalchemy import select, func, or_, update
from sqlalchemy.exc import IntegrityError

import os
from app.entities import (
    Department, Employee, Process, EmployeeProcess, Module, ModuleScope, JobRank,
    PracticeSession, AiSession, StandardItem, ProcessStandard, ScoreDimension, PassLine,
    AppConfig, Job, utc_now,
)
from app.repositories.learning import LearningRepository


class Queries:
    def __init__(self, db):
        self.db = db

    def add(self, *rows):
        self.db.add_all(rows)

    async def flush(self):
        await self.db.flush()

    async def rows(self, stmt):
        return (await self.db.scalars(stmt)).all()

    async def job_ranks(self):
        return await self.rows(select(JobRank.job_rank).order_by(JobRank.job_rank))

    async def department_codes(self, allowed=None, *, lock=False):
        stmt = select(Department.code).where(Department.status == 1).order_by(Department.code)
        if allowed is not None:
            stmt = stmt.where(Department.id.in_(allowed))
        return await self.rows(stmt.with_for_update() if lock else stmt)

    async def knowledge_bases(self):
        return sorted({kb.strip() for kb in os.getenv("WEKNORA_KB_IDS", "").split(",") if kb.strip()})

    async def app_options(self):
        return {"providers": ["openai-compatible"], "credential_aliases": ["intranet"]}

    async def page(self, stmt, page, size, *, multi=False):
        count = select(func.count()).select_from(stmt.order_by(None).subquery())
        total = await self.db.scalar(count)
        result = await self.db.execute(stmt.limit(size).offset(size * (page - 1)))
        return total, result.all() if multi else result.scalars().all()


class OrganizationRepo(Queries):
    async def try_import_employees(self, rows):
        self.add(*rows)
        try:
            await self.flush()
        except IntegrityError:
            # The caller must roll back this unit of work before reclassifying duplicates.
            return False
        return True

    async def departments(self, *, ids=None, codes=None, lock=False):
        stmt = select(Department).order_by(Department.id)
        if ids is not None:
            stmt = stmt.where(Department.id.in_(ids))
        if codes is not None:
            stmt = stmt.where(Department.code.in_(codes))
        if lock:
            stmt = stmt.with_for_update()
        return await self.rows(stmt)

    async def employees(self, depts, page, page_size, job_rank, emp_id, status, process, keyword,
                        first_org=None, second_org=None):
        enabled = (EmployeeProcess.is_enabled == 1, Process.status == 1, Process.is_leaf == 1)
        counts = (select(EmployeeProcess.emp_id, func.count().label("cnt"))
                  .join(Process, Process.code == EmployeeProcess.process)
                  .where(*enabled).group_by(EmployeeProcess.emp_id).subquery())
        stmt = (select(Employee, Department.name, func.coalesce(counts.c.cnt, 0))
                .join(Department, Department.id == Employee.dept_id)
                .outerjoin(counts, counts.c.emp_id == Employee.emp_id)
                .where(Employee.dept_id.in_(depts)).order_by(Employee.emp_id))
        if keyword:
            stmt = stmt.where(or_(Employee.emp_id.contains(keyword, autoescape=True),
                                  Employee.name.contains(keyword, autoescape=True)))
        if process:
            assigned = (select(EmployeeProcess.id).join(Process, Process.code == EmployeeProcess.process)
                        .where(*enabled, EmployeeProcess.process == process,
                               EmployeeProcess.emp_id == Employee.emp_id))
            stmt = stmt.where(assigned.exists())
        for key, val in ((Employee.job_rank, job_rank),
                         (Employee.emp_id, emp_id), (Employee.status, status),
                         (Employee.one_lvl_org_short, first_org), (Employee.tw_lvl_org_short, second_org)):
            if val is not None:
                stmt = stmt.where(key == val)
        return await self.page(stmt, page, page_size, multi=True)

    async def employee(self, emp_id, depts, lock=False):
        stmt = select(Employee).where(Employee.dept_id.in_(depts), Employee.emp_id == emp_id)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def existing(self, ids, depts):
        # Out-of-scope matches are needed only for duplicate detection.
        existing = set(await self.rows(select(Employee.emp_id).where(Employee.emp_id.in_(ids))))
        visible = await self.rows(select(Employee).where(Employee.emp_id.in_(existing),
                                                        Employee.dept_id.in_(depts)))
        return existing, {row.emp_id: row for row in visible}

    async def process_options(self):
        return (await self.db.execute(LearningRepository.leaf_catalog())).all()

    async def available(self, emp):
        allowed = (select(ModuleScope.module_id).join(Module, ModuleScope.module_id == Module.id)
                   .where(ModuleScope.dept_id == emp.dept_id,
                          Module.process == Process.code, Module.is_enabled == 1,
                          Module.category == "PROCESS"))
        stmt = LearningRepository.leaf_catalog().where(allowed.exists())
        return (await self.db.execute(stmt)).all()

    async def assignments(self, emp_id):
        rows = await self.rows(select(EmployeeProcess).where(EmployeeProcess.emp_id == emp_id))
        return {row.process: row for row in rows}

    async def revoke(self, emp_id, processes=None):
        stmt = update(PracticeSession).where(PracticeSession.emp_id == emp_id,
                                            PracticeSession.status == "IN_PROGRESS")
        if processes is not None:
            stmt = stmt.where(PracticeSession.process.in_(processes))
        await self.db.execute(stmt.values(status="CANCELLED", cancelled_at=utc_now(),
                                          version=PracticeSession.version + 1))
        await self.db.execute(update(AiSession).where(AiSession.emp_id == emp_id,
                                                      AiSession.status == "OPEN").values(status="CLOSED"))


class ConfigurationRepo(Queries):
    async def standards(self, page, page_size, dept_code, job_rank, dim_id, status, keyword):
        s = StandardItem
        stmt = (select(s, ScoreDimension.dim_name).outerjoin(ScoreDimension, ScoreDimension.dim_id == s.dim_id)
                .order_by(s.dept_code, s.job_rank, s.sort_order, s.id))
        for key, val in ((s.dept_code, dept_code), (s.job_rank, job_rank), (s.dim_id, dim_id), (s.status, status)):
            if val is not None:
                stmt = stmt.where(key == val)
        if keyword:
            stmt = stmt.where(or_(s.title.contains(keyword, autoescape=True),
                                  s.description.contains(keyword, autoescape=True)))
        return await self.page(stmt, page, page_size, multi=True)

    async def standard(self, item_id):
        return await self.db.get(StandardItem, item_id, with_for_update=True)

    async def bound(self, item_id):
        return await self.db.scalar(select(ProcessStandard.id).where(
            ProcessStandard.standard_item_id == item_id, ProcessStandard.status == 1).limit(1))

    async def mappings(self):
        p, s = ProcessStandard, StandardItem
        return (await self.db.execute(select(p, s.title, s.dept_code, s.job_rank, Process.name)
            .join(s, s.id == p.standard_item_id).join(Process, p.process == Process.code)
            .where(p.status == 1, s.status == 1, Process.status == 1)
            .order_by(Process.sort_order, p.process, p.sort_order, p.id))).all()

    async def mapping(self, *, mapping_id=None, process=None, item_id=None):
        stmt = select(ProcessStandard).with_for_update()
        if mapping_id is not None:
            stmt = stmt.where(ProcessStandard.id == mapping_id)
        else:
            stmt = stmt.where(ProcessStandard.process == process, ProcessStandard.standard_item_id == item_id)
        return await self.db.scalar(stmt)

    async def process(self, code):
        return await self.db.scalar(select(Process).where(Process.code == code, Process.is_leaf == 1,
                                                         Process.status == 1))

    async def dimensions(self, status=None, dim_name=None):
        stmt = select(ScoreDimension)
        if dim_name is not None:
            stmt = stmt.where(ScoreDimension.dim_name == dim_name)
        if status is not None:
            stmt = stmt.where(ScoreDimension.status == status)
        return await self.rows(stmt.order_by(ScoreDimension.sort_order, ScoreDimension.dim_id))

    async def lock_dimension_changes(self, changed_departments):
        # A publication locks the employee before inserting training scores
        # with dimension FKs. Keep the same order and hold both until commit.
        with self.db.no_autoflush:
            if changed_departments:
                ids = await self.rows(select(Department.id).where(Department.code.in_(changed_departments)))
                await self.db.execute(update(Employee).where(Employee.dept_id.in_(ids))
                                      .values(profile_revision=Employee.profile_revision + 1))
            versions = select(ScoreDimension.dim_id, ScoreDimension.version).order_by(ScoreDimension.dim_id)
            return dict((await self.db.execute(versions.with_for_update())).all())

    async def levels(self, *, lock=False):
        stmt = select(PassLine).order_by(PassLine.dept_code, PassLine.job_rank)
        return await self.rows(stmt.with_for_update() if lock else stmt)

    async def level(self, dept_code, rank):
        return await self.db.get(PassLine, (dept_code, rank), with_for_update=True)

    async def apps(self, lock=False):
        stmt = select(AppConfig).where(AppConfig.archived == 0).order_by(AppConfig.scene, AppConfig.id)
        return await self.rows(stmt.with_for_update() if lock else stmt)

    async def in_use(self, app_id):
        open_session = await self.db.scalar(select(AiSession.id).where(
            AiSession.app_id == app_id, AiSession.status == "OPEN", AiSession.expires_at > utc_now()).limit(1))
        if open_session:
            return True
        jobs = await self.rows(select(Job.payload).where(Job.status.in_(("QUEUED", "RUNNING", "RETRY"))))
        return any(isinstance(p, dict) and p.get("app_id") == app_id for p in jobs)
