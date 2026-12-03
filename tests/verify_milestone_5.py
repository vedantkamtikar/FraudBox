import sys
import uuid
from pathlib import Path
from datetime import datetime, timezone, timedelta

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db import get_db_cursor
from src.embeddings import generate_embedding
from src.pipeline.nodes.cleaner import clean_document_node
from src.dedup.manager import create_duplicate_group
from src.extraction.manager import process_document_into_knowledge_base
from src.retrieval.search import hybrid_search_fraud_cases


def setup_test_incident(doc_data: dict, tier: str) -> str:
    """Helper to store a document, assign a duplicate group, and process into knowledge base."""
    cleaned = clean_document_node(doc_data)
    doc_id = str(uuid.uuid4())
    emb = generate_embedding(cleaned["clean_text"])

    sql = """
        INSERT INTO documents (
            document_id, url, title, clean_text, content_hash,
            embedding, publication_date, country, source_tier, publisher
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
    """
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            sql,
            (
                doc_id,
                cleaned["url"],
                cleaned["title"],
                cleaned["clean_text"],
                cleaned["content_hash"],
                emb,
                cleaned.get("publication_date"),
                cleaned.get("country", "GLOBAL"),
                tier,
                cleaned.get("publisher", "Test Source"),
            ),
        )

    doc_record = {
        "document_id": doc_id,
        "url": cleaned["url"],
        "title": cleaned["title"],
        "clean_text": cleaned["clean_text"],
        "content_hash": cleaned["content_hash"],
        "embedding": emb,
        "publication_date": cleaned.get("publication_date"),
        "country": cleaned.get("country", "GLOBAL"),
    }

    group_id = create_duplicate_group(doc_id, duplicate_type="primary")
    case_id, _ = process_document_into_knowledge_base(doc_record, group_id, source_tier=tier)
    return case_id


def test_milestone_5():
    print("=" * 70)
    print("RUNNING MILESTONE 5 VERIFICATION TEST: HYBRID RETRIEVAL & PRD QUERY")
    print("=" * 70)

    now = datetime.now(timezone.utc)
    recent_date = (now - timedelta(days=10)).isoformat()

    # 1. Ingest Case 1: UPI QR code fraud in Mumbai, India (Tier S)
    print("\n[Step 1] Ingesting Case 1: UPI QR Fraud in India (Tier S)...")
    upi_case_id = setup_test_incident(
        {
            "title": "RBI Cyber Cell Advisory: Retail UPI QR Code Overlay Fraud Ring in Mumbai",
            "url": f"https://rbi.org.in/pressreleases/upi-qr-fraud-advisory-{uuid.uuid4().hex[:6]}",
            "abstract": "MUMBAI - The Reserve Bank of India and Cyber Cell issued an emergency advisory after uncovering an organized fraud ring pasting fraudulent QR code stickers over authentic merchant QR stands across Mumbai, diverting retail customer UPI payments to illicit mule accounts.",
            "publication_date": recent_date,
            "country": "India",
            "publisher": "Reserve Bank of India",
        },
        tier="S",
    )
    print(f"  -> Ingested India UPI QR Case: {upi_case_id}")

    # 2. Ingest Case 2: ATM Jackpotting in Texas, US (Tier A)
    print("\n[Step 2] Ingesting Case 2: ATM Jackpotting in Texas (Tier A)...")
    atm_case_id = setup_test_incident(
        {
            "title": "Cerebro ATM Malware Jackpotting Ring Indicted in Houston",
            "url": f"https://www.justice.gov/usao-sdtx/pr/atm-jackpotting-{uuid.uuid4().hex[:6]}",
            "abstract": "HOUSTON - Federal prosecutors indicted three individuals for installing Cerebro jackpotting malware on standalone Diebold ATM kiosks across Harris County, forcing machines to spit cash without customer account debits.",
            "publication_date": recent_date,
            "country": "US",
            "publisher": "Department of Justice",
        },
        tier="A",
    )
    print(f"  -> Ingested US ATM Case: {atm_case_id}")

    # 3. Ingest Case 3: Wire Fraud in London, UK (Tier B)
    print("\n[Step 3] Ingesting Case 3: Wire Fraud in London (Tier B)...")
    wire_case_id = setup_test_incident(
        {
            "title": "PayNova Wire Fraud: Hackers Siphon $20M Across Europe",
            "url": f"https://www.bbc.com/news/technology-paynova-wire-{uuid.uuid4().hex[:6]}",
            "abstract": "LONDON - European authorities are investigating after UK-based payment provider PayNova lost $20 million in an unauthorized wire fraud scheme earlier this week using hijacked admin credentials.",
            "publication_date": recent_date,
            "country": "UK",
            "publisher": "BBC News",
        },
        tier="B",
    )
    print(f"  -> Ingested UK Wire Case: {wire_case_id}")

    # 4. Execute the Exact Target PRD Natural Language Query
    prd_query = "UPI QR fraud reported in India in the last 3 months, tier S or A"
    print(f"\n[Step 4] Executing PRD Target Query:\n  >> \"{prd_query}\"")

    results = hybrid_search_fraud_cases(prd_query, limit=5)
    print(f"\n  -> Found {len(results)} matching case(s):")

    # 5. Assertions for PRD Done When Criterion
    assert len(results) > 0, "No results returned for the PRD target query!"
    top_result = results[0]

    print("\n[Step 5] Top Result Details:")
    print(f"  * Case ID:           {top_result['case_id']}")
    print(f"  * Fraud Type:        {top_result['fraud_type']}")
    print(f"  * Target:            {top_result['target']}")
    print(f"  * Payment Method:    {top_result['payment_method']}")
    print(f"  * Geography:         {top_result['geography']}")
    print(f"  * Source Tiers:      {top_result['source_tiers']}")
    print(f"  * Similarity Score:  {top_result['similarity_score']}")
    print(f"  * Corroborations:    {top_result['corroboration_count']}")
    print(f"  * Evidence Links:")
    for link in top_result["evidence_links"]:
        print(f"    - Publisher: {link['publisher']} (Tier {link['source_tier']})")
        print(f"      URL:       {link['doc_url']}")
        print(f"      Evidence:  \"{link['evidence_span'][:120]}...\"")

    # Assert correct case was returned
    assert top_result["case_id"] == upi_case_id, "Top result did not match the India UPI QR case!"
    assert "India" in top_result["geography"], f"Expected India geography, got {top_result['geography']}"
    assert any(t in ("S", "A") for t in top_result["source_tiers"]), f"Expected Tier S or A, got {top_result['source_tiers']}"
    assert len(top_result["evidence_links"]) >= 1, "Result must contain >= 1 verified evidence link!"

    # Assert non-matching cases were filtered out
    result_case_ids = [r["case_id"] for r in results]
    assert atm_case_id not in result_case_ids, "Texas ATM case was incorrectly included!"
    assert wire_case_id not in result_case_ids, "UK wire fraud case was incorrectly included!"

    print("\n" + "=" * 70)
    print("SUCCESS: MILESTONE 5 'DONE WHEN' CRITERION FULLY MET!")
    print("=" * 70)


if __name__ == "__main__":
    test_milestone_5()
