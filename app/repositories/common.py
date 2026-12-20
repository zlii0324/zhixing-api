import hashlib
import json
from datetime import timedelta
from sqlalchemy import select
from app.entities import Audit, Job, Idempotency, utc_now
from app.core import uid, Fault


def audit(db, user, action, target, change=None, *, outcome="SUCCESS"):
    db.add(Audit(request_id=user.request_id, actor_id=user.subject_id, action=action,
                 target=str(target)[:150], outcome=outcome, change_summary=change))


def _digest(body):
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


async def _lookup(db, user, operation, key):
    if len(key) > 128 or not key.strip():
        raise Fault(422, "VALIDATION_ERROR", "幂等键格式错误")
    return await db.scalar(select(Idempotency).filter_by(subject=user.subject_id,
                           operation=operation, request_key=key).with_for_update())


async def recall(db, user, operation, key, body):
    if key is None:
        return None
    row = await _lookup(db, user, operation, key)
    if row is None:
        return None
    if row.expires_at <= utc_now():
        await db.delete(row)
        await db.flush()
        return None
    if row.request_digest != _digest(body):
        raise Fault(409, "IDEMPOTENCY_CONFLICT", "该请求键已用于其他内容")
    return row.response


async def remember(db, user, operation, key, body, result):
    if key is not None:
        db.add(Idempotency(subject=user.subject_id, operation=operation, request_key=key,
                           request_digest=_digest(body), status="DONE",
                           response=json.loads(json.dumps(result, default=str)),
                           expires_at=utc_now() + timedelta(hours=24)))
        await db.flush()


async def enqueue(db, kind, key, payload, user=None):
    previous = await db.scalar(select(Job).filter_by(job_type=kind, dedupe_key=key).with_for_update())
    if previous:
        if previous.status in ("QUEUED", "RUNNING", "RETRY"):
            return previous
        previous.dedupe_key = "done:" + previous.id
        await db.flush()
    if user:
        payload = {**payload, "_actor": user.subject_id}
    job = Job(id=uid("J"), job_type=kind, dedupe_key=key, payload=payload)
    db.add(job)
    await db.flush()
    return job


async def lock_job(db, job):
    current = await db.scalar(select(Job).where(Job.id == job.id).with_for_update()
                              .execution_options(populate_existing=True))
    if (not current or current.status != "RUNNING" or current.owner_token != job.owner_token
            or not current.lease_until or current.lease_until < utc_now()):
        raise Fault(409, "LEASE_LOST", "任务已转交其他执行器")
    return current
