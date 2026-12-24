"""Database connection. One engine for the whole app, one session per unit of work."""

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import DATABASE_URL

# SQLite blocks use from a second thread by default; our worker runs in its own
# thread, so we switch that check off.
connect_arguments = (
    {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
)

# A database error would otherwise print its values, such as signed links, in the log.
engine = create_engine(
    DATABASE_URL,
    connect_args=connect_arguments,
    pool_pre_ping=True,
    hide_parameters=True,
)


if DATABASE_URL.startswith("sqlite"):

    @event.listens_for(engine, "connect")
    def tune_sqlite(connection, _):
        # Let the desk read while the worker writes, and wait instead of failing.
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=15000")


SessionFactory = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def create_tables() -> None:
    # Imported here so the model classes are registered on Base before create_all.
    from app import models  # noqa: F401

    Base.metadata.create_all(engine)
    # A database from before 2027 gets the one new column. Its claims all knew their network,
    # and the older build can still use the table if we have to go back.
    if "network_known" not in {c["name"] for c in inspect(engine).get_columns("eval_jobs")}:
        with engine.begin() as connection:
            connection.execute(
                text("ALTER TABLE eval_jobs ADD COLUMN network_known BOOLEAN NOT NULL DEFAULT TRUE")
            )
