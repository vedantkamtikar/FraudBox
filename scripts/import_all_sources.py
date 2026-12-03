import json
import sys
import uuid
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db import get_db_cursor


def import_sources():
    """Upsert all cataloged sources from data/sources.json into the sources table."""
    json_path = Path(__file__).resolve().parent.parent / "data" / "sources.json"
    if not json_path.exists():
        print(f"Error: {json_path} does not exist.")
        return

    with open(json_path, "r", encoding="utf-8") as f:
        sources = json.load(f)

    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT source_id, name FROM sources;")
        existing_by_name = {r["name"]: r["source_id"] for r in cur.fetchall()}

        insert_sql = """
            INSERT INTO sources (
                source_id, name, domain, category, tier, country,
                collection_method, search_query, frequency, enabled, status
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'IDLE');
        """
        update_sql = """
            UPDATE sources
            SET domain = %s,
                category = %s,
                tier = %s,
                country = %s,
                collection_method = %s,
                search_query = %s,
                frequency = %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE source_id = %s;
        """
        added = 0
        updated = 0
        for s in sources:
            name = s["name"]
            if name in existing_by_name:
                cur.execute(
                    update_sql,
                    (
                        s.get("domain"),
                        s["category"],
                        s["tier"],
                        s.get("country"),
                        s["collection_method"],
                        s.get("search_query"),
                        s.get("frequency", "24h"),
                        existing_by_name[name],
                    ),
                )
                updated += 1
            else:
                cur.execute(
                    insert_sql,
                    (
                        str(uuid.uuid4()),
                        name,
                        s.get("domain"),
                        s["category"],
                        s["tier"],
                        s.get("country"),
                        s["collection_method"],
                        s.get("search_query"),
                        s.get("frequency", "24h"),
                        1,
                    ),
                )
                added += 1

    print(f"Synced sources.json: {added} inserted, {updated} updated.")


if __name__ == "__main__":
    import_sources()
