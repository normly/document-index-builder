# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

"""
The caller address behind the trusted reverse proxy, as a key for rate limits.

The proxy APPENDS to X-Forwarded-For, so the rightmost entry is what our own
trusted hop observed; everything left of it is caller-supplied and freely
forgeable. Exactly one hop is trusted, matching the deployment model. This is
only safe because the proxy is the sole path to the service: a caller reaching
it directly could otherwise set the header itself.

The anonymous browser id arrives as X-Normly-Anon-Id. web_app keeps its own copy
of these rules for chat and accounts; both must accept the same values.
"""

from __future__ import annotations

import ipaddress
import uuid


def client_origin_address(forwarded_for: str | None, peer: str | None) -> str:
    """The rightmost X-Forwarded-For entry, else the direct peer address."""
    if forwarded_for and forwarded_for.strip():
        return forwarded_for.split(",")[-1].strip()
    return peer or "unknown"


def limit_address(address: str) -> str:
    """The address as a limit key: an IPv6 address by its /64 prefix.

    A single connection usually gets a whole /64; counted per address, it
    would have 2^64 fresh budgets. An IPv4-mapped IPv6 address counts as its
    IPv4 address; a value that is no address is kept as it is.
    """
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped is not None:
            return str(parsed.ipv4_mapped)
        return str(ipaddress.IPv6Network((parsed, 64), strict=False))
    return str(parsed)


def valid_anon_id(value: str | None) -> str | None:
    """The anon id in canonical UUID form, or None when it is no UUID.

    web_app issues UUIDs; anything else is dropped, which also bounds the
    length of every key built from it. The id is still client-chosen, so a
    limit keyed on it needs a second, per-address key as well.
    """
    if not value:
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None
