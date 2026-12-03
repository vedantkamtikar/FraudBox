# PRD: Fraud Intelligence Corpus & Knowledge Base
### (Phase 1 + Phase 2 of the Adaptive Fraud Detection Evaluation Sandbox)

**Status:** Ready for build
**Owner:** Vedant
**Scope of this PRD:** Phase 1 (collection & corpus) and Phase 2 (extraction & knowledge base) only. Scenario generation, model evaluation, and adversarial testing are explicitly out of scope and covered by a separate PRD later.

---

## 1. Problem Statement

Fraud-detection models are typically benchmarked against static historical datasets, which lag behind real-world fraud technique evolution. This project builds the foundation for a benchmark that stays current: a system that continuously monitors public sources for fraud intelligence, and turns that intelligence into a structured, evidence-linked, queryable knowledge base.

This PRD covers only the foundation — getting from "public sources" to "a fraud knowledge base you can query in natural language, with every claim traceable to its evidence." Nothing here generates synthetic transactions or evaluates any model.

---

## 2. Goals

1. Continuously and automatically discover fraud-related documents across a configurable set of public sources (regulators, law enforcement, news, research, community).
2. Preserve every collected document with full provenance — nothing is discarded, only linked or flagged.
3. Deduplicate correctly: distinguish exact duplicates, near-duplicates, and independent reports of the same real-world event, without losing distinct source articles.
4. Extract structured fraud intelligence (type, mechanism, target, indicators, geography, etc.) from relevant documents, with every extracted field traceable back to the source passage.
5. Score confidence based on source tier and corroboration, and flag low-confidence or ambiguous extractions for human review rather than silently trusting the LLM.
6. Support hybrid (semantic + structured) natural-language search over the resulting knowledge base.

## 3. Non-Goals (explicitly out of scope)

- Training or benchmarking fraud-detection models (XGBoost, LSTM, GNNs, etc.)
- Generating synthetic transaction data
- Adversarial scenario generation
- Production-grade deployment, auth, or multi-tenant concerns
- Dark-web collection or interaction with illicit infrastructure
- A finalized fraud taxonomy (Phase 1/2 clustering is provisional, not canonical)

## 4. Users

Just one for now: the project owner querying the knowledge base directly and, later, Phase 3 consuming it programmatically. No external users in this phase.

---

## 5. Tech Stack

| Layer | Choice | Notes |
|---|---|---|
| Orchestration | **LangGraph** | Pipeline modeled as a stateful DAG (fetch → filter → extract → dedup → store), not a freeform multi-agent chat. Conditional edges for discard/dedup branches; per-node retries. |
| LLM (relevance filtering + extraction) | **Gemini** (Flash for relevance filtering, Pro for extraction) | Cheap model on every document for filtering; stronger model only on documents that pass, since extraction output is what gets trusted downstream. |
| Embeddings | **BGE-M3** (self-hosted) | Multilingual, handles semantic filtering, similarity search, and dedup. No per-call cost. |
| Database | **PostgreSQL** | Structured tables: sources, documents, fraud_cases, links, collection_runs. |
| Vector search | **pgvector** | Embedding storage + similarity search, colocated with structured data for hybrid queries. |
| Object storage | **MinIO** (S3-compatible) | Raw PDFs/HTML artifacts; Postgres stores references, not blobs. |
| Search-based collection | **Serper / NewsAPI** | Query-driven discovery across news sources without per-source scrapers. |
| Feed/API collection | RSS parsers, arXiv API | Free, structured, no scraping concerns. |
| PDF/OCR | **Tesseract** (or equivalent) + a PDF text extractor | Needed because regulator PDFs (e.g. RBI circulars) are frequently scanned images, not text-layer PDFs. |
| Scheduling | **APScheduler** (or cron invoking the graph) | LangGraph itself doesn't schedule; something external triggers runs. |

---

## 6. Data Model (Phase 1 + 2)

```sql
sources (
  source_id, name, domain, category, tier, country,
  collection_method, search_query, frequency,
  enabled, last_success_at, last_attempt_at, status, last_error
)

documents (
  document_id, source_id, url, title, publisher,
  publication_date, retrieval_date, document_type, country,
  raw_content, clean_text, content_hash, embedding VECTOR,
  relevance_score, source_tier
)

fraud_cases (
  case_id, fraud_type, mechanism, target, payment_method,
  indicators JSONB, geography, occurred_date,
  extraction_confidence, needs_review BOOLEAN, schema_version,
  embedding VECTOR
)

fraud_case_links (
  case_id, document_id, evidence_span, extraction_timestamp
)

duplicate_groups (
  group_id, document_id, duplicate_type   -- exact | near | same_event
)

collection_runs (
  run_id, source_id, started_at, ended_at,
  discovered, retrieved, relevant, duplicates, new, failures, errors
)
```

Every `fraud_cases` row must have ≥1 row in `fraud_case_links` — no pattern without evidence.

---

## 7. Build Phases

This PRD splits the work into five buildable milestones. Each should be independently testable before moving to the next; don't build all five in parallel.

### Milestone 1 — Infrastructure & Source Registry
**Goal:** empty pipeline skeleton with real infrastructure, no fraud logic yet.

- Postgres schema (all tables above) + pgvector extension enabled
- MinIO bucket for raw artifacts
- Source registry populated with an initial source list (start small: 1 RSS feed, arXiv API, 1 search-based source)
- `collection_runs` logging wired up even before real collection logic exists

**Done when:** you can insert a source into the registry and see a (stubbed) run logged.

### Milestone 2 — Single-Source Vertical Slice
**Goal:** prove the full pipeline end-to-end on the simplest possible source before adding complexity.

- Collector for arXiv (cleanest API, no scraping/robots.txt concerns)
- Relevance filter node (Gemini Flash, keyword + semantic via BGE-M3)
- Text cleaning/normalization
- Store into `documents` with embedding

**Done when:** running the graph against arXiv populates `documents` with clean, embedded, relevance-scored rows and a correct `collection_runs` entry.

### Milestone 3 — Deduplication
**Goal:** correctly distinguish exact / near / same-event / distinct before extraction exists, since extraction depends on knowing what's already been seen.

- Level 1: URL dedup
- Level 2: content hash (SHA-256) dedup
- Level 3: BGE-M3 similarity + secondary signal (date proximity, entity/geography overlap) to separate "same event, different outlet" from "similar but distinct fraud"
- Concrete similarity thresholds set (tune later, but a real number now — not a placeholder)

**Done when:** feeding in 3 known-duplicate articles produces 1 corroborating group with 3 links, not 3 separate cases; feeding in 2 genuinely distinct fraud reports produces 2 separate cases.

### Milestone 4 — Extraction & Knowledge Base
**Goal:** turn relevant, deduplicated documents into structured, evidence-linked fraud patterns.

- Extraction node (Gemini Pro) against the fixed `fraud_cases` schema
- Verbatim evidence span requirement in the extraction prompt (no paraphrase-as-quote)
- Confidence scoring: concrete rubric (source tier + corroboration count → confidence level), not just a list of factors
- `needs_review` flag set when confidence is low or a dedup decision was borderline
- New documents update existing patterns (add corroboration) rather than always creating new ones

**Done when:** a known fraud event covered by 3 sources produces 1 `fraud_cases` row with `corroboration_count = 3`, correct evidence links, and a sensible confidence level.

### Milestone 5 — Remaining Sources, Scheduling, Retrieval
**Goal:** scale out and make the knowledge base actually usable.

- Add RSS sources
- Add Serper/NewsAPI search-based collection (highest noise — deliberately last)
- Per-tier volume cap for low-tier sources (e.g. Reddit) so they don't flood the corpus
- OCR path for scanned regulator PDFs
- Scheduler wired to run the graph on each source's configured frequency
- Hybrid search: semantic (BGE-M3) + structured filters (fraud_type, geography, date, source_tier) over `fraud_cases`

**Done when:** a natural-language query like "UPI QR fraud reported in India in the last 3 months, tier S or A" returns correct, evidence-linked results without manually checking any source website.

---

## 8. Success Criteria (Phase 1 + 2 combined)

1. Every stored fraud pattern traces to ≥1 real document with a verbatim evidence span.
2. Three independent articles about the same real event collapse into one corroborated pattern, not three.
3. Two similar-but-distinct fraud mechanisms remain separate patterns.
4. Low-confidence or ambiguous extractions are flagged, not silently trusted.
5. A new fraud type (unseen attribute) doesn't break the schema.
6. Natural-language + structured hybrid queries return correct, evidence-backed results.
7. Collection failures are logged and visible, never silent.

## 9. Open Parameters to Tune During Build

These are intentionally left as "set something reasonable, tune later" rather than blocking the PRD:
- Exact similarity thresholds for near-duplicate vs. same-event vs. distinct
- Confidence rubric weights
- Per-tier source volume caps
- Relevance filter keyword list (starting set, expected to grow)
