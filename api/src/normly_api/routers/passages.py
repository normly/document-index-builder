# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from normly_core.embeddings import MODEL_NAME, EmbeddingModel
from normly_core.graph.postgres.repositories import (
    PostgresDocumentRepository,
    PostgresSegmentRepository,
)

from normly_api.dependencies import get_embedding_model, get_session
from normly_api.schemas import (
    PassageMatchResponse,
    PassageSearchResponse,
    PassageSearchResultResponse,
)

passages_router = APIRouter(prefix="/v1/passages", tags=["search"])

_DEFAULT_LIMIT = 5
_MAX_LIMIT = 20
_MAX_QUERY_LENGTH = 2000

# Measured for the pinned e5 model, see docs/guide/retrieval-api.md. Unrelated
# questions reach similar values, so this only removes the clearest misses.
_DEFAULT_MIN_SIMILARITY = 0.78


@passages_router.get("/search", response_model=PassageSearchResponse)
def search_passages(
    jurisdiction: str,
    q: str = Query(min_length=1, max_length=_MAX_QUERY_LENGTH, pattern=r"\S"),
    limit: int = Query(_DEFAULT_LIMIT, ge=1, le=_MAX_LIMIT),
    min_similarity: float = Query(_DEFAULT_MIN_SIMILARITY, ge=0, le=1),
    session: Session = Depends(get_session),
    embedding_model: EmbeddingModel = Depends(get_embedding_model),
) -> PassageSearchResponse:
    """Return the sections closest in meaning to the question, closest first."""
    matches = PostgresSegmentRepository(session).find_similar_passages_for_jurisdiction(
        embedding_model.embed_query(q), jurisdiction, MODEL_NAME, limit,
        citable_only=True, max_distance=1 - min_similarity,
    )
    documents = PostgresDocumentRepository(session)
    results = []
    for match in matches:
        segment = match.segment
        document = documents.get_document_for_jurisdiction(segment.document_id, jurisdiction)
        if document is None:
            # The rights were withdrawn between the two queries.
            continue
        primary = next(
            (d.designation for d in documents.list_designations(document.id) if d.is_primary),
            document.origin_number,
        )
        results.append(
            PassageSearchResultResponse(
                document_id=document.id,
                segment_id=segment.id,
                issuer=document.origin_issuer,
                designation=primary,
                edition=document.edition,
                heading=segment.heading,
                text=segment.text,
                match=PassageMatchResponse(start=match.text_start, end=match.text_end),
                similarity=round(1 - match.distance, 4),
            )
        )
    return PassageSearchResponse(results=results)
