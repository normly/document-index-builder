# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

"""
Types for query parameters that reach the database. A NUL or an
unbounded string would otherwise fail inside PostgreSQL and come back as a 503.
"""

from __future__ import annotations

from normly_core.input_validation import JurisdictionCode, single_line_text

__all__ = ["JurisdictionCode", "LookupText"]

# Search terms, issuers and designations.
LookupText = single_line_text(200)
