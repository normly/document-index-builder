# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""Identifiers that come out the same whenever the same knowledge is rebuilt.

Every release is built in an empty database. Watchlists, notifications and
citations of a consumer point at ids of an earlier release, so a rebuild must
give the same work, document, edge or segment the same id. The ids are
therefore derived from what identifies a row, not drawn at random.

Changing the namespace, a kind or the parts of a key changes every id of that
kind. After the first published release that is a breaking change.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from itertools import count

_NAMESPACE = uuid.UUID("5b0c9d0e-7f0b-4c56-9a3e-2d1f6f1c8a47")


def stable_id(kind: str, *key: str | int | uuid.UUID | None) -> uuid.UUID:
    """Return the id of the `kind` identified by `key`."""
    # JSON keeps the parts apart and None distinct from the empty string.
    name = json.dumps(
        [kind, *(str(part) if isinstance(part, uuid.UUID) else part for part in key)],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return uuid.uuid5(_NAMESPACE, name)


def first_free_id(
    is_taken: Callable[[uuid.UUID], bool],
    kind: str,
    *key: str | int | uuid.UUID | None,
    distinguished_by: tuple[str | int | uuid.UUID | None, ...] = (),
) -> uuid.UUID:
    """Return the id for `key`, or a more specific one if a different row has it.

    `distinguished_by` names what tells two rows with the same key apart. Only
    rows that agree in that as well are numbered, in the order of creation.
    """
    candidate = stable_id(kind, *key)
    if not is_taken(candidate):
        return candidate
    for number in count(1):
        candidate = stable_id(kind, *key, *distinguished_by, number)
        if not is_taken(candidate):
            return candidate
    raise AssertionError("unreachable")
