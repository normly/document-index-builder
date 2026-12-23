# Building knowledge releases

A builder populates its own PostgreSQL/pgvector database and writes a signed, verified Parquet release. It never builds another container image, ingests into a consumer database or publishes data automatically. Use only authorized source inputs; synthetic inputs are the only inputs allowed in public CI.

Start with [`builds/example.json`](../../builds/example.json). Input directories may be absolute container paths or relative to the configuration file. The supported initial strategy is `source-adapters` revision `1`, with registered adapters `baua`, `dguv`, `eur-lex`. Unknown fields/strategies/models, duplicate source entries and symlinked inputs are refused. Credentials and signing keys never belong in JSON configuration.

### DGUV inputs

The `dguv` adapter reads its directory and all subdirectories. It takes PDFs whose name starts with `dguv`, with `vorschrift` and a number, or with a DGUV number such as `100-001`, which covers the portal's own download names. Byte-identical copies are read once. DGUV-Vorschriften are official works and need nothing further. Regeln, Informationen and Grundsätze are protected, and DGUV's [terms](https://publikationen.dguv.de/nutzungsbestimmungen) require prior consent and reserve text and data mining. Name the consent they rest on, or they are refused:

```json
{"adapter": "dguv", "directory": "/inputs/dguv", "permission_reference": "DGUV consent of YYYY-MM-DD"}
```

`ingest dguv` takes the same value as `--permission-reference`. The reference is recorded as the contract reference of a separate category C source. It is a statement by the operator; the code cannot check that the consent exists or what it covers. These works are stored, indexed and citable in the builder's own database, but **no release contains them**, because releases carry only freely exportable content.

One file must hold one work. A PDF that binds a Vorschrift together with a protected Regel is refused as a whole, with or without a permission; split it first. DGUV Regel 100-002 exists in versions of individual carriers, whose imprint still names the DGUV; the adapter takes the issuer from the preface. Two files with the same issuer, designation and edition but different text are not merged: the second goes to review. Durchführungsanweisungen get a designation of their own (`DGUV Vorschrift 3 DA`) and go to review, because their legal status is not established here.

Name files so that the kind is visible, for example `dguv_vorschrift_2_bgw.pdf` or `DGUV_Information_215-520_Titel.pdf`. Without a permission, a file whose name shows a protected kind is refused before it is opened. A file name narrows the designation found in the text and never replaces it.

A carrier's version of a Vorschrift is a document of its own, issued by that carrier and linked to the same edition of DGUV's model text with `ADOPTED_FROM`. Put the model text into the same or an earlier run; otherwise the link becomes a review case, which blocks a release. The date a version enters into force for a carrier is used as its edition only if the document shows no other date.

The supported initial embedding model is `intfloat/multilingual-e5-large` revision `3d7cfbdacd47fdda877c5cd8a79fbcc4f2a574f3`, dimension 1024. A different model/strategy requires a deliberate implementation and compatibility change, not just editing an identifier. Prepare model weights before runtime. Set `NORMLY_EMBEDDING_MODEL_PATH` to local weights and `HF_HUB_OFFLINE=1`; use the pinned builder image for reproducible Docling artifacts. The preparation command writes `model-identity.json`; loading checks identity and actual vector dimensions. An existing local Hugging Face snapshot is also accepted only at the exact pinned repository/revision cache path. Arbitrary unlabeled local directories are refused rather than silently called e5.

The command is:

```sh
python -m normly_core.pipeline build \
  --config builds/example.json \
  --output-directory .local/releases \
  --signing-key-file /path/to/private-signing-key.pem
```

Pass `NORMLY_DATABASE_URL` through the environment and use an empty, dedicated build database. The migration runner locates the package's `core/` directory or `NORMLY_CORE_DIR`. Never point the builder at a production or shared web application database.

Each database is claimed by a build ID and a fingerprint of configuration, input hashes and builder implementation, protected by a database advisory lock. Implementation identity includes source/image identifiers, actual package/migration source digests, Python version and an installed-package-version digest. Reusing another build's storage, changing configuration/inputs, or changing implementation is refused before old delivery hashes can be skipped. Even a developer dependency upgrade or source-only formatting change conservatively requires fresh build storage. A retry with the same inputs and implementation can reuse the same identity and idempotent deliveries. A different experiment needs a different database, not just a new output path. Consumer import markers also prevent accidental reuse.

Output versions are immutable. Existing destinations and concurrent output reservations are refused. Records failing processing or requiring identity/rights/work-merge review, skipped/corrupt PDFs, changed inputs/implementation, empty builds and failed verification do not emit a completed release. The authoritative pending-review table is checked before export; summary counters alone are insufficient. Diagnostic ingestion retains its existing review behavior. Review and resolve inputs before retrying. A crash can leave a `.VERSION.lock` directory: confirm no builder is running before manually removing that specific reservation; never delete storage broadly. A deferred narrow publication race remains if an unrelated process creates an empty destination between the final existence check and rename; do not create or reuse output destinations concurrently.

`build-provenance.json` records build/configuration/input identities, strategy/model identity and optional `NORMLY_SOURCE_COMMIT` / `NORMLY_BUILDER_IMAGE_DIGEST`. It is informational and **not authenticated** by the unchanged ADR-025 manifest. Never use this sidecar as a trust or compatibility authority. The signed manifest remains authoritative. Promotion requires a recorded image digest/source revision, verified rights/export gates, and retrieval smoke/integration checks before authorized STACKIT publication.

The `ingest SOURCE --directory PATH --docling-markdown-dir PATH` command remains for explicit local diagnostics and review. It does not emit a public release; the optional Markdown contains source text and requires the same storage permissions as the inputs. User cleanup/admin/notification commands belong to `web_app`, not this builder.
