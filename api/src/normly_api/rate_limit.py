# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from normly_core.client_address import client_origin_address, limit_address, valid_anon_id
from normly_core.graph.postgres.repositories import PostgresRateLimitRepository

# Anonymous requests/minute, applied to every api/ endpoint (not just search)
# -- see docs/superpowers/specs/2026-08-29-reference-graph-search-and-browse-
# design.md. A fixed one-minute bucket (floored to the minute), not a sliding
# window: simple, and precise enough for the abuse pattern this guards
# against (systematic scraping), not split-second fairness.
_ENV = {
    "per_caller": "NORMLY_API_REQUESTS_PER_MINUTE",
    "per_address": "NORMLY_API_REQUESTS_PER_ADDRESS_PER_MINUTE",
}


@dataclass(frozen=True)
class ApiRateLimits:
    """Starting values, not measured ones (docs/guide/retrieval-api.md)."""

    # Per caller (anon id and client address). 300, not the 60 originally
    # specified: one /documents/[id] page view alone costs 3+N requests
    # (detail, edges, validity, plus one per edge to resolve its label), so
    # ordinary browsing of a few documents would exhaust 60.
    per_caller: int = 300
    # Per client address alone. The anon id is a client cookie, so without
    # this a fresh cookie per request would buy a fresh budget; three times
    # the per-caller limit leaves room for several callers behind one address
    # (NAT).
    per_address: int = 900

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> ApiRateLimits:
        """Read once at start; an invalid value fails the start, never a limit silently off."""
        values: dict[str, int] = {}
        for field in fields(cls):
            name = _ENV[field.name]
            raw = environ.get(name)
            if raw is None:
                continue
            try:
                value = int(raw)
            except ValueError:
                raise ValueError(f"{name} must be a positive integer, got {raw!r}") from None
            if value <= 0:
                raise ValueError(f"{name} must be a positive integer, got {raw!r}")
            values[field.name] = value
        return cls(**values)


# How long a spent bucket is kept. Comfortably longer than the one-minute
# window it belongs to, so nothing in use is ever removed, but short enough
# that the table stays small and the caller addresses embedded in its keys are
# not retained indefinitely. Enforced opportunistically on each request rather
# than by a scheduled job.
_BUCKET_RETENTION = timedelta(minutes=10)


def _client_origin_address(request: Request) -> str:
    # The rightmost X-Forwarded-For entry, the one our trusted proxy appended;
    # the direct peer when the header is absent (local/test requests).
    return client_origin_address(
        request.headers.get("x-forwarded-for"), request.client.host if request.client else None,
    )


def enforce_rate_limit(request: Request) -> None:
    # X-Normly-Anon-Id is set by web_app: its frontend forwards it on every
    # proxied call, its chat service on the calls it makes for a caller. Its absence, or a value that
    # is no UUID, degrades to origin-address-only limiting rather than
    # rejecting the request.
    anon_id = valid_anon_id(request.headers.get("x-normly-anon-id"))
    origin = _client_origin_address(request)
    key = f"{anon_id}:{origin}" if anon_id else origin

    limits: ApiRateLimits = request.app.state.rate_limits
    now = datetime.now(timezone.utc)
    window_start = now.replace(second=0, microsecond=0)

    # Deliberately NOT the request's own session (get_session): that session is
    # closed -- and therefore rolled back -- at the end of the request, and
    # repository methods in this codebase flush but never commit. Counting a
    # request must survive the request, including when the handler afterwards
    # raises: a 404 from a scanned document ID has to count against the caller's
    # quota, because ID scanning is exactly the abuse this guards against.
    engine = request.app.state.engine
    with Session(engine) as session:
        repository = PostgresRateLimitRepository(session)
        allowed = repository.record_and_check(
            key=key, window_start=window_start, limit=limits.per_caller,
        )
        # Only requests the caller's own limit admits count against the
        # address, so one caller's refusals spare its neighbours. IPv6 counts
        # per /64 here, or rotating within one prefix would escape the cap.
        if allowed:
            allowed = repository.record_and_check(
                key=f"address:{limit_address(origin)}", window_start=window_start,
                limit=limits.per_address,
            )
        repository.delete_buckets_before(window_start - _BUCKET_RETENTION)
        session.commit()

    if not allowed:
        # Seconds until the next window; web_app's chat passes this on.
        retry_after = max(1, 60 - now.second)
        raise HTTPException(
            status_code=429, detail="rate limit exceeded",
            headers={"Retry-After": str(retry_after)},
        )
