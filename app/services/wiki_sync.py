"""WeKnora's paginated Wiki listing contains the full Markdown for each page."""
import asyncio
from itertools import batched
import re

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core import Fault
from app.db import Session
from app.repositories.wiki_sync import SnapshotRepository
from app.services.learning import now_utc
from app.services.learning_wiki import WikiContent


PAGE_SIZE = 20
MAX_RESPONSE = 48 * 1024**2
MAX_SNAPSHOT = 128 * 1024**2
SOURCE = "weknora:"
KB_ID = re.compile(r"[a-zA-Z0-9_-]{1,50}")


class RemotePage(BaseModel):
    model_config = ConfigDict(strict=True)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,36}$")
    knowledge_base_id: str
    slug: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=512)
    status: str
    page_type: str = Field(min_length=1, max_length=50)
    content: str
    version: int = Field(ge=1)
    updated_at: str
    deleted_at: str | None = None


class Batch(BaseModel):
    model_config = ConfigDict(strict=True)
    pages: list[RemotePage]
    total: int = Field(ge=0)
    page: int
    page_size: int
    total_pages: int


def invalid():
    return Fault(502, "WIKI_INVALID", "WeKnora 返回的页面、分页或版本信息不一致，本次未更新")


async def snapshot(client, kb_id, *, confirm=None):
    if not KB_ID.fullmatch(kb_id):
        raise ValueError("WEKNORA_KB_IDS 中的知识库编号无效")
    path = f"/api/v1/knowledgebase/{kb_id}/wiki/pages"
    pages, ids, slugs = {}, set(), set()
    total, number, size = None, 1, 0
    while True:
        params = dict(status="published", page=number, page_size=PAGE_SIZE,
                      sort_by="created_at", sort_order="asc")
        async with client.stream("GET", path, params=params) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > MAX_RESPONSE:
                    raise Fault(413, "WIKI_RESPONSE_LIMIT", "WeKnora 单批响应过大")
                body.extend(chunk)
        batch = Batch.model_validate_json(body)
        if total is None:
            total = batch.total
        last = (total + PAGE_SIZE - 1) // PAGE_SIZE
        expected = min(PAGE_SIZE, total - len(slugs))
        if ((batch.page, batch.page_size, batch.total, batch.total_pages) !=
                (number, PAGE_SIZE, total, last) or len(batch.pages) != expected):
            raise invalid()
        for row in batch.pages:
            if (row.knowledge_base_id != kb_id or row.slug != row.slug.strip() or not row.slug
                    or row.slug in slugs or row.id in ids or not row.title.strip()
                    or row.status not in {"published", "archived", "draft"}):
                raise invalid()
            ids.add(row.id)
            slugs.add(row.slug)
            if row.status != "published" or row.deleted_at or not row.content.strip():
                continue
            page = WikiContent(kb_id=kb_id, slug=row.slug, title=row.title, page_type=row.page_type,
                               content=row.content, revision=f"{SOURCE}{row.id}:{row.version}",
                               updated_at=row.updated_at)
            size += len(page.content.encode())
            if size > MAX_SNAPSHOT:
                raise Fault(413, "WIKI_SNAPSHOT_LIMIT", "单库 Wiki 正文合计过大")
            if confirm is not None:
                if confirm.get(row.slug) != page:
                    raise invalid()
                # Reuse the first copy when verifying removals on a second read.
                page = confirm[row.slug]
            pages[row.slug] = page
        if number >= last:
            if confirm is not None and pages.keys() != confirm.keys():
                raise invalid()
            return pages
        number += 1


def changed(old, page):
    if old is None:
        return True
    prefix, _, old_version = (old.source_revision or "").rpartition(":")
    new_prefix, _, new_version = page.revision.rpartition(":")
    if prefix != new_prefix or not old_version.isdecimal():
        raise Fault(409, "WIKI_ID_CONFLICT", "同一知识库的页面标识已被其他来源占用，请核对绑定")
    if (int(new_version) < int(old_version) or
            (old.source_updated_at and page.updated_at < old.source_updated_at)):
        raise Fault(409, "WIKI_STALE", "上游页面版本回退，保留上次成功快照")
    return (not old.is_enabled or old.source_revision != page.revision or
            old.source_updated_at != page.updated_at)


async def sync_wiki(client, kb_id):
    """Fetch outside the transaction. A failed page must not invalidate the last good snapshot."""
    async with Session() as db:
        before = await SnapshotRepository(db).versions(kb_id)
    try:
        async with asyncio.timeout(300):
            pages = await snapshot(client, kb_id)
            removed = [slug for slug, old in before.items() if slug not in pages and old.is_enabled
                       and (old.source_revision or "").startswith(SOURCE)]
            # WeKnora uses offset pagination without a snapshot token. Never retire
            # a previously published page on the strength of just one scan.
            if removed:
                await snapshot(client, kb_id, confirm=pages)
    except (TimeoutError, httpx.TimeoutException):
        raise Fault(504, "WIKI_TIMEOUT", "WeKnora 读取超时") from None
    except httpx.HTTPStatusError as exc:
        raise Fault(502, f"WIKI_HTTP_{exc.response.status_code}", "WeKnora 拒绝请求或返回错误") from None
    except httpx.HTTPError:
        raise Fault(502, "WIKI_CONNECTION", "WeKnora 连接失败") from None
    except ValidationError:
        raise invalid() from None

    updates = [page for slug, page in pages.items() if changed(before.get(slug), page)]
    async with Session.begin() as db:
        repo = SnapshotRepository(db)
        if before != await repo.versions(kb_id, lock=True):
            raise Fault(409, "WIKI_CONCURRENT_CHANGE", "同步期间本地页面发生变化，请重试")
        now = now_utc()
        for batch in batched(updates, 8):
            await repo.save_batch(kb_id, batch, now)
        for chunk in batched(removed, 500):
            await repo.retire(kb_id, chunk, now)
    return dict(received=len(pages), updated=len(updates), retired=len(removed),
                unchanged=len(pages) - len(updates))
