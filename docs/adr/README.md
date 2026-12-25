# Architecture decisions

## DI-001 — Independently released knowledge service

Status: accepted by the user's implementation request (2026-11-11).

`document_index` owns ingestion, the knowledge database and retrieval API. Build the builder and retrieval images independently of `web_app`; distribute populated knowledge as signed ADR-025 Parquet releases in STACKIT Object Storage. PostgreSQL stays a separate persistent service. No nested container builder and no data in public images.

Preserve existing `/v1` semantics and publish its OpenAPI contract. Consumers depend only on HTTP, not `normly_core` or knowledge SQL. Preserve ADR-006 repositories, ADR-025 exchange/rights/signatures and ADR-026 withdrawals. New knowledge-only migrations target empty databases, not the old combined application schema.

This supersedes ADR-023's single shared workspace/version for components extracted here. The coordinated `web_app` change must amend ADR-023, ADR-025/026's colocated-user assumptions, REQ-BUILD-002, REQ-GIT-001/005, registry references and architecture/deployment documentation. Original decision numbers remain owned by `web_app`; this index does not renumber them.

Rejected: embedding corpus in a database image (REQ-DIST-004 conflict), ingestion in consumer runtime (heavy/coupled), shared user/knowledge SQL (violates ownership).

## DI-002 — Data-driven real-PDF extraction tests

Status: accepted by the user's implementation request (2026-11-17).

Real-PDF extraction checks use one standard-family-agnostic local test harness. Private JSON annotation files identify the adapter family and its constructor options, exact source PDF, and selected or complete expected adapter outputs. A small explicit registry maps family keys to the existing adapters; shared assertions compare annotated Docling properties, records, sections, references, and anchor assignments. Real PDFs and source-derived text remain private and opt-in; CI uses synthetic fixtures only. Annotations derived from parser output remain drafts until human PDF validation.

Rejected: one test module per standard family (duplicates common checks and drifts as families are added), implicit plugin discovery (adds unnecessary indirection for the current adapter set), LLM pass/fail (non-deterministic), and full-document snapshots (brittle and broader than the reviewed expectations).

## DI-003 — DGUV document kinds, carriers and permissions

Status: proposed (2026-12-22), for review with the adapter change.

DGUV-Vorschriften stay category A. Regeln, Informationen and Grundsätze move to a separate category C source and are processed only under a permission reference named by the operator. Without one they are refused, before extraction where the file name shows the kind. They are never exported freely.

A Vorschrift is identified by issuer, designation and edition, where the issuer is DGUV for the model text and the carrier for its own version. Several editions are in force at the same time for different carriers, so a new model text does not replace a carrier's older version. `RawReference` gains an optional `target_edition`; a reference naming an edition never resolves to a different known one. For the other kinds the issuer is always DGUV, because their number identifies them whoever printed or handed out the copy. The exception is DGUV Regel 100-002, which explains Vorschrift 2: carriers complete DGUV's model text and issue it themselves, while the imprint still names the DGUV. Its issuer is read from the preface, and an unclear one goes to review. No other such publication is known, but this rests on samples.

Rejected: one source for all DGUV documents (attaches protected texts to an official-works basis), the carrier as a designation suffix (breaks lookup by designation), guessing the carrier or using the file name alone (files one carrier's law as everybody's), and dropping duplicate segments in the runner (withdrawing one delivery would remove text another still owns).

Open: a field for the date of entry into force per carrier.

## DI-004 — Several embeddings per segment

Status: accepted by the user's implementation request (2026-12-23).

The embedding model reads 512 tokens and drops the rest, so the end of a long section could not be found. A section stays one segment, the unit that is cited, and gets one embedding per passage. Passages follow the document's own structure. The embedding row records which part of the segment text it stands for. A search ranks a segment by its best passage and returns it once. The rules are described in [ingestion data flow](../guide/ingestion-data-flow.md#passages).

The exchange schema version rises to 2, because a consumer that expects one embedding per segment would misread such a release. Releases of version 1 are refused, so knowledge has to be built and released again.

Rejected: smaller segments (a citation would point to a fragment, and all segment references would change), a fixed window with overlap (cuts through rules and table rows), averaging the passage vectors (blurs exactly the detail that was lost), and a model with a longer input (changes the model for every consumer and still blurs long sections).

## DI-005 — Passage search over HTTP

Status: accepted by the user's implementation request (2026-12-25).

`GET /v1/passages/search` offers the similarity search over segments to `web_app`, whose chat otherwise needs direct access to the knowledge database. It returns whole segments with the matching part marked, only where the text may be cited, and a similarity per result. The similarity threshold has a measured default and can be set per request, because no value separates related from unrelated questions cleanly.

Rejected: passages as results of `/v1/documents/search` (it groups editions by work and has another response shape), returning only the matching part (the segment is the unit that is cited), and a fixed threshold (too high for English questions or useless for German ones).
