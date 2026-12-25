# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

import math
from datetime import date, datetime, timezone

import pytest

from normly_core.embeddings import MODEL_NAME
from normly_core.graph.domain import LegalBasisCategory
from normly_core.graph.postgres.repositories import (
    PostgresDeliveryRepository,
    PostgresDocumentRepository,
    PostgresEmbeddingRepository,
    PostgresRightsRepository,
    PostgresSegmentRepository,
    PostgresSourceRepository,
)

QUESTION = "Wer bestellt erfundene Fachleute?"


def _vector(question_vector, similarity):
    """A unit vector with the given cosine similarity to the question."""
    axis = question_vector.index(1.0)
    vector = [0.0] * 1024
    vector[axis] = similarity
    vector[(axis + 1) % 1024] = math.sqrt(1 - similarity**2)
    return vector


@pytest.fixture()
def add_section(db_session, fake_embedding_model):
    question = fake_embedding_model.embed_query(QUESTION)

    def add(name, similarities, *, text="Erster Teil. Zweiter Teil.", citable=True, jurisdiction="DE"):
        source = PostgresSourceRepository(db_session).create_source(
            publisher="DGUV", retrieval_path="https://example.de",
            legal_basis_category=LegalBasisCategory.A, jurisdiction="DE",
            reviewed_at=date(2026, 1, 15), responsible_person="Test Reviewer",
        )
        now = datetime.now(timezone.utc)
        delivery = PostgresDeliveryRepository(db_session).record_delivery(
            source_id=source.id, content_hash=f"sha256:{name}", ingested_at=now,
        )
        documents = PostgresDocumentRepository(db_session)
        document = documents.create_document(
            origin_issuer="BGW", origin_number=name, edition="2024-11", part=None,
            delivery_id=delivery.id,
        )
        documents.add_designation(
            document_id=document.id, issuer="BGW", designation=f"DGUV {name}", language="de",
            edition="2024-11", is_primary=True, delivery_id=delivery.id,
        )
        PostgresRightsRepository(db_session).classify(
            document_id=document.id, jurisdiction=jurisdiction, may_process=True,
            may_index_fulltext=True, may_cite_passages=citable, may_export_free=False,
            legal_basis_reference="synthetic", classified_at=now, classified_by="test",
            delivery_id=delivery.id,
        )
        segment, _ = PostgresSegmentRepository(db_session).add_segment(
            document_id=document.id, delivery_id=delivery.id, sequence_number=1,
            heading="§ 2 Bestellung", text=text, language="de",
        )
        size = len(text) // len(similarities)
        for position, similarity in enumerate(similarities):
            PostgresEmbeddingRepository(db_session).add_embedding(
                segment_id=segment.id, delivery_id=delivery.id, model_name=MODEL_NAME,
                vector=_vector(question, similarity), passage_number=position + 1,
                text_start=position * size, text_end=(position + 1) * size,
            )
        return document, segment

    return add


def _search(client, **params):
    return client.get("/v1/passages/search", params={"jurisdiction": "DE", "q": QUESTION, **params})


def test_a_section_is_returned_once_with_its_source_and_best_match(client, add_section):
    document, segment = add_section("Vorschrift 2", [0.8, 0.95])

    response = _search(client)

    assert response.status_code == 200
    assert response.json() == {"results": [{
        "document_id": str(document.id), "segment_id": str(segment.id), "issuer": "BGW",
        "designation": "DGUV Vorschrift 2", "edition": "2024-11", "heading": "§ 2 Bestellung",
        "text": "Erster Teil. Zweiter Teil.", "match": {"start": 13, "end": 26},
        "similarity": 0.95,
    }]}


def test_results_are_ordered_and_limited(client, add_section):
    for name, similarity in [("A", 0.85), ("B", 0.95), ("C", 0.9)]:
        add_section(name, [similarity])
    hits = _search(client, limit=2).json()["results"]
    assert [hit["designation"] for hit in hits] == ["DGUV B", "DGUV C"]


def test_nothing_similar_enough_is_an_empty_list_not_an_error(client, add_section):
    add_section("Vorschrift 2", [0.7])
    response = _search(client)
    assert (response.status_code, response.json()) == (200, {"results": []})
    assert len(_search(client, min_similarity=0.6).json()["results"]) == 1


def test_text_that_may_not_be_cited_or_seen_here_is_left_out(client, add_section):
    add_section("Nicht zitierbar", [0.99], citable=False)
    add_section("Andere Rechtsordnung", [0.99], jurisdiction="AT")
    add_section("Vorschrift 2", [0.85])
    assert [hit["designation"] for hit in _search(client).json()["results"]] == ["DGUV Vorschrift 2"]


def test_many_closer_hidden_passages_do_not_hide_a_visible_one(client, add_section):
    # More than the index window, so the nearest vectors are all ruled out.
    add_section("Nicht zitierbar", [0.99] * 60, text="x" * 60, citable=False)
    add_section("Vorschrift 2", [0.85])
    assert [hit["designation"] for hit in _search(client).json()["results"]] == ["DGUV Vorschrift 2"]


@pytest.mark.parametrize("params", [
    {"q": ""}, {"q": "  "}, {"q": "x" * 2001}, {"limit": 0}, {"limit": 21},
    {"min_similarity": -0.1}, {"min_similarity": 1.1}, {"min_similarity": "nan"},
])
def test_invalid_requests_are_refused(client, params):
    assert _search(client, **params).status_code == 400


@pytest.mark.parametrize("missing", ["q", "jurisdiction"])
def test_question_and_jurisdiction_are_required(client, missing):
    params = {"q": QUESTION, "jurisdiction": "DE"}
    del params[missing]
    assert client.get("/v1/passages/search", params=params).status_code == 400
