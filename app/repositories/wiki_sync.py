"""Keep a per-knowledge-base snapshot without changing learning units or their grants."""
from sqlalchemy import select, update

from app.entities import WikiPage
from app.repositories.learning_wiki import WikiRepository


class SnapshotRepository(WikiRepository):
    async def versions(self, kb_id, *, lock=False):
        stmt = (select(WikiPage.slug, WikiPage.source_revision, WikiPage.source_updated_at,
                       WikiPage.is_enabled, WikiPage.synced_at)
                .where(WikiPage.kb_id == kb_id).order_by(WikiPage.slug))
        if lock:
            stmt = stmt.with_for_update()
        return {r.slug: r for r in await self.db.execute(stmt)}

    async def save_batch(self, kb_id, batch, now):
        rows = await self.pages(kb_id, [page.slug for page in batch])
        for page in batch:
            self.write(rows.get(page.slug), page, now)
        await self.db.flush()

    async def retire(self, kb_id, slugs, now):
        # Keep the upstream ID and version for stale or conflicting re-publications.
        stmt = (update(WikiPage).where(WikiPage.kb_id == kb_id, WikiPage.slug.in_(slugs))
                .values(is_enabled=0, content=None, synced_at=now))
        await self.db.execute(stmt)
