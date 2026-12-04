from collections.abc import AsyncGenerator
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import settings


class Base(DeclarativeBase):
    pass


def build_engine(database_url: str) -> AsyncEngine:
    if not database_url.startswith("mysql+"):
        raise ValueError(
            "Only MySQL async URLs (e.g. mysql+aiomysql://...) are supported."
        )
    return create_async_engine(
        database_url,
        echo=False,
        pool_pre_ping=True,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_recycle=settings.DB_POOL_RECYCLE,
    )


engine: AsyncEngine = build_engine(settings.DATABASE_URL)
AsyncSessionLocal: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


async def init_db(target_engine: AsyncEngine | None = None) -> None:
    # Ensure all models are imported before creating metadata
    import app.models  # noqa: F401

    eng = target_engine or engine
    # In production MySQL (DEBUG=false), Alembic manages schema migrations;
    # keep auto-create active in DEBUG, explicit opt-in, or isolated SQLite tests.
    if not settings.should_auto_create_tables and eng.dialect.name != "sqlite":
        return
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
