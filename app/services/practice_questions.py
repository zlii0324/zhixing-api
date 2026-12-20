"""Generate a single eight-question round from authorized Wiki pages."""
from dataclasses import dataclass

from app.core import Fault, uid
from app.entities import QuestionRecord
from app.repositories.admin_knowledge import KnowledgeRepo
from app.repositories.wiki_questions import practice_sources
from app.schemas.admin import QuestionPatch
from app.schemas.practice import PROCESS_DIRECTIONS, QUESTION_COUNT
from app.services.structured_ai import provider_ready, wiki_questions


@dataclass(frozen=True)
class RoundPlan:
    application: tuple
    documents: dict
    dimensions: dict
    dim_id: str | None
    direction: None = None
    count: int = QUESTION_COUNT


async def plan_round(db, learner, module_id, target, dimensions, dim_id, *, lock=False):
    app = await KnowledgeRepo(db).generation_app()
    if not app or not provider_ready(app.provider_alias):
        raise Fault(503, "GENERATION_UNAVAILABLE", "请检查 AI 出题应用和模型配置")
    docs = await practice_sources(db, learner, module_id, target.unit_id, lock=lock)
    if not docs:
        raise Fault(409, "NO_PRACTICE_SOURCE", "当前学习范围尚无可用于出题的知识库资料")
    names = {d["dim_id"]: d["dim_name"] for d in dimensions}
    return RoundPlan((app.id, app.version, app.provider_alias), docs, names, dim_id)


async def generate_round(plan):
    expected = () if plan.dim_id else PROCESS_DIRECTIONS
    rows, seen = [], set()
    try:
        async for source, values in wiki_questions(plan, plan.dimensions, plan.documents, directions=expected):
            item = QuestionPatch.model_validate(values)
            text = "".join((item.question_text or "").casefold().split())
            if (not text or text in seen or not item.reference_points or not item.direction
                    or (expected and item.direction != expected[len(rows)])):
                raise ValueError("INVALID_QUESTION")
            seen.add(text)
            rows.append(QuestionRecord(
                id=uid("Q"), question_index=len(rows) + 1, direction=item.direction,
                question_text=item.question_text, reference_snapshot=item.reference_points,
                mcp_sources=[plan.documents[source].reference()],
            ))
        if len(rows) != QUESTION_COUNT:
            raise ValueError("INCOMPLETE_ROUND")
    except (ValueError, TimeoutError) as exc:
        raise Fault(502, "GENERATION_FAILED", "未能从知识库生成完整的八问，请稍后重试") from exc
    return rows
