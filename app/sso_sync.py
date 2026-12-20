"""Refresh local employees from the SSO table maintained by the existing MQ writer."""
import asyncio
import logging
import os

from app.db import Session, connect
from app.services.employee_sync import sync_sso


async def refresh():
    async with Session.begin() as db:
        return await sync_sso(db)


async def main():
    interval = int(os.environ.get("SSO_SYNC_INTERVAL_SECONDS", "0"))
    if interval < 0:
        raise ValueError("SSO_SYNC_INTERVAL_SECONDS 必须为非负整数")
    engine = connect()
    try:
        while True:
            try:
                stats = await refresh()
                print("SSO 同步，新建 {created}，更新 {updated}，未变化 {unchanged}，异常 {failed}".format(**stats))
                code = int(bool(stats["failed"]))
            except Exception as exc:
                # Database exceptions may contain identifiers or data from the source table.
                logging.error("SSO 同步已回滚，错误类型 %s", type(exc).__name__)
                code = 1
            if not interval:
                return code
            await asyncio.sleep(interval)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
