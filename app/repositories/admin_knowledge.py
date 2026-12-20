"""Current-version queries and isolated staging for questions and document tags."""
from sqlalchemy import select, func

from app.entities import (
    AccountGrant, AppConfig, DocumentBatch, DocumentTag, LearningUnit, Module,
    Process, QuestionBank, ScoreDimension, WikiPage,
)
from app.repositories.admin import Queries


class KnowledgeRepo(Queries):
    async def can_edit_all(self, account_id):
        return await self.db.get(AccountGrant, (account_id, "question.write", "GLOBAL")) is not None

    async def generation_app(self):
        return await self.db.scalar(select(AppConfig).where(
            AppConfig.scene == "GENERATION", AppConfig.archived == 0, AppConfig.status == 1,
        ).with_for_update())

    async def questions(self, page, size, process, dim_id, dept_code, status, direction, keyword, generation_job_id):
        q = QuestionBank
        stmt = select(q).where(q.archived == 0)
        for key, value in ((q.process, process), (q.dim_id, dim_id), (q.dept_code, dept_code), (q.status, status),
                           (q.direction, direction), (q.generation_job_id, generation_job_id)):
            if value is not None:
                stmt = stmt.where(key == value)
        if keyword:
            stmt = stmt.where(q.question_text.contains(keyword.strip(), autoescape=True))
        return await self.page(stmt.order_by(q.updated_at.desc(), q.id.desc()), page, size)

    async def question_counts(self):
        q = QuestionBank
        return (await self.db.execute(select(q.status, q.process, func.count())
                .where(q.archived == 0).group_by(q.status, q.process).order_by(q.process))).all()

    async def question(self, question_id):
        return await self.db.get(QuestionBank, question_id, with_for_update=True)

    async def fingerprints(self, values, exclude=None):
        stmt = select(QuestionBank.fingerprint).where(QuestionBank.fingerprint.in_(values))
        if exclude:
            stmt = stmt.where(QuestionBank.id != exclude)
        return set(await self.rows(stmt))

    async def generation_count(self, job_id):
        return await self.db.scalar(select(func.count()).select_from(QuestionBank)
                                    .where(QuestionBank.generation_job_id == job_id))

    async def process_codes(self):
        return set(await self.rows(select(Process.code).where(Process.status == 1, Process.is_leaf == 1)))

    async def dimensions(self):
        return {dim.dim_id: dim.dim_name for dim in await self.rows(select(ScoreDimension).where(
            ScoreDimension.status == 1).order_by(ScoreDimension.sort_order, ScoreDimension.dim_id))}

    async def active_ids(self, kb_ids):
        return await self.rows(select(DocumentBatch.id).where(DocumentBatch.kb_id.in_(kb_ids),
                                                             DocumentBatch.status == "ACTIVE"))

    async def tags(self, batch_ids, departments, page, size, process, module, keyword, cutoff=None):
        t = DocumentTag
        stmt = (select(t, DocumentBatch.source_revision).join(DocumentBatch, DocumentBatch.id == t.batch_id)
                .where(t.batch_id.in_(batch_ids), t.department.in_(departments)))
        if cutoff is not None:
            stmt = stmt.where(t.synced_at < cutoff)
        if process:
            stmt = stmt.where(t.process == process)
        if module:
            stmt = stmt.where(t.knowledge_module == module)
        if keyword:
            stmt = stmt.where(t.title.contains(keyword.strip(), autoescape=True))
        return await self.page(stmt.order_by(t.synced_at.desc(), t.id.desc()), page, size, multi=True)

    async def tag_counts(self, batch_ids, departments):
        t = DocumentTag
        base = (select(t.kb_id, t.weknora_knowledge_id, t.process, t.synced_at)
                .where(t.batch_id.in_(batch_ids), t.department.in_(departments)).subquery())
        rows, latest = (await self.db.execute(select(func.count(), func.max(base.c.synced_at))
                                              .select_from(base))).one()
        keys = [base.c.kb_id, base.c.weknora_knowledge_id]
        docs = await self.db.scalar(select(func.count()).select_from(select(*keys).distinct().subquery()))
        grouped = select(*keys, base.c.process).distinct().subquery()
        by_process = (await self.db.execute(select(grouped.c.process, func.count())
                                            .group_by(grouped.c.process).order_by(grouped.c.process))).all()
        return rows, latest, docs, by_process

    async def general_units(self, dim_id):
        units = await self.rows(select(LearningUnit.id)
            .join(Module, Module.id == LearningUnit.module_id)
            .join(WikiPage, (WikiPage.kb_id == LearningUnit.wiki_kb_id) & (WikiPage.slug == LearningUnit.wiki_slug))
            .where(Module.category == "GENERAL", Module.is_enabled == 1, LearningUnit.dim_id == dim_id,
                   LearningUnit.is_enabled == 1, LearningUnit.unit_type == "WIKI",
                   WikiPage.is_enabled == 1, WikiPage.content.is_not(None)))
        return {str(unit_id) for unit_id in units}
