# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""Numbered section headings, shared by adapters whose sources use them."""

from __future__ import annotations

import re

# Forms such as "1 Zielsetzung" and "2.1 Begriffsbestimmungen". A heading must
# be a short, standalone item; long numbered prose remains body text even when
# Docling assigns it a section-header label.
NUMBERED_HEADING_PATTERN = re.compile(r"^(\d+(?:\.\d+)*)(?:\.)?\s+(.+)$")
MAX_HEADING_WORDS = 14
_HEADING_LABELS = {"section_header", "list_item"}


def item_label(item: object) -> str:
    label = getattr(item, "label", "")
    return str(getattr(label, "value", label)).lower()


def is_numbered_heading(text: str, label: str) -> bool:
    """Return whether this compact Docling item is a numbered section heading.

    SectionHeaderItems are the primary signal. Docling sometimes classifies
    numbered subheadings as ListItems, so accept those only for nested section
    numbers; a top-level numbered list item is too ambiguous to split on.
    """
    if label not in _HEADING_LABELS:
        return False
    normalized = " ".join(text.split())
    match = NUMBERED_HEADING_PATTERN.fullmatch(normalized)
    if match is None:
        return False
    number, title = match.groups()
    words = title.split()
    if not words or len(words) > MAX_HEADING_WORDS:
        return False
    if not words[0][:1].isupper():
        return False
    if title.endswith((".", "!", "?", ";", ":")):
        return False
    if label == "list_item" and "." not in number:
        return False
    return True
