from datetime import timedelta
from sqlalchemy import select, and_, or_
from app.entities import Job, utc_now
from app.core import uid
from app.repositories.common import lock_job


async def claim(db):
    now = utc_now()
    job = await db.scalar(select(Job).where(or_(
        and_(Job.status.in_(("QUEUED","RETRY")), Job.available_at <= now),
        and_(Job.status == "RUNNING", Job.lease_until <= now),
    )).order_by(Job.available_at, Job.id).limit(1).with_for_update())
    if not job:
        return None
    job.owner_token = uid()
    job.lease_until = now + timedelta(seconds=120)
    job.attempts += 1
    job.status = "RUNNING"
    await db.flush()
    return job


async def finish(db, lease, result, error):
    job = await lock_job(db, lease)
    if error:
        job.status = "DEAD" if job.attempts >= 3 else "RETRY"
        job.available_at = utc_now() + timedelta(seconds=2**job.attempts)
    else:
        job.status = "SUCCEEDED"
        job.result = result
    job.error_code = error
    job.lease_until = job.owner_token = None
    await db.flush()
    return job
