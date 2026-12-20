"""One definition of published results for the dashboard, admins and learners."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction

from app.clock import local_day as _local_day, utc_now as _now, utc_start as _utc_start
from app.core import Fault, uid
from app.db import Session
from app.repositories.analytics import AnalyticsRepository, PROFILE_FIELDS
from app.repositories.common import audit, enqueue, lock_job, recall, remember
from app.schemas.practice import DIMENSION_COUNT
from app.services.auth import load_admin
from app.services.practice_policy import pass_status
from app.services.profile_scoring import (
    ALGORITHM, CATEGORY_WEIGHTS, PeriodScore, active_window, add_profile_summaries, department_weights, period_result,
    empty_summary, process_result, best_measurements, scope_card, score_profile,
)


BATCH_SIZE = 200


def _bounds(first, last):
    return (_utc_start(first) if first else None,
            _utc_start(last + timedelta(days=1)) if last else None)


def _mean(points, samples):
    if not samples:
        return None
    return float((Decimal(str(points)) / samples).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _number(value):
    return float(value) if value is not None else None


def _snapshot(row):
    return {
        **{key: row.payload[key] for key in PROFILE_FIELDS},
        "session_count": row.sample_count,
        "profile_score": _number(row.profile_score),
        "last_completed_at": row.last_completed_at,
    }


def _history_item(row, *, self_only):
    item = {"session_id": row.session_id, "completed_at": row.completed_at,
            "pass_status": row.pass_status, "process": row.process,
            "period_best_score": _number(row.rolling_score),
            "rolling_score": _number(row.rolling_score), "rolling_count": row.rolling_count,
            "practice_type": row.practice_type}
    if self_only:
        item["score"] = float(row.total_score)
    else:
        item.update(total_score=float(row.total_score), module_name=row.module_name,
                    process_name=row.process_name)
    return item


def _employee(emp, dept_name):
    return {"emp_id": emp.emp_id, "name": emp.name,
            "job_rank": emp.job_rank, "dept_name": dept_name, "dept_id": str(emp.dept_id)}


def _page(query, total, items):
    return {"page": query.page, "page_size": query.page_size, "total": total, "items": items}


def _training_window(now):
    today = _local_day(now)
    first = today - timedelta(days=29)
    monday = today - timedelta(days=today.weekday())
    # Ranges are half-open. Include completions timestamped exactly at as_of.
    return first, monday, (_utc_start(first), now + timedelta(microseconds=1))


def _heatmap(departments, dimensions, scores):
    cells = []
    minimum = {}
    for row in scores:
        dept = str(row.dept_id)
        score = _mean(row.points, row.samples)
        minimum[dept] = min(score, minimum.get(dept, score))
        cells.append(dict(dept_id=dept, dim_id=row.dim_id, avg_score=score, samples=row.samples))
    return {
        "departments": [dict(dept_id=str(d.id), dept_name=d.name) for d in departments],
        "dimensions": [dict(dim_id=d.dim_id, dim_name=d.dim_name) for d in dimensions],
        "cells": cells,
        "weakest": [c for c in cells if c["avg_score"] == minimum[c["dept_id"]]],
    }


def _day(value):
    return value if isinstance(value, date) else date.fromisoformat(value)


class Activity:
    def __init__(self):
        self.learners = set()
        self.sessions = self.passed = self.assessed = 0
        self.points = Decimal(0)

    def add(self, row):
        self.learners.add(row.emp_id)
        self.sessions += int(row.sessions)
        self.passed += int(row.passed)
        self.assessed += int(row.assessed)
        self.points += Decimal(str(row.total_score))

    def metrics(self):
        return {
            "active_learners": len(self.learners), "sessions": self.sessions,
            "assessed_sessions": self.assessed, "passed_sessions": self.passed,
            "pass_rate": self.passed / self.assessed if self.assessed else None,
            "avg_score": _mean(self.points, self.sessions),
        }


class AnalyticsService:
    def __init__(self, db):
        self.db = db
        self.repo = AnalyticsRepository(db)

    @staticmethod
    def _depts(user, filters):
        allowed = user.allowed_depts
        if filters.dept_id is None:
            return allowed
        if filters.dept_id not in allowed:
            raise Fault(403, "FORBIDDEN", "无权查看该部门")
        return {filters.dept_id}

    async def overview(self, user, query):
        depts = self._depts(user, query)
        now = _now()
        today = _local_day(now)
        first, last = query.start_date, query.end_date
        if not first and not last:
            first, last = today - timedelta(days=29), today
        start, stop = _bounds(first, last)
        practices, events, incomplete = await self.repo.activity(depts, query, start, stop)
        total = Activity()
        days = defaultdict(Activity)
        for row in practices:
            total.add(row)
            days[_day(row.day)].add(row)
        for event in events:
            total.learners.add(event.emp_id)
            days[_day(event.day)].learners.add(event.emp_id)
        last = last or max(today, max(days, default=today))
        first = first or min(days, default=last)
        if (last - first).days >= 366:
            raise Fault(422, "VALIDATION_ERROR", "请将驾驶舱统计范围缩小至 366 天以内")
        trend = []
        while first <= last:
            trend.append({"date": first.isoformat(), **days[first].metrics()})
            first += timedelta(days=1)
        result = total.metrics()
        result["completed_sessions"] = result.pop("sessions")
        # Imported progress may have no event trail. Report a lower bound on
        # activity and mark the first complete day instead of inventing events.
        boundary = _local_day(incomplete) + timedelta(days=1) if incomplete else None
        recent, monday, window = _training_window(now)
        counts = await self.repo.training_counts(depts, query, *window, _utc_start(monday))
        summary = dict(start_date=recent, end_date=today, week_start=monday,
                       untrained_count=counts.employees - counts.trained, week_sessions=counts.weekly)
        heatmap = _heatmap(*await self.repo.heatmap(depts, query, start, stop))
        completion = await self._period_completion(depts, query, now)
        return {**result, "employee_count": counts.employees, "trend": trend, "as_of": now,
                "training_summary": summary, "heatmap": heatmap, "monthly_completion": completion,
                "data_available_from": boundary,
                "activity_complete": boundary is None or (start is not None and start >= _utc_start(boundary))}

    async def _period_completion(self, depts, query, now):
        window = await active_window(self.db, now)
        scores = await self._period_scores(depts, window, query=query)
        completed = sum(score.completed for score in scores.values())
        fields = dict(window.metadata)
        fields["month"] = fields.pop("score_month")
        return dict(**fields, configured_count=len(scores), completed_count=completed,
                    completion_rate=completed / len(scores) if scores else None)

    async def _period_profiles(self, employees, now, *, process=None, detail=False):
        if not employees:
            return {}
        ids = {emp.emp_id for emp in employees}
        window = await active_window(self.db, now)
        if process:
            # The list is already filtered to authorized, assigned employees.
            departments = await self.repo.profile_departments(ids)
            dimensions = await self.repo.scoring_dimensions()
            weights = {code: department_weights(dimensions, code) for code in set(departments.values())}
            matrices = {emp: weights[dept] for emp, dept in departments.items()}
            points = await best_measurements(self.repo, matrices, process, period=window)
            result = {}
            for emp, dept in departments.items():
                _, score, count = process_result(points[emp].get(process, {}), weights[dept])
                result[emp] = dict(**window.metadata, profile_score=score, process_score=score,
                                   scored_sessions=count)
            return result
        scores = await self._period_scores({emp.dept_id for emp in employees}, window, emp_ids=ids, detail=detail)
        # A period boundary or configuration change never requires a snapshot refresh.
        return {emp: scores.get(emp, PeriodScore()).profile_fields(window, detail) for emp in ids}

    async def _period_scores(self, depts, window, *, query=None, emp_ids=None, detail=False):
        assignments, chapters, attempts = await self.repo.period_coverage(
            depts, query, window.start, window.stop, DIMENSION_COUNT, emp_ids=emp_ids)
        people = {r.emp_id: r for r in assignments}
        required = defaultdict(set)
        for row in assignments:
            if row.process is not None:
                required[row.emp_id].add(row.process)

        # Multiple chapters in one direction satisfy a single requirement. All
        # their valid attempts still contribute to the general category mean.
        direction = {(r.dept_id, r.id): r.dim_id for r in chapters}
        directions = defaultdict(set)
        for row in chapters:
            directions[row.dept_id].add(row.dim_id)
        covered, points, samples = defaultdict(set), defaultdict(Fraction), defaultdict(int)
        for row in attempts:
            dim_id = direction.get((people[row.emp_id].dept_id, row.unit_id))
            if dim_id is not None:
                covered[row.emp_id].add(dim_id)
                points[row.emp_id] += Fraction(row.points)
                samples[row.emp_id] += row.samples

        # A partial score is useful to the learner. Only the dashboard requires
        # full curriculum coverage and a passing score to count a completion.
        full_general = {emp for emp, seen in covered.items() if seen == directions[people[emp].dept_id]}
        scores = {emp: PeriodScore() for emp in people}
        candidates = [emp for emp in people if emp_ids is not None or
                      (emp in full_general and people[emp].pass_line is not None)]
        if candidates:
            dimensions = await self.repo.scoring_dimensions()
            weights = {code: department_weights(dimensions, code)
                       for code in {people[emp].dept_code for emp in candidates}}
            for offset in range(0, len(candidates), BATCH_SIZE):
                batch = candidates[offset:offset + BATCH_SIZE]
                matrices = {emp: weights[people[emp].dept_code] for emp in batch}
                best = await best_measurements(self.repo, matrices, period=window, totals=detail)
                # Only detail views need the per-direction winners. Keep the
                # same visibility and ranking as the learner's general map.
                general_best = {}
                if detail:
                    for dept in {people[emp].dept_id for emp in batch if samples[emp]}:
                        learners = {emp: matrices[emp] for emp in batch if people[emp].dept_id == dept}
                        units = [r.id for r in chapters if r.dept_id == dept]
                        general_best.update(await best_measurements(
                            self.repo, learners, general_units=units, period=window))
                for emp in batch:
                    person = people[emp]
                    general = points[emp] / samples[emp] if samples[emp] else None
                    scored = period_result(general, samples[emp], best[emp], matrices[emp],
                                           required[emp], directions=general_best.get(emp, {}) if detail else None)
                    if detail:
                        await add_profile_summaries(self.repo, {p["process"]: p for p in scored.processes}, best[emp])
                    scored.completed = (emp in full_general and scored.process_count == len(required[emp])
                                        and pass_status(scored.profile_score, person.pass_line) == "PASS")
                    scores[emp] = scored
        return scores

    async def untrained(self, user, query):
        # A dashboard grant can cover more departments than an employee-list grant.
        roster = await load_admin(self.db, user.account_id, "employee.read", user.request_id)
        if roster.auth_version != user.auth_version:
            raise Fault(401, "AUTH_REQUIRED", "请重新登录")
        depts = self._depts(user, query) & self._depts(roster, query)
        if query.category == "unassigned":
            # Employees without a process cannot match a particular assignment.
            query = query.model_copy(update={"process": None})
        _, _, window = _training_window(_now())
        total, rows = await self.repo.untrained(depts, query, *window)
        return _page(query, total, [_employee(row, row.dept_name) for row in rows])

    async def list_sessions(self, user, query):
        depts = self._depts(user, query)
        total, rows = await self.repo.sessions(depts, query, *_bounds(query.start_date, query.end_date))
        items = [{**row, "dept_id": str(row["dept_id"]), "module_id": str(row["module_id"]),
                  "total_score": _number(row["total_score"]), "period_best_score": _number(row["rolling_score"]),
                  "rolling_score": _number(row["rolling_score"])}
                 for row in rows]
        return _page(query, total, items)

    async def _scores(self, emp_ids, process=None):
        # Four queries per page/batch regardless of how many employees it contains.
        groups = defaultdict(dict)
        for row in await self.repo.profile_groups(emp_ids, process):
            groups[row.emp_id][row.process] = row
        departments = await self.repo.profile_departments(emp_ids)
        dimensions = await self.repo.scoring_dimensions()
        weights = {code: department_weights(dimensions, code) for code in set(departments.values())}
        matrices = {emp: weights[dept] for emp, dept in departments.items()}
        points = await best_measurements(self.repo, matrices, process)
        return {emp_id: score_profile(groups[emp_id], points[emp_id], weights[code])
                for emp_id, code in departments.items()}

    async def list_profiles(self, user, query):
        depts = self._depts(user, query)
        scope = f"P:{query.process}" if query.process else "ALL"
        total, rows = await self.repo.profiles(depts, query, scope, ALGORITHM)
        # A missing or stale projection must use the same calculation as the detail page.
        missing = {emp.emp_id for emp, _, row in rows
                   if row is None or row.is_stale or row.source_version != emp.profile_revision
                   or not isinstance(row.payload, dict)
                   or not all(field in row.payload for field in PROFILE_FIELDS)}
        fresh = await self._scores(missing, query.process) if missing else {}
        items = []
        now = _now()
        current = await self._period_profiles([emp for emp, _, _ in rows], now, process=query.process)
        labels = await self.repo.process_labels([query.process]) if query.process and rows else {}
        for emp, department, snapshot in rows:
            stale = emp.emp_id in missing
            data = fresh[emp.emp_id].get(scope, empty_summary()) if stale else _snapshot(snapshot)
            items.append({
                **_employee(emp, department), **data, **current[emp.emp_id], **CATEGORY_WEIGHTS,
                "scope_process": query.process, **labels.get(query.process, {}), "algorithm_version": ALGORITHM,
                "is_stale": stale and (snapshot is not None or data["session_count"] > 0),
                "as_of": now,
            })
        return _page(query, total, items)

    async def get_process_profile(self, user, emp_id, process, *, self_only=True):
        if self_only and user.emp_id != emp_id:
            raise Fault(403, "EMP_MISMATCH", "仅可查询本人画像")
        access = {} if self_only else {"dept_ids": user.allowed_depts}
        for _ in range(3):
            scope = await self.repo.process_context(emp_id, process, **access)
            if scope is None or scope.process != process:
                if not self_only:
                    raise Fault(404, "NOT_FOUND", "未找到有权查看的小工序画像")
                raise Fault(403, "PROCESS_FORBIDDEN", "该小工序未分配或已停用")
            now = _now()
            period = await active_window(self.db, now)
            history = await self.repo.history(emp_id, process=process)
            weights = department_weights(await self.repo.scoring_dimensions(), scope.dept_code)
            points = await best_measurements(self.repo, {emp_id: weights}, process=process, period=period, totals=True)
            card = scope_card(points[emp_id].get(process, {}), weights, _number(scope.pass_line),
                              include_radar=True)
            await add_profile_summaries(self.repo, {process: card}, points[emp_id])
            # A publication, reassignment or rule change during this read must
            # not combine stale scores with a new history or authorization.
            if await self.repo.process_context(emp_id, process, **access) == scope:
                break
        else:
            raise Fault(409, "STALE_VERSION", "工序画像正在更新，请重新查询")

        identity = {"emp_id": emp_id, "name": scope.name} if self_only else _employee(scope, scope.dept_name)
        return {
            **identity, "scope_process": scope.process, "process_name": scope.process_name,
            "parent_code": scope.parent_code, "parent_name": scope.parent_name, **card,
            "session_count": len(history),
            "latest_score": float(history[0].total_score) if history else None,
            "best_score": max((float(row.total_score) for row in history), default=None),
            "history": [_history_item(row, self_only=self_only) for row in history],
            **period.metadata, "algorithm_version": ALGORITHM, "as_of": now,
        }

    async def get_direction_profile(self, user, emp_id, direction):
        if user.emp_id != emp_id:
            raise Fault(403, "EMP_MISMATCH", "仅可查询本人画像")
        for _ in range(3):
            context = await self.repo.direction_context(emp_id, direction)
            if context is None:
                raise Fault(403, "DIRECTION_FORBIDDEN", "该通识方向不可用")
            learner, name, units, line = context
            now = _now()
            period = await active_window(self.db, now)
            history = await self.repo.history(emp_id, general_units=units)
            weights = department_weights(await self.repo.scoring_dimensions(), learner.dept_code)
            points = await best_measurements(self.repo, {emp_id: weights}, general_units=units, period=period, totals=True)
            card = scope_card(points[emp_id][direction], weights, _number(line), general=True, include_radar=True)
            await add_profile_summaries(self.repo, {direction: card}, points[emp_id])
            if await self.repo.direction_context(emp_id, direction) == context:
                break
        else:
            raise Fault(409, "STALE_VERSION", "通识方向画像正在更新，请重新查询")

        return {
            "emp_id": emp_id, "name": learner.name, "scope_direction": direction,
            "direction_name": name, **card, "session_count": len(history),
            "latest_score": float(history[0].total_score) if history else None,
            "best_score": max((float(row.total_score) for row in history), default=None),
            "history": [dict(_history_item(row, self_only=True), dim_id=row.dim_id, direction_name=name,
                             unit_id=str(row.unit_id), unit_title=row.unit_title) for row in history],
            **period.metadata, "algorithm_version": ALGORITHM, "as_of": now,
        }

    async def get_profile(self, user, emp_id, *, self_only):
        if self_only and user.emp_id != emp_id:
            raise Fault(403, "EMP_MISMATCH", "仅可查询本人画像")
        depts = None if self_only else user.allowed_depts
        # READ COMMITTED can see a new publication between the history and
        # radar queries. Retry only this read, without locking a scoring job.
        for _ in range(3):
            result = await self.repo.employee(emp_id, depts)
            if result is None:
                raise Fault(404, "NOT_FOUND", "没有找到学员")
            emp, department = result
            now = _now()
            history = await self.repo.history(emp.emp_id)
            profiles = await self._scores([emp.emp_id])
            current = await self._period_profiles([emp], now, detail=True)
            profile = current[emp.emp_id]
            by_code = {item["process"]: item for item in profile["processes"]}
            labels = await self.repo.process_labels(list(by_code))
            if await self.repo.current_revision(emp.emp_id, depts) == emp.profile_revision:
                break
        else:
            raise Fault(409, "STALE_VERSION", "画像正在更新，请重新查询")
        history_dto = [_history_item(row, self_only=self_only) for row in history]
        profile["processes"] = [{**by_code[code], **label} for code, label in labels.items()]
        identity = ({"emp_id": emp.emp_id, "name": emp.name} if self_only
                    else _employee(emp, department))
        return {**identity, **profiles[emp.emp_id]["ALL"], **profile, **CATEGORY_WEIGHTS,
                "history": history_dto,
                "algorithm_version": ALGORITHM, "is_stale": False, "as_of": now}

    async def request_refresh(self, user, backfill, key):
        if not user.account_id or not user.allowed_depts:
            raise Fault(403, "FORBIDDEN", "没有可刷新的授权部门")
        payload = {"backfill": backfill, "depts": sorted(user.allowed_depts),
                   "operator": user.account_id}
        active, recent = await self.repo.refreshes(user.account_id, _now() - timedelta(minutes=1))
        cached = await recall(self.db, user, "profile.refresh", key, payload)
        if cached is not None:
            return cached
        if active:
            job = active[0]
            if any(job.payload.get(k) != v for k, v in payload.items()):
                raise Fault(409, "INVALID_STATE", "已有其他范围的画像刷新任务正在执行")
        elif recent >= 5:
            raise Fault(429, "RATE_LIMITED", "刷新过于频繁，请稍后重试")
        else:
            job = await enqueue(self.db, "PROFILE_REFRESH", f"{user.account_id}:{uid()}",
                                payload, user)
            audit(self.db, user, "profile.refresh", job.id, {"backfill": backfill})
        result = {"job_id": job.id, "backfill": backfill, "status": job.status, "scope": "AUTHORIZED"}
        await remember(self.db, user, "profile.refresh", key, payload, result)
        return result

    async def refresh_batch(self, job, depts, *, backfill=False, emp_id=None):
        versions = await self.repo.candidates(
            depts, job.cursor_value, ALGORITHM, backfill=backfill, limit=BATCH_SIZE, emp_id=emp_id)
        if not versions:
            return None
        projections = await self._scores(versions.keys())
        saved = await self.repo.save_projections(versions, projections, ALGORITHM, _now(), depts)
        return next(reversed(versions)), len(saved), len(versions) - len(saved)


async def handle_job(job):
    """Commit projection changes and their cursor together. Retry a changed
    source on the catch-up pass, never replace newer revisions with old ones.
    """
    single = job.job_type == "PROFILE_ONE"
    while True:
        async with Session() as db:
            task = await lock_job(db, job)
            state = dict(task.result or {"succeeded": 0, "failed": 0, "total": 0, "phase": "scan"})
            if state["phase"] == "done":
                return state
            depts, emp_id = None, None
            if single:
                emp_id = task.payload["emp_id"]
            else:
                actor = await load_admin(db, task.payload["operator"], "profile.refresh", task.id)
                depts = frozenset(task.payload["depts"])
                if not depts or not depts.issubset(actor.allowed_depts):
                    raise Fault(403, "FORBIDDEN", "画像刷新权限已被撤销")
            batch = await AnalyticsService(db).refresh_batch(
                task, depts, emp_id=emp_id,
                backfill=single or (task.payload.get("backfill", False) and state["phase"] == "scan"))
            if batch is None:
                if state["phase"] == "scan" and not single:
                    task.cursor_value = None
                    state["phase"] = "catch_up"
                else:
                    state["phase"] = "done"
            else:
                task.cursor_value, saved, changed = batch
                state["succeeded"] += saved
                state["total"] += saved
                if single and changed:
                    raise Fault(503, "STALE_VERSION", "画像来源已更新，稍后重试")
                if state["phase"] == "catch_up":
                    state["failed"] += changed
                    state["total"] += changed
                if single:
                    state["phase"] = "done"
            if task.lease_until is not None and task.lease_until <= _now():
                raise Fault(409, "STALE_VERSION", "任务租约已到期")
            task.lease_until = _now() + timedelta(seconds=90)
            task.result = state
            await db.commit()
            if state["phase"] == "done":
                return state
