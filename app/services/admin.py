"""Worker for Wiki-backed draft generation."""
from pydantic import ValidationError

from app.core import uid
from app.db import Session
from app.entities import QuestionBank
from app.repositories.admin_knowledge import KnowledgeRepo
from app.repositories.common import audit, lock_job
from app.schemas.admin import Generate, QuestionPatch
from app.services.admin_common import check
from app.services.admin_knowledge import fingerprint_candidates, validate_generation
from app.services.auth import load_admin
from app.services.structured_ai import provider_ready, wiki_questions


async def authorized(db, job, permission):
    user = await load_admin(db, job.payload["_actor"], permission, job.id)
    check(user.global_access, "FORBIDDEN", "任务的全局权限已撤销", 403)
    return user


async def handle_job(job):
    check(provider_ready(job.payload.get("provider_alias")),
          "DEPENDENCY_UNAVAILABLE", "本次任务与当前模型配置不匹配", 503)
    body = Generate.model_validate({k: v for k, v in job.payload.items() if k in Generate.model_fields})
    async with Session() as db:
        await authorized(db, job, "question.generate")
        dims, docs = await validate_generation(KnowledgeRepo(db), body, task=job.payload)
    drafts = {}
    async for source, values in wiki_questions(body, dims, docs):
        try:
            row = QuestionPatch.model_validate(values)
        except ValidationError:
            continue
        if (source not in docs or not row.question_text or not row.reference_points
                or not row.direction or row.dim_id not in dims):
            continue
        signatures = fingerprint_candidates(row.question_text, body.process, body.dept_code, row.dim_id)
        drafts[signatures] = (row, source)
        if len(drafts) == body.count:
            break
    async with Session() as db:
        await lock_job(db, job)
        actor = await authorized(db, job, "question.generate")
        repo = KnowledgeRepo(db)
        dims, docs = await validate_generation(repo, body, task=job.payload)
        existing = await repo.fingerprints([sig for signatures in drafts for sig in signatures])
        for signatures, (item, source) in drafts.items():
            if not existing.isdisjoint(signatures) or source not in docs or item.dim_id not in dims:
                continue
            reference = docs[source].reference()
            repo.add(QuestionBank(id=uid("Q"), fingerprint=signatures[0], generation_job_id=job.id, status="DRAFT",
                                  process=body.process, dept_code=body.dept_code, dim_id=item.dim_id,
                                  question_text=item.question_text, direction=item.direction,
                                  reference_points=item.reference_points,
                                  sources=[reference]))
        await repo.flush()
        count = await repo.generation_count(job.id)
        audit(db, actor, "question.generated", job.id, {"created": count})
        await db.commit()
        return dict(total=body.count, succeeded=count, generated=count, failed=body.count-count,
                    reason=None if count == body.count else "DUPLICATE_OR_INVALID")
