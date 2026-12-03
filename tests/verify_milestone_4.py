import sys
import uuid
import json
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db import get_db_cursor
from src.embeddings import generate_embedding
from src.pipeline.nodes.cleaner import clean_document_node
from src.dedup.manager import create_duplicate_group, add_document_to_group
from src.extraction.manager import (
    process_document_into_knowledge_base,
    count_case_corroborations,
)
from src.extraction.extractor import validate_verbatim_evidence


def insert_doc_helper(doc_raw: dict) -> dict:
    """Clean, embed, and store document in database."""
    cleaned = clean_document_node(doc_raw)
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
                "B",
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


def test_milestone_4():
    print("=" * 65)
    print("RUNNING MILESTONE 4 VERIFICATION TEST: EXTRACTION & KNOWLEDGE BASE")
    print("=" * 65)

    # 1. Prepare 3 independent articles about the same real-world event
    print("\n[Step 1] Ingesting 3 articles covering a single known fraud incident...")

    art1_raw = {
        "title": "Fintech Startup Payment Gateway Breached in $20 Million Wire Fraud",
        "url": f"https://www.reuters.com/business/finance/wire-breach-20m-{uuid.uuid4().hex[:6]}/",
        "abstract": "LONDON (Reuters) - Cybercriminals compromised administrative credentials of payments platform PayNova on Tuesday, routing over $20 million in unauthorized fraudulent wire transactions across European accounts before fraud monitoring halted transfers.",
        "publication_date": "2026-10-01T08:00:00Z",
        "country": "UK",
    }
    art2_raw = {
        "title": "Over $20M Stolen from PayNova in Devastating Wire Fraud Attack",
        "url": f"https://financialnews.com/paynova-wire-attack-{uuid.uuid4().hex[:6]}/",
        "abstract": "LONDON - Hackers breached administrative access at payment provider PayNova on Tuesday, diverting more than $20 million through unauthorized wire transfers across European banking accounts before systems were frozen.",
        "publication_date": "2026-10-01T09:30:00Z",
        "country": "UK",
    }
    art3_raw = {
        "title": "PayNova Wire Fraud: Hackers Siphon $20M from European Accounts",
        "url": f"https://www.bbc.com/news/technology-paynova-fraud-{uuid.uuid4().hex[:6]}",
        "abstract": "European authorities are investigating after UK-based payment infrastructure provider PayNova lost $20 million in an unauthorized wire fraud scheme earlier this week using hijacked admin credentials.",
        "publication_date": "2026-10-02T11:00:00Z",
        "country": "UK",
    }

    doc1 = insert_doc_helper(art1_raw)
    doc2 = insert_doc_helper(art2_raw)
    doc3 = insert_doc_helper(art3_raw)

    # Assign all 3 to the same duplicate group
    group_id = create_duplicate_group(doc1["document_id"], duplicate_type="primary")
    add_document_to_group(group_id, doc2["document_id"], duplicate_type="same_event")
    add_document_to_group(group_id, doc3["document_id"], duplicate_type="same_event")
    print(f"  -> Created group {group_id} containing all 3 document links.")

    # 2. Process Document 1 into Knowledge Base
    print("\n[Step 2] Processing Document 1 (Reuters) into Knowledge Base...")
    case_id_1, case_1 = process_document_into_knowledge_base(doc1, group_id, source_tier="B")
    print(f"  -> Created Case ID: {case_id_1}")
    print(f"     Fraud Type: {case_1['fraud_type']}")
    print(f"     Confidence: {case_1['extraction_confidence']} (Base Tier B)")

    # 3. Process Document 2 (Syndicate) into Knowledge Base
    print("\n[Step 3] Processing Document 2 (Syndicate) - Corroborating Event...")
    case_id_2, case_2 = process_document_into_knowledge_base(doc2, group_id, source_tier="B")
    print(f"  -> Matched Case ID: {case_id_2} (Expected: {case_id_1})")
    assert case_id_2 == case_id_1, "Document 2 incorrectly spawned a new case instead of merging!"
    print(f"     Updated Confidence: {case_2['extraction_confidence']} (+0.10 boost)")

    # 4. Process Document 3 (BBC) into Knowledge Base
    print("\n[Step 4] Processing Document 3 (BBC) - Third Corroboration...")
    case_id_3, case_3 = process_document_into_knowledge_base(doc3, group_id, source_tier="B")
    print(f"  -> Matched Case ID: {case_id_3} (Expected: {case_id_1})")
    assert case_id_3 == case_id_1, "Document 3 incorrectly spawned a new case instead of merging!"
    print(f"     Final Confidence: {case_3['extraction_confidence']} (+0.20 total boost)")

    # 5. Verify Database Integrity & PRD Done When Criteria
    print("\n[Step 5] Verifying Knowledge Base Integrity...")
    corroboration_count = count_case_corroborations(case_id_1)
    print(f"  -> Total Corroboration Count: {corroboration_count} (Expected: 3)")
    assert corroboration_count == 3, f"Expected corroboration_count = 3, got {corroboration_count}"

    # Verify links and verbatim evidence spans
    sql_links = """
        SELECT fcl.link_id, fcl.document_id, fcl.evidence_span, d.title, d.clean_text
        FROM fraud_case_links fcl
        JOIN documents d ON fcl.document_id = d.document_id
        WHERE fcl.case_id = %s;
    """
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql_links, (case_id_1,))
        links = cur.fetchall()

    print(f"  -> Total Evidence Links: {len(links)}")
    assert len(links) == 3, f"Expected 3 evidence links, found {len(links)}"

    for i, link in enumerate(links, 1):
        span = link["evidence_span"]
        clean_text = link["clean_text"]
        print(f"\n     [Link {i}] From Document: {link['title'][:50]}...")
        print(f"       Evidence Span: \"{span}\"")
        is_verbatim = validate_verbatim_evidence(span, clean_text)
        print(f"       Verbatim Match Verified: {is_verbatim}")
        assert is_verbatim, f"Evidence span is not a verbatim quote in document {link['document_id']}!"

    # Verify final case confidence and review flag
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT * FROM fraud_cases WHERE case_id = %s;", (case_id_1,))
        final_case = dict(cur.fetchone())

    print("\n[Step 6] Final Fraud Case Summary:")
    print(f"  * Case ID:        {final_case['case_id']}")
    print(f"  * Fraud Type:     {final_case['fraud_type']}")
    print(f"  * Target:         {final_case['target']}")
    print(f"  * Payment Method: {final_case['payment_method']}")
    print(f"  * Geography:      {final_case['geography']}")
    print(f"  * Confidence:     {final_case['extraction_confidence']} (Expected >= 0.85)")
    print(f"  * Needs Review:   {final_case['needs_review']} (Expected False)")

    assert final_case["extraction_confidence"] >= 0.85, f"Expected confidence >= 0.85, got {final_case['extraction_confidence']}"
    assert final_case["needs_review"] == 0 or final_case["needs_review"] is False, "Expected needs_review = False for 3 corroborated sources!"

    print("\n" + "=" * 65)
    print("SUCCESS: MILESTONE 4 'DONE WHEN' CRITERION FULLY MET!")
    print("=" * 65)


if __name__ == "__main__":
    test_milestone_4()
