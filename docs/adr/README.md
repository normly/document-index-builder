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

A Vorschrift is identified by issuer, designation and edition, where the issuer is DGUV for the model text and the carrier for its own version. Several editions are in force at the same time for different carriers, so a new model text does not replace a carrier's older version. `RawReference` gains an optional `target_edition`; a reference naming an edition never resolves to a different known one. For the other kinds the issuer is always DGUV, because their number identifies them whoever printed or handed out the copy.

Rejected: one source for all DGUV documents (attaches protected texts to an official-works basis), the carrier as a designation suffix (breaks lookup by designation), guessing the carrier or using the file name alone (files one carrier's law as everybody's), and dropping duplicate segments in the runner (withdrawing one delivery would remove text another still owns).

Open: a field for the date of entry into force per carrier.
