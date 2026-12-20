"""All student-facing material uses the same Wiki and authorization predicates."""
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import aliased

from app.entities import (
    Department, Employee, EmployeeProcess, LearningEvent, LearningProgress,
    LearningUnit, Module, ModuleScope, PassLine, Process, ProcessStandard,
    ScoreDimension, StandardItem, WikiPage,
)

# Match the reader's nonblank-body check, including tabs and line breaks.
WIKI_READY = WikiPage.content.regexp_match(r"\S")


class LearningRepository:
    def __init__(self, db):
        self.db = db

    async def learner(self, emp_id, *, lock=False):
        stmt = (
            select(
                Employee.emp_id, Employee.name, Employee.dept_id, Employee.job_rank, Employee.process_version, Employee.profile_revision,
                Department.code.label("dept_code"), Department.name.label("dept_name"),
            )
            .join(Department, Department.id == Employee.dept_id)
            .where(Employee.emp_id == emp_id, Employee.status == 1, Department.status == 1)
        )
        if lock:
            # Serialize initial inserts and scope changes on the same employee.
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).one_or_none()

    async def level(self, learner):
        stmt = select(PassLine.level_name, PassLine.pass_line).where(
            PassLine.dept_code == learner.dept_code, PassLine.job_rank == learner.job_rank,
            PassLine.is_enabled == 1,
        )
        return (await self.db.execute(stmt)).one_or_none()

    @staticmethod
    def assigned(emp_id):
        return and_(
            EmployeeProcess.emp_id == emp_id, EmployeeProcess.is_enabled == 1,
            Process.status == 1, Process.is_leaf == 1,
        )

    @staticmethod
    def leaf_catalog():
        """Only a leaf is assignable or scoreable. A parent supplies grouping and display order."""
        parent = aliased(Process)
        return (
            select(Process.code, Process.name, parent.code.label("parent_code"), parent.name.label("parent_name"))
            .select_from(Process)
            .outerjoin(parent, and_(Process.parent_code == parent.code, parent.status == 1, parent.is_leaf == 0))
            .where(Process.status == 1, Process.is_leaf == 1)
            .order_by(parent.sort_order, parent.code, Process.sort_order, Process.code)
        )

    async def processes(self, emp_id, *, practice_dept=None):
        stmt = (self.leaf_catalog()
                .join(EmployeeProcess, EmployeeProcess.process == Process.code)
                .where(EmployeeProcess.emp_id == emp_id, EmployeeProcess.is_enabled == 1))
        if practice_dept is not None:
            stmt = (stmt.add_columns(Module.id.label("module_id"))
                    .join(Module, Module.process == Process.code)
                    .join(ModuleScope, ModuleScope.module_id == Module.id)
                    .where(Module.category == "PROCESS", Module.is_enabled == 1,
                           Module.is_practice_entry == 1, ModuleScope.dept_id == practice_dept))
        return (await self.db.execute(stmt)).all()

    async def standards(self, learner):
        leaves = (
            select(Process.code)
            .join(EmployeeProcess, EmployeeProcess.process == Process.code)
            .where(self.assigned(learner.emp_id))
        )
        stmt = (
            select(
                StandardItem.id, StandardItem.title, StandardItem.description,
                StandardItem.scope_type, StandardItem.dim_id,
                ProcessStandard.process, ProcessStandard.target,
            )
            .outerjoin(
                ProcessStandard,
                and_(
                    StandardItem.scope_type == "PROCESS",
                    ProcessStandard.standard_item_id == StandardItem.id,
                    ProcessStandard.status == 1,
                    ProcessStandard.process.in_(leaves),
                ),
            )
            .where(
                StandardItem.status == 1, StandardItem.dept_code == learner.dept_code,
                StandardItem.job_rank == learner.job_rank,
                or_(StandardItem.scope_type == "GENERAL", ProcessStandard.id.is_not(None)),
            )
            .order_by(StandardItem.sort_order, StandardItem.id,
                      ProcessStandard.sort_order, ProcessStandard.process)
        )
        return [dict(row) for row in (await self.db.execute(stmt)).mappings()]

    async def dimensions(self):
        stmt = (
            select(ScoreDimension.dim_id, ScoreDimension.dim_name)
            .where(ScoreDimension.status == 1)
            .order_by(ScoreDimension.sort_order, ScoreDimension.dim_id)
        )
        return (await self.db.execute(stmt)).all()

    @staticmethod
    def wiki_catalog(*columns):
        return (
            select(*columns)
            .select_from(Module)
            .join(LearningUnit, LearningUnit.module_id == Module.id)
            .outerjoin(WikiPage, and_(WikiPage.kb_id == LearningUnit.wiki_kb_id,
                                      WikiPage.slug == LearningUnit.wiki_slug))
            .where(
                Module.is_enabled == 1, LearningUnit.is_enabled == 1,
                LearningUnit.unit_type == "WIKI", LearningUnit.wiki_kb_id.is_not(None),
                LearningUnit.wiki_slug.is_not(None),
                or_(WikiPage.kb_id.is_(None), WikiPage.is_enabled == 1),
            )
        )

    @classmethod
    def visible(cls, learner, *columns):
        scope = (
            select(ModuleScope.module_id)
            .where(
                ModuleScope.module_id == Module.id,
                ModuleScope.dept_id == learner.dept_id,
            )
            .correlate(Module).exists()
        )
        assigned = (
            select(EmployeeProcess.id)
            .join(Process, Process.code == EmployeeProcess.process)
            .where(EmployeeProcess.process == Module.process, cls.assigned(learner.emp_id))
            .correlate(Module).exists()
        )
        dimension = (
            select(ScoreDimension.dim_id)
            .where(ScoreDimension.status == 1, ScoreDimension.dim_id == LearningUnit.dim_id)
            .correlate(LearningUnit).exists()
        )
        return cls.wiki_catalog(*columns).where(scope, or_(
            and_(Module.category == "PROCESS", assigned),
            and_(Module.category == "GENERAL", dimension),
        ))

    @staticmethod
    def own_progress(emp_id, unit_id):
        return and_(LearningProgress.unit_id == unit_id, LearningProgress.emp_id == emp_id)

    async def units(self, learner, *, category=None, processes=None, dim_id=None,
                    unit_id=None, slug=None, title=None, body=False, lock=False):
        columns = [
            Module.id.label("module_id"), Module.name.label("module_name"),
            Module.category, Module.process, LearningUnit.id.label("unit_id"),
            LearningUnit.dim_id, LearningUnit.title, LearningUnit.slug, LearningUnit.unit_type,
            LearningUnit.is_mandatory, LearningUnit.sort_order, LearningProgress.progress,
            LearningProgress.status, WikiPage.synced_at, WikiPage.source_revision,
            WIKI_READY.label("ready"),
        ]
        if body:
            columns.append(WikiPage.content)
        stmt = self.visible(learner, *columns).outerjoin(
            LearningProgress, self.own_progress(learner.emp_id, LearningUnit.id)
        )
        if category:
            stmt = stmt.where(Module.category == category)
        if processes is not None:
            stmt = stmt.where(Module.process.in_(processes))
        if dim_id is not None:
            stmt = stmt.where(LearningUnit.dim_id == dim_id)
        if unit_id is not None:
            stmt = stmt.where(LearningUnit.id == unit_id)
        if slug is not None:
            stmt = stmt.where(LearningUnit.slug == slug)
        if title is not None:
            stmt = stmt.where(LearningUnit.title == title)
        if lock:
            stmt = stmt.with_for_update()
        stmt = stmt.order_by(Module.sort_order, Module.id, LearningUnit.sort_order, LearningUnit.id)
        return (await self.db.execute(stmt)).all()

    async def summary(self, learner):
        # Start from assignments to include empty processes; filter by owner in ON.
        units = self.visible(
            learner, Module.process.label("process"), LearningUnit.id.label("uid"), WIKI_READY.label("ready")
        ).where(Module.category == "PROCESS").subquery()
        stmt = (
            select(
                EmployeeProcess.process,
                func.count(units.c.uid).label("total"),
                func.sum(case((LearningProgress.status == "COMPLETED", 1), else_=0)).label("completed"),
                func.max(units.c.ready).label("wiki_available"),
            )
            .select_from(EmployeeProcess)
            .join(Process, Process.code == EmployeeProcess.process)
            .outerjoin(units, units.c.process == EmployeeProcess.process)
            .outerjoin(LearningProgress, self.own_progress(learner.emp_id, units.c.uid))
            .where(self.assigned(learner.emp_id))
            .group_by(EmployeeProcess.process, Process.sort_order)
            .order_by(Process.sort_order, EmployeeProcess.process)
        )
        return (await self.db.execute(stmt)).all()

    async def lock_progress(self, emp_id, unit_id):
        return await self.db.scalar(
            select(LearningProgress)
            .where(LearningProgress.emp_id == emp_id, LearningProgress.unit_id == unit_id)
            .with_for_update()
        )

    async def record_progress(self, emp_id, unit_id, row, value, status, now):
        if row is None:
            row = LearningProgress(emp_id=emp_id, unit_id=unit_id, version=1)
            self.db.add(row)
        else:
            row.version += 1
        row.progress = value
        row.status = status
        row.started_at = row.started_at or now
        row.learned_at = now
        row.completed_at = now if status == "COMPLETED" else None
        await self.db.flush()
        self.db.add(LearningEvent(
            progress_id=row.id, progress_version=row.version, emp_id=emp_id,
            unit_id=unit_id, progress=value, occurred_at=now,
        ))
        return row
