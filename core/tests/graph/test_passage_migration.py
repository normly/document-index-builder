# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""An existing database keeps its vectors through the passage migration."""

from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command

from normly_core.migrate import _alembic_config

CORE_DIR = Path(__file__).parents[2]


@pytest.fixture()
def empty_database(db_url):
    name = f"migration_{uuid4().hex}"
    admin = sa.create_engine(db_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(sa.text(f'CREATE DATABASE "{name}"'))
    url = sa.make_url(db_url).set(database=name)
    engine = sa.create_engine(url)
    yield engine, _alembic_config(url.render_as_string(hide_password=False), CORE_DIR)
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(sa.text(f'DROP DATABASE "{name}"'))
    admin.dispose()


def _insert(connection, table, **values):
    names = ", ".join(values)
    marks = ", ".join(f":{name}" for name in values)
    connection.execute(sa.text(f"INSERT INTO {table} ({names}) VALUES ({marks})"), values)


def test_existing_vectors_become_passage_one_and_downgrade_keeps_it(empty_database):
    engine, config = empty_database
    command.upgrade(config, "0002_build_identity")
    segment, vector = uuid4(), str([1.0] + [0.0] * 1023)
    first, second = uuid4(), uuid4()
    with engine.begin() as connection:
        # Only the embedding table is of interest, not the rows it hangs on.
        connection.execute(sa.text("SET LOCAL session_replication_role = replica"))
        _insert(connection, "embedding", id=first, segment_id=segment, delivery_id=uuid4(),
                model_name="model", vector=vector)

    command.upgrade(config, "0003_embedding_passages")
    with engine.begin() as connection:
        rows = connection.execute(
            sa.text("SELECT id, passage_number, text_start, text_end FROM embedding")
        ).all()
        assert [tuple(row) for row in rows] == [(first, 1, 0, None)]
        connection.execute(sa.text("SET LOCAL session_replication_role = replica"))
        _insert(connection, "embedding", id=second, segment_id=segment, delivery_id=uuid4(),
                model_name="model", vector=vector, passage_number=2, text_start=5, text_end=9)

    command.downgrade(config, "0002_build_identity")
    with engine.connect() as connection:
        assert connection.scalars(sa.text("SELECT id FROM embedding")).all() == [first]
