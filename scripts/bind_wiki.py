"""Bind an existing training unit to a locally synced WeKnora page by its exact key."""
import argparse
import asyncio

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import load_only

from app.db import Session, connect
from app.entities import LearningUnit, WikiPage
from app.services.wiki_sync import KB_ID, SOURCE


class BindingError(ValueError):
    """A user-facing error with no Wiki contents or credentials."""


async def bind_wiki(db, unit_id: int, kb_id: str, slug: str) -> bool:
    unit = await db.get(
        LearningUnit, unit_id, with_for_update=True, populate_existing=True,
        options=[load_only(LearningUnit.unit_type, LearningUnit.wiki_kb_id, LearningUnit.wiki_slug)],
    )
    if unit is None:
        raise BindingError("学习单元不存在")
    if unit.unit_type != "WIKI":
        raise BindingError("仅可替换已有 Wiki 单元的绑定")

    # Lock the target through commit, so a concurrent sync cannot retire it mid-bind.
    query = (select(WikiPage.kb_id, WikiPage.slug, WikiPage.source_revision)
             .where(WikiPage.kb_id == kb_id, WikiPage.slug == slug, WikiPage.is_enabled == 1,
                    func.length(func.trim(WikiPage.content)) > 0)
             .with_for_update())
    page = (await db.execute(query)).one_or_none()
    if (page is None or (page.kb_id, page.slug) != (kb_id, slug)
            or not (page.source_revision or "").startswith(SOURCE)):
        raise BindingError("请先同步指定知识库中已发布且有正文的 WeKnora 页面")
    if (unit.wiki_kb_id, unit.wiki_slug) == (kb_id, slug):
        return False
    unit.wiki_kb_id, unit.wiki_slug = kb_id, slug
    await db.flush()
    return True


async def run(unit_id, kb_id, slug):
    engine = connect()
    try:
        async with Session.begin() as db:
            return await bind_wiki(db, unit_id, kb_id, slug)
    finally:
        await engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description="按知识库 ID 和页面 slug 替换学习单元的本地 Wiki 绑定")
    parser.add_argument("--unit-id", type=int, required=True, help="现有 Wiki 单元的数字 ID")
    parser.add_argument("--kb-id", required=True, help="已同步的 WeKnora 知识库 ID")
    parser.add_argument("--slug", required=True, help="该知识库的页面 slug，区分大小写")
    args = parser.parse_args(argv)
    if not 0 < args.unit_id < 2**63:
        parser.error("学习单元 ID 必须为有效正整数")
    if not KB_ID.fullmatch(args.kb_id):
        parser.error("知识库 ID 格式无效")
    if not 1 <= len(args.slug) <= 255 or args.slug != args.slug.strip():
        parser.error("页面 slug 格式无效")
    try:
        changed = asyncio.run(run(args.unit_id, args.kb_id, args.slug))
    except BindingError as exc:
        parser.exit(1, f"绑定失败，{exc}\n")
    except (SQLAlchemyError, ValueError):
        parser.exit(1, "绑定失败，请检查本地 MySQL 配置及迁移状态\n")
    print(f"学习单元 {args.unit_id} 的 Wiki 绑定" + ("已更新" if changed else "未变化"))


if __name__ == "__main__":
    main()
