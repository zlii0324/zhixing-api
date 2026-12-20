"""练习作用域、题目快照和成绩版本的 ORM 查询；事务由调用者控制。"""
from sqlalchemy import and_, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.clock import period_bounds
from app.entities import (
    AnswerGrade, AppConfig, Audit, Employee, EmployeeProcess, Job, LearningUnit, Module, ModuleScope,
    PassLine, PracticeReport, PracticeSession, Process, ProfileSnapshot,
    QuestionRecord, ScoreDimension, ScoreRun, TrainingScore, WikiPage,
)


class PracticeRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def employee(self, emp_id, *, lock=False, enabled=True):
        q = select(Employee).where(Employee.emp_id == emp_id)
        if enabled:
            q = q.where(Employee.status == 1)
        return await self.db.scalar(q.with_for_update() if lock else q)

    async def targets(self, emp, process, unit_id):
        entitled = exists().where(
            ModuleScope.module_id == Module.id, ModuleScope.dept_id == emp.dept_id,
        )
        if process is not None:
            q = (select(Module.id, Module.process)
                 .join(Process, Process.code == Module.process)
                 .join(EmployeeProcess, EmployeeProcess.process == Process.code)
                 .where(Module.category == "PROCESS", Module.is_practice_entry == 1,
                        Process.code == process, Process.status == 1, Process.is_leaf == 1,
                        EmployeeProcess.emp_id == emp.emp_id, EmployeeProcess.is_enabled == 1))
        else:
            q = (select(Module.id, LearningUnit.dim_id)
                 .join(LearningUnit, LearningUnit.module_id == Module.id)
                 .join(ScoreDimension, ScoreDimension.dim_id == LearningUnit.dim_id)
                 .join(WikiPage, and_(WikiPage.kb_id == LearningUnit.wiki_kb_id,
                                      WikiPage.slug == LearningUnit.wiki_slug))
                 .where(Module.category == "GENERAL", LearningUnit.id == unit_id,
                        LearningUnit.is_enabled == 1, LearningUnit.unit_type == "WIKI",
                        ScoreDimension.status == 1, WikiPage.is_enabled == 1))
        return (await self.db.execute(q.where(entitled, Module.is_enabled == 1).limit(2))).all()

    async def active(self, emp_id, scope, *, lock=False):
        q = select(PracticeSession).where(
            PracticeSession.emp_id == emp_id, PracticeSession.active_scope == scope,
        )
        return (await self.db.scalars(q.with_for_update() if lock else q)).all()

    async def allowed_session(self, session_id, departments, *, lock=False):
        q = (select(PracticeSession, Employee.name, Module.name, Process.name)
             .join(Employee, Employee.emp_id == PracticeSession.emp_id)
             .join(Module, Module.id == PracticeSession.module_id)
             .outerjoin(Process, Process.code == PracticeSession.process)
             .where(PracticeSession.id == session_id, Employee.dept_id.in_(departments)))
        return (await self.db.execute(q.with_for_update() if lock else q)).one_or_none()

    async def session(self, session_id, emp_id, *, lock=False):
        q = select(PracticeSession).where(
            PracticeSession.id == session_id, PracticeSession.emp_id == emp_id,
        )
        return await self.db.scalar(q.with_for_update() if lock else q)

    async def owner(self, session_id):
        return await self.db.scalar(
            select(PracticeSession.emp_id).where(PracticeSession.id == session_id)
        )

    async def dimensions(self):
        q = (select(ScoreDimension).where(ScoreDimension.status == 1)
             .order_by(ScoreDimension.sort_order, ScoreDimension.dim_id))
        return (await self.db.scalars(q)).all()

    async def scoring_app(self):
        return (await self.db.execute(
            select(AppConfig.id, AppConfig.provider_alias, AppConfig.version)
            .where(AppConfig.scene == "SCORING", AppConfig.status == 1, AppConfig.archived == 0)
        )).one_or_none()

    async def threshold(self, dept_code, rank):
        return await self.db.scalar(select(PassLine.pass_line).where(
            PassLine.dept_code == dept_code, PassLine.job_rank == rank, PassLine.is_enabled == 1,
        ))

    async def questions(self, session_id, *, lock=False):
        q = (select(QuestionRecord).where(QuestionRecord.session_id == session_id)
             .order_by(QuestionRecord.question_index))
        return (await self.db.scalars(q.with_for_update() if lock else q)).all()

    async def latest(self, session_id, *, lock=False):
        q = (select(ScoreRun).where(ScoreRun.session_id == session_id)
             .order_by(ScoreRun.run_no.desc()).limit(1))
        return await self.db.scalar(q.with_for_update() if lock else q)

    async def score_job(self, key):
        return await self.db.scalar(select(Job).where(
            Job.job_type == "SCORE", Job.dedupe_key == key,
        ))

    async def published(self, session_id, run_no):
        def current(model):
            return select(model).where(model.session_id == session_id, model.run_no == run_no)

        grades = (await self.db.scalars(current(AnswerGrade))).all()
        dims = (await self.db.scalars(current(TrainingScore).order_by(
            TrainingScore.sort_order, TrainingScore.dim_id
        ))).all()
        report = await self.db.scalar(current(PracticeReport))
        return {g.question_index: g for g in grades}, dims, report

    async def invalidate(self, emp_id):
        await self.db.execute(update(ProfileSnapshot).where(
            ProfileSnapshot.emp_id == emp_id
        ).values(is_stale=1))

    async def pass_context(self, anchor):
        """Read the scope once, including later attempts with different calendars.

        A calendar year contains every possible period affected by the change.
        Use the stored completion timestamp in case DATETIME(3) rounded across
        midnight. Do not load the full question snapshots for every dimension.
        """
        p, t = PracticeSession, TrainingScore
        await self.db.refresh(anchor, attribute_names=["completed_at"])
        start, stop = period_bounds(anchor.completed_at, "YEAR")
        unit_scope = p.unit_id == anchor.unit_id
        if anchor.practice_type == "UNIT":
            # All chapters in the same direction compete for one best result.
            direction = await self.db.scalar(select(LearningUnit.dim_id).where(LearningUnit.id == anchor.unit_id))
            if direction and direction.strip():
                unit_scope = p.unit_id.in_(select(LearningUnit.id).where(LearningUnit.dim_id == direction))
        query = (
            select(p, p.config_snapshot["score_period"].as_string(), t.dim_id, t.score, t.weight_snapshot)
            .options(load_only(p.completed_at, p.pass_line_snapshot, p.rolling_score, p.rolling_count, p.pass_status))
            .select_from(p)
            .join(ScoreRun, and_(ScoreRun.session_id == p.id, ScoreRun.run_no == p.current_run_no))
            .join(t, and_(t.session_id == p.id, t.run_no == p.current_run_no))
            .where(p.emp_id == anchor.emp_id, p.practice_type == anchor.practice_type,
                   p.process == anchor.process, unit_scope,
                   p.status == "COMPLETED", p.total_score.is_not(None),
                   p.completed_at >= start, p.completed_at < stop, ScoreRun.status == "SUCCEEDED")
            .order_by(p.completed_at, p.id)
        )
        return (await self.db.execute(query)).all()

    async def published_counts(self, session_id, run_no):
        def count(model):
            return select(func.count()).select_from(model).where(
                model.session_id == session_id, model.run_no == run_no,
            ).scalar_subquery()

        return tuple((await self.db.execute(select(
            count(AnswerGrade), count(TrainingScore), count(PracticeReport)
        ))).one())

    def publication_audit(self, job, run, now):
        self.db.add(Audit(
            actor_id=run.requested_by, action="practice.publish", request_id=job.id,
            outcome="SUCCESS", target=run.session_id,
            change_summary={"run_no": run.run_no, "published_at": now.isoformat() + "Z"},
        ))

    async def insert(self, *records):
        self.db.add_all(records)
        await self.db.flush()

    async def flush(self):
        await self.db.flush()
