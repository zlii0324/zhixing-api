"""Batch access to the cache; module references keep their original learning IDs."""
from sqlalchemy import select

from app.entities import LearningUnit, Module, WikiPage


class WikiRepository:
    def __init__(self, db):
        self.db = db

    async def references(self, kb_id, *, lock=False):
        stmt = (
            select(LearningUnit.wiki_slug, LearningUnit.id)
            .join(Module, Module.id == LearningUnit.module_id)
            .where(Module.is_enabled == 1, LearningUnit.is_enabled == 1,
                   LearningUnit.unit_type == "WIKI", LearningUnit.wiki_kb_id == kb_id)
            .order_by(LearningUnit.wiki_slug, LearningUnit.id)
        )
        if lock:
            stmt = stmt.with_for_update()
        result = {}
        for slug, unit_id in await self.db.execute(stmt):
            result.setdefault(slug, []).append(unit_id)
        return result

    async def pages(self, kb_id, slugs, *, lock=False):
        stmt = select(WikiPage).where(WikiPage.kb_id == kb_id, WikiPage.slug.in_(slugs)).order_by(WikiPage.slug)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return {p.slug: p for p in await self.db.scalars(stmt)}

    async def scan(self, kb_id, *, after=None, page_type=None, older_than=None, limit=100):
        stmt = select(WikiPage.slug, WikiPage.synced_at).where(WikiPage.kb_id == kb_id)
        if after is not None:
            stmt = stmt.where(WikiPage.slug > after)
        if page_type is not None:
            stmt = stmt.where(WikiPage.page_type == page_type)
        if older_than is not None:
            stmt = stmt.where(WikiPage.synced_at < older_than)
        return (await self.db.execute(stmt.order_by(WikiPage.slug).limit(limit))).all()

    def write(self, old, page, now):
        if old is None:
            old = WikiPage(kb_id=page.kb_id, slug=page.slug)
            self.db.add(old)
        old.title, old.page_type = page.title, page.page_type
        old.content, old.is_enabled = page.content, int(not page.deleted)
        old.source_updated_at, old.source_revision = page.updated_at, page.revision
        old.synced_at = now
