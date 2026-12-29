# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from normly_api.rate_limit import ApiRateLimits, enforce_rate_limit
from normly_core.graph.postgres.orm import RateLimitBucketORM


def _limits(client, per_caller: int, per_address: int | None = None) -> None:
    client.app.state.rate_limits = ApiRateLimits(
        per_caller=per_caller, per_address=per_address or per_caller * 3,
    )


@pytest.fixture()
def rate_limited_client(client):
    """
    The shared `client` fixture disables rate limiting for the rest of the
    suite (see conftest.py). These tests are the ones that must NOT be
    no-op'd, so they drop that override and run the real dependency --
    including its own session and its commit.
    """
    client.app.dependency_overrides.pop(enforce_rate_limit, None)
    return client


@pytest.fixture()
def anon_id() -> str:
    """
    A fresh identifier per test, in the UUID format the BFF issues. The real
    dependency commits to the session-scoped container, so a literal key would
    collide with a neighbouring test, a re-run of the same test, or a second
    test session within the same minute.
    """
    return str(uuid.uuid4())


@pytest.fixture()
def origin() -> str:
    """
    A fresh caller address per test, for the same reason: the per-address
    counter is committed too, and every request without X-Forwarded-For would
    otherwise share the test client's own address.
    """
    return f"addr-{uuid.uuid4()}"


def _get(client, anon_id: str | None, origin: str):
    headers = {"X-Forwarded-For": origin}
    if anon_id is not None:
        headers["X-Normly-Anon-Id"] = anon_id
    return client.get("/v1/documents/search", params={"jurisdiction": "DE"}, headers=headers)


def _bucket_total(engine, key_suffix: str) -> int:
    with Session(engine) as session:
        rows = session.execute(
            select(RateLimitBucketORM).where(RateLimitBucketORM.key.like(f"{key_suffix}%"))
        ).scalars().all()
        return sum(row.request_count for row in rows)


def test_requests_within_the_limit_succeed(rate_limited_client, anon_id, origin):
    _limits(rate_limited_client, 3)

    for _ in range(3):
        response = rate_limited_client.get(
            "/v1/documents/search",
            params={"jurisdiction": "DE"},
            headers={"X-Normly-Anon-Id": anon_id, "X-Forwarded-For": origin},
        )
        assert response.status_code == 200


def test_exceeding_the_limit_returns_429(rate_limited_client, anon_id, origin):
    _limits(rate_limited_client, 3)

    for _ in range(3):
        rate_limited_client.get(
            "/v1/documents/search",
            params={"jurisdiction": "DE"},
            headers={"X-Normly-Anon-Id": anon_id, "X-Forwarded-For": origin},
        )

    response = rate_limited_client.get(
        "/v1/documents/search",
        params={"jurisdiction": "DE"},
        headers={"X-Normly-Anon-Id": anon_id, "X-Forwarded-For": origin},
    )
    assert response.status_code == 429


def test_different_anon_ids_are_counted_separately(rate_limited_client, anon_id, origin):
    _limits(rate_limited_client, 1)
    other_anon_id = str(uuid.uuid4())

    rate_limited_client.get(
        "/v1/documents/search",
        params={"jurisdiction": "DE"},
        headers={"X-Normly-Anon-Id": anon_id, "X-Forwarded-For": origin},
    )
    response = rate_limited_client.get(
        "/v1/documents/search",
        params={"jurisdiction": "DE"},
        headers={"X-Normly-Anon-Id": other_anon_id, "X-Forwarded-For": origin},
    )
    assert response.status_code == 200


def test_the_counter_is_committed_and_outlives_the_request(
    rate_limited_client, anon_id, origin, migrated_engine,
):
    """
    The regression guard for the bug this whole dependency had:
    record_and_check only flushes, and the request's own session is rolled
    back when it closes, so unless enforce_rate_limit commits on a session of
    its own, nothing is ever persisted and the limiter is inert in production.
    Asserting the 429 alone does not prove this -- inside one test the shared,
    still-open session would show a working counter either way. Reading the
    row back through a *separate* connection is what proves the commit.
    """
    _limits(rate_limited_client, 2)

    statuses = [
        rate_limited_client.get(
            "/v1/documents/search",
            params={"jurisdiction": "DE"},
            headers={"X-Normly-Anon-Id": anon_id, "X-Forwarded-For": origin},
        ).status_code
        for _ in range(4)
    ]

    assert statuses == [200, 200, 429, 429]
    assert _bucket_total(migrated_engine, anon_id) == 4


def test_a_spoofed_leftmost_forwarded_for_does_not_buy_a_fresh_bucket(
    rate_limited_client, anon_id, origin,
):
    """
    Proxies append to X-Forwarded-For, so the leftmost entry is whatever the
    caller sent. Keying on it would let anyone reset their own counter by
    varying that value; only the rightmost entry -- what our own trusted hop
    saw -- is trustworthy.
    """
    _limits(rate_limited_client, 1)

    first = rate_limited_client.get(
        "/v1/documents/search",
        params={"jurisdiction": "DE"},
        headers={"X-Normly-Anon-Id": anon_id, "X-Forwarded-For": "203.0.113.9, " + origin},
    )
    second = rate_limited_client.get(
        "/v1/documents/search",
        params={"jurisdiction": "DE"},
        headers={"X-Normly-Anon-Id": anon_id, "X-Forwarded-For": "198.51.100.4, " + origin},
    )

    assert first.status_code == 200
    assert second.status_code == 429


def test_rotating_the_anon_id_from_one_address_still_hits_the_address_cap(
    rate_limited_client, origin,
):
    """
    The anon id is a client cookie: a fresh value per request must not buy a
    fresh budget. The per-address counter caps what rotating it can gain.
    """
    _limits(rate_limited_client, 2)
    address_limit = 6

    statuses = [
        _get(rate_limited_client, str(uuid.uuid4()), origin).status_code
        for _ in range(address_limit + 2)
    ]

    assert statuses == [200] * address_limit + [429, 429]


def test_the_address_cap_does_not_reach_other_addresses(
    rate_limited_client, origin,
):
    _limits(rate_limited_client, 1)
    for _ in range(3 + 1):
        _get(rate_limited_client, str(uuid.uuid4()), origin)

    assert _get(rate_limited_client, str(uuid.uuid4()), f"addr-{uuid.uuid4()}").status_code == 200


def test_requests_refused_by_the_callers_own_limit_spare_the_address(
    rate_limited_client, anon_id, origin,
):
    """
    Several callers can share one address (NAT). One caller hammering past
    its own limit must not use up the address budget of its neighbours.
    """
    _limits(rate_limited_client, 1)
    address_limit = 3

    for _ in range(address_limit * 3):
        _get(rate_limited_client, anon_id, origin)

    neighbours = [
        _get(rate_limited_client, str(uuid.uuid4()), origin).status_code
        for _ in range(address_limit - 1)
    ]
    assert neighbours == [200] * (address_limit - 1)


@pytest.mark.parametrize(
    "invalid", ["x", "A" * 5000, "anon-not-a-uuid"], ids=["short", "long", "prefixed"],
)
def test_an_anon_id_that_is_no_uuid_is_ignored(
    rate_limited_client, origin, migrated_engine, invalid,
):
    """
    An invalid anon id counts as no anon id: it neither opens a bucket of its
    own nor lands in the stored key.
    """
    _limits(rate_limited_client, 1)

    assert _get(rate_limited_client, None, origin).status_code == 200
    assert _get(rate_limited_client, invalid, origin).status_code == 429

    with Session(migrated_engine) as session:
        keys = session.execute(
            select(RateLimitBucketORM.key).where(RateLimitBucketORM.key.like(f"%{origin}%"))
        ).scalars().all()
    assert set(keys) == {origin, f"address:{origin}"}


def test_rotating_ipv6_addresses_within_one_64_prefix_meets_the_same_address_cap(
    rate_limited_client,
):
    """
    One connection usually gets a whole /64; counted per single address, it
    would have 2^64 fresh address budgets.
    """
    _limits(rate_limited_client, 1)
    address_limit = 3
    prefix = f"2001:db8:{uuid.uuid4().int % 0xFFFF:x}:{uuid.uuid4().int % 0xFFFF:x}"

    statuses = [
        _get(rate_limited_client, str(uuid.uuid4()), f"{prefix}::{n + 1:x}").status_code
        for n in range(address_limit + 1)
    ]

    assert statuses == [200] * address_limit + [429]


def test_a_refusal_says_when_the_window_ends(rate_limited_client, anon_id, origin):
    _limits(rate_limited_client, 1)
    _get(rate_limited_client, anon_id, origin)

    response = _get(rate_limited_client, anon_id, origin)

    assert response.status_code == 429
    assert 1 <= int(response.headers["Retry-After"]) <= 60


def test_the_limits_default_to_300_per_caller_and_900_per_address():
    assert ApiRateLimits.from_env({}) == ApiRateLimits(per_caller=300, per_address=900)


def test_the_limits_are_read_from_the_environment():
    limits = ApiRateLimits.from_env({
        "NORMLY_API_REQUESTS_PER_MINUTE": "50",
        "NORMLY_API_REQUESTS_PER_ADDRESS_PER_MINUTE": "2000",
    })
    assert limits == ApiRateLimits(per_caller=50, per_address=2000)


@pytest.mark.parametrize("raw", ["0", "-1", "many", ""])
def test_an_invalid_limit_fails_the_start(raw):
    with pytest.raises(ValueError, match="NORMLY_API_REQUESTS_PER_ADDRESS_PER_MINUTE"):
        ApiRateLimits.from_env({"NORMLY_API_REQUESTS_PER_ADDRESS_PER_MINUTE": raw})


def test_the_app_reads_its_limits_at_start(monkeypatch):
    from normly_api.main import create_app

    monkeypatch.setenv("NORMLY_API_REQUESTS_PER_MINUTE", "40")
    monkeypatch.delenv("NORMLY_API_REQUESTS_PER_ADDRESS_PER_MINUTE", raising=False)

    assert create_app().state.rate_limits == ApiRateLimits(per_caller=40, per_address=900)
