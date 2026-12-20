from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
import os
from app.config import database_url

Session = async_sessionmaker(expire_on_commit=False)


def connect():
    url = database_url(os.environ)
    if url.drivername != "mysql+asyncmy":
        raise RuntimeError("需要配置 MySQL DATABASE_URL (mysql+asyncmy)")
    engine = create_async_engine(
        url, pool_pre_ping=True, pool_recycle=1200, hide_parameters=True,
        isolation_level="READ COMMITTED",
        connect_args={"charset": "utf8mb4", "init_command": "SET time_zone='+00:00'"},
    )
    Session.configure(bind=engine)
    return engine
