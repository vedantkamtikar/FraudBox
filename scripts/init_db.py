import os
import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db import run_sql_file, get_db_cursor
from src.storage import ensure_bucket_exists
from src.config import settings


def init_database():
    schema_path = Path(__file__).resolve().parent.parent / "db" / "schema.sql"
    print(f"Applying schema from: {schema_path}")
    run_sql_file(str(schema_path))
    print("Schema applied successfully.")

    # Verify tables
    tables = [
        "sources",
        "documents",
        "fraud_cases",
        "fraud_case_links",
        "duplicate_groups",
        "collection_runs",
    ]
    with get_db_cursor(commit=False) as cur:
        for table in tables:
            cur.execute(
                "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = %s);",
                (table,),
            )
            exists = cur.fetchone()["exists"]
            print(f"Table '{table}': {'OK' if exists else 'MISSING'}")


def init_storage():
    print(f"Verifying MinIO bucket: {settings.minio_bucket}")
    ensure_bucket_exists(settings.minio_bucket)
    print(f"MinIO bucket '{settings.minio_bucket}' ready.")


if __name__ == "__main__":
    try:
        init_database()
        init_storage()
        print("\nInitialization completed successfully.")
    except Exception as e:
        print(f"\nInitialization failed: {e}", file=sys.stderr)
        sys.exit(1)
