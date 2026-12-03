import json
from fastapi.testclient import TestClient

from src.api import app
from src.collectors.web_article import extract_clean_article_from_html
from src.db import get_db_cursor
from src.dedup.manager import find_top_k_similar_documents
from src.extraction.manager import process_document_into_knowledge_base
from src.extraction.taxonomy import classify_canonical_category, extract_iocs
from src.registry import register_source


def test_html_article_extraction_strips_boilerplate():
    html = """
    <html>
      <head><meta property="article:published_time" content="2026-11-28T09:15:00Z"/></head>
      <body>
        <nav>Home | Menu | Login</nav>
        <article>
          <p>Investigators warned retailers about counterfeit UPI QR sticker fraud in Mumbai markets.</p>
          <p>Attackers replace legitimate merchant decals to siphon instant payments into mule accounts via malicious handles like fraudster@ybl.</p>
        </article>
        <script>console.log("tracking")</script>
      </body>
    </html>
    """
    parsed = extract_clean_article_from_html(html)
    assert parsed["published_date"] == "2026-11-28T09:15:00Z"
    assert "counterfeit UPI QR sticker fraud" in parsed["text"]
    assert "Home | Menu" not in parsed["text"]
    assert "tracking" not in parsed["text"]


def test_taxonomy_iocs_and_full_corpus_dedup():
    cat = classify_canonical_category(
        "UPI QR Overlay Fraud",
        "Fake QR decal placed over store counter",
        "UPI Payment",
        ["fraudster@ybl", "AnyDesk remote access"],
    )
    assert cat == "Authorized Push Payment / QR Fraud"

    trading_cat = classify_canonical_category(
        "Algorithmic Wash Trading & Pump and Dump",
        "Coordinated fake trading app and insider trading tips via WhatsApp",
        "Brokerage / Trading Account",
        ["SEBI", "Zerodha"],
    )
    assert trading_cat == "Securities & Market Manipulation"

    iocs = extract_iocs(
        "Scam linked to https://evil-pay.xyz/login, handle badactor@ybl, AnyDesk, and PayNova.",
        ["0x1234567890abcdef1234567890abcdef12345678"],
    )
    assert "badactor@ybl" in iocs["upi_handles"]
    assert "anydesk" in iocs["malware_families"]
    assert "PAYNOVA" in iocs["impersonated_brands"]
    assert "0x1234567890abcdef1234567890abcdef12345678" in iocs["crypto_wallets"]

    # Seed > 205 docs (past old limit=200 cutoff) and confirm top-k still finds oldest doc
    with get_db_cursor(commit=True) as cur:
        for i in range(205):
            vec = [1.0 if i == 0 else 0.0, 0.0 if i == 0 else 1.0, 0.0, 0.0]
            cur.execute(
                """
                INSERT INTO documents (document_id, url, title, clean_text, content_hash, embedding, retrieval_date)
                VALUES (%s, %s, %s, %s, %s, %s, %s);
                """,
                (
                    f"doc-{i}",
                    f"https://example.org/{i}",
                    f"Title {i}",
                    f"Body {i}",
                    f"hash-{i}",
                    json.dumps(vec),
                    f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z",
                ),
            )

    cands, _ = find_top_k_similar_documents(
        {"url": "https://new.org/x", "content_hash": "new-hash", "embedding": [1.0, 0.0, 0.0, 0.0]},
        k=5,
    )
    assert len(cands) == 5
    assert cands[0]["document_id"] == "doc-0"


def test_curation_sources_alerts_and_scenarios_api():
    client = TestClient(app)

    src = register_source(
        name="Test Tier S Regulator",
        category="regulator",
        tier="S",
        collection_method="rss",
        search_query="https://rbi.org.in/rss.xml",
    )
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO documents (document_id, source_id, url, title, publisher, publication_date, clean_text, content_hash, embedding, source_tier)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
            """,
            (
                "doc-tier-s",
                src["source_id"],
                "https://rbi.org.in/alert-1",
                "RBI UPI Fraud Alert",
                "Reserve Bank of India",
                "2026-12-01T10:00:00Z",
                "RBI warned about UPI mandate phishing scam via evil@ybl in Mumbai.",
                "hash-tier-s",
                json.dumps([0.5] * 8),
                "S",
            ),
        )
        cur.execute(
            """
            INSERT INTO duplicate_groups (id, group_id, document_id, duplicate_type)
            VALUES ('dg1', 'grp-1', 'doc-tier-s', 'primary');
            """
        )

    case_id, created = process_document_into_knowledge_base(
        document={
            "document_id": "doc-tier-s",
            "title": "RBI UPI Fraud Alert",
            "clean_text": "RBI warned about UPI mandate phishing scam via evil@ybl in Mumbai.",
            "publication_date": "2026-12-01T10:00:00Z",
            "country": "India",
        },
        group_id="grp-1",
        source_tier="S",
    )
    assert created["occurred_date"] == "2026-12-01"

    alerts_res = client.get("/api/alerts").json()
    assert alerts_res["total"] >= 1
    assert alerts_res["alerts"][0]["rule_name"] == "TIER_S_NOVEL_THREAT"

    # Curate case via PATCH
    patch_res = client.patch(f"/api/cases/{case_id}", json={"geography": "India - Maharashtra", "occurred_date": "2026-11-30"})
    assert patch_res.status_code == 200
    assert patch_res.json()["geography"] == "India - Maharashtra"
    assert patch_res.json()["occurred_date"] == "2026-11-30"

    # Generate Phase 3 synthetic scenario
    sc_res = client.post("/api/scenarios/generate", json={"case_id": case_id, "difficulty": "hard"})
    assert sc_res.status_code == 200
    assert sc_res.json()["case_id"] == case_id
    assert len(sc_res.json()["scenario_payload"]["simulated_steps"]) >= 3

    # Create and toggle custom source
    new_src_res = client.post("/api/sources", json={"name": "Custom CERT", "search_query": "https://cert.org/rss", "tier": "A", "collection_method": "rss"})
    assert new_src_res.status_code == 200
    custom_id = new_src_res.json()["source"]["source_id"]
    tog_res = client.patch(f"/api/sources/{custom_id}", json={"enabled": False})
    assert tog_res.status_code == 200
    assert tog_res.json()["source"]["enabled"] in (0, False)

    # Dismiss case via DELETE
    del_res = client.delete(f"/api/cases/{case_id}")
    assert del_res.status_code == 200
    assert client.get(f"/api/cases/{case_id}").status_code == 404
