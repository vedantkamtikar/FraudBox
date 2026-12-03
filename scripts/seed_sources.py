import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.registry import register_source, list_sources
from src.db import get_db_cursor


INITIAL_SOURCES = [
    {
        "name": "arXiv CS & Stats (Fraud Detection)",
        "domain": "arxiv.org",
        "category": "research",
        "tier": "B",
        "country": "GLOBAL",
        "collection_method": "api",
        "search_query": 'cat:cs.CR AND (ti:"fraud" OR abs:"fraud detection" OR abs:"financial fraud")',
        "frequency": "24h",
        "enabled": True,
    },
    {
        "name": "Reserve Bank of India Press Releases",
        "domain": "rbi.org.in",
        "category": "regulator",
        "tier": "S",
        "country": "IN",
        "collection_method": "rss",
        "search_query": "https://rbi.org.in/pressreleases_rss.xml",
        "frequency": "12h",
        "enabled": True,
    },
    {
        "name": "Serper News Fraud Monitor",
        "domain": "google.com",
        "category": "news",
        "tier": "B",
        "country": "GLOBAL",
        "collection_method": "search",
        "search_query": '"banking fraud" OR "UPI scam" OR "credit card fraud ring"',
        "frequency": "6h",
        "enabled": True,
    },
]


def seed_sources():
    print("Checking existing sources in registry...")
    existing = list_sources()
    existing_names = {s["name"] for s in existing}

    added = 0
    for src in INITIAL_SOURCES:
        if src["name"] in existing_names:
            print(f"Source '{src['name']}' already exists, skipping.")
            continue

        created = register_source(
            name=src["name"],
            domain=src["domain"],
            category=src["category"],
            tier=src["tier"],
            country=src["country"],
            collection_method=src["collection_method"],
            search_query=src["search_query"],
            frequency=src["frequency"],
            enabled=src["enabled"],
        )
        print(f"Registered source [{created['source_id']}]: {created['name']} (Tier: {created['tier']})")
        added += 1

    print(f"\nSeeding complete. {added} new sources registered.")


if __name__ == "__main__":
    seed_sources()
