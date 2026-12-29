# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""A build names every input it cannot read and never quotes one."""

import json

import pytest
import sqlalchemy as sa

from normly_core.exchange.signing import generate_keypair
from normly_core.pipeline.cli import main

from .test_build_config import config_document
from .test_runner import _FakeAdapter, _make_source

_SOURCE_TEXT = "Synthetic wording that must stay out of logs"


@pytest.fixture()
def arguments(tmp_path, db_url, monkeypatch):
    monkeypatch.setenv("NORMLY_DATABASE_URL", db_url)
    # The database is shared with other tests: nothing here may be committed.
    monkeypatch.setattr("normly_core.pipeline.build.upgrade_to_head", lambda *a: None)
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    config = tmp_path / "build.json"
    config.write_text(json.dumps(config_document(inputs)))
    key = tmp_path / "private.pem"
    key.write_bytes(generate_keypair()[0])
    return [
        "build", "--config", str(config), "--signing-key-file", str(key),
        "--output-directory", str(tmp_path / "releases"),
    ]


@pytest.mark.parametrize("name", ["TRGS-001.pdf", "nested/baua_trgs_900.pdf", "info.txt"])
def test_build_names_an_input_no_adapter_reads(
    arguments, migrated_engine, tmp_path, monkeypatch, capsys, name
):
    def must_not_run(*args, **kwargs):
        raise AssertionError("extraction started")

    monkeypatch.setattr("normly_core.pipeline.build.run_adapter", must_not_run)
    for file in ("baua_trgs_401.pdf", name):
        path = tmp_path / "inputs" / file
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"synthetic")
    assert main(arguments) == 1
    error = capsys.readouterr().err
    assert name in error
    assert "baua_trgs_401.pdf" not in error


def test_sources_may_share_a_directory(tmp_path):
    from normly_core.pipeline.adapters.baua import BauaAdapter
    from normly_core.pipeline.adapters.dguv import DguvAdapter
    from normly_core.pipeline.build import refuse_unrecognised_inputs
    from normly_core.pipeline.build_config import load_build_config

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "baua_trgs_401.pdf").write_bytes(b"synthetic")
    (inputs / "dguv_vorschrift_2.pdf").write_bytes(b"synthetic")
    data = config_document(inputs)
    data["sources"].append({"adapter": "dguv", "directory": str(inputs)})
    path = tmp_path / "build.json"
    path.write_text(json.dumps(data))
    refuse_unrecognised_inputs(
        load_build_config(path),
        [adapter(directory=inputs, source_id=None) for adapter in (BauaAdapter, DguvAdapter)],
    )


def test_a_failed_build_does_not_print_the_rejected_row(
    arguments, migrated_engine, monkeypatch, capsys
):
    def reject(adapter, session):
        session.execute(
            sa.text("INSERT INTO source (publisher) VALUES (:text)"), {"text": _SOURCE_TEXT}
        )

    monkeypatch.setattr("normly_core.pipeline.build.run_adapter", reject)
    assert main(arguments) == 1
    output = capsys.readouterr()
    assert _SOURCE_TEXT not in output.err + output.out
    assert "IntegrityError at " in output.err


def test_a_failed_record_is_named_by_its_hash_only(db_session, capsys):
    from normly_core.pipeline.domain import RawRecord
    from normly_core.pipeline.runner import run_adapter

    class Failing(_FakeAdapter):
        def classify_rights(self, record):
            raise ValueError(record.full_text)

    source_id = _make_source(db_session).id
    record = RawRecord(
        source_id=source_id, content_hash="sha256:failing", raw_designation=_SOURCE_TEXT,
        raw_issuer="Test", raw_title=None, full_text=_SOURCE_TEXT,
    )
    assert run_adapter(Failing(source_id, [record]), db_session).records_failed == 1
    error = capsys.readouterr().err
    assert _SOURCE_TEXT not in error
    assert "sha256:failing failed: ValueError at " in error
