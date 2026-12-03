import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.retrieval.search import parse_natural_language_query
from src.db import get_db_cursor
from src.dedup.signals import parse_date
from datetime import datetime, timezone, timedelta

query = "UPI QR fraud reported in India in the last 3 months, tier S or A"
clean_semantic, filters = parse_natural_language_query(query)
print(f"semantic: {clean_semantic}")
print(f"filters: {filters}")

sql = """
    SELECT fc.*,
           fcl.link_id, fcl.document_id, fcl.evidence_span, fcl.extraction_timestamp,
           d.title as doc_title, d.url as doc_url, d.publisher, d.source_tier, d.publication_date
    FROM fraud_cases fc
    JOIN fraud_case_links fcl ON fc.case_id = fcl.case_id
    JOIN documents d ON fcl.document_id = d.document_id
    ORDER BY fc.created_at DESC;
"""
with get_db_cursor(commit=False) as cur:
    cur.execute(sql)
    rows = cur.fetchall()

print(f"Total rows fetched: {len(rows)}")
for r in rows[:3]:
    print("--- Row ---")
    print(f"case_id: {r['case_id']}")
    print(f"geography: {r['geography']}")
    print(f"source_tier: {r['source_tier']}")
    print(f"publication_date: {r['publication_date']}")
    print(f"occurred_date: {r['occurred_date']}")
    d_str = str(r['publication_date'])
    dt = parse_date(d_str)
    print(f"parsed dt: {dt}")
