"""Independent durable worker. No transaction stays open between claim and dispatch."""
import asyncio
import logging

from app.core import Fault
from app.db import Session, connect
from app.repositories.jobs import claim, finish
from app.services import analytics, practice

log = logging.getLogger("worker")


def handler(kind):
    if kind == "SCORE":
        return practice
    if kind in ("PROFILE_ONE", "PROFILE_REFRESH"):
        return analytics
    if kind == "QUESTION_GENERATE":
        from app.services import admin
        return admin
    raise Fault(422, "UNSUPPORTED_JOB", "未支持的任务类型")


async def run_once():
    async with Session.begin() as db:
        job = await claim(db)
    if not job:
        return False
    result = error = module = None
    try:
        module = handler(job.job_type)
        result = await module.handle_job(job)
    except Exception as exc:
        error = exc.code if isinstance(exc, Fault) else "EXECUTION_FAILED"
        log.warning("job=%s attempt=%d code=%s type=%s", job.id, job.attempts, error, type(exc).__name__)
    try:
        async with Session.begin() as db:
            saved = await finish(db, job, result, error)
    except Fault as exc:
        if exc.code != "LEASE_LOST":
            raise
        return True
    if saved.status == "DEAD" and saved.job_type == "SCORE" and module:
        await module.fail_job(saved)
    return True


async def main():
    engine = connect()
    try:
        while True:
            try:
                if not await run_once():
                    await asyncio.sleep(0.5)
            except Exception as exc:
                log.error("worker failure type=%s", type(exc).__name__)
                await asyncio.sleep(2)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
