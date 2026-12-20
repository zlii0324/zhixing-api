"""Question review, document visibility and durable command submission."""
import hashlib
import json
import unicodedata
from datetime import UTC

from app.repositories.admin_knowledge import KnowledgeRepo
from app.repositories.common import enqueue
from app.repositories.wiki_questions import wiki_sources
from app.services.admin_common import AdminContext, check, found, mutation, paged, pick, update_row, version
from app.services.structured_ai import provider_ready


def fingerprint_candidates(text, process, dept_code, dimension):
    normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    # Older shared seed questions hashed '*' and generated drafts hashed JSON null.
    scopes = ("*", None) if dept_code is None else (dept_code,)
    return tuple(hashlib.sha256(json.dumps([normalized, process, scope, dimension]).encode()).hexdigest()
                 for scope in scopes)


async def validate_generation(repo, command, *, task=None):
    check(command.process in await repo.process_codes(), "PROCESS_INVALID", "请选择有效工序")
    dimensions = await repo.dimensions()
    check(dimensions and (not command.dim_id or command.dim_id in dimensions), "DIMENSION_INVALID", "评分维度无效")
    if command.dept_code is not None:
        check(command.dept_code in await repo.department_codes(), "DEPARTMENT_INVALID", "所选部门无效")
    if task is not None:
        app = await repo.generation_app()
        check(app and provider_ready(app.provider_alias), "DEPENDENCY_UNAVAILABLE", "请配置内网出题应用", 503)
    documents = await wiki_sources(repo.db, command.process, command.dept_code, command.source_ids,
                                   lock=task is not None)
    check(documents and (not command.source_ids or set(command.source_ids) == set(documents)),
          "SOURCE_OUT_OF_SCOPE", "请绑定本工序有权使用的 WeKnora 页面，来源编号填写本地学习单元编号")
    if task is not None:
        check(app.id == task.get("app_id") and app.version == task.get("app_version") and
              task.get("wiki_references") == [d.reference() for d in documents.values()],
              "STALE_VERSION", "出题应用或 Wiki 版本已变化，请重新提交", 409)
    return dimensions, documents


class KnowledgeService(AdminContext):
    def __init__(self, db, user, key=None):
        super().__init__(db, user, key)
        self.repo = KnowledgeRepo(db)

    async def questions(self, page, size, process, dim_id, dept_code, status, direction, keyword, generation_job_id):
        self.require_global()
        total, rows = await self.repo.questions(page, size, process, dim_id, dept_code, status, direction, keyword,
                                               generation_job_id)
        fields = "id process dim_id dept_code direction question_text status version generation_job_id"
        if "question.write" in self.user.permissions and await self.repo.can_edit_all(self.user.account_id):
            fields += " reference_points sources"
        return paged([pick(row, fields) for row in rows], total, page, size)

    async def question_counts(self):
        self.require_global()
        counts = {"draft": 0, "enabled": 0, "disabled": 0}
        by_process = {}
        for state, process, count in await self.repo.question_counts():
            counts[state.lower()] += count
            by_process[process] = by_process.get(process, 0) + count
        return dict(**counts, total=sum(counts.values()),
                    by_process=[{"process": p, "count": n} for p, n in by_process.items()])

    @mutation("question.generate")
    async def generate(self, body):
        self.require_global()
        app = await self.repo.generation_app()
        check(app and provider_ready(app.provider_alias), "DEPENDENCY_UNAVAILABLE",
              "请检查题目生成应用和模型配置", 503)
        _, docs = await validate_generation(self.repo, body)
        command = body.model_dump()
        command.update(app_id=app.id, app_version=app.version, provider_alias=app.provider_alias)
        command.update(wiki_references=[d.reference() for d in docs.values()])
        command_key = hashlib.sha256(json.dumps([self.user.subject_id, command], sort_keys=True).encode()).hexdigest()
        job = await enqueue(self.db, "QUESTION_GENERATE", command_key, command, self.user)
        return dict(job_id=job.id, status=job.status, requested=body.count)

    @mutation("question.update")
    async def edit_question(self, question_id, body):
        self.require_global()
        row = found(await self.repo.question(question_id))
        check(not row.archived, "NOT_FOUND", "该题已归档", 404)
        version(row, body.version)
        changes = body.changes()
        dim = changes.get("dim_id", row.dim_id)
        if "dim_id" in changes or changes.get("status", row.status) == "ENABLED":
            check(dim in await self.repo.dimensions(), "DIMENSION_INVALID", "评分维度无效")
        if changes.get("status", row.status) == "ENABLED":
            check(row.sources and changes.get("reference_points", row.reference_points)
                  and changes.get("direction", row.direction) and changes.get("question_text", row.question_text),
                  "QUESTION_INCOMPLETE", "发布题目须有题干、方向、来源和参考要点")
            if row.process:
                ids = [s.get("unit_id") for s in row.sources if isinstance(s, dict)]
                pages = await wiki_sources(self.db, row.process, row.dept_code, ids, lock=True)
                check(len(ids) == len(row.sources) and pages and
                      all(i in pages and pages[i].reference() == ref for i, ref in zip(ids, row.sources)),
                      "SOURCE_OUT_OF_SCOPE", "出题 Wiki 已变更或不可用，请重新生成并审核")
            else:
                unit_ids = {str(s["unit_id"]) for s in row.sources if isinstance(s, dict) and s.get("unit_id")}
                check(unit_ids and unit_ids <= await self.repo.general_units(dim), "SOURCE_OUT_OF_SCOPE",
                      "通识题需要关联该维度下的有效 Wiki 章节")
        if "question_text" in changes or "dim_id" in changes:
            signatures = fingerprint_candidates(changes.get("question_text", row.question_text),
                                                row.process, row.dept_code, dim)
            check(not await self.repo.fingerprints(signatures, exclude=row.id), "DUPLICATE_QUESTION", "题目重复", 409)
            changes["fingerprint"] = signatures[0]
        update_row(row, changes)
        return pick(row, "id status version")

    @mutation("question.archive")
    async def archive_question(self, question_id):
        self.require_global()
        row = found(await self.repo.question(question_id))
        if not row.archived:
            update_row(row, {"archived": 1, "status": "DISABLED"})
        return dict(id=row.id, status=row.status, archived=True)

    async def tags(self, page, size, kb_id, department, process, module, keyword, synced_before=None):
        kb_ids = await self.repo.knowledge_bases()
        check(kb_id is None or kb_id in kb_ids, "FORBIDDEN", "知识库未授权", 403)
        departments = await self.repo.department_codes(self.user.allowed_depts)
        if department is not None:
            check(department in departments, "FORBIDDEN", "部门未授权", 403)
            departments = [department]
        ids = await self.repo.active_ids([kb_id] if kb_id else kb_ids)
        cutoff = synced_before.astimezone(UTC).replace(tzinfo=None) if synced_before else None
        total, rows = await self.repo.tags(ids, departments, page, size, process, module, keyword, cutoff)
        fields = "id kb_id weknora_knowledge_id department process knowledge_module title synced_at"
        return paged([dict(**pick(row, fields), source_revision=revision) for row, revision in rows],
                     total, page, size)

    async def tag_counts(self):
        ids = await self.repo.active_ids(await self.repo.knowledge_bases())
        departments = await self.repo.department_codes(self.user.allowed_depts)
        rows, latest, docs, groups = await self.repo.tag_counts(ids, departments)
        return dict(documents=docs, tag_rows=rows, last_synced_at=latest,
                    by_process=[dict(process=p, documents=count) for p, count in groups])
