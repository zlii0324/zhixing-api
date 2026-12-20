"""External process and general coach. Existing student practice, reports and analytics share facts."""
import time

from app.core import Fault, uid
from app.entities import Audit, PracticeSession, QuestionRecord, ScoreRun, utc_now
from app.repositories.learning import LearningRepository
from app.repositories.practice import PracticeRepository
from app.schemas.practice import PROCESS_DIRECTIONS as DIRECTIONS, QUESTION_COUNT, Target
from app.services.agent_access import REPORT_TTL
from app.services.agent_grading import grade_agent, km_id, weak_directions
from app.services.agent_report import render_agent_report
from app.services.practice_grading import digest, frozen_dimensions, is_agent_session
from app.services.practice_scoring import ScoringService
from app.services.structured_ai import provider_ready


def _questions(rows):
    return [dict(question_index=q.question_index, direction=q.direction, question_text=q.question_text,
                 user_text=q.user_text, mcp_sources=q.mcp_sources, **q.reference_snapshot) for q in rows]


def _progress(session, count):
    directions = session.config_snapshot["slots"]
    return dict(ok=True, practice_id=session.id, answered_count=count, total_questions=len(directions),
                all_directions=directions, next_direction=directions[count] if count < len(directions) else None)


class AgentService:
    def __init__(self, db, access, request_id):
        self.db, self.access, self.request_id = db, access, request_id
        self.learning = LearningRepository(db)
        self.repo = PracticeRepository(db)

    def _audit(self, session, action, **changes):
        actor = "agent:" + session.config_snapshot["agent_app_id"]
        self.db.add(Audit(actor_id=actor, request_id=self.request_id,
                          target=session.id, action="agent." + action, outcome="SUCCESS", change_summary=changes))

    async def _learner(self, emp_id, *, lock=False):
        emp = await self.learning.learner(emp_id, lock=lock)
        if not emp or emp.emp_id != emp_id:
            raise Fault(403, "FORBIDDEN", "员工或部门未启用")
        return emp

    async def info(self, emp_id):
        emp = await self._learner(emp_id)
        level = await self.learning.level(emp)
        targets = await self.learning.processes(emp_id, practice_dept=emp.dept_id)
        # The prompt's 'role' denotes the department. No position model is involved.
        return dict(ok=True, emp_id=emp_id, name=emp.name, dept=emp.dept_code, dept_name=emp.dept_name,
                    department=emp.dept_name, role=emp.dept_code, role_name=emp.dept_code,
                    job_rank=emp.job_rank, level_name=(level.level_name if level else None) or f"JG{emp.job_rank}",
                    pass_line=float(level.pass_line) if level else None,
                    sub_processes=[dict(sub_process=p.name, process_module=p.parent_name or p.name,
                                        code=p.code) for p in targets])

    async def _target(self, emp, name):
        key, separator, title = name.partition("|")
        if separator and key in {f"km{i}" for i in range(1, 7)}:
            units = await self.learning.units(emp, category="GENERAL", title=title)
            try:
                matches = [u for u in units if u.ready and u.title == title and km_id(u.dim_id) == key]
            except ValueError as exc:
                raise Fault(409, "INVALID_DIMENSION", "请检查通识章节对应的能力维度") from exc
            if not matches:
                raise Fault(403, "UNIT_FORBIDDEN", "请选择本人已开放的通识章节")
            if len(matches) != 1:
                raise Fault(409, "UNIT_AMBIGUOUS", "通识章节重名，请核对章节配置")
            unit = matches[0]
            return Target(unit_id=unit.unit_id), unit.module_id, unit.dim_id
        leaves = await self.learning.processes(emp.emp_id, practice_dept=emp.dept_id)
        matches = [p for p in leaves if p.name == name]
        if not matches:
            raise Fault(403, "PROCESS_FORBIDDEN", "请选择本人已开放的小工序名称")
        if len(matches) != 1:
            raise Fault(409, "PROCESS_AMBIGUOUS", "该名称对应多个陪练入口，请核对工序配置")
        leaf = matches[0]
        return Target(sub_process=leaf.code), leaf.module_id, None

    async def start(self, body):
        emp = await self._learner(body.emp_id, lock=True)
        target, module_id, dim_id = await self._target(emp, body.sub_process)
        app_id = self.access.application(target.kind)
        active = await self.repo.active(emp.emp_id, target.scope, lock=True)
        session = active[0] if active else None
        if session:
            if (len(active) != 1 or not is_agent_session(session) or session.module_id != module_id
                    or session.config_snapshot["agent_app_id"] != app_id
                    or session.config_snapshot.get("dim_id") != dim_id
                    or session.config_snapshot["process_name"] != body.sub_process):
                raise Fault(409, "OTHER_ACTIVE", "该范围正在其他入口陪练，请先完成原场次")
            # Retrying a new chat's start call must not discard its own progress.
            same_chat = body.session_id and body.session_id == session.external_ref
            if body.force_new in ("1", "true") and not same_chat:
                if session.status != "IN_PROGRESS":
                    raise Fault(409, "SCORING_IN_PROGRESS", "本场正在评分，暂时无法重开")
                session.status, session.cancelled_at = "CANCELLED", utc_now()
                session.version += 1
                self._audit(session, "cancel")
                await self.repo.flush()
                session = None
        if session:
            if body.session_id and session.external_ref != body.session_id:
                session.external_ref = body.session_id
                session.version += 1
                self._audit(session, "bind_chat")
            count = len(await self.repo.questions(session.id))
        else:
            scoring = await self.repo.scoring_app()
            if not scoring or not provider_ready(scoring.provider_alias):
                raise Fault(503, "DEPENDENCY_UNAVAILABLE", "请检查六维评分应用配置")
            line = await self.repo.threshold(emp.dept_code, emp.job_rank)
            try:
                dims = frozen_dimensions(await self.repo.dimensions(), emp.dept_code)
                if {km_id(d["dim_id"]) for d in dims} != {f"km{i}" for i in range(1, 7)}:
                    raise ValueError("DIMENSION_SET_MISMATCH")
            except ValueError as exc:
                raise Fault(409, "INVALID_WEIGHTS", "请检查部门六维权重") from exc
            names = {d["dim_id"]: d["dim_name"] for d in dims}
            if dim_id and dim_id not in names:
                raise Fault(409, "INVALID_DIMENSION", "请检查通识章节对应的能力维度")
            slots = [names[dim_id]] * QUESTION_COUNT if dim_id else list(DIRECTIONS)
            snapshot = dict(source="AGENT", agent_app_id=app_id, process_name=body.sub_process,
                            slots=slots, dim_id=dim_id, dimensions=dims,
                            pass_line=str(line) if line is not None else None,
                            app_id=scoring.id, app_version=scoring.version, model_alias=scoring.provider_alias)
            session = PracticeSession(id=uid("P"), emp_id=emp.emp_id, module_id=module_id,
                                      process=target.sub_process, unit_id=target.unit_id, practice_type=target.kind,
                                      status="IN_PROGRESS", external_ref=body.session_id,
                                      dept_code=emp.dept_code, job_rank=emp.job_rank, pass_line_snapshot=line,
                                      config_snapshot=snapshot)
            await self.repo.insert(session)
            self._audit(session, "start")
            count = 0
        progress = _progress(session, count)
        return dict(**progress, sub_process=body.sub_process, first_direction=progress["next_direction"],
                    pass_line=float(session.pass_line_snapshot) if session.pass_line_snapshot is not None else None,
                    next_question_index=count + 1 if count < QUESTION_COUNT else None)

    async def _session(self, emp_id, sid, *, lock=True):
        emp = await self._learner(emp_id, lock=lock)
        session = await self.repo.session(sid, emp_id, lock=lock)
        if (not session or session.id != sid or not is_agent_session(session)
                or session.config_snapshot["agent_app_id"] != self.access.application(session.practice_type)):
            raise Fault(404, "NOT_FOUND", "未找到该场外部陪练")
        targets = await self.repo.targets(emp, session.process, session.unit_id)
        if len(targets) != 1 or targets[0][0] != session.module_id:
            raise Fault(403, "PROCESS_FORBIDDEN", "当前工序或通识章节未授权")
        expected = session.config_snapshot.get("dim_id") if session.unit_id else session.process
        if targets[0][1] != expected:
            raise Fault(403, "PROCESS_FORBIDDEN", "当前陪练范围已变更")
        return session, await self.repo.questions(sid, lock=lock)

    async def record(self, body):
        session, rows = await self._session(body.emp_id, body.practice_id)
        index = body.question_index
        if session.config_snapshot["slots"][index - 1] != body.direction:
            raise Fault(422, "INVALID_DIRECTION", "请使用当前题号对应的提问方向")
        fields = body.model_dump(mode="json")
        fields["score"] = float(body.score)
        key = digest(fields)
        if index <= len(rows):
            if rows[index - 1].answer_key != key:
                raise Fault(409, "QUESTION_CONFLICT", "该题已有不同的作答或评分")
        else:
            if session.status != "IN_PROGRESS" or index != len(rows) + 1:
                raise Fault(409, "QUESTION_OUT_OF_ORDER", "场次已结束或题号不连续")
            await self.repo.insert(QuestionRecord(
                id=uid("Q"), session_id=session.id, question_index=index, direction=body.direction,
                question_text=body.question_text, user_text=body.user_text, mcp_sources=fields["mcp_sources"],
                reference_snapshot={k: fields[k] for k in ("score", "hit_points", "missed_points", "suggestion")},
                answer_key=key, answered_at=utc_now(),
            ))
            session.version += 1
            self._audit(session, "record", question_index=index)
        return dict(**_progress(session, index), question_index=index, direction=body.direction)

    async def _for_summary(self, body):
        session, rows = await self._session(body.emp_id, body.practice_id)
        cfg = session.config_snapshot
        if body.sub_process != cfg["process_name"] or body.app_id != cfg["agent_app_id"]:
            raise Fault(403, "AGENT_SCOPE_MISMATCH", "工序或陪练应用不匹配")
        if "closure" in cfg:
            if cfg["closure"]["digest"] != digest(body.model_dump(mode="json")):
                raise Fault(409, "SUMMARY_CONFLICT", "本场已使用其他汇总信息结束")
        elif session.status != "IN_PROGRESS":
            raise Fault(409, "INVALID_STATE", "本场陪练不可汇总")
        return session, rows

    async def _check_model(self, cfg):
        app = await self.repo.scoring_app()
        if (not app or app.id != cfg["app_id"] or app.version != cfg["app_version"]
                or app.provider_alias != cfg["model_alias"] or not provider_ready(app.provider_alias)):
            raise Fault(503, "SCORING_UNAVAILABLE", "本场评分应用配置已变化或不可用")

    async def finish(self, body):
        session, rows = await self._for_summary(body)
        cfg = session.config_snapshot
        if "closure" in cfg:
            return await self._reply(session, rows)
        questions = _questions(rows)
        if len(rows) == QUESTION_COUNT:
            await self._check_model(cfg)
            fingerprint = digest([cfg, questions])
            role = session.dept_code
            # No DB connection or employee lock is held during inference.
            await self.db.rollback()
            try:
                raw, resources, weak = await grade_agent(
                    questions, cfg["dimensions"], role=role, process=cfg["process_name"],
                )
            except (ValueError, TimeoutError) as exc:
                raise Fault(503, "AGENT_SCORING_FAILED", "六维评分暂未完成，请重试本场汇总") from exc
            session, rows = await self._for_summary(body)
            if "closure" in session.config_snapshot:
                return await self._reply(session, rows)
            await self._check_model(session.config_snapshot)
            if digest([session.config_snapshot, _questions(rows)]) != fingerprint:
                raise Fault(409, "STALE_VERSION", "本场评分依据发生变化")
            run = ScoreRun(session_id=session.id, run_no=1, kind="INITIAL", requested_by="agent:" + body.app_id,
                           config_snapshot=cfg, input_digest=fingerprint)
            await self.repo.insert(run)
            emp = await self.repo.employee(body.emp_id, lock=True)
            data = {"questions": [{"question_index": q.question_index, "evidence_ids": []} for q in rows]}
            await ScoringService(self.db).publish_result(
                emp, session, rows, run, data, raw, weak_directions=weak, learning_resources=resources,
            )
        else:
            # A deliberate early exit releases the slot without publishing partial scores.
            session.status, session.cancelled_at = "CANCELLED", utc_now()
            session.version += 1
        meta = body.model_dump(mode="json")
        closure = {k: meta[k] for k in ("scenario", "message_count", "start_time", "end_time")}
        closure.update(digest=digest(meta), expires=int(time.time()) + REPORT_TTL)
        session.config_snapshot = {**session.config_snapshot, "closure": closure}
        session.external_ref = body.chat_session_id or session.external_ref
        self._audit(session, "finish", answered_count=len(rows))
        await self.repo.flush()
        return await self._reply(session, rows)

    async def _result(self, session, rows):
        dims, report = [], None
        if session.current_run_no:
            _, dims, report = await self.repo.published(session.id, session.current_run_no)
        questions = _questions(rows)
        return dict(
            process_name=session.config_snapshot["process_name"], practice_type=session.practice_type,
            questions=questions,
            total_score=float(session.total_score) if session.total_score is not None else None,
            score_period=session.config_snapshot.get("score_period", "MONTH"),
            period_best_score=float(session.rolling_score) if session.rolling_score is not None else None,
            rolling_count=session.rolling_count,
            pass_status=(session.pass_status or "incomplete").lower(),
            pass_line=float(session.pass_line_snapshot) if session.pass_line_snapshot is not None else None,
            weak_directions=report.weak_directions if report else weak_directions(questions),
            learning_resources=report.learning_resources if report else [],
            dimensions=[dict(dim_id=d.dim_id, dim_name=d.dim_name_snapshot, score=float(d.score),
                             weight=float(d.weight_snapshot)) for d in dims],
            summary=report.summary if report else "本场提前结束，已保存逐题反馈，未计入成绩。",
            overall_suggestion=report.overall_suggestion if report else "",
        )

    async def _reply(self, session, rows):
        result = await self._result(session, rows)
        expires = session.config_snapshot["closure"]["expires"]
        if expires <= time.time():
            expires = int(time.time()) + REPORT_TTL
            cfg = session.config_snapshot
            session.config_snapshot = {**cfg, "closure": {**cfg["closure"], "expires": expires}}
        return dict(ok=True, session_id=session.id, total_score=result["total_score"],
                    pass_status=result["pass_status"], pass_line=result["pass_line"],
                    period_best_score=result["period_best_score"],
                    rolling_score=result["period_best_score"], rolling_count=result["rolling_count"],
                    answered_count=len(rows), total_questions=QUESTION_COUNT,
                    weak_directions=result["weak_directions"],
                    learning_resources=result["learning_resources"], overall_suggestion=result["overall_suggestion"],
                    dim_scores={km_id(d["dim_id"]): d["score"] for d in result["dimensions"]},
                    **self.access.link(session, expires))

    async def report(self, token):
        sid, version = self.access.verify(token)
        owner = await self.repo.owner(sid)
        if not owner:
            raise Fault(404, "NOT_FOUND", "未找到该报告")
        session, rows = await self._session(owner, sid, lock=False)
        if session.version != version or "closure" not in session.config_snapshot:
            raise Fault(403, "INVALID_REPORT", "该报告已失效")
        return render_agent_report(await self._result(session, rows))
