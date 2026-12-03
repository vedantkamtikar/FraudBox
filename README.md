# FraudBox // Fraud Intelligence Corpus & Knowledge Base

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![LangGraph](https://img.shields.io/badge/orchestration-LangGraph-orange.svg)](https://github.com/langchain-ai/langgraph)
[![Embeddings](https://img.shields.io/badge/embeddings-BAAI%2Fbge--m3-purple.svg)](https://huggingface.co/BAAI/bge-m3)
[![LLM Extraction](https://img.shields.io/badge/LLM-Gemini%20Flash%20%7C%20Pro-green.svg)](https://ai.google.dev/)
[![Status](https://img.shields.io/badge/status-Phase%201%20%26%202%20Verified-brightgreen.svg)]()

> **Phase 1 (Collection & Corpus) & Phase 2 (Extraction & Knowledge Base) of the Adaptive Fraud Detection Evaluation Sandbox.**

Fraud-detection models are traditionally benchmarked against static historical datasets (e.g. Kaggle credit card dumps), which lag months or years behind real-world attacker techniques. **FraudBox** solves this by continuously monitoring global threat intelligence sources, deduplicating multi-source reporting, and extracting structured, evidence-linked fraud patterns into a queryable knowledge base where **every claim is character-for-character traceable to its verbatim source passage**.

---

## Architecture Overview

```
[77 Public Threat Sources] ──> arXiv API / RSS Feeds / Serper Search / PDF OCR
                                           │
                                           ▼
                             [LangGraph Collection DAG]
                                           │
                  ┌────────────────────────┴────────────────────────┐
                  ▼                                                 ▼
            Text Cleaning                                     Relevance Node
         (SHA-256 Hash / Scrub)                         (Gemini Flash + Heuristics)
                  │                                                 │
                  └────────────────────────┬────────────────────────┘
                                           ▼
                            [BAAI/bge-m3 Dense Embeddings]
                            (1024-dim vectors on GPU/CUDA)
                                           │
                                           ▼
                            [3-Level Deduplication Engine]
                 L1: Exact URL  ──>  L2: Content Hash  ──>  L3: Vector Cosine
                                           │
                                           ▼
                           [Structured Knowledge Extractor]
                              (Gemini 3.5 / Gemini 3.8)
                          Strict Verbatim Evidence Checking
                                           │
                                           ▼
                            [Confidence & Corroboration]
                        Tier Rubric (S/A/B/C) + Multi-Source Merge
                                           │
                                           ▼
                              [Dual-Storage Database Layer]
                          PostgreSQL (pgvector) / Local SQLite WAL
                                           │
                  ┌────────────────────────┴────────────────────────┐
                  ▼                                                 ▼
           [Hybrid Retrieval]                            [Enterprise Terminal UI]
      (Semantic Vector + SQL Filters)                     (Bloomberg/Datadog-Style)
```

---

## Key Features

1. **77-Feed Source Registry across 4 Trust Tiers:**
   - **Tier S (Regulators & Law Enforcement):** RBI, FTC, FBI IC3, SEC, CFPB.
   - **Tier A (Academic & Investigative):** arXiv (`cs.CR`), KrebsOnSecurity, BleepingComputer.
   - **Tier B (News & Aggregators):** Reuters, Financial Times, Serper query stream.
   - **Tier C (Community & Practitioner):** Reddit FinTech forums with rate caps.

2. **3-Level Deduplication Engine:**
   - **Level 1 (Exact URL):** Instant match on known URLs.
   - **Level 2 (Content Hash):** Identifies identical press releases via SHA-256.
   - **Level 3 (Semantic & Proximity):** Compares BGE-M3 cosine similarity (>0.85) plus secondary entity overlap (monetary amounts, bank names, dates) to separate *"same event reported by different outlets"* from *"similar but distinct attacks"*.

3. **Structured Extraction with Verbatim Quote Enforcement:**
   - Extracts structured schema: `fraud_type`, `mechanism`, `target`, `payment_method`, `indicators`, and `geography`.
   - **Zero Hallucination Rule:** Extractions are verified with `validate_verbatim_evidence()`; an extraction is only stored if its evidence quote exists verbatim in the source text.

4. **Tier & Corroboration Confidence Rubric:**
   - Base score determined by source tier (Tier S: `0.90`, Tier A: `0.80`, Tier B: `0.65`).
   - Corroboration from independent outlets boosts confidence (`+0.10` per source up to `1.0`).
   - If confidence is `< 0.75` or deduplication is borderline, FraudBox flags `needs_review = True` for human verification.

5. **Natural Language Hybrid Retrieval:**
   - Executes queries like:  
     `"UPI QR fraud reported in India in the last 3 months, tier S or A"`
   - Automatically decomposes queries into semantic vectors (`UPI QR fraud`) and structured SQL filters (`geography = 'India'`, `tiers = ['S', 'A']`, `cutoff = 90 days`).

6. **High-Density Enterprise Web Terminal:**
   - Bloomberg/Datadog-inspired Swiss design UI running at `http://127.0.0.1:8000`.
   - Monochromatic grayscale (`#09090B`), tabular monospace numbers, sortable cases matrix, and slide-out verbatim evidence drawer.

---

## Directory Structure

```text
FraudBox/
├── data/
│   ├── fraudbox.db               # Resilient local SQLite database (WAL mode)
│   └── sources.json              # 77 categorized threat intelligence sources
├── db/
│   └── schema.sql                # PostgreSQL + pgvector schema definition
├── scripts/
│   ├── import_all_sources.py     # Batch import sources into the database
│   └── search_cli.py             # Interactive terminal search CLI
├── src/
│   ├── api.py                    # FastAPI server for the enterprise dashboard
│   ├── config.py                 # Pydantic environment configuration
│   ├── db.py                     # Resilient DB manager (PostgreSQL / SQLite fallback)
│   ├── embeddings.py             # BAAI/bge-m3 dense 1024-dim embedding engine
│   ├── scheduler.py              # APScheduler background polling daemon
│   ├── storage.py                # Artifact storage (MinIO / local disk fallback)
│   ├── collectors/               # Source collectors (arXiv, RSS, Serper, PDF OCR)
│   ├── dedup/                    # 3-level deduplication engine and signals
│   ├── extraction/               # Gemini extraction, schemas, and confidence rubric
│   ├── pipeline/                 # Stateful LangGraph DAG and processing nodes
│   └── retrieval/                # Natural language hybrid search engine
├── static/
│   └── index.html                # High-density Swiss enterprise dashboard SPA
├── tests/
│   ├── verify_milestone_1.py     # Milestone 1: Schema, registry, and storage
│   ├── verify_milestone_2.py     # Milestone 2: arXiv single-source vertical slice
│   ├── verify_milestone_3.py     # Milestone 3: 3-tier deduplication engine
│   ├── verify_milestone_4.py     # Milestone 4: Knowledge base & verbatim extraction
│   └── verify_milestone_5.py     # Milestone 5: Scheduling, volume caps, & hybrid search
├── .env                          # Local environment variables and API keys
├── docker-compose.yml            # PostgreSQL (pgvector) and MinIO services
├── fraud-intel-prd.md            # Comprehensive system PRD
└── requirements.txt              # Python dependencies
```

---

## Installation & Setup

### 1. Prerequisites
- **Python 3.11+**
- **CUDA-compatible GPU** (Optional, for acceleration; runs on CPU automatically)
- **Virtual Environment:** Recommended to use `uv` or standard venv (`aiml_env`).

### 2. Install Dependencies
```powershell
pip install -r requirements.txt
```

### 3. Environment Configuration
Create or update [`.env`](file:///.env) in the project root:

```env
# Database Configuration (Defaults to SQLite fallback if Postgres is offline)
POSTGRES_USER=fraudbox
POSTGRES_PASSWORD=fraudbox_secret
POSTGRES_DB=fraudbox
POSTGRES_HOST=localhost
POSTGRES_PORT=5433

# MinIO Storage (Defaults to local disk fallback if offline)
MINIO_ENDPOINT=localhost:9000
MINIO_ROOT_USER=minioadmin
MINIO_ROOT_PASSWORD=minioadmin
MINIO_SECURE=false
MINIO_BUCKET=fraud-artifacts

# Gemini API Configuration (For LLM extraction & filtering)
GEMINI_API_KEY="your-gemini-api-key"
GEMINI_MODEL="gemini-3.5-flash-lite"
MOCK_LLM=false

# Search Collector (For news discovery)
SERPER_API_KEY="your-serper-api-key"
```

---

## Running FraudBox

### 1. Launch the Enterprise Web Terminal
Start the high-density FastAPI dashboard:

```powershell
python -m uvicorn src.api:app --host 127.0.0.1 --port 8000 --reload
```
Open your browser to:
- **Terminal UI:** [http://127.0.0.1:8000/](http://127.0.0.1:8000/)
- **Interactive OpenAPI Docs:** [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

### 2. Querying the Knowledge Base
Run hybrid natural-language queries directly in Python:

```python
from src.retrieval.search import hybrid_search_fraud_cases

results = hybrid_search_fraud_cases(
    "UPI QR fraud reported in India in the last 3 months, tier S or A",
    limit=5
)

for r in results:
    print(f"[{r['fraud_type']}] {r['mechanism']}")
    print(f"Evidence: \"{r['evidence_links'][0]['evidence_span']}\"")
```

### 3. Batch Ingesting Sources
To populate the registry with the complete catalog of 77 sources:

```powershell
python scripts/import_all_sources.py
```

### 4. Background Scheduling Daemon
To start continuous polling according to source frequencies (e.g. 6h for regulators, 24h for news):

```powershell
python src/scheduler.py
```

---

## Verification Test Suite

Every milestone from the PRD has an independent, deterministic verification script:

```powershell
# Milestone 1: Database Schema & Source Registry
python tests/verify_milestone_1.py

# Milestone 2: arXiv Ingestion & BGE-M3 Dense Embeddings
python tests/verify_milestone_2.py

# Milestone 3: 3-Tier Deduplication (Exact/Near/Same-Event)
python tests/verify_milestone_3.py

# Milestone 4: Structured Extraction & Verbatim Evidence Links
python tests/verify_milestone_4.py

# Milestone 5: Full Hybrid Retrieval & Target PRD Query
python tests/verify_milestone_5.py
```

---

## Roadmap: What's Next

This repository completes **Phase 1 & Phase 2** of the Adaptive Fraud Detection Evaluation Sandbox. The remaining roadmap consists of:

- **Phase 3 — Synthetic Transaction Generation:** Ingesting structured fraud topologies from the knowledge base to synthesize realistic transaction streams and customer graphs.
- **Phase 4 — Model Evaluation Sandbox:** Benchmarking ML detection models (XGBoost, LightGBM, Graph Neural Networks) against the generated fraud scenarios.
- **Phase 5 — Adversarial Testing:** Evaluating model resilience against emerging fraud techniques before they appear in historical training sets.

---

## License

Internal proprietary research — Adaptive Fraud Detection Evaluation Sandbox.
