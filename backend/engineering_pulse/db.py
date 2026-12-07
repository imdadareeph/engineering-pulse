"""Database engine and session helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from engineering_pulse.settings import Settings, get_settings

_engine: Engine | None = None
_engine_url: str | None = None


def get_engine(settings: Settings | None = None) -> Engine:
    global _engine, _engine_url
    current = settings or get_settings()
    if _engine is None or _engine_url != current.database_url:
        if _engine is not None:
            _engine.dispose()
        _engine = create_engine(current.database_url, pool_pre_ping=True, future=True)
        _engine_url = current.database_url
    return _engine


def session_factory(settings: Settings | None = None) -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(settings), expire_on_commit=False, future=True)


@contextmanager
def session_scope(settings: Settings | None = None) -> Iterator[Session]:
    factory = session_factory(settings)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def truncate_application_tables(session: Session) -> None:
    session.execute(
        text(
            """
            DO $$ DECLARE r RECORD;
            BEGIN
              FOR r IN
                SELECT tablename
                FROM pg_tables
                WHERE schemaname = 'public' AND tablename <> 'alembic_version'
              LOOP
                EXECUTE 'TRUNCATE TABLE '
                  || quote_ident(r.tablename)
                  || ' RESTART IDENTITY CASCADE';
              END LOOP;
            END $$;
            """
        )
    )
    session.commit()
