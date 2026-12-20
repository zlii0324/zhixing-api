"""版本化评分：答卷事务写任务；短事务认领；离线计算；持租约原子发布。"""
from bisect import bisect_left

from app.clock import period_bounds
from app.core import Fault, uid
from app.db import Session
from app.entities import AnswerGrade, PracticeReport, ScoreRun, TrainingScore, utc_now
from app.repositories.common import audit, enqueue, lock_job, recall, remember
from app.repositories.practice import PracticeRepository
from app.repositories.scoring_period import scoring_period
from app.services.auth import load_admin
from app.services.practice_policy import pass_status, period_best
from app.services.practice_grading import (
    collect, digest, is_agent_session, render_report, validate_grades,
)
from app.schemas.practice import DIMENSION_COUNT, QUESTION_COUNT
from app.services.structured_ai import CompatibleScorer, provider_ready


def score_key(session_id, run_no):
    return f"{session_id}/{run_no}"


def validated_input(session, rows):
    try:
        return collect(session.config_snapshot, rows)
    except (ValueError, TypeError, KeyError) as exc:
        if str(exc) == "ANSWERS_INCOMPLETE":
            raise Fault(409, "ANSWERS_INCOMPLETE", "需要八份完整回答才能评分") from exc
        raise Fault(409, "CONFIG_SNAPSHOT_MISSING", "缺少有效的原始评分依据") from exc


class ScoringService:
    def __init__(self, db):
        self.db = db
        self.repo = PracticeRepository(db)

    async def schedule(self, user, session, rows, run_no):
        data = validated_input(session, rows)
        config = session.config_snapshot
        await self.repo.insert(ScoreRun(
            session_id=session.id, run_no=run_no, kind="INITIAL" if run_no == 1 else "RESCORE",
            requested_by=user.subject_id, status="PENDING", config_snapshot=config,
            input_digest=digest([config, data]),
        ))
        return await enqueue(
            self.db, "SCORE", score_key(session.id, run_no),
            {"session_id": session.id, "run_no": run_no, "expected_run": session.current_run_no,
             "app_id": config["app_id"]},
            user,
        )

    async def request_rescore(self, user, sid, key):
        record = await self.repo.allowed_session(sid, user.allowed_depts, lock=True)
        if not record:
            raise Fault(404, "NOT_FOUND", "未找到该陪练")
        session = record[0]
        if is_agent_session(session):
            raise Fault(409, "EXTERNAL_SESSION", "外部陪练暂不支持在此重评")
        body = {"session_id": sid}
        cached = await recall(self.db, user, "practice.rescore", key, body)
        if cached is not None:
            return cached
        if session.status not in ("COMPLETED", "FAILED", "SCORING"):
            raise Fault(409, "ANSWERS_INCOMPLETE", "本场未交卷，无法重新评分")
        rows = await self.repo.questions(sid, lock=True)
        latest = await self.repo.latest(sid, lock=True)
        if latest and latest.status in ("PENDING", "RUNNING"):
            no = latest.run_no
            job = await self.repo.score_job(score_key(sid, no))
            if not job:
                raise Fault(409, "INVALID_STATE", "原评分任务缺失，请检查任务状态")
        else:
            if not latest or session.status == "SCORING":
                raise Fault(409, "INVALID_STATE", "原始评分版本缺失或状态冲突")
            no = latest.run_no + 1
            job = await self.schedule(user, session, rows, no)
            audit(self.db, user, "practice.rescore", sid, {"run_no": no, "job_id": job.id})
        reply = {
            "session_id": sid, "job_id": job.id, "run_no": no, "status": job.status,
            "current_run_no": session.current_run_no,
        }
        await remember(self.db, user, "practice.rescore", key, body, reply)
        return reply

    async def load(self, job):
        """每次进入写事务均从数据库复核任务、答卷、快照和当前指针。"""
        await lock_job(self.db, job)
        sid = job.payload["session_id"]
        emp_id = await self.repo.owner(sid)
        emp = await self.repo.employee(emp_id, enabled=False, lock=True)
        session = await self.repo.session(sid, emp_id, lock=True)
        rows = await self.repo.questions(sid, lock=True)
        run = await self.repo.latest(sid, lock=True)
        if not (emp and session and run) or job.payload["run_no"] != run.run_no:
            raise Fault(409, "STALE_VERSION", "评分版本已被取代")
        if run.status == "SUCCEEDED":
            return None
        if run.kind == "RESCORE":
            actor = await load_admin(self.db, run.requested_by, "session.rescore", job.id)
            if emp.dept_id not in actor.allowed_depts:
                raise Fault(403, "FORBIDDEN", "重评范围已变更")
        if (
            run.status not in ("PENDING", "RUNNING")
            or run.config_snapshot != session.config_snapshot
            or session.current_run_no != job.payload.get("expected_run")
            or session.status not in ("SCORING", "COMPLETED", "FAILED")
        ):
            raise Fault(409, "STALE_VERSION", "原评分或会话状态已改变")
        data = validated_input(session, rows)
        if run.input_digest != digest([run.config_snapshot, data]):
            raise Fault(409, "STALE_VERSION", "答卷与评分版本不一致")
        if run.config_snapshot.get("model_alias") == "openai-compatible":
            app = await self.repo.scoring_app()
            if (not app or not provider_ready(app.provider_alias)
                    or app.provider_alias != run.config_snapshot["model_alias"]
                    or app.id != run.config_snapshot["app_id"] or app.version != run.config_snapshot["app_version"]):
                raise Fault(409, "STALE_VERSION", "评分应用已停用或发生变化")
        return emp, session, rows, run, data

    async def publish(self, job, raw):
        locked = await self.load(job)
        if locked is None:
            return
        emp, session, rows, run, data = locked
        await self.publish_result(emp, session, rows, run, data, raw)
        self.repo.publication_audit(job, run, run.published_at)

    async def publish_result(self, emp, session, rows, run, data, raw, *, weak_directions=(),
                             learning_resources=()):
        """Publish one complete eight-answer, six-dimension version under the caller's locks."""
        sid, no = session.id, run.run_no
        config = run.config_snapshot
        result, total = validate_grades(raw, data, config, rows)
        grades = [AnswerGrade(
            session_id=sid, run_no=no, question_index=q.question_index, score=q.score,
            hit_points=q.hit_points, missed_points=q.missed_points, suggestion=q.suggestion,
        ) for q in result.questions]
        dims = {d.dim_id: d for d in result.dimensions}
        scores = []
        for definition in config["dimensions"]:
            d = dims[definition["dim_id"]]
            scores.append(TrainingScore(
                id=uid("D"), session_id=sid, run_no=no, dim_id=d.dim_id,
                dim_name_snapshot=definition["dim_name"], sort_order=definition["sort_order"],
                weight_snapshot=definition["weight"], score=d.score, hit_points=d.hit_points,
                missed_points=d.missed_points, suggestion=d.suggestion,
            ))
        report = PracticeReport(
            session_id=sid, run_no=no, summary=result.summary,
            report_html=render_report(result, scores, total),
            overall_suggestion=result.overall_suggestion,
            dim_scores=[{"dim_id": d.dim_id, "score": float(d.score),
                         "evidence_question_indices": d.evidence_question_indices}
                        for d in result.dimensions],
            direction_scores=[],  # Legacy non-null column. Individual grades remain in AnswerGrade.
            weak_directions=list(weak_directions),
            learning_resources=list(learning_resources),
        )
        await self.repo.insert(*grades, *scores, report)
        if await self.repo.published_counts(sid, no) != (QUESTION_COUNT, DIMENSION_COUNT, 1):
            raise Fault(409, "INCOMPLETE_REPORT", "评分明细不完整")
        if session.completed_at is None:
            session.config_snapshot = {**session.config_snapshot, "score_period": await scoring_period(self.db)}
        now = utc_now()
        run.status, run.published_at = "SUCCEEDED", now
        run.result_digest = digest(result.model_dump(mode="json"))
        session.current_run_no = no
        session.status = "COMPLETED"
        session.completed_at = session.completed_at or now
        session.total_score = total
        await self.refresh_passing(session)
        session.version += 1
        emp.profile_revision += 1
        await self.repo.invalidate(emp.emp_id)
        await enqueue(self.db, "PROFILE_ONE", score_key(sid, no), {"emp_id": emp.emp_id})

    async def refresh_passing(self, session):
        """Rebuild every verdict whose original calendar includes the changed result."""
        await self.repo.flush()
        attempts = {}
        for attempt, period, dim_id, score, weight in await self.repo.pass_context(session):
            _, _, scores, weights = attempts.setdefault(attempt.id, (attempt, period, {}, {}))
            scores[dim_id], weights[dim_id] = score, weight
        timestamps, vectors, prefixes = [], [], {}
        affected = False
        for attempt, period, scores, weights in attempts.values():
            if len(scores) != DIMENSION_COUNT:
                continue
            timestamps.append(attempt.completed_at)
            vectors.append(scores)
            affected = affected or attempt.id == session.id
            if not affected:
                continue
            first, _ = period_bounds(attempt.completed_at, period or "MONTH")
            if first > session.completed_at:
                continue
            # The employee may have changed departments or the administrator
            # may have changed the calendar. Extend each distinct prefix once.
            key = (first, tuple(sorted(weights.items())))
            if key in prefixes:
                cursor, previous = prefixes[key]
                best = max(previous, period_best(vectors[cursor:], weights))
            else:
                best = period_best(vectors[bisect_left(timestamps, first):], weights)
            prefixes[key] = len(vectors), best
            attempt.rolling_count = 1
            attempt.rolling_score = best
            attempt.pass_status = pass_status(best, attempt.pass_line_snapshot)
        if not affected:
            raise Fault(409, "INCOMPLETE_REPORT", "当前陪练缺少完整的六维分数")
        await self.repo.flush()


async def handle_job(job):
    result = {"session_id": job.payload["session_id"], "run_no": job.payload["run_no"]}
    async with Session() as db:
        current = await ScoringService(db).load(job)
        if current is None:
            return result
        _, _, _, run, data = current
        alias = run.config_snapshot.get("model_alias")
        run.status = "RUNNING"
        await db.commit()
    if not provider_ready(alias):
        raise Fault(503, "DEPENDENCY_UNAVAILABLE", "评分任务与当前模型配置不匹配")
    raw = await CompatibleScorer().grade(data)
    async with Session() as db:
        await ScoringService(db).publish(job, raw)
        await db.commit()
    return result


async def fail_job(job):
    """仅在重试耗尽后收尾。重评失败时不修改已发布版本及完成时间。"""
    async with Session() as db:
        repo = PracticeRepository(db)
        sid, no = job.payload["session_id"], job.payload["run_no"]
        failed = await repo.score_job(score_key(sid, no))
        if not failed or failed.id != job.id or failed.status != "DEAD":
            return
        emp_id = await repo.owner(sid)
        session = await repo.session(sid, emp_id, lock=True)
        run = await repo.latest(sid, lock=True)
        if not run or run.run_no != no or run.status not in ("PENDING", "RUNNING"):
            return
        run.status, run.error_code = "FAILED", failed.error_code or "SCORING_FAILED"
        if session.current_run_no is None and session.status == "SCORING":
            session.status = "FAILED"
            session.version += 1
        await db.commit()
