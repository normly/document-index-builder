# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

"""
Shared limits for text that callers send and the service looks up.

PostgreSQL rejects NUL in text and cannot encode a lone surrogate, so such a
value would only fail deep inside a query as a database error. Refusing
control characters at the request turns it into an ordinary 400.
"""

from __future__ import annotations

import unicodedata
from typing import Annotated

from pydantic import AfterValidator, StringConstraints
from pydantic_core import PydanticCustomError

# Any code of the jurisdiction format, served or not: a lookup answers an
# unserved code with an empty result rather than an error.
JurisdictionCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]

# Cc: C0/C1 control characters including NUL; Cs: lone surrogates.
_REFUSED_CATEGORIES = frozenset({"Cc", "Cs"})


def _refuse_control_characters(value: str) -> str:
    if any(unicodedata.category(character) in _REFUSED_CATEGORIES for character in value):
        raise PydanticCustomError(
            "control_character", "the text contains a control character",
        )
    return value


def single_line_text(max_length: int):
    """Text of at most max_length characters without any control character."""
    return Annotated[
        str,
        StringConstraints(max_length=max_length),
        AfterValidator(_refuse_control_characters),
    ]
