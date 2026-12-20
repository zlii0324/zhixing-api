"""Initialize an empty, fully migrated database with python -m app.bootstrap."""
import asyncio
from getpass import getpass
import os
import sys

from sqlalchemy import select

from app import entities as e
from app.core import uid
from app.db import Session, connect
from app.services.auth import passwords


DEPARTMENTS = ("ME", "PE", "QA", "PRD")
PASS_LINES = {7: 75, 8: 80, 9: 85, 10: 90}
DIMENSIONS = (
    ("工程方法", 0.20), ("产品知识", 0.20), ("体系流程", 0.15),
    ("设备原理", 0.15), ("工艺基础", 0.20), ("生产管理", 0.10),
)
SCENES = {
    "TEACHING": "知识陪学", "DAILY_CARD": "每日一课",
    "SCORING": "陪练评分", "GENERATION": "AI 出题",
}
PERMISSIONS = (
    "dashboard.read", "session.read", "session.rescore", "profile.read", "profile.refresh",
    "employee.read", "employee.write", "employee.import", "department.read",
    "standard.read", "standard.write", "config.read", "config.write", "app.read", "app.write",
    "question.read", "question.write", "question.generate", "tag.read", "tag.sync",
)


def _first_admin():
    username = os.getenv("BOOTSTRAP_ADMIN_USERNAME", "admin").strip()
    if not 1 <= len(username) <= 100:
        raise ValueError("管理员用户名长度应为 1 到 100 个字符")
    password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD")
    if password is None:
        if not sys.stdin.isatty():
            raise ValueError("非交互模式请设置 BOOTSTRAP_ADMIN_PASSWORD")
        password = getpass("初始管理员密码：")
        if password != getpass("请再次输入密码："):
            raise ValueError("两次输入的密码不一致")
    if not (10 <= len(password) <= 512 and any(c.isalpha() for c in password)
            and any(c.isdigit() for c in password)):
        raise ValueError("密码需包含字母和数字，长度应为 10 到 512 个字符")
    return e.Account(id=uid(), username=username, password_hash=passwords.hash(password))


async def bootstrap(db):
    # Serialize concurrent first runs using the singleton created by migration 0007.
    if await db.get(e.ScoringPeriod, 1, with_for_update=True) is None:
        raise ValueError("请先执行 alembic upgrade head")
    if await db.scalar(select(e.Account.id).limit(1)) is not None:
        return False
    # Existing installations may deliberately restrict modules or disable accounts.
    # Never grant additional scopes or recreate an administrator in these databases.
    for key in (e.Department.id, e.ScoreDimension.dim_id, e.AppConfig.id, e.ModuleScope.module_id):
        if await db.scalar(select(key).limit(1)) is not None:
            raise ValueError("检测到已有业务配置，仅支持初始化迁移后的空库")

    ranks = set(await db.scalars(select(e.JobRank.job_rank)))
    leaves = set(await db.scalars(select(e.Process.code).where(e.Process.is_leaf == 1, e.Process.status == 1)))
    entries = list(await db.scalars(select(e.Module)))
    if (ranks != PASS_LINES.keys() or not leaves or {m.process for m in entries} != leaves
            or not all(m.is_enabled and m.is_practice_entry for m in entries)):
        raise ValueError("职级或小工序入口不符合新库要求，请检查迁移状态")

    admin = _first_admin()
    general = e.Module(name="通识学习", category="GENERAL")
    departments = [e.Department(code=code, name=code) for code in DEPARTMENTS]
    db.add_all([admin, general, *departments])
    await db.flush()

    db.add_all(e.AccountGrant(account_id=admin.id, permission=p, scope_key="GLOBAL") for p in PERMISSIONS)
    db.add_all(e.ModuleScope(module_id=m.id, dept_id=d.id) for m in [general, *entries] for d in departments)
    db.add_all(e.PassLine(dept_code=code, job_rank=rank, level_name=f"L{rank}", pass_line=score)
               for code in DEPARTMENTS for rank, score in PASS_LINES.items())
    db.add_all(e.ScoreDimension(dim_id=f"D{i:02d}", dim_name=name, sort_order=i,
                                dept_weights=dict.fromkeys(DEPARTMENTS, weight))
               for i, (name, weight) in enumerate(DIMENSIONS, 1))
    db.add_all(e.AppConfig(id=uid(), scene=scene, name=name, provider_alias="openai-compatible",
                           secret_ref="alias:intranet", status=1) for scene, name in SCENES.items())
    await db.flush()
    return True


async def main():
    engine = connect()
    try:
        async with Session.begin() as db:
            created = await bootstrap(db)
    finally:
        await engine.dispose()
    print("已写入基础配置并创建首个管理员。" if created else "已有管理账号，未修改任何配置。")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ValueError as error:
        raise SystemExit(str(error)) from None
