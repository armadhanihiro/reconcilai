from contextlib import asynccontextmanager

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import DATA_DIR, settings

DATA_DIR.mkdir(parents=True, exist_ok=True)
engine = create_async_engine(settings.database_url, echo=False, pool_pre_ping=True)

if engine.url.get_backend_name() == "sqlite":

    @event.listens_for(engine.sync_engine, "connect")
    def configure_sqlite(dbapi_connection, _connection_record):
        """Configure SQLite integrity and concurrency settings."""
        cursor = dbapi_connection.cursor()

        try:
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA busy_timeout = 5000")
            cursor.execute("PRAGMA journal_mode = WAL")
            cursor.execute("PRAGMA synchronous = FULL")
        finally:
            cursor.close()


ASYNC_SESSION_FACTORY = async_sessionmaker(
    bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
)


async def get_session():
    async with ASYNC_SESSION_FACTORY() as session:
        yield session


@asynccontextmanager
async def transaction():
    async with ASYNC_SESSION_FACTORY() as session:
        async with session.begin():
            yield session


async def check_database():
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def close_database():
    await engine.dispose()
