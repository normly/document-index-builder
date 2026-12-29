# Building on a private STACKIT server

The complete set of source files lives on STACKIT only. A server there fetches it, builds and signs a release, uploads the release and deletes its copies. Nothing here publishes a release.

```text
 private Git repository         private bucket: sources
 sources.toml (names, hashes)   sha256/<hash>.pdf
            |                              |
            +----------- server -----------+
                           |  scripts/run-knowledge-build
                           |  fetch > check hashes > check image signature
                           |  > build offline > sign > upload > delete copies
                           v
                private bucket: releases        public bucket
                kb/<version>/  -- a person approves -->  kb/<version>/
```

## The source manifest

`sources.toml` belongs in a private repository, because it shows which works are held. It contains no source text. [`scripts/source-manifest`](../../scripts/source-manifest) checks it and refuses the whole file if one entry is wrong.

```toml
format = 1

[[source]]
file = "baua_trgs_001.pdf"        # name the adapter recognises
sha256 = "<64 hex digits>"        # names the object in the bucket
adapter = "baua"                  # baua, dguv or eur-lex
origin = "https://example.org/original.pdf"
retrieved = 2026-10-28
rights = "official-work"          # or "licensed"
rights_reference = "§ 5 UrhG"     # why it may be used
# valid_until = 2027-12-31        # optional, end of a licence
# note = "..."                    # optional
```

- Git records which files made up which release. A new edition is a new hash, so nothing in the bucket is overwritten.
- `licensed` files can be stored and tracked. A build leaves them out, because a release holds freely exportable texts only.
- `rights` decides only which files are fetched. The export gate of the builder still classifies every text itself.
- After `valid_until` the check fails until the entry is removed. The file in the bucket has to be deleted as well, including older versions of the object.

```sh
scripts/source-manifest add sources.toml Downloaded.pdf --name baua_trgs_001.pdf \
  --adapter baua --origin https://example.org/original.pdf \
  --rights official-work --rights-reference "§ 5 UrhG"
scripts/source-manifest check sources.toml
scripts/source-manifest upload sources.toml ./downloads stackit:SOURCES_BUCKET
```

`upload` finds listed files by content, whatever their names, and reports those it did not find.

## Access

Give the service account of the server these rights through bucket policies, and no others:

| Bucket | Allowed | Reason |
|---|---|---|
| sources | `s3:ListBucket`, `s3:GetObject` | A build cannot change or delete sources |
| releases | `s3:ListBucket`, `s3:GetObject`, `s3:PutObject` | Deny `s3:PutOverwriteObject`: a release stays as it was signed |

The server needs `docker` with the compose plugin, `rclone`, `cosign`, `curl` and Python 3.11 or newer. It needs outgoing connections to Object Storage, `ghcr.io` and the Sigstore services, and Docker Hub for PostgreSQL. It needs incoming SSH from the operator only.

## A run

```sh
export NORMLY_SOURCES_REMOTE=stackit:SOURCES_BUCKET
export NORMLY_RELEASES_REMOTE=stackit:RELEASES_BUCKET
export NORMLY_SERVICE_ACCOUNT=<mail of the attached service account>
export NORMLY_BUILDER_VERSION=<X.Y.Z>
scripts/run-knowledge-build sources.toml 2026.12.1 /path/to/signing-key.pem
```

- Use the scripts of the same release tag as `NORMLY_BUILDER_VERSION`.
- Keys for Object Storage come from the metadata service, live 48 hours and never reach a container. If the first request ever is refused, wait a minute and try again.
- The builder runs by the digest whose signature was checked, in a network without a way out.
- The signed manifest of the release records the SHA-256 of `sources.toml` as `source_manifest_sha256`. `sha256sum` on a version from Git shows whether it is the one.
- The working directory and the build database are removed after every run, and before the next one if the server was cut off. Deallocate the server afterwards: a server that is only stopped still costs money.
- An interrupted upload leaves a version without `manifest.json`. It is unusable. Use the next version number.

`NORMLY_REHEARSAL=1` with `NORMLY_BUILDER_IMAGE` runs an image that was not verified. Use it for synthetic files only.

## Approval

A person verifies the release with the trusted public key, compares it with the previous one, and copies `kb/<version>/` to the public bucket. Only then do they change `kb/latest`. The server has no access to the public bucket.
