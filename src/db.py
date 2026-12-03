import os
import socket
import time
import sqlite3
import json
import uuid
import logging
from pathlib import Path
from contextlib import contextmanager
import psycopg2
from psycopg2.extras import RealDictCursor
from pgvector.psycopg2 import register_vector
from src.config import settings

logger = logging.getLogger(__name__)

SQLITE_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "fraudbox.db"
_PG_AVAIL_CACHE = {"ts": 0.0, "val": False}


def get_sqlite_db_path() -> Path:
    """Resolve active SQLite database path, supporting FRAUDBOX_SQLITE_PATH for isolated tests."""
    override = os.getenv("FRAUDBOX_SQLITE_PATH", "").strip()
    return Path(override) if override else SQLITE_DB_PATH


def is_postgres_available() -> bool:
    """Check if PostgreSQL server is actively listening and accessible (cached 30s)."""
    if os.getenv("FRAUDBOX_SQLITE_PATH", "").strip():
        return False
    now = time.monotonic()
    if now - _PG_AVAIL_CACHE["ts"] < 30.0:
        return _PG_AVAIL_CACHE["val"]

    avail = False
    try:
        with socket.create_connection((settings.postgres_host, int(settings.postgres_port)), timeout=0.3):
            pass
        conn = psycopg2.connect(
            host=settings.postgres_host,
            port=settings.postgres_port,
            dbname=settings.postgres_db,
            user=settings.postgres_user,
            password=settings.postgres_password,
            connect_timeout=1,
        )
        conn.close()
        avail = True
    except Exception:
        avail = False

    _PG_AVAIL_CACHE["ts"] = now
    _PG_AVAIL_CACHE["val"] = avail
    return avail


def get_postgres_connection():
    """Establish and return a new PostgreSQL connection with pgvector registered."""
    conn = psycopg2.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        dbname=settings.postgres_db,
        user=settings.postgres_user,
        password=settings.postgres_password,
    )
    register_vector(conn)
    return conn


class SQLiteCursorWrapper:
    """Wrapper around sqlite3.Cursor that emulates RealDictCursor and PostgreSQL query syntax."""

    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql, params=None):
        params = params or ()
        # Convert PostgreSQL parameterized %s to SQLite ?
        converted_sql = sql.replace("%s", "?")
        # Strip PostgreSQL-specific syntax like '::jsonb', '::real[]', 'gen_random_uuid()'
        converted_sql = converted_sql.replace("::jsonb", "").replace("::real[]", "")
        converted_sql = converted_sql.replace("gen_random_uuid()", "lower(hex(randomblob(16)))")
        converted_sql = converted_sql.replace("NOW()", "CURRENT_TIMESTAMP")

        # Convert complex objects in params (dicts/lists for JSON or vectors)
        adapted_params = []
        for p in params:
            if isinstance(p, (dict, list)):
                adapted_params.append(json.dumps(p))
            else:
                adapted_params.append(p)

        return self._cursor.execute(converted_sql, tuple(adapted_params))

    def fetchone(self):
        row = self._cursor.fetchone()
        if row is None:
            return None
        return dict(row)

    def fetchall(self):
        rows = self._cursor.fetchall()
        return [dict(r) for r in rows]

    @property
    def rowcount(self):
        return self._cursor.rowcount


def init_sqlite_db(db_path: Path):
    """Initialize SQLite database with FraudBox schema."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS sources (
            source_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            domain TEXT,
            category TEXT NOT NULL,
            tier TEXT NOT NULL,
            country TEXT,
            collection_method TEXT NOT NULL,
            search_query TEXT,
            frequency TEXT DEFAULT '24h',
            enabled BOOLEAN DEFAULT 1,
            last_success_at TIMESTAMP,
            last_attempt_at TIMESTAMP,
            status TEXT DEFAULT 'IDLE',
            last_error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS documents (
            document_id TEXT PRIMARY KEY,
            source_id TEXT REFERENCES sources(source_id),
            url TEXT UNIQUE,
            title TEXT,
            publisher TEXT,
            publication_date TIMESTAMP,
            retrieval_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            document_type TEXT,
            country TEXT,
            raw_content TEXT,
            clean_text TEXT,
            content_hash TEXT,
            embedding TEXT,
            relevance_score REAL,
            source_tier TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS fraud_cases (
            case_id TEXT PRIMARY KEY,
            fraud_type TEXT NOT NULL,
            mechanism TEXT,
            target TEXT,
            payment_method TEXT,
            indicators TEXT DEFAULT '[]',
            canonical_category TEXT,
            iocs TEXT DEFAULT '{}',
            geography TEXT,
            occurred_date TIMESTAMP,
            extraction_confidence REAL,
            needs_review BOOLEAN DEFAULT 0,
            schema_version TEXT DEFAULT '1.0',
            embedding TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS fraud_case_links (
            link_id TEXT PRIMARY KEY,
            case_id TEXT NOT NULL REFERENCES fraud_cases(case_id),
            document_id TEXT NOT NULL REFERENCES documents(document_id),
            evidence_span TEXT NOT NULL,
            extraction_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(case_id, document_id, evidence_span)
        );

        CREATE TABLE IF NOT EXISTS duplicate_groups (
            id TEXT PRIMARY KEY,
            group_id TEXT NOT NULL,
            document_id TEXT NOT NULL REFERENCES documents(document_id),
            duplicate_type TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(group_id, document_id)
        );

        CREATE TABLE IF NOT EXISTS collection_runs (
            run_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL REFERENCES sources(source_id),
            started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            ended_at TIMESTAMP,
            discovered INTEGER DEFAULT 0,
            retrieved INTEGER DEFAULT 0,
            relevant INTEGER DEFAULT 0,
            duplicates INTEGER DEFAULT 0,
            new INTEGER DEFAULT 0,
            failures INTEGER DEFAULT 0,
            errors TEXT DEFAULT '[]',
            status TEXT DEFAULT 'RUNNING'
        );

        CREATE TABLE IF NOT EXISTS scan_jobs (
            job_id TEXT PRIMARY KEY,
            mode TEXT NOT NULL,
            query TEXT,
            tier TEXT,
            status TEXT DEFAULT 'RUNNING',
            sources_scanned INTEGER DEFAULT 0,
            discovered INTEGER DEFAULT 0,
            relevant INTEGER DEFAULT 0,
            new INTEGER DEFAULT 0,
            extracted_cases INTEGER DEFAULT 0,
            errors TEXT DEFAULT '[]',
            started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            ended_at TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS alert_events (
            alert_id TEXT PRIMARY KEY,
            case_id TEXT NOT NULL REFERENCES fraud_cases(case_id),
            rule_name TEXT NOT NULL,
            severity TEXT NOT NULL,
            message TEXT NOT NULL,
            dispatched INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS synthetic_scenarios (
            scenario_id TEXT PRIMARY KEY,
            case_id TEXT NOT NULL REFERENCES fraud_cases(case_id),
            title TEXT NOT NULL,
            difficulty TEXT DEFAULT 'medium',
            scenario_payload TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    existing_cols = {row[1] for row in cur.execute("PRAGMA table_info(fraud_cases);").fetchall()}
    if "canonical_category" not in existing_cols:
        cur.execute("ALTER TABLE fraud_cases ADD COLUMN canonical_category TEXT;")
    if "iocs" not in existing_cols:
        cur.execute("ALTER TABLE fraud_cases ADD COLUMN iocs TEXT DEFAULT '{}';")
    conn.commit()
    conn.close()


@contextmanager
def get_db_cursor(commit: bool = True):
    """Context manager yielding a cursor with RealDict/dict support and auto-commit/rollback."""
    if is_postgres_available():
        conn = get_postgres_connection()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                yield cur
            if commit:
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        db_path = get_sqlite_db_path()
        init_sqlite_db(db_path)
        conn = sqlite3.connect(str(db_path), timeout=30.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout = 30000;")
        conn.row_factory = sqlite3.Row
        try:
            cur = SQLiteCursorWrapper(conn.cursor())
            yield cur
            if commit:
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def get_connection():
    """Return active database connection (PostgreSQL if available, else SQLite)."""
    if is_postgres_available():
        return get_postgres_connection()
    db_path = get_sqlite_db_path()
    init_sqlite_db(db_path)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def run_sql_file(file_path: str):
    """Execute raw SQL statements from file."""
    if is_postgres_available():
        with open(file_path, "r", encoding="utf-8") as f:
            sql = f.read()
        conn = get_postgres_connection()
        conn.autocommit = True
        try:
            with conn.cursor() as cur:
                cur.execute(sql)
        finally:
            conn.close()
    else:
        init_sqlite_db(get_sqlite_db_path())
