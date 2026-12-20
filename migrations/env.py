import asyncio
from alembic import context
from app.db import connect
from app.entities import Base


def migrate(connection=None):
    opts = {"target_metadata": Base.metadata, "compare_type": True}
    if connection is None:
        opts.update(url="mysql+asyncmy://", literal_binds=True)
    else:
        opts["connection"] = connection
    context.configure(**opts)
    with context.begin_transaction():
        context.run_migrations()


async def online():
    engine = connect()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    migrate()
else:
    asyncio.run(online())
