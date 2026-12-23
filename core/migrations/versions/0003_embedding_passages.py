# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""Let one segment carry several embeddings, one per passage."""
from alembic import op
import sqlalchemy as sa

revision = "0003_embedding_passages"
down_revision = "0002_build_identity"
branch_labels = None
depends_on = None


def upgrade():
    # Existing rows stand for their whole segment: passage 1, from the start.
    op.add_column("embedding", sa.Column("passage_number", sa.Integer(), server_default="1", nullable=False))
    op.add_column("embedding", sa.Column("text_start", sa.Integer(), server_default="0", nullable=False))
    op.add_column("embedding", sa.Column("text_end", sa.Integer(), nullable=True))
    op.drop_constraint("uq_embedding_segment_model", "embedding", type_="unique")
    op.create_unique_constraint(
        "uq_embedding_segment_model_passage", "embedding", ["segment_id", "model_name", "passage_number"]
    )


def downgrade():
    # Without passages only one vector per segment is allowed; keep the first.
    op.execute("DELETE FROM embedding WHERE passage_number <> 1")
    op.drop_constraint("uq_embedding_segment_model_passage", "embedding", type_="unique")
    op.create_unique_constraint("uq_embedding_segment_model", "embedding", ["segment_id", "model_name"])
    op.drop_column("embedding", "text_end")
    op.drop_column("embedding", "text_start")
    op.drop_column("embedding", "passage_number")
