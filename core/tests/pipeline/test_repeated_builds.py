# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""A later release must keep the ids that consumers already point at."""

import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from normly_core.embeddings import MODEL_NAME, MODEL_REVISION
from normly_core.exchange.importer import import_dump
from normly_core.exchange.signing import generate_keypair
from normly_core.graph.domain import EdgeType
from normly_core.graph.postgres.exchange import PostgresKnowledgeExchangeRepository
from normly_core.graph.postgres.repositories import PostgresSourceRepository
from normly_core.pipeline.build import run_build
from normly_core.pipeline.build_config import load_build_config
from normly_core.pipeline.domain import RawRecord, RawReference, RawSection
from normly_core.pipeline.sources import resolve_source

from .test_build_config import config_document
from .test_runner import _FakeAdapter, _make_source


class _Model:
    def count_tokens(self, text):
        return len(text.split())

    def embed(self, text):
        return [1.0] + [0.0] * 1023


def _record(number, *, content=None, **changes):
    record = RawRecord(
        source_id=None,
        content_hash=f"sha256:{content or number}",
        raw_designation=f"TRGS {number}",
        raw_issuer="BAuA",
        raw_title=f"Synthetic {number}",
        full_text="synthetic",
    )
    return replace(record, **changes)


@pytest.fixture()
def database(migrated_engine):
    """Return a function that creates an empty database of its own."""
    created = []

    def create(name):
        with migrated_engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as connection:
            connection.execute(sa.text(f'CREATE DATABASE "{name}"'))
        created.append(name)
        return migrated_engine.url.set(database=name).render_as_string(
            hide_password=False
        )

    yield create
    with migrated_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        for name in created:
            connection.execute(sa.text(f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.fixture()
def build(database, tmp_path, monkeypatch):
    """Return a function that builds a release from records in a new database."""
    private_key, public_key = generate_keypair()
    key_file = tmp_path / "private.pem"
    key_file.write_bytes(private_key)
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    monkeypatch.setattr("normly_core.pipeline.runner.EmbeddingModel", _Model)

    def run(version, records, sections):
        def adapter(source, *, directory, session):
            registered = resolve_source(PostgresSourceRepository(session), source)
            return _FakeAdapter(
                registered.id,
                [replace(record, source_id=registered.id) for record in records],
                sections,
            )

        monkeypatch.setattr("normly_core.pipeline.build.build_adapter", adapter)
        config = tmp_path / f"{version}.json"
        config.write_text(
            json.dumps(config_document(inputs) | {"output_version": version})
        )
        return run_build(
            load_build_config(config),
            database_url=database(f"build-{version}"),
            output_dir=tmp_path / "releases",
            signing_key_file=key_file,
        )

    run.public_key = public_key
    return run


def _import(engine, release, public_key):
    with Session(engine) as session, session.begin():
        import_dump(
            PostgresKnowledgeExchangeRepository(session),
            dump_dir=release,
            public_key_pem=public_key,
            expected_model_name=MODEL_NAME,
            expected_model_revision=MODEL_REVISION,
        )


def _rows(engine, query):
    with engine.connect() as connection:
        return {tuple(row) for row in connection.execute(sa.text(query))}


_WORKS = "SELECT id FROM work WHERE retired_at IS NULL"
_DOCUMENTS = "SELECT origin_number, id FROM document WHERE retired_at IS NULL"
_EDGES = "SELECT id FROM edge WHERE retired_at IS NULL"
_SEGMENTS = "SELECT text, id FROM segment"


def test_a_rebuild_keeps_the_ids_a_consumer_points_at(build, database):
    from normly_core.migrate import upgrade_to_head

    old = _record("900")
    referring = _record(
        "910",
        raw_references=[
            RawReference(
                target_issuer="BAuA",
                target_designation="TRGS 900",
                edge_type=EdgeType.REFERENCES,
            )
        ],
    )
    sections = {
        "TRGS 900": [RawSection(1, "1 Scope", "first"), RawSection(2, "2 Terms", "second")],
        "TRGS 910": [RawSection(1, "1 Scope", "other")],
    }
    first = build("2026.12.1", [old, referring], sections)
    # The new document comes first and one section was inserted, so nothing
    # keeps its id merely because rows are created in the same order.
    changed = sections | {
        "TRGS 100": [RawSection(1, "1 Scope", "added")],
        "TRGS 900": [
            RawSection(1, "1 Scope", "first"),
            RawSection(2, "1.1 New", "inserted"),
            RawSection(3, "2 Terms", "second"),
        ],
    }
    second = build("2026.12.2", [_record("100"), old, referring], changed)

    url = database("consumer")
    upgrade_to_head(url, Path(__file__).parents[2])
    engine = sa.create_engine(url)
    try:
        _import(engine, first, build.public_key)
        before = {q: _rows(engine, q) for q in (_WORKS, _DOCUMENTS, _EDGES, _SEGMENTS)}
        assert [len(before[q]) for q in before] == [2, 2, 1, 3]
        _import(engine, second, build.public_key)
        after = {q: _rows(engine, q) for q in before}

        for query in (_WORKS, _DOCUMENTS, _EDGES):
            assert before[query] <= after[query]
        assert len(after[_DOCUMENTS]) == 3
        assert _rows(engine, "SELECT id FROM document WHERE retired_at IS NOT NULL") == set()
        ids = {id_: text for text, id_ in before[_SEGMENTS]}
        kept = {text for text, id_ in after[_SEGMENTS] if id_ in ids}
        assert kept == {"first", "other"}
        # An id that survives still names the text that was cited.
        assert all(ids[id_] == text for text, id_ in after[_SEGMENTS] if id_ in ids)
    finally:
        engine.dispose()


def test_a_work_keeps_its_id_when_its_first_edition_is_dropped(build):
    import pyarrow.parquet as pq

    def works(release):
        return {
            row["id"]
            for path in release.rglob("*.parquet")
            if "created_via" in (schema := pq.read_schema(path)).names
            and "origin_issuer" not in schema.names
            for row in pq.read_table(path).to_pylist()
        }

    old = _record("900", content="old", edition="2020")
    new = _record("900", content="new", edition="2026")
    both = works(build("2026.12.1", [old, new], {}))
    assert len(both) == 1
    assert works(build("2026.12.2", [new], {})) == both


def test_rows_that_share_a_key_still_get_ids_of_their_own(db_session):
    from normly_core.graph.postgres.repositories import (
        PostgresDeliveryRepository,
        PostgresDocumentRepository,
    )

    source = _make_source(db_session)
    documents = PostgresDocumentRepository(db_session)
    created = [
        documents.create_document(
            origin_issuer="unknown", origin_number="1", edition="", part=None,
            delivery_id=PostgresDeliveryRepository(db_session).record_delivery(
                source_id=source.id, content_hash=tag, ingested_at=datetime.now(timezone.utc)
            ).id,
        )
        for tag in ("a", "b")
    ]
    assert len({d.id for d in created}) == len({d.work_id for d in created}) == 2


def test_key_parts_are_kept_apart():
    from normly_core.graph.stable_ids import stable_id

    ids = {
        stable_id("document", "a", "b"),
        stable_id("document", "a,b"),
        stable_id("document", "a", "b", None),
        stable_id("document", "a", "b", ""),
        stable_id("work", "a", "b"),
    }
    assert len(ids) == 5


def test_published_ids_do_not_move():
    from normly_core.graph.stable_ids import stable_id

    # A failure here means every consumer loses its references.
    assert str(stable_id("document", "BAuA", "TRGS 900", "", None)) == "0ce206e0-7ff3-5184-9272-97833e051da1"
