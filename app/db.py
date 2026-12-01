from pathlib import Path

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from .config import settings


def make_engine(url: str):
    kwargs: dict = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in url:
            # One shared connection, otherwise every connection gets its own empty DB.
            kwargs["poolclass"] = StaticPool
    return create_engine(url, **kwargs)


engine = make_engine(settings.database_url)


MIGRATIONS = Path(__file__).resolve().parent / "migrations"
BASELINE = "0001"


def migrate(target_engine=None) -> None:
    """Bring the database schema up to date with Alembic. Safe to run on every start."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect

    eng = target_engine or engine
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.attributes["configure_logger"] = False
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        tables = set(inspect(conn).get_table_names())
        if tables and "alembic_version" not in tables:
            # Created by create_all: it's either fully current, or from before migrations existed.
            from alembic.autogenerate import compare_metadata
            from alembic.migration import MigrationContext

            current = not compare_metadata(MigrationContext.configure(conn), SQLModel.metadata)
            command.stamp(cfg, "head" if current else BASELINE)
        command.upgrade(cfg, "head")


def init_db() -> None:
    from . import models  # noqa: F401  (registers tables on the metadata)

    if engine.url.database in (None, "", ":memory:"):
        SQLModel.metadata.create_all(engine)  # tests and throwaway demos
    else:
        migrate()


def get_session():
    with Session(engine) as session:
        yield session
