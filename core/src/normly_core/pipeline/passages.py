# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""
Split a section into passages the embedding model can read completely.

The section stays the citable unit; a passage only decides what one vector
stands for. Passages follow the document's own structure and use the coarsest
boundary that yields pieces of the right size: numbered paragraphs, then
numbered items, then letters and bullets, then text blocks and table rows, then
sentences. Cutting between words is the last resort.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass

# The model reads 512 tokens, including its instruction prefix and markers.
MODEL_TOKENS = 512
_RESERVED_TOKENS = 12
TARGET_TOKENS = 400
SMALL_TOKENS = 80
_MAX_LEAD_IN_TOKENS = 60
_MAX_TABLE_HEADER_TOKENS = 100
_MAX_CONTEXT_TOKENS = 100
_MAX_OVERLAP_TOKENS = 40
_MAX_SUBHEADING_WORDS = 14

_PARAGRAPH, _NUMBER, _LETTER, _BLOCK = range(4)
_NUMBERED_PARAGRAPH = re.compile(r"^\((\d+[a-z]?)\)\s")
_SUBHEADING = re.compile(r"^(?:(?:Abschnitt|Teil)\s+(?:\d+|[IVX]+)|[IVX]+\.|\d+(?:\.\d+)+\.?)(?=\s|$)")
_NUMBERED_ITEM = re.compile(r"^\d+[.)]\s")
_LETTERED_ITEM = re.compile(r"^(?:[a-z]{1,2}[.)]|[-–•·●▪])\s")
_TABLE_ROW = re.compile(r"^\|\s")
# "Nr. 3", "z. B." and "1. Januar" end no sentence: the next word must open
# one, and the word before the stop must be longer than an abbreviation.
_SENTENCE_BREAK = re.compile(r"(?<=[a-zäöüß)]{3}[.!?;:])\s+(?=[A-ZÄÖÜ(„\"])")

TokenCounter = Callable[[str], int]


@dataclass(frozen=True)
class Passage:
    """`section_text[start:end]`, and the text handed to the model for it."""

    start: int
    end: int
    embedding_text: str


def _level(block: str) -> int:
    if _NUMBERED_PARAGRAPH.match(block) or _SUBHEADING.match(block):
        return _PARAGRAPH
    if _NUMBERED_ITEM.match(block):
        return _NUMBER
    if _LETTERED_ITEM.match(block):
        return _LETTER
    return _BLOCK


class _Section:
    def __init__(self, text: str, block_starts: Sequence[int], count: TokenCounter):
        self.text = text
        self.count = count
        starts = sorted({0, *(s for s in block_starts if 0 < s < len(text))})
        self.starts = starts
        self.blocks = [
            text[start:end].strip() for start, end in zip(starts, [*starts[1:], len(text)])
        ]
        self.levels = [_level(block) for block in self.blocks]

    def tokens(self, start: int, end: int) -> int:
        return self.count(self.text[start:end])

    def block_at(self, position: int) -> int:
        return bisect_right(self.starts, position) - 1

    # --- boundaries -------------------------------------------------------

    def split(self, start: int, end: int, budget: int) -> list[tuple[int, int]]:
        if self.tokens(start, end) <= budget:
            return [(start, end)]
        first = bisect_right(self.starts, start)
        inside = range(first, bisect_left(self.starts, end))
        if inside:
            level = min(self.levels[i] for i in inside)
            cuts = [self.starts[i] for i in inside if self.levels[i] == level]
        else:
            level = _BLOCK
            cuts = [
                start + match.end()
                for match in _SENTENCE_BREAK.finditer(self.text[start:end])
            ] or self._word_cuts(start, end, budget)
        pieces = [
            piece
            for piece_start, piece_end in zip([start, *cuts], [*cuts, end])
            for piece in (
                self.split(piece_start, piece_end, budget)
                if (piece_start, piece_end) != (start, end)
                else [(start, end)]
            )
        ]
        return self._merge(pieces, budget, only_small=level == _PARAGRAPH)

    def _word_cuts(self, start: int, end: int, budget: int) -> list[int]:
        """Halve a run without any sentence boundary, at a space if it has one."""
        middle = (start + end) // 2
        space = self.text.find(" ", middle, end)
        cut = space + 1 if 0 <= space < end - 1 else middle
        return [cut] if start < cut < end else []

    def _merge(
        self, pieces: list[tuple[int, int]], budget: int, *, only_small: bool
    ) -> list[tuple[int, int]]:
        """
        Fill passages up to the budget.

        Numbered paragraphs are separate rules, so two of them share a passage
        only if one is too small to stand alone.
        """
        merged = [pieces[0]]
        for piece in pieces[1:]:
            previous = merged[-1]
            joined = (previous[0], piece[1])
            if self.tokens(*joined) <= budget and (
                not only_small
                or min(self.tokens(*previous), self.tokens(*piece)) < SMALL_TOKENS
            ):
                merged[-1] = joined
            else:
                merged.append(piece)
        return merged

    # --- what a passage needs from its surroundings -------------------------

    def _starts_block(self, position: int) -> bool:
        return self.starts[self.block_at(position)] == position

    def lead_in(self, start: int) -> str:
        """The sentence an enumeration hangs on: "Der Unternehmer hat ...:"."""
        index = self.block_at(start)
        level = self.levels[index]
        if start == 0 or level not in (_NUMBER, _LETTER) or not self._starts_block(start):
            return ""
        for i in range(index - 1, -1, -1):
            is_item = self.levels[i] in (_NUMBER, _LETTER)
            if self.levels[i] >= level and is_item:
                continue
            if _TABLE_ROW.match(self.blocks[i]):
                return ""
            sentence = _SENTENCE_BREAK.split(self.blocks[i])[-1]
            open_ended = not sentence.endswith((".", "!", "?"))
            fits = self.count(sentence) <= _MAX_LEAD_IN_TOKENS
            return sentence if open_ended and fits else ""
        return ""

    def table_header(self, start: int) -> str:
        index = self.block_at(start)
        if not _TABLE_ROW.match(self.blocks[index]):
            return ""
        first = index
        while first > 0 and _TABLE_ROW.match(self.blocks[first - 1]):
            first -= 1
        if self.starts[first] >= start:
            return ""
        header = self.blocks[first]
        return header if self.count(header) <= _MAX_TABLE_HEADER_TOKENS else ""

    def overlap_start(self, start: int) -> int:
        """Begin one sentence earlier where the cut is not a structural one."""
        index = self.block_at(start)
        if start == 0 or _TABLE_ROW.match(self.blocks[index]):
            return start
        if self._starts_block(start):
            if self.levels[index] != _BLOCK or _TABLE_ROW.match(self.blocks[index - 1]):
                return start
            index -= 1
        block_start = self.starts[index]
        cuts = [
            block_start + match.end()
            for match in _SENTENCE_BREAK.finditer(self.text[block_start:start])
        ]
        previous = max((cut for cut in cuts if cut < start), default=block_start)
        return previous if self.tokens(previous, start) <= _MAX_OVERLAP_TOKENS else start

    def place(self, start: int, end: int) -> str:
        """Name the numbered paragraphs or the subsection a passage lies in."""
        index = self.block_at(start)
        inside = range(index, bisect_left(self.starts, end))
        numbers = [m.group(1) for i in inside if (m := _NUMBERED_PARAGRAPH.match(self.blocks[i]))]
        for i in range(index, -1, -1):
            if self.levels[i] != _PARAGRAPH:
                continue
            paragraph = _NUMBERED_PARAGRAPH.match(self.blocks[i])
            if paragraph:
                first, last = paragraph.group(1), (numbers or [paragraph.group(1)])[-1]
                return f"Absatz {first}" + (f" bis {last}" if last != first else "")
            # A passage that begins with its subheading needs no second one.
            fits = len(self.blocks[i].split()) <= _MAX_SUBHEADING_WORDS
            return self.blocks[i] if fits and self.starts[i] != start else ""
        return ""


def split_section(
    text: str,
    *,
    context: Sequence[str],
    block_starts: Sequence[int],
    count_tokens: TokenCounter,
) -> list[Passage]:
    """
    Split `text` into passages that cover it completely and in order.

    `context` names where the section comes from, for example the designation
    and the heading. `block_starts` are the offsets at which the source starts
    a new paragraph, list item or table row.
    """
    origin = " > ".join(part for part in context if part)
    whole = f"{origin}\n{text}" if origin else text
    limit = MODEL_TOKENS - _RESERVED_TOKENS
    if count_tokens(whole) <= limit:
        return [Passage(0, len(text), whole)]

    section = _Section(text, block_starts, count_tokens)
    passages = []
    for start, end in section.split(0, len(text), TARGET_TOKENS):
        overlap = section.overlap_start(start)
        place = section.place(start, end)
        heading = " > ".join(part for part in (origin, place) if part)
        if count_tokens(heading) > _MAX_CONTEXT_TOKENS:
            heading = origin if count_tokens(origin) <= _MAX_CONTEXT_TOKENS else ""
        # In order of usefulness; whatever no longer fits is left out.
        body = text[start:end].strip()
        lines = [body]
        for extra in (
            heading,
            section.table_header(start),
            section.lead_in(start),
            text[overlap:start].strip(),
        ):
            if extra and count_tokens("\n".join([extra, *lines])) <= limit:
                position = 1 if extra != heading and lines[0] == heading else 0
                lines.insert(position, extra)
        passages.append(Passage(start, end, "\n".join(lines)))
    return passages
