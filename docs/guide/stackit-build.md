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
| Credentials group of the builder | list, read | list, read, create; never replace or delete |
| Every other key of the project, and no key | nothing | nothing |

[`scripts/stackit-buckets`](../../scripts/stackit-buckets) sets the policies and proves them. Do this before the first real file is uploaded:

```sh
scripts/stackit-buckets apply SOURCES RELEASES --key stackit-build --admin <group URN> --builder <group URN>
scripts/stackit-buckets check SOURCES RELEASES --role admin --key stackit-build
scripts/stackit-buckets check SOURCES RELEASES --role other --key <remote with an existing key> --control <bucket it uses>
scripts/stackit-buckets check SOURCES RELEASES --role builder --key <remote with a key of the builder>
scripts/stackit-buckets clean SOURCES RELEASES --key stackit-build
```

- `apply` sets a first policy on empty buckets only. With a wrong operator URN the policy shuts out everyone, and an empty bucket is no loss. A later `apply` has to name the same operator.
- `check --role other` first shows that the key works on a bucket it is meant for. A key that is simply invalid would be refused too and prove nothing. Run it for one key of every credentials group in the project.
- Whoever may create credentials in the project can add a key to the operator's group. The policies protect against keys, not against administrators of the project.
- The policies bind the builder's key in these two buckets only. In the other buckets of the project it may do what every key of the project may do. Create it for one build with an expiry date and delete it afterwards.
- Never delete the operator's credentials group. A lost key is replaced by a new one in the same group.

The server needs `docker` with the compose plugin, `rclone`, `cosign`, `curl` and Python 3.11 or newer. It needs outgoing connections to Object Storage, `ghcr.io` and the Sigstore services, and Docker Hub for PostgreSQL. It needs incoming SSH from the operator only.

### Service account or key

A server used for builds only can take its keys from an attached service account: `--builder` is then the URN of the account, and `NORMLY_SERVICE_ACCOUNT` its mail. Do not attach one to a server that runs other containers. The metadata service answers every process on the server, and by default containers reach it too, so each of them could read the sources.

## Beside other services

The build may share a server with the application that uses the knowledge base. It then has to stay the weaker one:

- `NORMLY_BUILD_MEMORY_GB` (default 8) and `NORMLY_BUILD_CPUS` (default 2) limit the builder; its database gets 2 GB more. If memory runs out, the kernel ends the build first.
- A run refuses to start unless that memory is available and 20 GB of disk are free (`NORMLY_BUILD_DISK_GB`).
- The build has a Compose project, network and database of its own. It never uses those of the application.
- Ten TRGS with 280 pages took 32 minutes with these limits on a machine with four processors, and at most 4.4 GB of memory.
- `docker image rm` removes the builder image after a build, about 8 GB.

If a build is refused because a file needs review, the log names the file by its SHA-256, the reason, and nothing else. Look the hash up in `sources.toml`.

## A run

```sh
export NORMLY_SOURCES_REMOTE=stackit:SOURCES_BUCKET
export NORMLY_RELEASES_REMOTE=stackit:RELEASES_BUCKET
export RCLONE_CONFIG=/dev/shm/rclone.conf   # key of the builder, in memory only
export NORMLY_BUILDER_VERSION=<X.Y.Z>
scripts/run-knowledge-build sources.toml 2026.12.1 /path/to/signing-key.pem
```

- Use the scripts of the same release tag as `NORMLY_BUILDER_VERSION`.
- Keys for Object Storage never reach a container. From the metadata service they live 48 hours; if the first request ever is refused, wait a minute and try again.
- The builder runs by the digest whose signature was checked, in a network without a way out.
- The signed manifest of the release records the SHA-256 of `sources.toml` as `source_manifest_sha256`. `sha256sum` on a version from Git shows whether it is the one.
- The working directory and the build database are removed after every run, and before the next one if the server was cut off.
- An interrupted upload leaves a version without `manifest.json`. It is unusable. Use the next version number.

`NORMLY_REHEARSAL=1` with `NORMLY_BUILDER_IMAGE` runs an image that was not verified. Use it for synthetic files only.

## Splitting it off later

- **Own server:** [`builds/stackit-server.yaml`](../../builds/stackit-server.yaml) installs everything as cloud-init user data on Ubuntu 24.04. The commands stay the same. Delete the server with its volume and public IP between builds: a stopped one costs its full price, a deallocated one still its volume and address.
- **Own project:** create buckets and the two identities there, run `apply` and `check` with the new names, and copy the objects with `rclone copy`. Bucket names and project stand in no script, and neither the manifest nor the object names change.

## Approval

A person verifies the release with the trusted public key, compares it with the previous one, and copies `kb/<version>/` to the public bucket. Only then do they change `kb/latest`. Do this from the operator's machine, not with the builder's key.
