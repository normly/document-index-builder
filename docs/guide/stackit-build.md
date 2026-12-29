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

The buckets may share a STACKIT project with other services. By default every Object Storage key of a project reaches all of its buckets, so a policy on each bucket shuts out everyone except two identities:

| Identity | sources | releases |
|---|---|---|
| Credentials group of the operator, used by nothing else | everything | everything |
| Service account of the build server | list, read | list, read, create; never replace or delete |
| Every other key of the project, and no key | nothing | nothing |

[`scripts/stackit-buckets`](../../scripts/stackit-buckets) sets the policies and proves them. Do this before the first real file is uploaded:

```sh
scripts/stackit-buckets apply SOURCES RELEASES --key stackit-build --admin <group URN> --builder <service account URN>
scripts/stackit-buckets check SOURCES RELEASES --role admin --key stackit-build
scripts/stackit-buckets check SOURCES RELEASES --role other --key <remote with an existing key> --control <bucket it uses>
# on the server
scripts/stackit-buckets check SOURCES RELEASES --role builder --service-account <mail>
scripts/stackit-buckets clean SOURCES RELEASES --key stackit-build
```

- `apply` sets a first policy on empty buckets only. With a wrong operator URN the policy shuts out everyone, and an empty bucket is no loss. A later `apply` has to name the same operator.
- `check --role other` first shows that the key works on a bucket it is meant for. A key that is simply invalid would be refused too and prove nothing. Run it for one key of every credentials group in the project.
- Whoever may create credentials in the project can add a key to the operator's group. The policies protect against keys, not against administrators of the project.
- Never delete the operator's credentials group. A lost key is replaced by a new one in the same group.

The server needs `docker` with the compose plugin, `rclone`, `cosign`, `curl` and Python 3.11 or newer. It needs outgoing connections to Object Storage, `ghcr.io` and the Sigstore services, and Docker Hub for PostgreSQL. It needs incoming SSH from the operator only. [`builds/stackit-server.yaml`](../../builds/stackit-server.yaml) installs all of it as cloud-init user data on Ubuntu 24.04.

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
- The working directory and the build database are removed after every run, and before the next one if the server was cut off. Between builds, delete the server with its volume and public IP, since nothing on it is needed again. A stopped server still costs its full price, a deallocated one still its volume and address. The service account stays, so the policies stay valid.
- An interrupted upload leaves a version without `manifest.json`. It is unusable. Use the next version number.

`NORMLY_REHEARSAL=1` with `NORMLY_BUILDER_IMAGE` runs an image that was not verified. Use it for synthetic files only.

## Moving to a project of its own

Create buckets, operator group, service account and server there, run `apply` and `check` with the new names, and copy the objects with `rclone copy`. Then change the two remotes and the service account of the run. Bucket names, project and account stand in no script, and neither the manifest nor the object names change.

## Approval

A person verifies the release with the trusted public key, compares it with the previous one, and copies `kb/<version>/` to the public bucket. Only then do they change `kb/latest`. The server has no access to the public bucket.
