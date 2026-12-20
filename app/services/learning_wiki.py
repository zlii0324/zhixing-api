"""Wiki import boundary. Inject the local fixture or an approved enterprise adapter.

Only explicitly configured course resources may be refreshed. A missing item in
an incremental list is never treated as an instruction to delete cached text.
"""
import asyncio
from datetime import UTC, datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, model_validator

from app.core import Fault
from app.db import Session
from app.repositories.learning_wiki import WikiRepository
from app.services.learning import now_utc


class WikiClient(Protocol):
    async def list_pages(self, kb_id: str, cursor: str | None, changed_since: datetime | None) -> dict: ...
    async def get_page(self, kb_id: str, source_slug: str) -> dict: ...


class WikiIndex(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slugs: list[str] = Field(max_length=500)
    next_cursor: str | None = Field(default=None, min_length=1, max_length=500)


class WikiContent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kb_id: str = Field(min_length=1, max_length=50)
    slug: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=512)
    page_type: str | None = Field(default=None, max_length=50)
    content: str | None = None
    revision: str = Field(min_length=1, max_length=150)
    updated_at: datetime
    deleted: StrictBool = False

    @model_validator(mode="after")
    def normalize(self):
        if self.updated_at.tzinfo is None:
            raise ValueError("Wiki update timestamp requires a timezone")
        dt = self.updated_at.astimezone(UTC).replace(tzinfo=None)
        self.updated_at = dt.replace(microsecond=dt.microsecond // 1000 * 1000)
        if self.deleted:
            self.content = None
        elif not (self.content or "").strip() or len(self.content.encode()) > 2 * 1024 * 1024:
            raise ValueError("Empty or oversized Wiki page")
        return self


class WikiSyncService:
    def __init__(self, client: WikiClient):
        self.client = client

    async def _collect(self, kb_id, allowed, since):
        cursor = None
        seen, pages = set(), {}
        size = 0
        while True:
            if cursor in seen or len(seen) > 1000:
                raise Fault(502, "UPSTREAM_INVALID", "Wiki 列表分页异常")
            seen.add(cursor)
            batch = WikiIndex.model_validate(await self.client.list_pages(kb_id, cursor, since))
            for slug in batch.slugs:
                if slug not in allowed or slug in pages:
                    continue
                page = WikiContent.model_validate(await self.client.get_page(kb_id, slug))
                if (page.kb_id, page.slug) != (kb_id, slug):
                    raise Fault(502, "UPSTREAM_INVALID", "Wiki 来源不一致")
                size += len((page.content or "").encode())
                if size > 32 * 1024 * 1024:
                    raise Fault(413, "FILE_TOO_LARGE", "Wiki 批次过大")
                pages[slug] = page
            cursor = batch.next_cursor
            if cursor is None:
                return pages

    @staticmethod
    def newer(old, page):
        if not old or old.source_updated_at is None:
            return True
        if page.updated_at != old.source_updated_at:
            return page.updated_at > old.source_updated_at
        if old.source_revision == page.revision:
            return False
        if (old.source_revision or "").isdecimal() and page.revision.isdecimal():
            return int(page.revision) > int(old.source_revision)
        raise Fault(409, "STALE_VERSION", "相同时间的 Wiki 修订号无法确认顺序")

    async def refresh(self, kb_id, *, full=False):
        async with Session() as db:
            repo = WikiRepository(db)
            allowed = await repo.references(kb_id)
            if not allowed:
                raise Fault(404, "NOT_FOUND", "未配置此 Wiki 库")
            existing = await repo.pages(kb_id, list(allowed))
            times = [p.source_updated_at for p in existing.values() if p.source_updated_at]
            since = max(times).replace(tzinfo=UTC) if len(times) == len(allowed) and not full else None

        # Complete all list/content reads and validation before opening the write transaction.
        try:
            async with asyncio.timeout(30):
                pages = await self._collect(kb_id, allowed, since)
        except TimeoutError as exc:
            raise Fault(504, "UPSTREAM_TIMEOUT", "Wiki 同步超时，保留原有版本") from exc
        except (ValidationError, OSError) as exc:
            raise Fault(502, "UPSTREAM_INVALID", "Wiki 同步失败，保留原有版本") from exc

        async with Session() as db:
            repo = WikiRepository(db)
            current = await repo.references(kb_id, lock=True)
            if current != allowed:
                raise Fault(409, "STALE_VERSION", "课程配置已变化，请重试")
            existing = await repo.pages(kb_id, list(pages), lock=True)
            now, updates = now_utc(), 0
            for slug, page in pages.items():
                old = existing.get(slug)
                if self.newer(old, page):
                    repo.write(old, page, now)
                    updates += 1
            await db.commit()
            return dict(received=len(pages), updated=updates, unchanged=len(pages) - updates)
