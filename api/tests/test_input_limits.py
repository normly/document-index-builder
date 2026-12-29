# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

"""Query parameters are checked before they reach the database."""

import uuid

import pytest

_DOCUMENT = f"/v1/documents/{uuid.uuid4()}"

# Every route that takes a jurisdiction, with its other required parameters.
JURISDICTION_ROUTES = [
    ("/v1/documents/search", {}),
    ("/v1/documents", {"issuer": "DGUV", "designation": "DGUV Vorschrift 1"}),
    (_DOCUMENT, {}),
    (f"{_DOCUMENT}/validity", {}),
    (f"{_DOCUMENT}/rights", {}),
    (f"{_DOCUMENT}/segments", {}),
    (f"{_DOCUMENT}/edges", {}),
    (f"{_DOCUMENT}/work", {}),
    ("/v1/export", {}),
]


@pytest.mark.parametrize(("path", "params"), JURISDICTION_ROUTES)
@pytest.mark.parametrize("jurisdiction", ["D\x00", "Q" * 30_000, "de", ""])
def test_a_malformed_jurisdiction_is_refused_with_400(client, path, params, jurisdiction):
    response = client.get(path, params={**params, "jurisdiction": jurisdiction})

    assert response.status_code == 400


def test_a_well_formed_but_unserved_jurisdiction_still_finds_nothing(client):
    response = client.get("/v1/documents/search", params={"jurisdiction": "XX", "q": "x"})

    assert response.status_code == 200
    assert response.json()["total"] == 0


@pytest.mark.parametrize("field", ["q", "issuer"])
@pytest.mark.parametrize("value", ["a\x00b", "x" * 201])
def test_search_text_with_a_control_character_or_too_long_is_refused(client, field, value):
    response = client.get("/v1/documents/search", params={"jurisdiction": "DE", field: value})

    assert response.status_code == 400


@pytest.mark.parametrize("field", ["issuer", "designation"])
def test_a_designation_lookup_with_a_control_character_is_refused(client, field):
    params = {"issuer": "DGUV", "designation": "DGUV Vorschrift 1", "jurisdiction": "DE"}

    response = client.get("/v1/documents", params={**params, field: "a\x00b"})

    assert response.status_code == 400
