"""Read the shared scoring calendar without a per-process cache."""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.entities import ScoringPeriod


async def period_config(db, *, lock=False) -> ScoringPeriod:
    query = select(ScoringPeriod).where(ScoringPeriod.id == 1)
    if lock:
        query = query.with_for_update()
    query = query.execution_options(populate_existing=True)
    row = await db.scalar(query)
    if row is not None:
        return row
    # The migration seeds the singleton. Keep empty create_all schemas readable
    # without writing on GET, and serialize competing first saves on the PK.
    default = ScoringPeriod(id=1, period="MONTH", version=1)
    if lock:
        try:
            async with db.begin_nested():
                db.add(default)
                await db.flush()
        except IntegrityError:
            row = await db.scalar(query)
            if row is None:
                raise
            return row
    return default


async def scoring_period(db) -> str:
    return (await period_config(db)).period
