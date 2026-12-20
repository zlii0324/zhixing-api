"""Question sources must be visible to the same audience as the practice entry."""
from dataclasses import dataclass

from sqlalchemy import and_, func, select

from app.repositories.learning import LearningRepository
from app.entities import Department, LearningUnit, Module, ModuleScope, Process, WikiPage


@dataclass(frozen=True)
class WikiSource:
    unit_id: str
    kb_id: str
    slug: str
    revision: str
    title: str
    excerpt: str

    def reference(self):
        return dict(unit_id=self.unit_id, kb_id=self.kb_id, wiki_slug=self.slug,
                    source_revision=self.revision)


async def wiki_sources(db, process, dept_code, unit_ids=None, *, lock=False):
    """One active practice module per process. Never draw material from a sibling module."""
    scope = (select(ModuleScope.module_id)
             .join(Department, Department.id == ModuleScope.dept_id)
             .where(Department.status == 1))
    if dept_code is not None:
        scope = scope.where(Department.code == dept_code)
    query = (select(LearningUnit.id, WikiPage.kb_id, WikiPage.slug, WikiPage.source_revision,
                    WikiPage.title, func.substr(WikiPage.content, 1, 5000))
             .select_from(LearningUnit)
             .join(Module, Module.id == LearningUnit.module_id)
             .join(Process, Process.code == Module.process)
             .join(WikiPage, and_(LearningUnit.wiki_kb_id == WikiPage.kb_id,
                                  LearningUnit.wiki_slug == WikiPage.slug))
             .where(Module.category == "PROCESS", Module.is_practice_entry == 1,
                    Module.is_enabled == 1, Module.id.in_(scope), Module.process == process,
                    Process.status == 1, Process.is_leaf == 1,
                    LearningUnit.unit_type == "WIKI", LearningUnit.is_enabled == 1,
                    WikiPage.is_enabled == 1, WikiPage.source_revision.startswith("weknora:"))
             .order_by(LearningUnit.sort_order, LearningUnit.id))
    if unit_ids is None:
        query = query.limit(10)
    else:
        if not all(isinstance(i, str) and i.isascii() and i.isdecimal() and len(i) <= 19
                   and 0 < int(i) < 2**63 for i in unit_ids):
            return {}
        query = query.where(LearningUnit.id.in_([int(i) for i in unit_ids]))
    rows = await db.execute(query.with_for_update() if lock else query)
    return {str(row[0]): WikiSource(str(row[0]), *row[1:]) for row in rows if (row[-1] or "").strip()}


async def practice_sources(db, learner, module_id, unit_id, *, lock):
    """Scope an on-demand round to this authorized module or one general Wiki unit."""
    query = LearningRepository.visible(
        learner, LearningUnit.id, WikiPage.kb_id, WikiPage.slug, WikiPage.source_revision,
        WikiPage.title, func.substr(WikiPage.content, 1, 5000),
    ).where(Module.id == module_id, WikiPage.is_enabled == 1, func.length(func.trim(WikiPage.content)) > 0)
    if unit_id is not None:
        query = query.where(LearningUnit.id == unit_id, Module.category == "GENERAL")
    else:
        query = query.where(Module.is_practice_entry == 1, Module.category == "PROCESS")
    query = query.where(WikiPage.source_revision.startswith("weknora:"))
    query = query.order_by(LearningUnit.sort_order, LearningUnit.id).limit(10)
    rows = await db.execute(query.with_for_update() if lock else query)
    return {str(row[0]): WikiSource(str(row[0]), *row[1:]) for row in rows if (row[-1] or "").strip()}
