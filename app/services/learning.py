"""Authorization, catalog presentation and progress rules shared by the two courses."""
from datetime import UTC

from app.clock import utc_now
from app.core import Fault
from app.khm import public_config
from app.repositories.analytics import AnalyticsRepository
from app.repositories.common import recall, remember
from app.repositories.learning import LearningRepository
from app.repositories.learning_ai import TeachingRepository
from app.services.profile_scoring import active_window, department_weights, scope_card, best_measurements
from app.services.structured_ai import provider_ready


def now_utc():
    # Store UTC to the same millisecond precision supported by DATETIME(3).
    value = utc_now()
    return value.replace(microsecond=value.microsecond // 1000 * 1000)


def timestamp(value):
    if value is None:
        return None
    return value.replace(tzinfo=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def counts(total, completed):
    return dict(total=total, completed=completed, completion_rate=round(completed / total, 4) if total else None)


class StudentAccess:
    def __init__(self, db):
        self.db = db
        self.repo = LearningRepository(db)

    async def authorize(self, user, emp_id, *, dept=None, lock=False):
        if user.audience != "STUDENT" or not emp_id or user.emp_id != emp_id:
            raise Fault(403, "EMP_MISMATCH", "只能访问本人的学习资料")
        learner = await self.repo.learner(emp_id, lock=lock)
        if not learner:
            raise Fault(403, "EMPLOYEE_DISABLED", "当前员工或部门已停用")
        if dept is not None and dept != learner.dept_code:
            raise Fault(403, "DEPT_FORBIDDEN", "无权访问此部门")
        return learner

    async def process_codes(self, learner, process):
        leaves = await self.repo.processes(learner.emp_id)
        result = [r.code for r in leaves if process in (r.code, r.parent_code)]
        if not result:
            raise Fault(403, "PROCESS_FORBIDDEN", "此工序尚未分配")
        return result


class StudentService(StudentAccess):
    async def info(self, user, emp_id):
        learner = await self.authorize(user, emp_id)
        level = await self.repo.level(learner)
        leaves = await self.repo.processes(emp_id)
        apps = await TeachingRepository(self.db).active_apps("TEACHING", "SCORING", "GENERATION")
        return dict(
            emp_id=learner.emp_id, name=learner.name,
            mock_ai=False, khm=public_config(),
            teaching_available="TEACHING" in apps and provider_ready(apps["TEACHING"].provider_alias),
            generation_available="GENERATION" in apps and provider_ready(apps["GENERATION"].provider_alias),
            scoring_available="SCORING" in apps and provider_ready(apps["SCORING"].provider_alias),
            dept=learner.dept_code, dept_code=learner.dept_code, dept_name=learner.dept_name,
            job_rank=learner.job_rank, level_name=level.level_name if level else None,
            sub_processes=[p.code for p in leaves],
        )

    async def processes(self, user, emp_id):
        learner = await self.authorize(user, emp_id)
        leaves = await self.repo.processes(emp_id)
        if not leaves:
            return dict(emp_id=emp_id, processes=[])
        level = await self.repo.level(learner)
        line = float(level.pass_line) if level else None
        reports = AnalyticsRepository(self.db)
        period = await active_window(self.db, utc_now())
        weights = department_weights(await reports.scoring_dimensions(), learner.dept_code)
        best = (await best_measurements(reports, {emp_id: weights}, period=period))[emp_id]
        groups = {}
        for leaf in leaves:
            code = leaf.parent_code or leaf.code
            parent = groups.setdefault(code, dict(code=code, name=leaf.parent_name or leaf.name, sub_processes=[]))
            card = scope_card(best.get(leaf.code, {}), weights, line)
            parent["sub_processes"].append(dict(code=leaf.code, name=leaf.name, **period.metadata, **card))
        return dict(emp_id=emp_id, processes=list(groups.values()))

    async def standards(self, user, emp_id):
        learner = await self.authorize(user, emp_id)
        level = await self.repo.level(learner)
        period = await active_window(self.db, utc_now())
        return dict(
            **period.metadata, dept=learner.dept_code, dept_code=learner.dept_code, dept_name=learner.dept_name,
            job_rank=learner.job_rank,
            level_name=level.level_name if level else None,
            pass_line=float(level.pass_line) if level else None,
            pass_line_status="CONFIGURED" if level else "UNCONFIGURED",
            items=await self.repo.standards(learner),
        )


class CatalogService(StudentAccess):
    @staticmethod
    def unit(row, *, body):
        ready = bool((row.content or "").strip()) if body else bool(row.ready)
        item = dict(
            unit_id=str(row.unit_id), module_id=str(row.module_id), slug=row.slug, title=row.title,
            unit_type=row.unit_type, category=row.category, process=row.process, dim_id=row.dim_id,
            sort_order=row.sort_order, is_mandatory=row.is_mandatory, progress=row.progress or 0,
            status=row.status or "NOT_STARTED", resource_status="READY" if ready else "UNAVAILABLE",
        )
        if body:
            item["content"] = row.content if ready else None
        return item

    async def catalog(self, user, emp_id, process):
        learner = await self.authorize(user, emp_id)
        processes = await self.process_codes(learner, process)
        rows = await self.repo.units(learner, category="PROCESS", processes=processes, body=True)
        modules = {}
        for row in rows:
            module = modules.setdefault(row.module_id, dict(
                module_id=str(row.module_id), name=row.module_name, process=row.process, units=[],
            ))
            module["units"].append(self.unit(row, body=True))
        return dict(process=process, modules=list(modules.values()))

    async def general(self, user, emp_id, dept, dim_id=None):
        learner = await self.authorize(user, emp_id, dept=dept)
        dimensions = await self.repo.dimensions()
        groups = {
            d.dim_id: dict(dim_id=d.dim_id, dim_name=d.dim_name, files=[])
            for d in dimensions if dim_id is None or dim_id == d.dim_id
        }
        if dim_id is not None and dim_id not in groups:
            raise Fault(404, "DIM_NOT_VISIBLE", "此维度不存在或已停用")
        body = dim_id is not None
        rows = await self.repo.units(learner, category="GENERAL", dim_id=dim_id, body=body)
        for row in rows:
            if row.dim_id in groups:
                groups[row.dim_id]["files"].append(self.unit(row, body=body))
        reports = AnalyticsRepository(self.db)
        period = await active_window(self.db, utc_now())
        weights = department_weights(await reports.scoring_dimensions(), learner.dept_code)
        measurements = await best_measurements(reports, {emp_id: weights}, period=period,
                                               general_units=[r.unit_id for r in rows])
        level = await self.repo.level(learner)
        line = float(level.pass_line) if level else None
        for key, group in groups.items():
            files = group["files"]
            group.update(counts(len(files), sum(u["status"] == "COMPLETED" for u in files)))
            group.update(period.metadata)
            group.update(scope_card(measurements[emp_id][key], weights, line, general=True))
        if dim_id is not None:
            return groups[dim_id]
        return dict(dimensions=list(groups.values()), **counts(
            sum(g["total"] for g in groups.values()), sum(g["completed"] for g in groups.values()),
        ))


class ProgressService(StudentAccess):
    async def summary(self, user, emp_id):
        learner = await self.authorize(user, emp_id)
        rows = await self.repo.summary(learner)
        return dict(items=[dict(process=r.process, wiki_available=bool(r.wiki_available),
                                **counts(int(r.total), int(r.completed))) for r in rows])

    async def mastery(self, user, emp_id, process):
        learner = await self.authorize(user, emp_id)
        processes = await self.process_codes(learner, process)
        units = await self.repo.units(learner, category="PROCESS", processes=processes)
        points = [dict(
            unit_id=str(u.unit_id), title=u.title, slug=u.slug, process=u.process,
            progress=u.progress or 0, mastered=u.status == "COMPLETED", basis="LEARNING_COMPLETED",
        ) for u in units]
        return dict(process=process, points=points, total=len(points),
                    mastered_count=sum(p["mastered"] for p in points))

    async def _resolve(self, learner, body, category):
        if body.slug:
            if category != "PROCESS":
                raise Fault(422, "VALIDATION_ERROR", "通识学习须使用单元编号")
            rows = await self.repo.units(
                learner, category=category, processes=[body.process], slug=body.slug, body=True, lock=True,
            )
        else:
            rows = await self.repo.units(
                learner, category=category, unit_id=body.unit_id, body=True, lock=True,
            )
        if not rows:
            raise Fault(404, "UNIT_NOT_VISIBLE", "未找到可访问的学习单元")
        if len(rows) > 1:
            raise Fault(409, "AMBIGUOUS_UNIT", "多个单元使用此别名，请只提供单元编号")
        target = rows[0]
        if any(v is not None and v != actual for v, actual in (
            (body.unit_id, target.unit_id), (body.process, target.process),
            (body.dim_id, target.dim_id), (body.slug, target.slug),
        )):
            raise Fault(422, "VALIDATION_ERROR", "请求与学习单元不匹配")
        if not (target.content or "").strip():
            raise Fault(409, "WIKI_UNAVAILABLE", "Wiki 正文暂不可用，请稍后重试")
        return target.unit_id

    async def record(self, user, body, category, key=None):
        learner = await self.authorize(user, body.emp_id, lock=True)
        unit_id = await self._resolve(learner, body, category)
        operation = f"progress.{category}"
        command = body.model_dump()
        cached = await recall(self.db, user, operation, key, command)
        row = await self.repo.lock_progress(body.emp_id, unit_id)
        if cached is not None and (row is None or cached["unit_id"] != str(unit_id)):
            raise Fault(409, "STALE_VERSION", "学习单元已变更，请刷新")
        if row is None or row.status == "NOT_STARTED" or row.progress < body.percentage:
            value = body.percentage
            row = await self.repo.record_progress(
                learner.emp_id, unit_id, row, value,
                "COMPLETED" if value == 100 else "IN_PROGRESS", now_utc(),
            )
        result = dict(
            unit_id=str(unit_id), progress=row.progress, status=row.status,
            completed_at=timestamp(row.completed_at), version=row.version,
        )
        if cached is None:
            await remember(self.db, user, operation, key, command, result)
        return result
