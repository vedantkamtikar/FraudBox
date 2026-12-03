import argparse
import sys
from pathlib import Path
from typing import Dict, Any

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.retrieval.search import hybrid_search_fraud_cases, parse_natural_language_query


def _print_results(query: str, results: list):
    semantic_core, parsed_filters = parse_natural_language_query(query)
    print("\n" + "=" * 72)
    print(f"QUERY: {query}")
    print(f"PARSED CORE: '{semantic_core}' | FILTERS: {parsed_filters}")
    print("=" * 72)

    if not results:
        print("No matching fraud cases found.")
        return

    for idx, res in enumerate(results, 1):
        date_str = str(res.get("display_date") or res.get("occurred_date") or res.get("latest_published_at") or res.get("created_at") or "N/A")[:10]
        print(f"\n[{idx}] {res['fraud_type']}  (date={date_str}, sim={res['similarity_score']}, conf={res['extraction_confidence']}, corr={res['corroboration_count']}x)")
        print(f"    Target: {res.get('target')} | Payment: {res.get('payment_method')} | Geo: {res.get('geography')} | Tiers: {res.get('source_tiers')}")
        print(f"    Mechanism: {res.get('mechanism')}")
        for link in res.get("evidence_links", [])[:2]:
            link_date = str(link.get("publication_date") or link.get("extraction_timestamp") or "")[:10]
            date_tag = f" | {link_date}" if link_date else ""
            print(f"    Evidence [{link.get('publisher')} | Tier {link.get('source_tier')}{date_tag}]: \"{link.get('evidence_span', '')[:160]}\"")
            if link.get("doc_url"):
                print(f"    Source URL: {link['doc_url']}")


def main():
    parser = argparse.ArgumentParser(description="FraudBox Hybrid Intelligence Search CLI")
    parser.add_argument("--query", "-q", type=str, default=None, help="Natural language search query")
    parser.add_argument("--tier", "-t", type=str, default=None, help="Restrict source tier (S, A, B, C)")
    parser.add_argument("--geo", "-g", type=str, default=None, help="Restrict geography (e.g. India, US, UK)")
    parser.add_argument("--fraud-type", type=str, default=None, help="Filter by fraud type substring")
    parser.add_argument("--limit", "-l", type=int, default=5, help="Maximum results to display")
    args = parser.parse_args()

    explicit_filters: Dict[str, Any] = {}
    if args.tier:
        explicit_filters["tiers"] = [args.tier.upper()]
    if args.geo:
        explicit_filters["geography"] = args.geo
    if args.fraud_type:
        explicit_filters["fraud_type"] = args.fraud_type

    if args.query:
        results = hybrid_search_fraud_cases(args.query, explicit_filters=explicit_filters or None, limit=args.limit)
        _print_results(args.query, results)
        return

    print("FraudBox Interactive Search CLI (type 'exit' or 'quit' to stop)")
    while True:
        try:
            q = input("\nfraudbox> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q or q.lower() in ("exit", "quit"):
            break
        results = hybrid_search_fraud_cases(q, explicit_filters=explicit_filters or None, limit=args.limit)
        _print_results(q, results)


if __name__ == "__main__":
    main()
