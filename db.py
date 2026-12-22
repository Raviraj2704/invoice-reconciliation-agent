"""Database connection for the invoice agent (PostgreSQL on Neon).

.env settings:
    DATABASE_URL=postgresql+psycopg://...        the application database
    TEST_DATABASE_URL=postgresql+psycopg://...   a separate Neon branch, used only by pytest
"""
import os
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

load_dotenv(Path(__file__).parent / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not set. Add it to .env (see the format at the top of db.py).")

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def session_scope():
    """Use for one unit of work: commits if the block succeeds, rolls back if it fails, always closes."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_session():
    """FastAPI dependency: one transaction per request."""
    with session_scope() as session:
        yield session


if __name__ == "__main__":
    with engine.connect() as conn:
        version = conn.execute(text("SELECT version()")).scalar()
    print("Connected:", version.split(",")[0])