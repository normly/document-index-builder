# Extraction verification record

This is a local synthetic verification record, not a production deployment or
registry publication. The extraction source is `web-app-local_dev_tooling` at
`41a3ce276505f2edd11bdb5ad0db1ae85acbed64`; its unrelated untracked
`.github/dependabot.yml` was preserved. `web_app` product code and live databases
were not modified.

## Evidence

- Ran all 43 legacy migrations in disposable PostgreSQL/pgvector and compared
  the 14 extracted baseline tables with the new baseline: column types/defaults,
  checks, unique constraints, foreign keys and indexes matched. Preserved six
  migration-only server defaults and `segment.text`'s SQL `TEXT` type that the
  old ORM did not fully describe. New build identity is a separate migration.
- Generated an export using the **original** exporter and synthetic rows,
  verified it using the extracted verifier, and imported it into a fresh
  knowledge-only database with the same document UUID.
- Ran the complete package/developer/lifecycle suite with cached pinned e5 and
  Docling models, offline: **516 passed** after the review fixes. The three image-only cases are
  deliberately opt-in in the ordinary suite and were run separately:
  **3 passed**. The suite reports upstream Starlette/AnyIO and Docling/Pydantic
  deprecation warnings (78 in the final source-suite run); they were not hidden as successful real-source checks.
- Built both runtime images locally and inspected actual contents: non-root,
  prepared offline weights, full license text, no source PDFs/private inputs,
  and no importable Docling in retrieval.
- Ran `tests/container_smoke.py`: single-PDF container inspection with four
  output files and host ownership; two isolated build configurations producing
  signed releases; fresh consumer import and ready API; document search and
  three parsed segments; explicit update; rejected bad signature preserving
  the active release; restart preservation. Only the rehearsal's newly created
  unique Docker projects/volumes were removed.
- OpenAPI equality and intentional-schema-drift rejection passed. Compared
  the original `/v1` operations and components with the extracted schema;
  `/v1` remains unchanged. License metadata is corrected to AGPL, and readiness
  is an additive route with an explicitly modeled 503 response.
- Bash syntax and workflow YAML parsing passed. The release bake definition
  resolves both repository-specific registry namespaces and provenance/SBOM
  attestations without publishing.

See [releasing](guide/releasing.md) for repeatable commands and
[`tests/container_smoke.py`](../tests/container_smoke.py) for the container
rehearsal. Use prepared models, not implicit runtime downloads. Final branch
review and any subsequent fix verification are recorded in Git history.

## Whole-branch review

A fresh read-only review identified three Important issues, each reproduced by
a failing test and corrected:

1. Restrict the shared Docling converter to PDF, preventing authorized/hash-matched
   HTML or images from entering alternative pipelines with unrelated defaults.
2. Check the authoritative pending identity/work-review table before export,
   rather than relying only on the runner's summary counter. Legacy diagnostic
   ingestion retains its existing counter behavior.
3. Bind reusable storage to actual implementation identity: source/image IDs,
   package/migration source digests, installed package versions and Python version.
   Pin the resolved builder image ID for a job, not a mutable tag. This prevents
   old delivery hashes from hiding implementation changes while provenance
   advertises a newer builder.

The complete suite passed after these fixes. The locally rebuilt images carry
code revision `99af4eeecbc582dad2f654896656cd0567e46cb8`:

| Image | Local image ID (not a published registry manifest digest) |
|---|---|
| Builder | `sha256:215d408baec465875a245d477143297f6d631cb7eaba1a54fbba845b9b98bc77` |
| Retrieval | `sha256:ae23ca967adea6cf4bf5d5e82649909819d0896de818c803559d8ef7472218e3` |

Against these post-review images, the three image-boundary tests passed and the
complete shipped container rehearsal passed again: inspection/ownership, both
implementation-bound signed builds, fresh consumer retrieval, explicit update,
bad-signature preservation and restart. This also exercises the real resolved
image-ID selection and implementation fingerprint during actual model loading.

One minor finding is deferred: existence checks followed by directory rename
are not atomically no-replace. A concurrently created **empty** destination can
be replaced in that narrow interval. Existing nonempty output is protected;
ordinary sequential reruns refuse any existing destination. The guides warn
against concurrent destination creation. This is not a claim of general loss
of populated output.

## Deliberate boundaries and outstanding external checks

- The earlier verification run did not access a real/private corpus or publisher
  canary. Its synthetic Docling and embedding checks validate wiring, not
  comprehensive extraction/retrieval quality for production sources.
- The VS Code task definitions and their exact terminal wrappers were tested;
  the graphical editor/Markdown preview was not exercised in this headless
  session.
- GitHub workflows were authored and checked locally, not pushed/executed.
  Actual registry publication, OIDC signatures, SBOM/provenance uploads and
  release assets still require an authorized CI run.
- User-data migrations, new passage/batch/notification contracts and production
  rollback remain gated by the separate `web_app` cutover design. Fresh isolated
  experimental databases do not promise identical UUIDs across rebuilds;
  export/import preserves a build's identifiers and retains missing IDs as
  tombstones.
- Knowledge signing keys used by tests were ephemeral and synthetic. No real
  signing ceremony, corpus publication, production key management or encrypted
  infrastructure setup was performed by this change.

## Local real-PDF check result

The family-neutral real-PDF test procedure is documented in the
[verification guide](guide/verification.md), with annotation rules in the
private [`web-app-raw-data/EXTRACTION_TESTS.md`](../web-app-raw-data/EXTRACTION_TESTS.md).
Real-PDF assertions are opt-in and are not CI inputs. The test oracle is
annotated JSON, not an LLM; default CI continues to use synthetic inputs only.
The current BAuA TRGS-401 expectations remain a draft copied from an existing
Docling Markdown parse and cannot serve as ground truth until checked against
the rendered PDF.

### Current local test status — 2026-11-17

- Annotation JSON shape: **1 passed** with opt-in; the four annotation/extraction
  tests **skip** without opt-in.
- Explicit opt-in against the current TRGS-401 `draft`: **1 validation-guard
  failure, 2 extraction tests skipped**. The source PDF was not read or parsed;
  no annotation was marked verified.
- Focused registry, annotation, real-PDF gating, adapter, and Docling regression
  tests: **96 passed, 4 skipped** (57 upstream deprecation warnings).
- Full suite: **499 passed, 8 skipped, 29 failed**. The failures trace to the
  missing prepared local embedding model (`a prepared local embedding model
  directory is required`); no model was downloaded for this run.

## DGUV adapter — 2026-12-22

Run in a workspace without the prepared Docling and embedding models. PostgreSQL 16 with pgvector was real and local. Text extraction and embeddings were replaced by throwaway stand-ins outside the repository.

- New `test_dguv_document_kinds.py`: **53 passed**. Its documents are invented and enter as Docling items.
- Pipeline and graph suites: **380 passed, 5 skipped, 35 failed**. The same 35 tests fail without this change in that workspace; they need the models or real table extraction.
- Exchange and migration suites: **99 passed**. API and repository suites: **70 passed, 3 skipped**.
- **Not run:** any test with the real Docling or embedding model, and any real DGUV document. Both are outstanding before the adapter can be called verified.

## DGUV adapter with real models and documents — 2026-12-23

Locked environment (`uv sync --locked`, Python 3.12), pinned Docling and e5 weights, CPU only.

- Full suite before the changes below: **585 passed, 7 skipped**. The 35 failures noted on 2026-12-22 came from the missing models.
- Both images built; image boundaries **3 passed**; `tests/container_smoke.py` passed (two signed releases, import, search, update, refused bad signature). The builds used a base image with this environment's proxy certificate.
- Real ingestion of the DGUV files in the private raw-data repository: 18 distinct files, 0 failed. 15 Vorschriften stored with 342 embedded segments, including eight carrier versions. Refused without text: one Regel, one Durchführungsanweisung, one PDF binding a Vorschrift with a Regel.
- That run exposed and now covers: table rows missing from the text, carriers named only in the imprint, a reprinted law cited as the Vorschrift's own paragraphs, designations printed inside the cover picture, portal file names and subdirectories.
- Found in that run: segments were embedded whole, but the model reads 512 tokens. 68 of 342 segments are longer; about 36 % of all tokens reach a vector. This concerned every adapter and is resolved by the passages below.
- **Not checked by a person:** the extracted headings and tables against the rendered PDFs. No protected publication was processed.

## Passages for long sections — 2026-12-23

Same environment, real Docling and e5 weights. 15 Vorschriften with 342 segments; the split gives 878 embeddings, at most 54 for one segment.

| Search over these segments | One vector per segment | Passages |
| --- | --- | --- |
| 30 questions, right segment first | 63 % | 87 % |
| 30 questions, right segment in the first five | 87 % | 100 % |
| 221 phrases from beyond the model's limit, right segment in the first five | 20 % | 74 % |

- The passage figures for the 30 questions come from the repository search on the ingested database. All other figures were computed in memory from the same texts; there the first row gives 90 %. The index returned the same results as an exact search.
- Naming the origin in front of short sections as well, not only in front of parts, raised the first row from 83 % to 90 % in memory, so it is done for all.
- The questions were written, and their expected sections chosen, by the author of the change. They compare the two versions; they are not an independent measure of quality. Only DGUV-Vorschriften were measured.
- Full suite: **651 passed, 7 skipped, 1 failed**. The failing readiness test named exchange version 1; after correcting it and simplifying one query, the API readiness and graph suites passed (**163 passed**). The full suite was not repeated.
- Both images rebuilt; image boundaries **3 passed**; `tests/container_smoke.py` passed.
- **Not checked:** DGUV Regel 100-002. Its carrier detection was tested with invented text only, because no permission for the protected Regeln is on record.

## Passage search endpoint — 2026-12-25

Same environment, real Docling and e5 weights, 15 ingested Vorschriften with 878 embeddings.

- Full suite: **667 passed, 7 skipped**. The API matches the reviewed contract.
- 30 questions through `GET /v1/passages/search`: right segment first in **87 %**, among the first five in **100 %**, the same as the repository search. Median response 0.22 s on CPU, in process.
- Similarity of the best passage: 54 German questions on the subject 0.80–0.91, 12 English ones 0.78–0.82, 32 unrelated questions 0.72–0.83. No value separates them; the default of 0.78 keeps all of the former and removes 12 of the 32. The abbreviation "Sibe" alone scored 0.77 and finds nothing. All questions were written by the author of the change.
- Both images rebuilt; image boundaries **3 passed**; `tests/container_smoke.py` passed, now including a passage search in the consumer container.
