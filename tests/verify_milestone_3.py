import sys
import uuid
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db import get_db_cursor
from src.embeddings import generate_embedding
from src.pipeline.nodes.cleaner import clean_document_node
from src.dedup.engine import DeduplicationEngine
from src.dedup.manager import (
    create_duplicate_group,
    add_document_to_group,
    get_group_members,
)


def insert_test_document(doc: dict) -> dict:
    """Helper to clean, embed, and store a document for deduplication testing."""
    cleaned = clean_document_node(doc)
    doc_id = str(uuid.uuid4())
    emb = generate_embedding(cleaned["clean_text"])

    sql = """
        INSERT INTO documents (
            document_id, url, title, clean_text, content_hash,
            embedding, publication_date, country, source_tier
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s);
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
                "A",
            ),
        )

    return {
        "document_id": doc_id,
        "url": cleaned["url"],
        "title": cleaned["title"],
        "clean_text": cleaned["clean_text"],
        "content_hash": cleaned["content_hash"],
        "embedding": emb,
        "publication_date": cleaned.get("publication_date"),
        "country": cleaned.get("country", "GLOBAL"),
    }


def test_milestone_3():
    print("=" * 65)
    print("RUNNING MILESTONE 3 VERIFICATION TEST: DEDUPLICATION ENGINE")
    print("=" * 65)

    engine = DeduplicationEngine()
    candidate_pool = []
    doc_group_map = {}

    # -------------------------------------------------------------
    # PART 1: 3 Known-Duplicate / Same-Event Articles
    # -------------------------------------------------------------
    print("\n[Part 1] Ingesting 3 articles reporting the SAME real-world event...")

    art1_raw = {
        "title": "Fintech Startup Payment Gateway Breached in $20 Million Wire Fraud",
        "url": f"https://www.reuters.com/business/finance/fintech-payment-gateway-breach-20m-{uuid.uuid4().hex[:6]}/",
        "abstract": "LONDON (Reuters) - Cybercriminals compromised administrative credentials of payments platform PayNova on Tuesday, routing over $20 million in unauthorized fraudulent wire transactions across European accounts before fraud monitoring halted transfers.",
        "publication_date": "2026-10-01T08:00:00Z",
        "country": "UK",
    }
    doc1 = insert_test_document(art1_raw)
    group_1 = create_duplicate_group(doc1["document_id"], duplicate_type="primary")
    doc_group_map[doc1["document_id"]] = group_1
    candidate_pool.append(doc1)
    print(f"  -> Article 1 (Reuters) stored as primary in Group: {group_1}")

    # Article 2: Syndicate copy with near-identical wording
    art2_raw = {
        "title": "Over $20M Stolen from PayNova in Devastating Wire Fraud Attack",
        "url": f"https://financialnews.com/paynova-20m-wire-fraud-breach-{uuid.uuid4().hex[:6]}/",
        "abstract": "LONDON - Hackers breached administrative access at payment provider PayNova on Tuesday, diverting more than $20 million through unauthorized wire transfers across European banking accounts before systems were frozen.",
        "publication_date": "2026-10-01T09:30:00Z",
        "country": "UK",
    }
    doc2 = insert_test_document(art2_raw)
    classif_2 = engine.classify(doc2, candidate_pool, doc_group_map)
    print(f"  -> Article 2 classified as: '{classif_2.duplicate_type}' (Score: {classif_2.similarity_score})")
    assert classif_2.duplicate_type in ("near", "same_event"), f"Expected near or same_event, got {classif_2.duplicate_type}"
    add_document_to_group(classif_2.matched_group_id, doc2["document_id"], classif_2.duplicate_type)
    doc_group_map[doc2["document_id"]] = classif_2.matched_group_id
    candidate_pool.append(doc2)

    # Article 3: Independent outlet (BBC) reporting the same incident
    art3_raw = {
        "title": "PayNova Wire Fraud: Hackers Siphon $20M from European Accounts",
        "url": f"https://www.bbc.com/news/technology-paynova-fraud-attack-{uuid.uuid4().hex[:6]}",
        "abstract": "European authorities are investigating after UK-based payment infrastructure provider PayNova lost $20 million in an unauthorized wire fraud scheme earlier this week using hijacked admin credentials.",
        "publication_date": "2026-10-02T11:00:00Z",
        "country": "UK",
    }
    doc3 = insert_test_document(art3_raw)
    classif_3 = engine.classify(doc3, candidate_pool, doc_group_map)
    print(f"  -> Article 3 classified as: '{classif_3.duplicate_type}' (Score: {classif_3.similarity_score})")
    assert classif_3.duplicate_type in ("near", "same_event"), f"Expected near or same_event, got {classif_3.duplicate_type}"
    add_document_to_group(classif_3.matched_group_id, doc3["document_id"], classif_3.duplicate_type)
    doc_group_map[doc3["document_id"]] = classif_3.matched_group_id
    candidate_pool.append(doc3)

    # Verify Part 1 Assertion: Exactly 1 duplicate group with 3 members
    members = get_group_members(group_1)
    print(f"\n  [Assertion 1] Checking Group {group_1} membership:")
    print(f"    Total members linked: {len(members)} (Expected: 3)")
    for m in members:
        print(f"    * {m['duplicate_type'].upper()}: {m['title'][:55]}...")
    assert len(members) == 3, f"Expected exactly 3 members in group, found {len(members)}"

    # -------------------------------------------------------------
    # PART 2: 2 Genuinely Distinct Fraud Reports
    # -------------------------------------------------------------
    print("\n[Part 2] Ingesting 2 DISTINCT fraud reports...")

    # Report X: ATM Jackpotting in Texas
    rep_x_raw = {
        "title": "Cerebro ATM Malware Jackpotting Ring Busted in Houston",
        "url": f"https://www.justice.gov/usao-sdtx/pr/atm-jackpotting-crew-{uuid.uuid4().hex[:6]}",
        "abstract": "HOUSTON - Federal prosecutors indicted three individuals for installing Cerebro jackpotting malware on standalone Diebold ATM kiosks across Harris County, forcing machines to spit cash without customer account debits.",
        "publication_date": "2026-09-15T14:00:00Z",
        "country": "US",
    }
    doc_x = insert_test_document(rep_x_raw)
    classif_x = engine.classify(doc_x, candidate_pool, doc_group_map)
    print(f"  -> Report X (ATM Jackpotting) classified as: '{classif_x.duplicate_type}' (Score: {classif_x.similarity_score})")
    assert classif_x.duplicate_type == "distinct", f"Expected distinct, got {classif_x.duplicate_type}"
    group_x = create_duplicate_group(doc_x["document_id"], duplicate_type="primary")
    doc_group_map[doc_x["document_id"]] = group_x
    candidate_pool.append(doc_x)

    # Report Y: UPI QR Code Scam in Mumbai
    rep_y_raw = {
        "title": "Cyber Cell Uncovers Mumbai-Wide UPI QR Code Overlay Scam",
        "url": f"https://www.thehindu.com/news/cities/mumbai/mumbai-police-upi-qr-fraud-{uuid.uuid4().hex[:6]}",
        "abstract": "MUMBAI - The Mumbai Cyber Crime Branch arrested five individuals who pasted counterfeit QR codes over merchant payment stickers at retail shops, diverting customer UPI payments to mule bank accounts.",
        "publication_date": "2026-10-01T10:00:00Z",
        "country": "IN",
    }
    doc_y = insert_test_document(rep_y_raw)
    classif_y = engine.classify(doc_y, candidate_pool, doc_group_map)
    print(f"  -> Report Y (UPI QR Scam) classified as: '{classif_y.duplicate_type}' (Score: {classif_y.similarity_score})")
    assert classif_y.duplicate_type == "distinct", f"Expected distinct, got {classif_y.duplicate_type}"
    group_y = create_duplicate_group(doc_y["document_id"], duplicate_type="primary")
    doc_group_map[doc_y["document_id"]] = group_y
    candidate_pool.append(doc_y)

    # Verify Part 2 Assertion: Separate distinct groups
    print(f"\n  [Assertion 2] Distinct Groups Verification:")
    print(f"    PayNova Wire Fraud Group:   {group_1}")
    print(f"    ATM Jackpotting Group:      {group_x}")
    print(f"    UPI QR Phishing Group:      {group_y}")

    assert group_1 != group_x, "ATM jackpotting falsely merged with PayNova breach!"
    assert group_1 != group_y, "UPI scam falsely merged with PayNova breach!"
    assert group_x != group_y, "UPI scam falsely merged with ATM jackpotting!"

    print("\n" + "=" * 65)
    print("SUCCESS: MILESTONE 3 'DONE WHEN' CRITERION FULLY MET!")
    print("=" * 65)


if __name__ == "__main__":
    test_milestone_3()
