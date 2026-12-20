"""工序与通识共用同一套八问、恢复、交卷和版本化报告流程。"""
from app.core import Fault, uid
from app.entities import PracticeSession, utc_now
from app.repositories.common import audit, recall, remember
from app.repositories.learning import LearningRepository
from app.repositories.practice import PracticeRepository
from app.schemas.practice import Abandon, Answer, Target
from app.services.agent_access import AgentAccess
from app.services.practice_grading import frozen_dimensions, is_agent_session, slot_ids
from app.services.practice_questions import generate_round, plan_round
from app.services.practice_policy import QUESTION_COUNT, freeze_slots
from app.services.practice_scoring import ScoringService, fail_job, handle_job
from app.services.structured_ai import provider_ready

__all__ = ["PracticeService", "ScoringService", "handle_job", "fail_job"]


def _question(q):
    if q is None:
        return None
    return {"question_index": q.question_index, "question_text": q.question_text,
            "text": q.question_text}


def _resume(session, rows, reused):
    current = next((q for q in rows if not q.answered_at), None)
    return {
        "active": True, "reused": reused, "session_id": session.id, "status": session.status,
        "answered_count": sum(q.answered_at is not None for q in rows),
        "current_question": _question(current), "question_count": QUESTION_COUNT,
    }


class PracticeService:
    def __init__(self, db):
        self.db = db
        self.repo = PracticeRepository(db)

    async def _employee(self, user, emp_id, *, lock):
        if not user.emp_id or emp_id != user.emp_id:
            raise Fault(403, "EMP_MISMATCH", "只可操作本人陪练")
        emp = await LearningRepository(self.db).learner(emp_id, lock=lock)
        if not emp:
            raise Fault(403, "FORBIDDEN", "员工或部门未启用")
        return emp

    async def _resolve(self, emp, target):
        options = await self.repo.targets(emp, target.sub_process, target.unit_id)
        if not options or (target.sub_process and options[0][1] != target.sub_process):
            raise Fault(403, "FORBIDDEN", "工序或单元未授权，或尚未开放陪练")
        if len(options) > 1:
            raise Fault(409, "MODULE_AMBIGUOUS", "该范围存在多个陪练入口")
        module_id, value = options[0]
        return module_id, value if target.unit_id else None

    async def _active(self, emp_id, target, module_id, *, lock, khm=False, dim_id=None):
        sessions = await self.repo.active(emp_id, target.scope, lock=lock)
        if len(sessions) > 1:
            raise Fault(409, "MULTIPLE_ACTIVE", "存在多场进行中的陪练")
        session = sessions[0] if sessions else None
        if khm:
            app_id = AgentAccess.load().application(target.kind)
            if session:
                if not is_agent_session(session):
                    raise Fault(409, "LOCAL_ACTIVE", "该范围有进行中的专项陪练，请先完成专项陪练")
                cfg = session.config_snapshot
                if cfg.get("agent_app_id") != app_id or cfg.get("dim_id") != dim_id:
                    raise Fault(409, "MODULE_CHANGED", "原陪练应用或维度已变更，请联系管理员")
        elif session and is_agent_session(session):
            raise Fault(409, "EXTERNAL_ACTIVE", "请先在外部陪练中结束当前场次")
        if session and session.module_id != module_id:
            raise Fault(409, "MODULE_CHANGED", "原陪练模块已变更，请联系管理员")
        return session

    async def find_active(self, user, emp_id, target: Target, *, khm=False):
        emp = await self._employee(user, emp_id, lock=False)
        module_id, dim_id = await self._resolve(emp, target)
        session = await self._active(emp_id, target, module_id, lock=False, khm=khm, dim_id=dim_id)
        if not session:
            return {"active": False, "session_id": None}
        rows = await self.repo.questions(session.id)
        if khm:
            # The local practice ID guards a restart. Only the KHM chat ID may go in a URL.
            return {"active": True, "session_id": session.id, "chat_session_id": session.external_ref,
                    "sub_process": session.config_snapshot["process_name"], "answered_count": len(rows)}
        return _resume(session, rows, True)

    async def abandon(self, user, target: Abandon, key):
        emp = await self._employee(user, user.emp_id, lock=True)
        module_id, dim_id = await self._resolve(emp, target)
        body = target.model_dump()
        cached = await recall(self.db, user, "practice.abandon", key, body)
        if cached is not None:
            return cached
        session = await self._active(emp.emp_id, target, module_id, lock=True, khm=True, dim_id=dim_id)
        if not session or session.id != target.previous_session_id:
            raise Fault(409, "STALE_VERSION", "当前陪练已切换，请重新查询")
        if session.status != "IN_PROGRESS":
            raise Fault(409, "SCORING_IN_PROGRESS", "本场正在评分，暂时无法重开")
        session.status, session.cancelled_at = "CANCELLED", utc_now()
        session.version += 1
        audit(self.db, user, "practice.abandon", session.id, {"scope": target.scope})
        reply = {"active": False, "session_id": None}
        await remember(self.db, user, "practice.abandon", key, body, reply)
        return reply

    async def start(self, user, emp_id, target: Target, force_new=False, key=None, previous=None):
        body = {"scope": target.scope, "force_new": force_new, "previous_session_id": previous}
        rows = original = None
        # Inference runs outside the transaction. Recheck the same learner,
        # active attempt, app versions and source revisions before writing any rows.
        for _ in range(2):
            emp = await self._employee(user, emp_id, lock=True)
            module_id, dim_id = await self._resolve(emp, target)
            cached = await recall(self.db, user, "practice.start", key, body)
            if cached is not None:
                return cached
            active = await self._active(emp_id, target, module_id, lock=True)
            if previous and (not active or active.id != previous):
                raise Fault(409, "STALE_VERSION", "当前陪练已切换，请重新查询")
            if active and not force_new:
                reply = _resume(active, await self.repo.questions(active.id), True)
                await remember(self.db, user, "practice.start", key, body, reply)
                return reply
            if active and active.status == "SCORING":
                raise Fault(409, "SCORING_IN_PROGRESS", "本场正在评分，暂时无法重开")
            scoring = await self.repo.scoring_app()
            if not scoring or not provider_ready(scoring.provider_alias):
                raise Fault(503, "DEPENDENCY_UNAVAILABLE", "请检查评分应用和模型配置")
            try:
                dims = frozen_dimensions(await self.repo.dimensions(), emp.dept_code)
            except ValueError as exc:
                raise Fault(409, "INVALID_WEIGHTS", "请检查该部门的六维权重配置") from exc
            plan = await plan_round(self.db, emp, module_id, target, dims, dim_id,
                                    lock=rows is not None)
            context = (emp, module_id, scoring, plan, (active.id, active.version) if active else None)
            if rows is not None:
                if context != original:
                    raise Fault(409, "STALE_VERSION", "出题期间资料、配置或作答进度已变化，请重新开始")
                break
            original = context
            await self.db.rollback()
            rows = await generate_round(plan)

        threshold = await self.repo.threshold(emp.dept_code, emp.job_rank)
        snapshot = {
            "schema_version": 1, "source": "WIKI", "practice_type": target.kind,
            "dept_code": emp.dept_code, "job_rank": emp.job_rank,
            "pass_line": str(threshold) if threshold is not None else None,
            "dimensions": dims, "rubric_version": "semantic-points-v1",
            "prompt_version": "structured-v1",
            "model_alias": scoring.provider_alias, "app_id": scoring.id, "app_version": scoring.version,
            "generation_app_id": plan.application[0], "generation_app_version": plan.application[1],
            "question_ids": [q.id for q in rows], "slot_ids": slot_ids(target.kind),
            "slots": list(freeze_slots(target.kind, [q.direction for q in rows])),
        }
        if target.unit_id:
            snapshot["dim_id"] = dim_id
        if active:
            active.status, active.cancelled_at = "CANCELLED", utc_now()
            active.version += 1
            await self.repo.flush()
            audit(self.db, user, "practice.cancel", active.id)
        session = PracticeSession(
            id=uid("P"), emp_id=emp_id, module_id=module_id, unit_id=target.unit_id,
            process=target.sub_process, practice_type=target.kind, status="IN_PROGRESS",
            dept_code=emp.dept_code, job_rank=emp.job_rank, pass_line_snapshot=threshold,
            config_snapshot=snapshot,
        )
        await self.repo.insert(session)
        for row in rows:
            row.session_id = session.id
        await self.repo.insert(*rows)
        audit(self.db, user, "practice.start", session.id, {"scope": target.scope})
        reply = _resume(session, rows, False)
        await remember(self.db, user, "practice.start", key, body, reply)
        return reply

    async def _own(self, user, sid, *, lock):
        emp = await self._employee(user, user.emp_id, lock=lock)
        session = await self.repo.session(sid, emp.emp_id, lock=lock)
        if not session:
            raise Fault(404, "NOT_FOUND", "未找到该陪练")
        target = Target(sub_process=session.process, unit_id=session.unit_id)
        module_id, _ = await self._resolve(emp, target)
        if session.module_id != module_id:
            raise Fault(403, "FORBIDDEN", "原陪练模块不可用")
        return session

    async def answer(self, user, sid, body: Answer):
        session = await self._own(user, sid, lock=True)
        if is_agent_session(session):
            raise Fault(409, "EXTERNAL_SESSION", "外部陪练不接受本地提交")
        rows = await self.repo.questions(sid, lock=True)
        if [q.question_index for q in rows] != list(range(1, QUESTION_COUNT + 1)):
            raise Fault(409, "INVALID_TEMPLATE", "本场题目快照不完整")
        index = body.question_index
        row = rows[index - 1]
        existing = next((q for q in rows if q.answer_key == body.client_answer_id), None)
        if existing:
            if row is not existing or body.text != row.user_text:
                raise Fault(409, "DUPLICATE", "该提交标识已用于其他回答")
        else:
            if session.status != "IN_PROGRESS":
                raise Fault(409, "INVALID_STATE", "该场陪练不再接收回答")
            pending = next((q for q in rows if q.answered_at is None), None)
            if pending is not row:
                raise Fault(409, "QUESTION_OUT_OF_ORDER", "请按顺序提交当前问题")
            row.user_text, row.answer_key, row.answered_at = body.text, body.client_answer_id, utc_now()
            session.version += 1
            if index == QUESTION_COUNT:
                session.status = "SCORING"
                await ScoringService(self.db).schedule(user, session, rows, 1)
            audit(self.db, user, "practice.answer", sid, {"question_index": index})
        # 重放须保留第一次提交时看到的进度，即使后台已经发布成绩。
        return {
            "accepted": True, "answered_count": index,
            "status": "SCORING" if index == QUESTION_COUNT else "IN_PROGRESS",
            "next_question": _question(rows[index] if index < QUESTION_COUNT else None),
        }

    async def result(self, user, sid):
        session = await self._own(user, sid, lock=False)
        if not session.current_run_no:
            return {
                "session_id": sid, "status": session.status, "score": None, "report": None,
                "process": session.process, "practice_type": session.practice_type,
                "retry_after": 3 if session.status == "SCORING" else None,
            }
        return await self._report(session, student=True)

    async def detail(self, user, sid):
        record = await self.repo.allowed_session(sid, user.allowed_depts)
        if not record:
            raise Fault(404, "NOT_FOUND", "未找到该陪练")
        session, name, module_name, process_name = record
        result = await self._report(session, student=False)
        latest = await self.repo.latest(sid)
        result.update(
            emp_id=session.emp_id, name=name, module_name=module_name, process_name=process_name,
            module_id=str(session.module_id), unit_id=str(session.unit_id) if session.unit_id else None,
            started_at=session.started_at, completed_at=session.completed_at,
            rescore_status=latest.status if latest and latest.kind == "RESCORE" else None,
        )
        return result

    async def _report(self, session, *, student):
        sid, no = session.id, session.current_run_no
        rows = await self.repo.questions(sid)
        grades, dims, report = await self.repo.published(sid, no) if no else ({}, [], None)
        questions = []
        for q in rows:
            grade = grades.get(q.question_index)
            info = dict(question_index=q.question_index, question_text=q.question_text,
                        user_text=q.user_text, score=float(grade.score) if grade else None,
                        suggestion=grade.suggestion if grade else None)
            if not student and grade:
                info.update(hit_points=grade.hit_points, missed_points=grade.missed_points)
            questions.append(info)
        score = float(session.total_score) if session.total_score is not None else None
        best = float(session.rolling_score) if session.rolling_score is not None else None
        return {
            "id": sid, "session_id": sid, "status": session.status, "current_run_no": no,
            "source": "AGENT" if is_agent_session(session) else "LOCAL",
            "process": session.process, "practice_type": session.practice_type,
            "unit_id": str(session.unit_id) if session.unit_id is not None else None,
            "score": score, "total_score": score, "pass_status": session.pass_status,
            "period_best_score": best, "rolling_score": best,
            "rolling_count": session.rolling_count,
            "pass_line": float(session.pass_line_snapshot) if session.pass_line_snapshot is not None else None,
            "questions": questions,
            "dimensions": [
                {"dim_id": d.dim_id, "dim_name": d.dim_name_snapshot, "score": float(d.score),
                 "weight": float(d.weight_snapshot), "suggestion": d.suggestion}
                for d in dims
            ],
            "report": {
                "summary": report.summary, "overall_suggestion": report.overall_suggestion,
                "weak_directions": report.weak_directions, "learning_resources": report.learning_resources,
            } if report else None,
        }
