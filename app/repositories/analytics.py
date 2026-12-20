"""Authorization-scoped analytics queries and projection persistence.

A row in PracticeSession is a fact. Only its current successful run is
eligible. Never count rows of a join with the six dimensions as sessions.
"""
from sqlalchemy import and_, case, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.entities import (
    Account, Department, Employee, EmployeeProcess, Job, LearningEvent, LearningProgress,
    LearningUnit, Module, ModuleScope, PassLine, PracticeReport, PracticeSession, Process, ProfileSnapshot, ScoreDimension,
    ScoreRun, TrainingScore,
)
from app.repositories.learning import LearningRepository


P = PracticeSession
S = ProfileSnapshot
PROFILE_FIELDS = ("latest_score", "best_score", "pass_status", "general_score",
                  "process_score", "general_count", "process_count")
CURRENT_RUN = and_(ScoreRun.session_id == P.id, ScoreRun.run_no == P.current_run_no)
VALID_RESULT = and_(P.status == "COMPLETED", P.total_score.is_not(None),
                    ScoreRun.status == "SUCCEEDED", P.completed_at.is_not(None))


def _period(col, start, stop):
    conditions = []
    if start is not None:
        conditions.append(col >= start)
    if stop is not None:
        conditions.append(col < stop)
    return conditions


def _employees(dept_ids, filters, *, include_session_id=False):
    clauses = [Employee.dept_id.in_(dept_ids)]
    if filters.emp_id is not None:
        clauses.append(Employee.emp_id == filters.emp_id)
    if filters.job_rank is not None:
        clauses.append(Employee.job_rank == filters.job_rank)
    if keyword := getattr(filters, "keyword", None):
        like = [Employee.name.contains(keyword, autoescape=True),
                Employee.emp_id.contains(keyword, autoescape=True)]
        if include_session_id:
            like.append(P.id.contains(keyword, autoescape=True))
        clauses.append(or_(*like))
    return clauses


def _assigned(process):
    return (select(EmployeeProcess.id).join(Process, Process.code == EmployeeProcess.process)
            .where(LearningRepository.assigned(Employee.emp_id), EmployeeProcess.process == process)
            .correlate(Employee).exists())


def _dashboard_scope(depts, filters):
    scope = _employees(depts, filters) + [Employee.status == 1]
    if filters.process:
        scope.append(_assigned(filters.process))
    return scope


def _dashboard_results(filters, start, stop, *, rank_scopes=False):
    """One row per published completion. Apply employee scope in the outer query."""
    rows = (select(P.id, P.emp_id, P.completed_at, P.current_run_no, P.total_score, P.pass_status)
            .select_from(P).join(ScoreRun, CURRENT_RUN)
            .where(VALID_RESULT, *_period(P.completed_at, start, stop)))
    if filters.process:
        rows = rows.where(P.process == filters.process)
    if rank_scopes:
        # Rank every valid result before checking FAIL, so a later success
        # replaces an old failure only within that process or general direction.
        # Legacy units without a direction remain independent of one another.
        rows = rows.outerjoin(LearningUnit, LearningUnit.id == P.unit_id)
        legacy_unit = case((LearningUnit.dim_id.is_(None), P.unit_id))
        rows = rows.add_columns(func.row_number().over(
            partition_by=(P.emp_id, P.practice_type, P.process, LearningUnit.dim_id, legacy_unit),
            order_by=(P.completed_at.desc(), P.id.desc()),
        ).label("recency"))
    return rows.subquery()


def _ordered_page(query, sort_column, primary_key, filters):
    order = [sort_column, primary_key] if sort_column is not primary_key else [sort_column]
    if filters.order == "desc":
        order = [col.desc() for col in order]
    return query.order_by(*order).limit(filters.page_size).offset((filters.page - 1) * filters.page_size)


class AnalyticsRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def employee(self, emp_id, dept_ids):
        query = (select(Employee, Department.name)
                 .join(Department, Department.id == Employee.dept_id)
                 .where(Employee.emp_id == emp_id))
        if dept_ids is not None:
            query = query.where(Employee.dept_id.in_(dept_ids))
        else:
            query = query.where(Employee.status == 1)
        return (await self.db.execute(query.execution_options(populate_existing=True))).one_or_none()

    def _business_day(self, field):
        # DATETIME values in this project are UTC. Numeric offsets work without
        # installing time zone tables on the local MySQL server.
        if self.db.get_bind().dialect.name == "sqlite":
            return func.date(field, "+8 hours")
        return func.date(func.convert_tz(field, "+00:00", "+08:00"))

    async def activity(self, depts, filters, start, stop):
        people = select(Employee.emp_id).where(*_dashboard_scope(depts, filters)).subquery()
        facts = _dashboard_results(filters, start, stop).c
        day = self._business_day(facts.completed_at)
        passes = func.sum(case((facts.pass_status == "PASS", 1), else_=0))
        assessed = func.sum(case((facts.pass_status.in_(["PASS", "FAIL"]), 1), else_=0))
        practices = (
            select(day.label("day"), facts.emp_id, func.count().label("sessions"),
                   func.sum(facts.total_score).label("total_score"), passes.label("passed"),
                   assessed.label("assessed"))
            .join(people, people.c.emp_id == facts.emp_id)
            .group_by(day, facts.emp_id)
        )
        events = (select(self._business_day(LearningEvent.occurred_at).label("day"),
                         LearningEvent.emp_id)
                  .join(people, people.c.emp_id == LearningEvent.emp_id)
                  .where(*_period(LearningEvent.occurred_at, start, stop)).distinct())
        missing = (
            select(func.max(LearningProgress.learned_at))
            .join(people, people.c.emp_id == LearningProgress.emp_id)
            .where(LearningProgress.learned_at.is_not(None),
                   ~select(LearningEvent.id).where(
                       LearningEvent.progress_id == LearningProgress.id,
                       LearningEvent.progress_version == LearningProgress.version,
                   ).exists())
        )
        if filters.process:
            units = (select(LearningUnit.id)
                     .join(Module, Module.id == LearningUnit.module_id)
                     .where(Module.process == filters.process))
            events = events.where(LearningEvent.unit_id.in_(units))
            missing = missing.where(LearningProgress.unit_id.in_(units))
        return ((await self.db.execute(practices)).all(),
                (await self.db.execute(events)).all(), await self.db.scalar(missing))

    async def training_counts(self, depts, filters, start, stop, week_start):
        recent = _dashboard_results(filters, start, stop)
        # Keep employees without a completed practice. The weekly metric counts
        # attempts, whereas the 30-day participant count deduplicates employees.
        query = (select(func.count(Employee.emp_id.distinct()).label("employees"),
                        func.count(recent.c.emp_id.distinct()).label("trained"),
                        func.count(case((recent.c.completed_at >= week_start, 1))).label("weekly"))
                 .select_from(Employee).outerjoin(recent, recent.c.emp_id == Employee.emp_id)
                 .where(*_dashboard_scope(depts, filters)))
        return (await self.db.execute(query)).one()

    async def period_coverage(self, depts, filters, start, stop, dimension_count, *, emp_ids=None):
        # A process filter selects employees. Keep *all* their enabled assignments
        # and all visible general directions when testing completeness.
        # Profiles are already scoped to a page of authorized employees. Keep
        # general results even if their last process assignment was withdrawn.
        profiles = emp_ids is not None
        scope = ([Employee.dept_id.in_(depts), Employee.emp_id.in_(emp_ids)] if profiles
                 else _dashboard_scope(depts, filters))
        assignments = (
            select(Employee.emp_id, Employee.dept_id, Department.code.label("dept_code"),
                   Process.code.label("process"), PassLine.pass_line)
            .select_from(Employee)
            .join(Department, Department.id == Employee.dept_id)
            .join(EmployeeProcess, EmployeeProcess.emp_id == Employee.emp_id, isouter=profiles)
            .join(Process, and_(Process.code == EmployeeProcess.process,
                                LearningRepository.assigned(Employee.emp_id)), isouter=profiles)
            .outerjoin(PassLine, and_(PassLine.dept_code == Department.code,
                                      PassLine.job_rank == Employee.job_rank, PassLine.is_enabled == 1))
            .where(*scope, Department.status == 1)
        )
        rows = (await self.db.execute(assignments)).all()
        if not rows:
            return [], [], []

        chapters = (
            LearningRepository.wiki_catalog(ModuleScope.dept_id, LearningUnit.id, LearningUnit.dim_id)
            .join(ModuleScope, ModuleScope.module_id == Module.id)
            .join(ScoreDimension, ScoreDimension.dim_id == LearningUnit.dim_id)
            .where(ModuleScope.dept_id.in_(depts), Module.category == "GENERAL", ScoreDimension.status == 1)
        )
        employees = {row.emp_id for row in rows}
        attempts = (self._complete_sessions(employees, dimension_count, P.unit_id, P.total_score)
                    .where(P.practice_type == "UNIT", *_period(P.completed_at, start, stop)).subquery().c)
        general = (select(attempts.emp_id, attempts.unit_id, func.sum(attempts.total_score).label("points"),
                          func.count().label("samples"))
                   .group_by(attempts.emp_id, attempts.unit_id))
        return rows, (await self.db.execute(chapters)).all(), (await self.db.execute(general)).all()

    async def untrained(self, depts, filters, start, stop):
        query = (select(Employee.emp_id, Employee.name, Employee.job_rank, Employee.dept_id,
                        Department.name.label("dept_name"))
                 .join(Department, Department.id == Employee.dept_id)
                 .where(*_dashboard_scope(depts, filters)))
        if filters.category == "unassigned":
            assigned = (select(EmployeeProcess.id)
                        .join(Process, Process.code == EmployeeProcess.process)
                        .where(LearningRepository.assigned(Employee.emp_id)))
            query = query.where(~assigned.exists())
        elif filters.category == "failed":
            recent = _dashboard_results(filters, start, stop, rank_scopes=True).c
            failed = select(recent.emp_id).where(recent.recency == 1, recent.pass_status == "FAIL")
            query = query.where(Employee.emp_id.in_(failed))
        else:
            recent = _dashboard_results(filters, start, stop).c
            query = query.where(~select(recent.id).where(recent.emp_id == Employee.emp_id).exists())
        total = await self.db.scalar(select(func.count()).select_from(query.subquery()))
        page = _ordered_page(query, Employee.emp_id, Employee.emp_id, filters)
        return total, (await self.db.execute(page)).all()

    async def heatmap(self, depts, filters, start, stop):
        results = _dashboard_results(filters, start, stop)
        facts, score = results.c, TrainingScore
        query = (select(Employee.dept_id, score.dim_id, func.sum(score.score).label("points"),
                        func.count().label("samples"))
                 .select_from(Employee).join(results, facts.emp_id == Employee.emp_id)
                 .join(score, and_(score.session_id == facts.id, score.run_no == facts.current_run_no))
                 .join(ScoreDimension, ScoreDimension.dim_id == score.dim_id)
                 .where(*_dashboard_scope(depts, filters), ScoreDimension.status == 1)
                 .group_by(Employee.dept_id, score.dim_id)
                 .order_by(Employee.dept_id, score.dim_id))
        departments = (select(Department.id, Department.name)
                       .where(Department.id.in_(depts)).order_by(Department.id))
        return ((await self.db.execute(departments)).all(), await LearningRepository(self.db).dimensions(),
                (await self.db.execute(query)).all())

    async def sessions(self, depts, filters, start, stop):
        clauses = _employees(depts, filters, include_session_id=True) + _period(P.started_at, start, stop)
        for key in ("status", "pass_status", "practice_type", "process", "module_id"):
            value = getattr(filters, key)
            if value is not None:
                clauses.append(getattr(P, key) == value)
        if filters.pass_status:
            clauses.append(VALID_RESULT)
        query = (
            select(P.id, P.emp_id, Employee.name, Employee.dept_id, Employee.job_rank,
                   Department.name.label("dept_name"), P.module_id, Module.name.label("module_name"),
                   P.process, Process.name.label("process_name"), P.practice_type, P.status,
                   case((VALID_RESULT, P.total_score)).label("total_score"),
                   case((VALID_RESULT, P.pass_status)).label("pass_status"),
                   case((VALID_RESULT, P.rolling_score)).label("rolling_score"),
                   case((VALID_RESULT, P.rolling_count)).label("rolling_count"),
                   P.started_at, P.completed_at, P.current_run_no)
            .select_from(P)
            .join(Employee, Employee.emp_id == P.emp_id)
            .join(Department, Department.id == Employee.dept_id)
            .join(Module, Module.id == P.module_id)
            .outerjoin(Process, Process.code == P.process)
            .outerjoin(ScoreRun, CURRENT_RUN)
            .where(*clauses)
        )
        total = await self.db.scalar(select(func.count()).select_from(query.subquery()))
        order = {"started_at": P.started_at, "completed_at": P.completed_at,
                 "total_score": query.selected_columns.total_score, "id": P.id}
        page = _ordered_page(query, order[filters.sort_by], P.id, filters)
        return total, (await self.db.execute(page)).mappings().all()

    @staticmethod
    def _ranked(emp_ids, *, process=None, by_process=False):
        # Window over session facts only. Session ID breaks exact timestamp ties.
        partition = [P.emp_id, P.process] if by_process else [P.emp_id]
        rank = func.row_number().over(partition_by=partition,
                                      order_by=(P.completed_at.desc(), P.id.desc()))
        facts = (select(P.id, P.emp_id, P.process, P.total_score, P.completed_at,
                        P.pass_status, rank.label("recency"))
                 .join(ScoreRun, CURRENT_RUN)
                 .where(P.emp_id.in_(emp_ids), VALID_RESULT))
        if process:
            facts = facts.where(P.process == process)
        return facts.subquery()

    async def profile_groups(self, emp_ids, process=None):
        # One row for all UNIT attempts (process IS NULL), one for each leaf process.
        # Keep the per-session statistics independent of the six TrainingScore rows.
        facts = self._ranked(emp_ids, process=process, by_process=True).c
        current = facts.recency == 1
        query = select(
            facts.emp_id, facts.process, func.count().label("session_count"),
            func.sum(facts.total_score).label("points"),
            func.max(facts.total_score).label("best_score"),
            func.max(case((current, facts.id))).label("latest_id"),
            func.max(case((current, facts.total_score))).label("latest_score"),
            func.max(case((current, facts.pass_status))).label("pass_status"),
            func.max(facts.completed_at).label("last_completed_at"),
        ).group_by(facts.emp_id, facts.process)
        return (await self.db.execute(query)).all()

    @staticmethod
    def _complete_sessions(emp_ids, dimension_count, *scopes):
        # One row per published attempt with a complete set of enabled dimensions.
        t = TrainingScore
        return (
            select(P.emp_id, P.id, P.current_run_no, *scopes)
            .select_from(P).join(ScoreRun, CURRENT_RUN)
            .join(t, and_(t.session_id == P.id, t.run_no == P.current_run_no))
            .join(ScoreDimension, ScoreDimension.dim_id == t.dim_id)
            .where(P.emp_id.in_(emp_ids), VALID_RESULT, ScoreDimension.status == 1)
            .group_by(P.emp_id, P.id, P.current_run_no, P.completed_at, *scopes)
            .having(func.count() == dimension_count)
        )

    async def best_dimensions(self, emp_ids, *, weight_groups, dimension_count, process=None,
                              general_units=None, start=None, stop=None, totals=False):
        t = TrainingScore
        general = general_units is not None
        scope = LearningUnit.dim_id if general else P.process
        # Compare integer tenths times millionths, without rounding the result
        # until display. Ties favor the latest completion, then the largest ID.
        matrices = [(ids, case(dict(matrix), value=t.dim_id)) for matrix, ids in weight_groups.items()]
        weight = (matrices[0][1] if len(matrices) == 1 else
                  case(*[(P.emp_id.in_(ids), weights) for ids, weights in matrices]))
        weighted = func.sum(func.round(t.score * 10, 0) * weight)
        rank = func.row_number().over(partition_by=(P.emp_id, scope),
                                      order_by=(weighted.desc(), P.completed_at.desc(), P.id.desc()))
        valid = (self._complete_sessions(emp_ids, dimension_count, scope.label("scope_code"))
                 .add_columns(rank.label("priority"))
                 .where(P.practice_type == ("UNIT" if general else "PROCESS"),
                        *_period(P.completed_at, start, stop)))
        if totals:
            # Keep the two published totals for the trend, independently of
            # which session wins under the current department weights.
            timeline = dict(partition_by=(P.emp_id, scope), order_by=(P.completed_at.desc(), P.id.desc()),
                            rows=(None, None))
            valid = valid.add_columns(
                func.count().over(partition_by=(P.emp_id, scope)).label("total_sessions"),
                func.first_value(P.total_score).over(**timeline).label("latest_total"),
                func.nth_value(P.total_score, 2).over(**timeline).label("previous_total"),
            )
        if general:
            valid = valid.join(LearningUnit, LearningUnit.id == P.unit_id).where(P.unit_id.in_(general_units))
        elif process:
            valid = valid.where(P.process == process)
        winner = valid.subquery().c
        query = (
            select(winner.emp_id, winner.scope_code, t.dim_id, t.score, t.session_id, t.run_no)
            .join(t, and_(t.session_id == winner.id, t.run_no == winner.current_run_no))
            .where(winner.priority == 1)
        )
        if totals:
            query = query.add_columns(winner.total_sessions, winner.latest_total, winner.previous_total)
        return (await self.db.execute(query)).all()

    async def profile_reports(self, versions):
        """Fetch only the feedback of the authorized winning attempts, in one batch."""
        if not versions:
            return {}
        report = PracticeReport
        query = (
            select(report.session_id, report.run_no, report.summary, report.overall_suggestion,
                   ScoreRun.config_snapshot["model_alias"].as_string().label("model_alias"),
                   ScoreRun.config_snapshot["source"].as_string().label("source"))
            .join(ScoreRun, and_(ScoreRun.session_id == report.session_id, ScoreRun.run_no == report.run_no))
            .where(tuple_(report.session_id, report.run_no).in_(versions), ScoreRun.status == "SUCCEEDED")
        )
        return {(r.session_id, r.run_no): r for r in (await self.db.execute(query)).all()}

    async def profile_departments(self, emp_ids):
        query = (select(Employee.emp_id, Department.code)
                 .join(Department, Department.id == Employee.dept_id)
                 .where(Employee.emp_id.in_(emp_ids)))
        return dict((await self.db.execute(query)).all())

    async def scoring_dimensions(self):
        query = (select(ScoreDimension).where(ScoreDimension.status == 1)
                 .order_by(ScoreDimension.sort_order, ScoreDimension.dim_id))
        return (await self.db.scalars(query.execution_options(populate_existing=True))).all()

    async def profiles(self, depts, filters, scope, algorithm):
        predicates = _employees(depts, filters)
        if filters.process:
            predicates.append(_assigned(filters.process))
        if filters.pass_status:
            eligible = select(Employee.emp_id).where(*predicates)
            ranked = self._ranked(eligible, process=filters.process).c
            predicates.append(Employee.emp_id.in_(select(ranked.emp_id).where(
                ranked.recency == 1, ranked.pass_status == filters.pass_status)))
        total = await self.db.scalar(select(func.count()).select_from(Employee).where(*predicates))
        query = (
            select(Employee, Department.name, S)
            .join(Department, Department.id == Employee.dept_id)
            .outerjoin(S, and_(S.emp_id == Employee.emp_id, S.algorithm_version == algorithm,
                               S.scope_key == scope))
            .where(*predicates)
        )
        sort = {"emp_id": Employee.emp_id, "name": Employee.name}[filters.sort_by]
        page = _ordered_page(query, sort, Employee.emp_id, filters)
        return total, (await self.db.execute(page)).all()

    async def process_labels(self, codes):
        if not codes:
            return {}
        query = LearningRepository.leaf_catalog().where(Process.code.in_(codes))
        return {r.code: dict(process_name=r.name, parent_code=r.parent_code, parent_name=r.parent_name)
                for r in await self.db.execute(query)}

    async def process_context(self, emp_id, process, *, dept_ids=None):
        # The parent is display metadata only. Match the exact assigned leaf,
        # even when there are no Wiki pages, past attempts or pass line.
        leaf = LearningRepository.leaf_catalog().where(Process.code == process).order_by(None).subquery()
        query = (
            select(Employee.emp_id, Employee.name, Employee.profile_revision, Employee.process_version,
                   Employee.dept_id, Employee.job_rank, Department.name.label("dept_name"),
                   Department.code.label("dept_code"), leaf.c.code.label("process"),
                   leaf.c.name.label("process_name"), leaf.c.parent_code, leaf.c.parent_name, PassLine.pass_line)
            .select_from(Employee)
            .join(Department, Department.id == Employee.dept_id)
            .join(EmployeeProcess, EmployeeProcess.emp_id == Employee.emp_id)
            .join(leaf, leaf.c.code == EmployeeProcess.process)
            .outerjoin(PassLine, and_(PassLine.dept_code == Department.code,
                                      PassLine.job_rank == Employee.job_rank, PassLine.is_enabled == 1))
            .where(Employee.emp_id == emp_id, Employee.status == 1, Department.status == 1,
                   EmployeeProcess.is_enabled == 1)
        )
        if dept_ids is not None:
            query = query.where(Employee.dept_id.in_(dept_ids))
        return (await self.db.execute(query)).one_or_none()

    async def direction_context(self, emp_id, direction):
        # The same module grants and enabled Wiki sources gate the map and its report.
        catalog = LearningRepository(self.db)
        learner = await catalog.learner(emp_id)
        if not learner:
            return None
        name = await self.db.scalar(select(ScoreDimension.dim_name).where(
            ScoreDimension.dim_id == direction, ScoreDimension.status == 1))
        if name is None:
            return None
        visible = (catalog.visible(learner, LearningUnit.id)
                   .where(Module.category == "GENERAL", LearningUnit.dim_id == direction)
                   .order_by(LearningUnit.id))
        units = tuple(await self.db.scalars(visible))
        level = await catalog.level(learner)
        return learner, name, units, level.pass_line if level else None

    async def history(self, emp_id, process=None, *, general_units=None):
        query = (
            select(P.id.label("session_id"), P.total_score, P.pass_status, P.completed_at,
                   P.rolling_score, P.rolling_count,
                   P.process, Process.name.label("process_name"), P.practice_type,
                   Module.name.label("module_name"))
            .select_from(P).join(ScoreRun, CURRENT_RUN)
            .join(Module, Module.id == P.module_id)
            .outerjoin(Process, Process.code == P.process)
            .where(P.emp_id == emp_id, VALID_RESULT)
            .order_by(P.completed_at.desc(), P.id.desc())
        )
        if general_units is not None:
            query = (query.join(LearningUnit, LearningUnit.id == P.unit_id)
                     .add_columns(P.unit_id, LearningUnit.title.label("unit_title"), LearningUnit.dim_id)
                     .where(P.practice_type == "UNIT", P.unit_id.in_(general_units)))
        elif process is not None:
            query = query.where(P.practice_type == "PROCESS", P.process == process)
        return (await self.db.execute(query)).all()

    async def current_revision(self, emp_id, depts):
        query = select(Employee.profile_revision).where(Employee.emp_id == emp_id)
        if depts is not None:
            query = query.where(Employee.dept_id.in_(depts))
        else:
            query = query.where(Employee.status == 1)
        return await self.db.scalar(query)

    async def refreshes(self, account_id, since):
        # Serialize requests from a single operator, including requests without a key.
        await self.db.scalar(select(Account.id).where(Account.id == account_id).with_for_update())
        active = ("QUEUED", "RUNNING", "RETRY")
        query = (select(Job).where(Job.job_type == "PROFILE_REFRESH",
                                   Job.dedupe_key.startswith(account_id + ":", autoescape=True),
                                   or_(Job.status.in_(active), Job.created_at >= since)))
        owned = [job for job in await self.db.scalars(query) if job.payload.get("operator") == account_id]
        return [job for job in owned if job.status in active], len(owned)

    async def candidates(self, depts, cursor, algorithm, *, backfill, limit, emp_id=None):
        query = select(Employee.emp_id, Employee.profile_revision)
        if emp_id is not None:
            query = query.where(Employee.emp_id == emp_id)
        else:
            query = query.where(Employee.dept_id.in_(depts))
        if cursor is not None:
            query = query.where(Employee.emp_id > cursor)
        if not backfill:
            # An interrupted legacy import can leave ALL intact but a per-process
            # projection missing. Repair both cases without per-employee queries.
            current = aliased(S)
            dirty = (select(current.emp_id)
                     .where(current.emp_id == Employee.emp_id, current.algorithm_version == algorithm,
                            or_(current.is_stale == 1, current.source_version != Employee.profile_revision))
                     .exists())
            missing_process = (
                select(P.emp_id).join(ScoreRun, CURRENT_RUN)
                .outerjoin(current, and_(current.emp_id == P.emp_id,
                                         current.algorithm_version == algorithm,
                                         current.scope_key == func.concat("P:", P.process)))
                .where(P.emp_id == Employee.emp_id, VALID_RESULT, P.process.is_not(None),
                       current.emp_id.is_(None)).exists()
            )
            query = (query.outerjoin(S, and_(S.emp_id == Employee.emp_id,
                                             S.algorithm_version == algorithm, S.scope_key == "ALL"))
                     .where(or_(S.emp_id.is_(None), dirty, missing_process)))
        return dict((await self.db.execute(query.order_by(Employee.emp_id).limit(limit))).all())

    async def save_projections(self, versions, by_employee, algorithm, as_of, depts):
        # Lock after computing aggregates. A concurrently published score increments
        # profile_revision on this same row and must never be lost.
        query = (select(Employee.emp_id, Employee.profile_revision)
                 .where(Employee.emp_id.in_(versions))
                 .order_by(Employee.emp_id).with_for_update())
        if depts is not None:
            query = query.where(Employee.dept_id.in_(depts))
        current = dict((await self.db.execute(query)).all())
        eligible = {emp for emp in by_employee if current.get(emp) == versions[emp]}
        existing = (await self.db.scalars(select(S).where(
            S.emp_id.in_(eligible), S.algorithm_version == algorithm,
        ).with_for_update())).all()
        snapshots = {(p.emp_id, p.scope_key): p for p in existing}
        for emp in sorted(eligible):
            for scope, data in by_employee[emp].items():
                snapshot = snapshots.pop((emp, scope), None)
                if snapshot is None:
                    snapshot = S(emp_id=emp, scope_key=scope, algorithm_version=algorithm)
                    self.db.add(snapshot)
                snapshot.source_version = versions[emp]
                snapshot.sample_count = data["session_count"]
                snapshot.last_completed_at = data["last_completed_at"]
                snapshot.profile_score = data["profile_score"]
                snapshot.payload = {field: data[field] for field in PROFILE_FIELDS}
                snapshot.is_stale = 0
                snapshot.as_of = as_of
        for obsolete in snapshots.values():
            await self.db.delete(obsolete)
        await self.db.flush()
        return eligible
