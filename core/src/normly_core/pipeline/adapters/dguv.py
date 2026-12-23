# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

from __future__ import annotations

import hashlib
import re
import sys
import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from normly_core.pipeline.docling_extraction import (
    DocumentExtractionError,
    extract_document,
    report_skipped_source,
)
from normly_core.pipeline.adapters.dguv_carriers import find_carriers
from normly_core.pipeline.docling_markdown import export_document_markdown
from normly_core.graph.domain import EdgeType
from normly_core.pipeline.domain import RawRecord, RawReference, RawSection, RightsRule
from normly_core.pipeline.numbered_headings import (
    MAX_HEADING_WORDS,
    NUMBERED_HEADING_PATTERN,
    is_numbered_heading,
    item_label,
)

# A paragraph marker: "§ 1", "§ 12", occasionally "§ 2a" in German legal
# numbering. Kept as one building block so the heading matcher below and the
# splitter in _logical_lines() can never drift apart.
_PARAGRAPH_MARKER = r"§\s*\d+[a-z]?"

# A heading line is a paragraph marker, optionally followed by its title.
# The title is optional on purpose: _split_paragraph_run() falls back to a bare
# marker heading when it cannot tell title from body text (see there), and
# real publications also set the marker and its title on two separate lines.
_HEADING_PATTERN = re.compile(rf"^{_PARAGRAPH_MARKER}(?:\s+\S.*)?$")

_MARKER_PATTERN = re.compile(_PARAGRAPH_MARKER)

_SENTENCE_END = (".", "!", "?")

# A §-heading's title is a noun phrase and never runs longer than this. The cap
# only bounds the search for the title/body boundary below; exceeding it means
# "no confident boundary found", not "cut here".
_MAX_HEADING_WORDS = 10

# German capitalises nouns, so a capitalised word is either a noun or the first
# word of a sentence. A capitalised word from this closed class of non-nouns is
# therefore a sentence start -- the cue used to find where a §-heading's title
# ends and its body begins inside one merged Docling text item. Lower-case
# occurrences ("Pflichten des Unternehmers") never match: the check requires an
# upper-case initial.
#
# Being a word list, it is necessarily incomplete, so it is only ever used
# where a missing word cannot fabricate anything:
#
# * _split_paragraph_run(), inside a run whose heading is already confirmed --
#   a missing opener costs a bare "§ N" heading instead of the full one.
# * _is_publication_title_line(), as one rejection test among several -- a
#   missing opener there is caught by the structural rules beside it, and a
#   heading is never admitted *because* a word is absent from this list.
#
# _is_heading_start() itself does not consult it: deciding a heading on "the
# word in front is not in this list" is what the designation test replaced --
# see the note there.
_SENTENCE_OPENERS = frozenset(
    """
    der die das dem den des dieser diese dieses diesem diesen
    ein eine einer eines einem einen kein keine keiner keinem keinen
    er sie es wer was welche welcher wenn sofern soweit solange während falls
    alle allen aller jeder jede jedes jedem jeden beide beiden
    bei für fuer nach vor zur zum im in an auf aus mit ohne über ueber unter
    durch gegen je pro von vom beim am ab bis neben seit trotz um zu
    und oder sowie auch als ferner außerdem ausserdem zusätzlich zusaetzlich
    darüber darueber daneben dabei dazu dadurch damit deshalb daher somit
    hierzu hierfür hierfuer insbesondere weiterhin ergänzend ergaenzend
    abweichend entsprechend zusammen gemeinsam gemäß gemaess gemäss
    ist sind war waren hat haben muss müssen muessen kann können koennen
    darf dürfen duerfen soll sollen wird werden gilt gelten liegt liegen
    """.split()
)

# Reference syntax: a "§ 5" inside running text is a cross-reference, not a new
# heading, and these are the words that typically follow one. Splitting on them
# would fabricate a section out of a sentence's middle.
_REFERENCE_FOLLOWERS = frozenset(
    {"absatz", "abs", "abs.", "satz", "nr", "nr.", "nummer", "buchstabe", "ff", "ff."}
)

# Docling merges visually adjacent lines into one text block -- designation
# ("DGUV Vorschrift 1") and title ("Grundsätze der Prävention") are two
# separate lines in the source PDF but arrive as a single Docling text item,
# unlike pdfplumber's per-line output. _logical_lines() restores the line
# breaks it can recognise (§-headings); the designation and its title carry no
# such marker, so they are split back apart here by the designation's known
# prefix rather than by assuming two separate elements.
#
# Covers both of DGUV's real numbering conventions (see
# https://publikationen.dguv.de/regelwerk/): "DGUV Vorschrift <N>" uses a
# plain running number (Vorschrift 1, Vorschrift 2, ...); "DGUV Regel",
# "DGUV Information", and "DGUV Grundsatz" instead use a "<NNN>-<NNN>"
# scheme where the first three digits mark the publication series (Regeln
# 100-xxx, Informationen 2xx-xxx, Grundsätze 3xx-xxx) -- e.g. "DGUV Regel
# 100-001", "DGUV Information 204-022", "DGUV Grundsatz 314-003".
_DESIGNATION_PATTERN = re.compile(
    r"^(DGUV (?:Vorschrift \d+|(?:Regel|Information|Grundsatz) \d{3}-\d{3}))\s*(.*)$"
)

_GERMAN_MONTHS = {
    "januar": 1, "februar": 2, "märz": 3, "april": 4, "mai": 5, "juni": 6,
    "juli": 7, "august": 8, "september": 9, "oktober": 10, "november": 11,
    "dezember": 12,
}


# Every form a publication prints its edition in. Day precision normalises to
# YYYY-MM-DD, month precision to YYYY-MM; both sort chronologically as strings,
# which `find_previous_edition` relies on.
_MONTH_NAMES = "|".join(name.capitalize() for name in _GERMAN_MONTHS)
_EDITION_DATE = (
    rf"(?:(?P<d>\d{{1,2}})\.\s*(?:(?P<dm>\d{{1,2}})\.|(?P<dmn>{_MONTH_NAMES}))\s*(?P<dy>\d{{4}})"
    rf"|(?P<mn>{_MONTH_NAMES})\s+(?P<my>\d{{4}})"
    r"|(?P<nm>\d{1,2})/(?P<ny>\d{4})"
    r"|(?P<iy>\d{4})[.-](?P<im>\d{2}))(?!\d)"
)
_LEADING_EDITION = re.compile(rf"^(?:vom\s+)?{_EDITION_DATE}\s*")
_LABELLED_EDITION = re.compile(
    rf"\b(?:Fassung|Ausgabe|Ausgabedatum)\s*:?\s*(?:vom\s+)?{_EDITION_DATE}"
)
_IMPRINT_EDITION = re.compile(rf"\bAusgabe(?:datum)?\s*:\s*{_EDITION_DATE}")
_STANDALONE_EDITION = re.compile(rf"^(?:vom\s+)?{_EDITION_DATE}$")


# Only a carrier puts a Vorschrift into force; the model text has no such date.
_EFFECTIVE_DATE = re.compile(rf"\b[Gg](?:ültig|ilt) ab\s+(?:dem\s+)?{_EDITION_DATE}")


def _edition_value(match: re.Match[str]) -> str | None:
    part = match.groupdict()
    if part["d"]:
        month = part["dm"] or _GERMAN_MONTHS[part["dmn"].lower()]
        try:
            return date(int(part["dy"]), int(month), int(part["d"])).isoformat()
        except ValueError:
            return None
    if part["mn"]:
        year, month = part["my"], _GERMAN_MONTHS[part["mn"].lower()]
    elif part["nm"]:
        year, month = part["ny"], part["nm"]
    else:
        year, month = part["iy"], part["im"]
    if not 1 <= int(month) <= 12:
        return None
    return f"{int(year):04d}-{int(month):02d}"


def _leading_edition(text: str) -> tuple[str | None, str]:
    """Split a leading edition date off `text`."""
    match = _LEADING_EDITION.match(text)
    if match is None:
        return None, text
    return _edition_value(match), text[match.end() :].strip()

# The Inkrafttreten/Außerkrafttreten section's heading -- matched by
# substring, case-insensitively, since the exact surrounding wording
# ("Inkrafttreten/Außerkrafttreten" vs. a future publication phrasing it
# slightly differently) is not itself the signal; "inkrafttreten" appearing
# in a §-heading reliably is. Carriers also print it as "In-Kraft-Treten".
_TAKES_EFFECT_HEADING = re.compile(r"in-?\s?kraft-?\s?treten", re.IGNORECASE)

# Isolates the clause naming whoever is being withdrawn: "tritt ... außer
# Kraft" is this section's one fixed phrase for it, regardless of how the
# surrounding sentence is otherwise worded ("Gleichzeitig tritt ... außer
# Kraft", "... tritt gleichzeitig außer Kraft", etc.) -- non-greedy so it
# stops at the FIRST "außer Kraft" rather than swallowing the rest of the
# section if the phrase repeats.
_RETIRING_CLAUSE = re.compile(r"(?:tritt|treten)\s+(.+?)\s+außer\s+Kraft", re.IGNORECASE | re.DOTALL)

# A predecessor named by its own modern DGUV designation (rare today, common
# once this system re-ingests a later edition of an already-known
# Vorschrift/Regel/Information/Grundsatz) -- reuses _DESIGNATION_PATTERN's
# own designation shape, unanchored so it can be found anywhere inside the
# retiring clause rather than only at its start.
_MODERN_PREDECESSOR = re.compile(
    r"DGUV (?:Vorschrift \d+|(?:Regel|Information|Grundsatz) \d{3}-\d{3})"
)

# The far more common case: a predecessor from before the DGUV numbering
# reform, named only by its free-text title in quotes ("„Bauarbeiten"" in a
# real, professionally typeset PDF; a reportlab-generated test fixture's
# Helvetica font cannot render „/" at all and collapses both to a plain "'"
# -- _normalise_quotes() below unifies every quote-like character to "'"
# before this pattern ever runs, so it only has to handle one form.
_QUOTED_PREDECESSOR_TITLE = re.compile(r"'([^']+)'")

# Every quote-like character this text might contain, normalised to a
# single straight apostrophe before pattern-matching: German „low-high"
# double quotes and their single-quote counterpart (‚...') as real PDFs set
# them, plain typographic single quotes ('...'), and the plain ASCII quotes
# a reportlab-generated fixture actually produces.
_QUOTE_CHARACTERS = "„“‚‘’\"'"


def _normalise_quotes(text: str) -> str:
    for character in _QUOTE_CHARACTERS:
        text = text.replace(character, "'")
    return text


def _extract_predecessor_reference(
    lines: list[str], issuer: str = "DGUV"
) -> RawReference | None:
    """Find the Inkrafttreten/Außerkrafttreten section within an already
    logical-line-split document (see `_logical_lines`) and, if it names a
    predecessor being withdrawn, return the RawReference for it.

    Mirrors extract_structure()'s own heading-boundary walk (a section runs
    from its own heading line up to, but not including, the next heading
    line) rather than diverging from it -- this has to run here, before
    `RawRecord` is constructed, since `RawRecord` is frozen and
    `extract_structure()` itself is only called later, separately, by the
    runner.
    """
    section_body: list[str] = []
    in_target_section = False
    for line in lines:
        if _HEADING_PATTERN.match(line):
            # An empty match is a table-of-contents line; keep looking.
            if section_body:
                break
            in_target_section = bool(_TAKES_EFFECT_HEADING.search(line))
            continue
        if in_target_section:
            section_body.append(line)

    if not section_body:
        return None

    text = " ".join(section_body)
    clause_match = _RETIRING_CLAUSE.search(text)
    if clause_match is None:
        return None
    clause = clause_match.group(1)

    modern_match = _MODERN_PREDECESSOR.search(clause)
    if modern_match is not None:
        # A carrier withdraws its own earlier text, never another carrier's.
        return RawReference(
            target_issuer=issuer, target_designation=modern_match.group(0),
            edge_type=EdgeType.REPLACES,
            target_edition=_leading_edition(clause[modern_match.end() :].strip())[0],
        )

    quoted_match = _QUOTED_PREDECESSOR_TITLE.search(_normalise_quotes(clause))
    if quoted_match is not None:
        return RawReference(
            target_issuer=issuer, target_designation=quoted_match.group(1),
            edge_type=EdgeType.REPLACES,
        )

    return None


def _is_publication_title_line(lead: str) -> bool:
    """Is this lead text the publication's own designation-and-title line?

    `_DESIGNATION_PATTERN` alone cannot answer that: its tail is `\\s*(.*)$`,
    so it accepts anything glued behind the designation number, including a
    whole second sentence ("DGUV Vorschrift 1 Grundsätze der Prävention
    Ausweislich § 14 ArbSchG trägt ..."). The tail therefore has to look like a
    title as well, and a DGUV title is a plain noun phrase:

    * it opens with a capitalised word -- its head noun -- with only an issue
      date allowed in front. A designation continued by prose opens with a verb
      instead ("DGUV Vorschrift 1 regelt ...", "... nennt folgende ...").
    * it stays within the length a heading title stays within.
    * German capitalises nouns and nothing else, so inside a noun phrase the
      capitalised words are separated by lower-case function words ("Grundsätze
      der Prävention", "Betriebsärzte und Fachkräfte für Arbeitssicherheit").
      Two capitalised words in a row therefore mark a new constituent -- a
      sentence starting behind the title ("... der Prävention Ausweislich § 14
      ...", "... im Betrieb Laut § 5 ..."). The title's own first two words are
      exempt: a title's opening word is capitalised whatever it is, so an
      adjective may legitimately stand before its noun there ("Erste Hilfe im
      Betrieb").
    * it contains no capitalised sentence opener beyond its own first word.
      That word list is incomplete by construction (see `_SENTENCE_OPENERS`) --
      it is one test among several here, never the test, and the structural
      rule above is what catches the openers it does not know.
    """
    match = _DESIGNATION_PATTERN.match(lead)
    if match is None:
        return False
    tail = _leading_edition(match.group(2).strip())[1]
    words = tail.split()
    if not words:
        # Designation alone on the line; the title is set elsewhere or absent.
        return True
    if not words[0][:1].isupper():
        return False
    if len(words) > _MAX_HEADING_WORDS:
        return False
    if any(
        word[:1].isupper() and previous[:1].isupper()
        for previous, word in zip(words[1:], words[2:])
    ):
        return False
    return not any(
        word[:1].isupper() and word.strip(",.;:()").lower() in _SENTENCE_OPENERS
        for word in words[1:]
    )


def _heading_has_a_title(run: str) -> bool:
    """Does the text behind this marker separate into a title and a body?

    The evidence on the marker's other side. `_split_paragraph_run()` falls
    back to a bare "§ N" heading whenever it cannot tell one from the other,
    and that is exactly what happens when the marker is a cross-reference and
    everything behind it is the rest of a sentence ("§ 14 ArbSchG trägt der
    Unternehmer die Kosten.").
    """
    return _MARKER_PATTERN.fullmatch(_split_paragraph_run(run)[0]) is None


def _is_heading_start(text: str, match: re.Match[str], *, is_first_marker: bool) -> bool:
    """Does this paragraph marker start a heading, or is it a cross-reference?

    Both look identical to a regex; what separates them is their surroundings.
    A heading is followed by its title -- a capitalised noun -- and preceded
    either by nothing, by the end of the previous section's last sentence, or
    by the publication's title line. A cross-reference sits inside a sentence:
    it is introduced by a lower-case word ("nach § 5", "gemäß § 12") and
    followed either by a lower-case word or by reference syntax ("§ 5 Absatz
    2").

    The title line is the awkward case: it ends in a capitalised noun with no
    full stop ("... Grundsätze der Prävention § 1 Geltungsbereich"), so a
    capitalised word before the marker has to be allowed to precede a heading.
    That allowance is deliberately kept as narrow as the case that needs it:

    * `is_first_marker` -- only the item's *first* marker can be preceded by
      the publication's own title. Every later marker in the same item sits
      after body text, where a capitalised word before a "§" is a sentence
      start, not a title tail ("... zu tragen. Nach § 14 DGUV Vorschrift 1
      ...", "Ausweislich § 3 ..."), so those require a real sentence boundary.
    * `_is_publication_title_line()` -- and even the first marker must actually
      have that title line in front of it: the lead text must be the
      publication's designation *and nothing but its title* ("DGUV Vorschrift 1
      Grundsätze der Prävention § 1 ..."). Anything else in front of a first
      marker is a sentence. Testing the designation alone was not enough: a
      sentence glued onto the title with no punctuation between them ("... der
      Prävention Ausweislich § 14 ArbSchG trägt ...") still opens with the
      designation, so the title's own shape has to be checked as well.
    * `_heading_has_a_title()` -- and the allowance wants corroboration from
      the marker's other side too. It exists for a heading, and a heading is a
      marker plus its title; where no title can be told apart from what follows
      the marker, nothing supports splitting here.

    The designation test replaces an earlier attempt that instead rejected a
    known list of sentence-opening words (`_SENTENCE_OPENERS`). That direction
    cannot be finished: it closed "Nach § 14 ..." and "Gemäß § 12 ..." but not
    "Ausweislich § 14 ...", not the ß-less "Gemäss § 12 ...", and by
    construction not "Es gelten folgende Vorschriften: § 14 ...", where the
    word before the marker is a capitalised noun like a title's last word.
    Asking instead for the one shape the allowance exists for turns an
    open-ended exclusion list into a closed positive match.

    `_DESIGNATION_PATTERN` is anchored and applied with `.match()`. The anchor
    is what does the work: cover text before the designation denies the
    allowance, so a sentence that merely names a publication ("... nach der
    DGUV Vorschrift 1 § 5 ...") cannot readmit the fabrication. `.search()`
    would behave identically here -- the pattern carries `^` and no MULTILINE
    flag, and the lead text is newline-free by the time it arrives (see
    _logical_lines(), which joins on spaces) -- so `.match()` is chosen only
    for saying plainly what the pattern already requires. The same anchored
    assumption carries the designation/title split in _fetch_file(), where such
    an item would be misread first anyway.

    Every guard fails towards "not a heading". The cost of that is a section
    whose heading is not recognised -- its text is kept, merged into what
    precedes it. The cost of the opposite error is a fabricated section, the
    sentence's opening word orphaned into the previous one, and the rest of a
    perfectly ordinary sentence filed under a heading that does not exist.
    """
    following = text[match.end() :].lstrip().split(" ", 1)[0]
    if not following[:1].isupper():
        return False
    if following.rstrip(",.;:").lower() in _REFERENCE_FOLLOWERS:
        return False

    preceding = text[: match.start()].rstrip()
    if not preceding:
        return True
    previous_word = preceding.rsplit(" ", 1)[-1]
    if previous_word.endswith(_SENTENCE_END):
        return True
    # A lower-case word before the marker means the marker is part of that
    # sentence, so it cannot be a heading.
    if previous_word[:1].islower():
        return False
    if not is_first_marker:
        return False
    if not _is_publication_title_line(preceding):
        return False
    # The run this marker would open, bounded by the next marker: what lies
    # beyond that belongs to the next run either way, and shortening the text
    # under test cannot invent a title where there is none.
    next_marker = _MARKER_PATTERN.search(text, match.end())
    run_end = next_marker.start() if next_marker else len(text)
    return _heading_has_a_title(text[match.start() : run_end].strip())


def _split_paragraph_run(run: str) -> list[str]:
    """Split one "§ N ..." run into a heading line and, if present, a body line.

    Docling hands over whatever its layout model considered one block. That is
    a single line ("§ 1 Geltungsbereich") for a PDF whose paragraphs are set
    apart by blank lines, but a whole continuously-set page -- heading and body
    glued together with spaces -- for one that is not. Both shapes reach this
    function; the line break between title and body has to be reconstructed.
    """
    marker_match = _MARKER_PATTERN.match(run)
    assert marker_match is not None
    marker = f"§ {run[marker_match.start() : marker_match.end()].lstrip('§').strip()}"
    words = run[marker_match.end() :].split()
    if not words:
        return [marker]

    # Where does the title end? A capitalised sentence opener starts the body.
    # The title's own first word is skipped: it is the title, whatever it is.
    boundary: int | None = None
    for index, word in enumerate(words[: _MAX_HEADING_WORDS + 1]):
        if index == 0:
            continue
        if word[:1].isupper() and word.strip(",.;:()").lower() in _SENTENCE_OPENERS:
            boundary = index
            break
        if word.endswith(_SENTENCE_END):
            # A sentence ended before any opener was found: past this point
            # everything is body text, so no boundary can be recovered.
            break

    if boundary is not None:
        return [f"{marker} {' '.join(words[:boundary])}", " ".join(words[boundary:])]

    if len(words) <= _MAX_HEADING_WORDS and not any(
        word.endswith(_SENTENCE_END) for word in words
    ):
        # No sentence in sight and short enough: the whole run is a heading --
        # the shape Docling produces for a PDF with blank lines between
        # paragraphs, where one text item really is one line.
        return [f"{marker} {' '.join(words)}"]

    # Body text is in here but the boundary is not recoverable. Keep the marker
    # as the heading and hand the rest over as body: a bare "§ N" heading is
    # less useful than the real one, but nothing is lost or invented.
    return [marker, " ".join(words)]


def _logical_lines(text: str) -> list[str]:
    """Rebuild the logical lines of one Docling text item.

    Docling's layout model merges visually adjacent lines into a single text
    item, and how much it merges depends on the source PDF's spacing -- from
    one item per line to one item per page. This restores the line structure
    extract_structure() needs, using the §-paragraph markers Docling's own
    element classification does not reliably expose (it labels them ListItem;
    see tests/pipeline/test_dguv_adapter.py).
    """
    text = " ".join(text.split())
    if not text:
        return []

    # "First marker" is counted over every marker in the item, not over the
    # ones that turned out to be headings: what the allowance in
    # _is_heading_start() exists for is a marker that can still have the
    # publication's title in front of it, and only the very first one can.
    starts = [
        match
        for position, match in enumerate(_MARKER_PATTERN.finditer(text))
        if _is_heading_start(text, match, is_first_marker=position == 0)
    ]
    if not starts:
        return [text]

    lines = []
    lead = text[: starts[0].start()].strip()
    if lead:
        lines.append(lead)
    for position, match in enumerate(starts):
        end = starts[position + 1].start() if position + 1 < len(starts) else len(text)
        lines.extend(_split_paragraph_run(text[match.start() : end].strip()))
    return lines



# --- Document kinds ---------------------------------------------------------

_KIND_PATTERN = re.compile(r"^DGUV (Vorschrift|Regel|Information|Grundsatz) ")
VORSCHRIFT = "Vorschrift"
GUIDANCE_SUFFIX = " DA"


def _kind(designation: str) -> str | None:
    match = _KIND_PATTERN.match(designation)
    return match.group(1) if match else None


# Files are recognised by their "dguv" prefix, whatever the separator or case,
# so that both `dguv_vorschrift_2.pdf` and a portal download such as
# `DGUV_Information_215-520_Titel.pdf` are read. Other sources share the
# directory, so the prefix itself is required.
# DGUV's portal names its downloads "vorschrift1.pdf, inline.pdf" and
# "100-001.pdf, inline.pdf", without the prefix.
_FILE_PATTERN = re.compile(
    r"^(?:dguv[_\- .]|vorschrift[_\- .]*\d|[123]\d{2}-\d{3}(?!\d)).*\.pdf$", re.IGNORECASE
)
_FILENAME_HINT = re.compile(
    r"(?<![a-zäöü])(vorschrift|regel|information|grundsatz)"
    r"(?:[_\- .]*(\d{3})[_\- .](\d{3})(?!\d)|[_\- .]*(\d+)(?!\d))?",
    re.IGNORECASE,
)
_BARE_NUMBER = re.compile(r"^(?:dguv[_\- .]+)?([123])(\d{2})-(\d{3})(?!\d)", re.IGNORECASE)
_SERIES = {"1": "Regel", "2": "Information", "3": "Grundsatz"}


def _filename_hint(path: Path) -> tuple[str | None, str | None]:
    """Return the (kind, designation) the operator's file name claims."""
    number_only = _BARE_NUMBER.match(path.stem)
    if number_only is not None:
        series, rest, serial = number_only.groups()
        kind = _SERIES[series]
        return kind, f"DGUV {kind} {series}{rest}-{serial}"
    match = _FILENAME_HINT.search(path.stem)
    if match is None:
        return None, None
    kind = match.group(1).capitalize()
    if kind == VORSCHRIFT:
        number = match.group(4) or None
    else:
        number = f"{match.group(2)}-{match.group(3)}" if match.group(2) else None
    return kind, f"DGUV {kind} {number}" if number else None


def _names_several_works(path: Path) -> bool:
    """
    Does the file name announce more than one publication?

    Carriers bind a Vorschrift and the Regel explaining it into one PDF. One
    record cannot carry two rights classes, and reading it as the Vorschrift
    would release the protected Regel as an official work.
    """
    return (
        len({match.group(1).lower() for match in _FILENAME_HINT.finditer(path.stem)}) > 1
    )


_PROTECTED_TITLE_LINE = re.compile(r"DGUV (?:Regel|Information|Grundsatz) \d{3}-\d{3}")


# --- Front matter -----------------------------------------------------------

_MAX_FRONT_PAGE = 5
_MAX_FRONT_LINES = 80
_MAX_TITLE_WORDS = 14
_MAX_CONTEXT_WORDS = 12

_DESIGNATION_ANYWHERE = re.compile(
    r"(?<!\w)DGUV (?:Vorschrift \d+|(?:Regel|Information|Grundsatz) \d{3}-\d{3})(?![\d-])"
)
# A designation behind one of these is another document being cited.
_CITATION_WORDS = frozenset(
    """
    zu zur zum nach gemäß gemäss siehe vgl vgl. der die das den dem des und oder
    in im mit von aus auf bisher bisherige ehemals früher ersetzt durch
    """.split()
)
_TITLE_CONNECTORS = frozenset("und oder für bei mit von der die das des zur zum in im".split())
_LEGAL_FORM = re.compile(r"^(?:Unfallverhütungsvorschrift|Mustertext|Muster)\b", re.IGNORECASE)
_NOT_A_TITLE = re.compile(
    r"^Vorschriften\b|^Regelwerk\b|-$|@|www\.|https?:|\bTel|Herausge|Inhalt|Unfallverhütungsvorschrift|Mustertext"
    r"|Impressum|Überreicht|Bestell|Artikelnummer|\be\.\s?V\.|\bDGUV\b"
    r"|Deutsche Gesetzliche Unfallversicherung",
    re.IGNORECASE,
)


def _canonical(text: str) -> str:
    """Unify the spellings of a designation ("DGUV-Regel", en dashes)."""
    text = " ".join(text.split())
    text = re.sub(r"(?<=\d)\s?[‐‑‒–]\s?(?=\d)", "-", text)
    text = re.sub(r"\bDGUV\s?[-‑–]\s?(?=Vorschrift|Regel|Information|Grundsatz)", "DGUV ", text)
    # Some covers print the bare number in front of the full designation.
    return re.sub(r"^\d{3}-\d{3}\s+(?=DGUV )", "", text)


def _as_title(text: str) -> str | None:
    """Return `text` if it reads like a publication's title, else `None`."""
    text = text.strip(" „“\"'")
    words = text.split()
    if (
        not words
        or len(words) > _MAX_TITLE_WORDS
        or not words[0][:1].isupper()
        or text.endswith((".", ";", ":"))
        or _MARKER_PATTERN.search(text)
        or _NOT_A_TITLE.search(text)
        or _LABELLED_EDITION.search(text)
        or _STANDALONE_EDITION.match(text)
        or _EFFECTIVE_DATE.search(text)
        or find_carriers(text)
    ):
        return None
    return text


@dataclass(frozen=True)
class _Identity:
    designation: str
    title: str | None
    edition: str | None


def _find_designation(
    front: list[str], hint_kind: str | None, hint_designation: str | None
) -> tuple[str, int, str]:
    """
    Find the publication's own designation, its line and the text behind it.

    Candidates are ranked by how clearly they are the publication naming
    itself rather than citing another one. Only the best rank present counts,
    and it must agree on one designation: a competing one returns "" and the
    record goes to review instead of being filed under a guess. A file name
    narrows the candidates but never supplies one the text does not contain.
    """
    ranked: dict[int, list[tuple[str, int, str]]] = {}
    for index, line in enumerate(front):
        for match in _DESIGNATION_ANYWHERE.finditer(line):
            designation = match.group(0)
            if hint_kind and _kind(designation) != hint_kind:
                continue
            if hint_designation and designation != hint_designation:
                continue
            before = line[: match.start()].strip()
            behind = line[match.end() :].strip()
            if not before and _is_publication_title_line(line):
                rank = 0
            elif behind.startswith(")") and _LEGAL_FORM.match(
                before.rstrip("(").strip().rsplit(" ", 1)[-1]
            ):
                # The title stands in front of the bracket; what follows it on
                # a merged cover line is the edition or the carrier.
                rank, behind = 0, behind[1:].strip()
                if not _STANDALONE_EDITION.match(behind):
                    behind = ""
            elif not before:
                rank = 1
            else:
                words = before.rstrip("(").split()
                if (
                    len(words) > _MAX_CONTEXT_WORDS
                    or not words
                    or words[-1].lower() in _CITATION_WORDS
                    or behind.strip(") ")
                ):
                    continue
                rank, behind = 2, ""
            ranked.setdefault(rank, []).append((designation, index, behind))
    if not ranked:
        return "", -1, ""
    best = ranked[min(ranked)]
    if len({designation for designation, _, _ in best}) != 1:
        return "", -1, ""
    # Prefer the occurrence that carries the title.
    return max(best, key=lambda candidate: bool(candidate[2]))


_IMPLEMENTING_GUIDANCE = re.compile(r"^(?:DA\b|Durchführungsanweisung(?:en)?\b)")
_COVER_LINES = 8


def _continued_title(title: str, front: list[str]) -> str:
    """Complete a title that breaks off in front of its last noun."""
    if title not in front or title.split()[-1].lower() not in _TITLE_CONNECTORS:
        return title
    for line in front[front.index(title) + 1 :][:1]:
        rest = re.sub(r"\s*\(DGUV [^)]*\)\s*$", "", line).strip()
        if _as_title(rest):
            return f"{title} {rest}"
    return title


def _identify(
    front: list[str],
    all_lines: list[str],
    hint_kind: str | None,
    hint_designation: str | None,
) -> _Identity:
    designation, index, tail = _find_designation(front, hint_kind, hint_designation)
    if not designation:
        return _Identity("", None, None)

    guidance = _IMPLEMENTING_GUIDANCE.match(tail)
    if guidance or any(_IMPLEMENTING_GUIDANCE.match(line) for line in front[:_COVER_LINES]):
        # The guidance on a Vorschrift is a document of its own.
        designation += GUIDANCE_SUFFIX
        tail = tail[guidance.end() :].strip() if guidance else tail
    edition, tail = _leading_edition(tail)
    # Docling can merge the edition line into the title line.
    label = _LABELLED_EDITION.search(tail)
    title: str | None = (tail[: label.start()] if label else tail).strip() or None
    if title is None:
        # The title stands beside the designation. A designation in brackets
        # or behind other text follows its title; a bare one precedes it.
        line = front[index]
        before = line[: line.index(designation)].strip(" (")
        before = re.sub(r"\s*Unfallverhütungsvorschrift$", "", before)
        undated = [text for text in front[index + 1 :] if not _STANDALONE_EDITION.match(text)]
        following = [_as_title(text) for text in undated[:2]]
        preceding = [_as_title(text) for text in reversed(front[max(0, index - 3) : index])]
        neighbours = (
            [_as_title(before), *preceding, *following]
            if line != designation
            else [*following, *preceding]
        )
        title = next((text for text in neighbours if text), None)
        if title:
            title = _continued_title(title, front)

    if edition is None:
        edition = _find_edition(front, all_lines, _kind(designation))
    return _Identity(designation, title, edition)


def _find_edition(
    front: list[str], all_lines: list[str], kind: str | None
) -> str | None:
    """
    Read the edition from its label, or from a date standing on its own line.

    Dates of a resolution, an approval or an entry into force are not editions
    and carry other words in front, so an unlabelled date inside a sentence is
    never used. Publications often print "Ausgabe:" in an imprint at the end.
    """
    own = [line for line in front if not re.search("ersetzt|bisher|außer Kraft", line)]
    labelled = [
        value
        for line in own
        for match in _LABELLED_EDITION.finditer(line)
        if (value := _edition_value(match))
    ]
    if not labelled and kind != VORSCHRIFT:
        labelled = [
            value
            for line in all_lines
            for match in _IMPRINT_EDITION.finditer(line)
            if (value := _edition_value(match))
        ]
    if labelled:
        # "Ausgabe Oktober 2011, aktualisierte Fassung Mai 2020" is the latter.
        return max(labelled)
    standalone = {
        value
        for line in own
        if (match := _STANDALONE_EDITION.match(line)) and (value := _edition_value(match))
    }
    # "1. Juni 2001" on the title page and "Juni 2001" on the cover agree.
    exact = max(standalone, key=len, default=None)
    return exact if all((exact or "").startswith(value) for value in standalone) else None


_CARRIER_RESOLUTION = re.compile(
    r"Vertreterversammlung[^.]{0,200}?beschlossen|beschlossen[^.]{0,120}?Vertreterversammlung"
)


_CARRIER_EXTRACT = re.compile(r"Auszug für die [^.]{3,120}? aus der Klassifikation")
_IMPRINT_LINES = 12


def _effective_date(front: list[str]) -> str | None:
    """
    Return the date a carrier's version takes effect, if the cover names one.

    Some carriers print no other date. It then stands in for the edition,
    because two versions without any could not be told apart. It says nothing
    about the edition of the model text, so it is never used to look that up.
    """
    dates = {
        value
        for line in front
        for match in _EFFECTIVE_DATE.finditer(line)
        if (value := _edition_value(match))
    }
    return dates.pop() if len(dates) == 1 else None


def _find_issuer(front: list[str], all_lines: list[str], path: Path) -> str | None:
    """
    Tell DGUV's model text from a carrier's own version of a Vorschrift.

    `None` means the document shows signs of a carrier version without naming
    exactly one carrier. Filing it as the model text would present one
    carrier's law as everybody's, so it goes to review.
    """
    named = find_carriers(" ".join(front))
    if len(named) == 1:
        return next(iter(named))

    text = " ".join(all_lines)
    resolutions = list(_CARRIER_RESOLUTION.finditer(text))
    near = {
        carrier
        for match in resolutions
        for carrier in find_carriers(text[max(0, match.start() - 300) : match.end() + 300])
    }
    if len(near) == 1:
        return next(iter(near))
    if named or near:
        return None

    # A cover may show the carrier as a logo only. Its own version still names
    # it in the extract from the industry classification, or in the imprint.
    extract = {
        carrier
        for match in _CARRIER_EXTRACT.finditer(text)
        for carrier in find_carriers(match.group(0))
    }
    imprint = {
        carrier
        for line in all_lines[-_IMPRINT_LINES:]
        if len(line.split()) <= _MAX_CONTEXT_WORDS
        for carrier in find_carriers(line)
    }
    for evidence in (extract, imprint):
        if len(evidence) == 1:
            return next(iter(evidence))
    claimed = find_carriers(path.stem.replace("_", " ").replace("-", " ").upper())
    in_force = any(_EFFECTIVE_DATE.search(line) for line in front)
    if resolutions or extract or imprint or claimed or in_force:
        return None
    return "DGUV"


def _adopted_from_model(designation: str, edition: str | None) -> RawReference:
    return RawReference(
        target_issuer="DGUV", target_designation=designation,
        edge_type=EdgeType.ADOPTED_FROM, target_edition=edition,
    )


# DGUV publishes this Regel, like the Vorschrift 2 it explains, as a model
# text that every carrier completes and issues itself.
_CARRIER_ISSUED_PUBLICATIONS = frozenset({"DGUV Regel 100-002"})
_MODEL_PLACEHOLDER = re.compile(r"jeweiligen\s+Unfallversicherungsträgers\s+einsetzen")


def _find_publication_issuer(front: list[str], lines: list[str], path: Path) -> str | None:
    """
    Tell the model text of a carrier-issued publication from a carrier's own.

    The imprint names the DGUV in both, and the carrier stands in the preface.
    The model text shows by the places it leaves for the carrier to fill in.
    As for a Vorschrift, `None` means the issuer is unclear.
    """
    sections = _split_sections(lines, _is_publication_heading)[1]
    preface = find_carriers(
        " ".join(line for heading, body in sections if "Vorbemerkung" in heading for line in body)
    )
    cover = find_carriers(" ".join(front))
    named = (preface & cover) or (preface | cover)
    if _MODEL_PLACEHOLDER.search(" ".join(lines)):
        named.add("DGUV")
    named |= find_carriers(path.stem.replace("_", " ").replace("-", " ").upper())
    return named.pop() if len(named) == 1 else None


# --- Structure --------------------------------------------------------------

# Dot leaders mark a table of contents. Its lines look exactly like headings.
_CONTENTS_LINE = re.compile(r"\.{4,}|(?:\.\s){4,}|…{2,}")
_APPENDIX_START = re.compile(
    r"^((?:Anlage|Anhang)(?:\s+(?:\d+[a-z]?|[A-Z]|[IVX]+))?)(?=\s|:|$)"
    r"(\s*\(zu\s[^)]*\))?\s*[:–-]?\s*"
)
_CHAPTER_HEADING = re.compile(
    r"^(?:(?:Erstes|Zweites|Drittes|Viertes|Fünftes|Sechstes|Siebtes|Achtes|Neuntes|Zehntes)"
    r"\s+Kapitel|(?:Kapitel|Abschnitt)\s+(?:\d+|[IVX]+))\s*[:–-]?(?:\s+[A-ZÄÖÜ].*)?$"
)
_UNNUMBERED_HEADINGS = frozenset({"Vorwort", "Vorbemerkung", "Einleitung", "Präambel"})


def _split_appendix(text: str) -> list[str] | None:
    """Split "Anlage 1 (zu § 2) Title body" into heading and body lines."""
    match = _APPENDIX_START.match(text)
    if match is None:
        return None
    heading = (match.group(1) + (match.group(2) or "")).strip()
    rest = text[match.end() :].strip()
    if not rest:
        return [heading]
    first = rest.split(" ", 1)[0]
    if not first[:1].isupper() or first.rstrip(",.;:").lower() in (
        _REFERENCE_FOLLOWERS | {"abschnitt", "teil"}
    ):
        return None
    if len(rest.split()) <= MAX_HEADING_WORDS and not rest.endswith((*_SENTENCE_END, ";", ",")):
        return [f"{heading} {rest}"]
    # Without the "(zu § N)" bracket a long line may be a sentence about the
    # appendix ("Anlage 1 Buchstabe a gilt ..."), so it is not split.
    return [heading, rest] if match.group(2) else None


# Symbol fonts put their check boxes and bullets into the private use area.
_PRIVATE_USE = re.compile("[\ue000-\uf8ff]")


def _clean(text: str) -> str:
    """Drop soft hyphens kept from line breaks, and symbol-font glyphs."""
    text = _PRIVATE_USE.sub(" ", re.sub("\u00ad\\s*", "", text))
    # Covers that print a line twice, one above the other, extract it twice.
    words = text.split()
    half = len(words) // 2
    if half >= 2 and len(words) % 2 == 0 and words[:half] == words[half:]:
        return " ".join(words[:half])
    return text


def _item_text(item: object) -> str:
    """
    The item's text, with the number Docling keeps apart from list items.

    Without it "(3)" and "2." would be missing, and with them every way to
    cite a paragraph or number inside a section.
    """
    text = _clean(getattr(item, "text", None) or "")
    marker = getattr(item, "marker", None) or ""
    if text and getattr(item, "enumerated", False) and not text.startswith(marker):
        return f"{marker} {text}"
    return text


def _table_lines(table: object) -> list[str]:
    """
    Return one line per table row, cells separated by "|".

    Whole parts of a Vorschrift exist only as tables, such as the care groups
    in Anlage 2 of DGUV Vorschrift 2. The leading "|" also keeps a row that
    begins with "§ 3" or "Anlage 1" from being read as a heading.
    """
    if item_label(table) == "document_index":
        return []
    lines = []
    for row in getattr(getattr(table, "data", None), "grid", None) or []:
        cells: list[str] = []
        previous = None
        for cell in row:
            # A cell spanning several columns appears once per column.
            if cell is not previous and cell != previous:
                cells.append(" ".join(_clean(cell.text).split()))
            previous = cell
        if any(cells):
            lines.append(f"| {' | '.join(cells)} |")
    return lines


def _pages(item: object) -> list[int]:
    return [
        page
        for entry in (getattr(item, "prov", None) or [])
        if isinstance((page := getattr(entry, "page_no", None)), int)
    ]


def _with_whole_cover(
    document: object, items: list[tuple[str, object]]
) -> list[tuple[str, object]]:
    """
    Add the text on the first page that is missing from the reading order.

    Docling leaves text inside a cover picture and in the page footer out of
    the reading order. On DGUV's older Vorschriften the designation and the
    edition stand exactly there. They identify the document but are not body
    text, so only the front matter sees them.
    """
    known = {id(item) for _, item in items}
    missing = [
        (_clean(item.text), item)
        for item in getattr(document, "texts", None) or []
        if getattr(item, "text", None)
        and _pages(item)[:1] == [1]
        and id(item) not in known
    ]
    behind_cover = next(
        (n for n, (_, item) in enumerate(items) if _pages(item)[:1] != [1]), len(items)
    )
    return items[:behind_cover] + missing + items[behind_cover:]


def _join_split_markers(
    items: list[tuple[str, object]]
) -> list[tuple[str, object]]:
    """Rejoin "§ 1" with a title that is set as a heading of its own."""
    joined: list[tuple[str, object]] = []
    for text, item in items:
        if (
            joined
            and _MARKER_PATTERN.fullmatch(joined[-1][0].strip())
            and item_label(item) == "section_header"
            and text[:1].isupper()
            and not _CHAPTER_HEADING.match(text)
            and _split_appendix(text) is None
        ):
            joined[-1] = (f"{joined[-1][0].strip()} {text.strip()}", joined[-1][1])
        else:
            joined.append((text, item))
    return joined


def _vorschrift_lines(text: str) -> list[str]:
    text = " ".join(text.split())
    if _CONTENTS_LINE.search(text):
        return [text]
    untitled = _UNTITLED_PARAGRAPH.match(text)
    if untitled is not None:
        return list(untitled.groups())
    return _split_appendix(text) or _logical_lines(text)


def _publication_lines(text: str, label: str) -> list[str]:
    """
    Keep an item as one line, with a blank line in front of a heading.

    `RawRecord` carries text but no Docling labels, so the blank line is how
    `extract_structure()` learns which numbered lines were real headings.
    """
    text = " ".join(text.split())
    if not text:
        return []
    if _CONTENTS_LINE.search(text):
        return [text]
    appendix = _split_appendix(text)
    if appendix:
        return ["", *appendix]
    if text in _UNNUMBERED_HEADINGS or is_numbered_heading(text, label):
        return ["", text]
    return [text]


# "§ 22 Jugendarbeitsschutzgesetz lautet:" quotes another law.
_LAW_NAME_ENDINGS = ("gesetz", "gesetzes", "gesetzbuch", "gesetzbuches", "verordnung")
_UNTITLED_PARAGRAPH = re.compile(rf"^({_PARAGRAPH_MARKER})\s+(\(1\)\s.+)$")


def _is_vorschrift_heading(line: str, _after_blank: bool) -> bool:
    if _HEADING_PATTERN.match(line):
        # "§ 23 Abs. 1 in der Fassung ..." cites a paragraph.
        follower = _MARKER_PATTERN.sub("", line, count=1).split()[:1]
        if not follower:
            return True
        word = follower[0].rstrip(",.;:").lower()
        return word not in _REFERENCE_FOLLOWERS and not word.endswith(_LAW_NAME_ENDINGS)
    appendix = _split_appendix(line)
    return appendix is not None and len(appendix) == 1


def _is_publication_heading(line: str, after_blank: bool) -> bool:
    if not after_blank:
        return False
    if line in _UNNUMBERED_HEADINGS or _split_appendix(line) == [line]:
        return True
    match = NUMBERED_HEADING_PATTERN.fullmatch(line)
    return (
        match is not None
        and len(match.group(2).split()) <= MAX_HEADING_WORDS
        and match.group(2)[:1].isupper()
        and not match.group(2).endswith((".", "!", "?", ";", ":"))
    )


def _heading_key(heading: str) -> str:
    marker = _MARKER_PATTERN.match(heading) or _APPENDIX_START.match(heading)
    return " ".join((marker.group(0) if marker else heading).split())


def _split_sections(
    lines: list[str], is_heading: Callable[[str, bool], bool]
) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """Return the lines before the first heading and the (heading, body) pairs."""
    preamble: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    chapter: str | None = None
    after_blank = True
    for raw in lines:
        line = raw.strip()
        if not line:
            after_blank = True
            continue
        if _CONTENTS_LINE.search(line):
            continue
        if is_heading(line, after_blank):
            # A chapter title belongs to the section it introduces, not to the
            # end of the one before it.
            sections.append((line, [chapter] if chapter else []))
            chapter = None
        elif _CHAPTER_HEADING.match(line) and len(line.split()) <= MAX_HEADING_WORDS:
            chapter = line
        elif sections:
            sections[-1][1].append(line)
        else:
            preamble.append(line)
        after_blank = False

    # A table of contents without dot leaders yields empty sections whose
    # headings come again further down. Only the later ones are real.
    kept = []
    for position, (heading, body) in enumerate(sections):
        later = {_heading_key(h) for h, _ in sections[position + 1 :]}
        if not body and _heading_key(heading) in later:
            continue
        kept.append((heading, body))
    return preamble, _qualify_reprinted_paragraphs(kept)


def _qualify_reprinted_paragraphs(
    sections: list[tuple[str, list[str]]]
) -> list[tuple[str, list[str]]]:
    """
    Name the appendix in front of paragraphs that belong to a reprinted law.

    Carriers reprint the Arbeitssicherheitsgesetz in an appendix. Its "§ 5"
    would otherwise be cited as § 5 of the Vorschrift. The reprint shows by
    its numbering starting over at § 1 behind an appendix heading. Any other
    repeated number is a citation that ended up on a line of its own, and a
    repeated bare "Anlage 2" is the running header of its continuation pages.
    """
    qualified: list[tuple[str, list[str]]] = []
    own: set[str] = set()
    appendix: str | None = None
    reprint = False
    for heading, body in sections:
        if _MARKER_PATTERN.match(heading):
            key = _heading_key(heading)
            repeated = key in own
            reprint = reprint or (appendix is not None and repeated and key == "§ 1")
            if repeated and not reprint:
                qualified[-1][1].extend([heading, *body])
                continue
            if reprint:
                heading = f"{appendix}, {heading}"
            else:
                own.add(key)
        elif match := _APPENDIX_START.match(heading):
            if heading == appendix and not reprint:
                qualified[-1][1].extend(body)
                continue
            appendix, reprint = match.group(1), False
        qualified.append((heading, body))
    return qualified


def _informative_preamble(lines: list[str], record: RawRecord) -> list[str]:
    """Drop cover lines that only repeat metadata; return the rest."""
    kept = []
    for line in lines:
        text = _canonical(line)
        if record.raw_designation and record.raw_designation in text and len(text.split()) <= 20:
            continue
        if record.raw_title and text == _canonical(record.raw_title):
            continue
        kept.append(line)
    # A bare publisher line or date is not worth a segment of its own.
    return kept if len(" ".join(kept).split()) >= 8 else []


# --- Batch ------------------------------------------------------------------


def _in_dependency_order(records: list[RawRecord]) -> list[RawRecord]:
    """
    Put every record behind the ones it refers to.

    References are resolved against the database when a record is written and
    are not retried, so a model text must precede the carrier versions adopted
    from it, and an older edition its successor.
    """
    ordered: list[RawRecord] = []
    visited: set[int] = set()

    def depends_on(record: RawRecord, other: RawRecord) -> bool:
        if (other.raw_issuer, other.raw_designation) == (
            record.raw_issuer,
            record.raw_designation,
        ):
            return (other.edition or "") < (record.edition or "")
        return any(
            (reference.target_issuer, reference.target_designation)
            == (other.raw_issuer, other.raw_designation)
            for reference in record.raw_references
        )

    def visit(position: int) -> None:
        if position in visited:
            return
        visited.add(position)
        for other, candidate in enumerate(records):
            if other != position and depends_on(records[position], candidate):
                visit(other)
        ordered.append(records[position])

    for position in range(len(records)):
        visit(position)
    return ordered


class DguvAdapter:
    """
    Reads DGUV-Vorschriften and, under a permission, DGUV's other publications.

    Vorschriften are official works. Regeln, Informationen and Grundsätze are
    protected, so they are processed only when `permission_reference` names
    the consent they rest on. Their deliveries then belong to
    `publications_source_id`, the matching category C register entry. Without
    a permission they go to review, unread where the file name shows the kind.
    """

    def __init__(
        self,
        *,
        directory: Path,
        source_id: uuid.UUID,
        docling_markdown_dir: Path | None = None,
        publications_source_id: uuid.UUID | None = None,
        permission_reference: str | None = None,
    ):
        if (publications_source_id is None) != (permission_reference is None):
            raise ValueError(
                "publications_source_id and permission_reference belong together"
            )
        if permission_reference is not None and not permission_reference.strip():
            raise ValueError("permission_reference must not be empty")
        self.directory = directory
        self.source_id = source_id
        self.docling_markdown_dir = docling_markdown_dir
        self.publications_source_id = publications_source_id
        self.permission_reference = permission_reference

    def fetch(self) -> Iterable[RawRecord]:
        read: list[tuple[Path, RawRecord]] = []
        seen: dict[str, Path] = {}
        for pdf_path in sorted(self.directory.rglob("*")):
            if not pdf_path.is_file() or not _FILE_PATTERN.match(pdf_path.name):
                continue
            digest = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
            if seen.setdefault(digest, pdf_path) is not pdf_path:
                print(f"skipping {pdf_path}: same file as {seen[digest]}", file=sys.stderr)
                continue
            # One unreadable file must cost only that file. Without this, the
            # error would surface in the runner's `for record in fetch()` line,
            # outside its per-record guard, aborting the run and losing every
            # file behind this one -- see report_skipped_source().
            #
            # DocumentExtractionError only. A PipelineInitializationError is a
            # broken deployment, not a broken file: it would fail identically
            # for every file here, so skipping it would turn a misconfigured
            # run into a silent, exit-0 "success" over zero records. It is a
            # separate class precisely so this clause lets it through.
            try:
                read.append((pdf_path, self._read_file(pdf_path)))
            except DocumentExtractionError as error:
                report_skipped_source(pdf_path, error)
        yield from _in_dependency_order(self._without_copies(read))

    def _read_file(self, pdf_path: Path) -> RawRecord:
        content = pdf_path.read_bytes()
        content_hash = f"sha256:{hashlib.sha256(content).hexdigest()}"
        hint_kind, hint_designation = _filename_hint(pdf_path)

        several = _names_several_works(pdf_path)
        if several or (
            hint_kind not in (None, VORSCHRIFT) and self.permission_reference is None
        ):
            # Refuse before Docling opens the file: extraction is already the
            # processing that needs consent.
            if several:
                print(f"review {pdf_path}: holds several works, split it first", file=sys.stderr)
            return self._unread(
                content_hash, "" if several else hint_designation or f"DGUV {hint_kind}"
            )

        document = extract_document(pdf_path)
        items = [
            (_item_text(item), item)
            for item, _level in document.iterate_items()
        ]
        blocks = _join_split_markers(
            [(text, item) for text, item in items if text or _table_lines(item)]
        )
        items = [(text, item) for text, item in blocks if text]

        # Identity first: it decides which structure rules apply to the text.
        leading = _with_whole_cover(document, items)
        identity = self._identity(leading, hint_kind, hint_designation)
        kind = _kind(identity.designation)
        issuer: str | None = "DGUV"
        edition = identity.edition
        references: list[RawReference] = []
        if kind == VORSCHRIFT:
            lines = [
                line
                for text, item in blocks
                for line in (_vorschrift_lines(text) if text else _table_lines(item))
            ]
            front = self._front_matter(leading)
            issuer = _find_issuer(front, lines, pdf_path)
            body = [line for line in lines if not _CONTENTS_LINE.search(line)]
            predecessor = _extract_predecessor_reference(body, issuer or "DGUV")
            if issuer is not None and issuer != "DGUV":
                effective = _effective_date(front)
                edition = edition or effective
                # A date of entry into force names no model edition.
                dated_by_effect = effective and effective.startswith(identity.edition or "")
                references.append(
                    _adopted_from_model(
                        identity.designation, None if dated_by_effect else identity.edition
                    )
                )
            if predecessor is not None:
                references.append(predecessor)
        else:
            lines = [
                line
                for text, item in blocks
                for line in (
                    _publication_lines(text, item_label(item)) if text else _table_lines(item)
                )
            ]
            if identity.designation in _CARRIER_ISSUED_PUBLICATIONS:
                issuer = _find_publication_issuer(self._front_matter(leading), lines, pdf_path)
                if issuer is not None and issuer != "DGUV":
                    references.append(_adopted_from_model(identity.designation, edition))

        if kind == VORSCHRIFT and any(
            _PROTECTED_TITLE_LINE.fullmatch(_canonical(text)) for text, _ in items
        ):
            # Another cover inside the file, although its name shows only one.
            print(f"review {pdf_path}: holds several works, split it first", file=sys.stderr)
            return self._unread(content_hash, "")

        protected = kind not in (None, VORSCHRIFT)
        permitted = not protected or self.permission_reference is not None
        record = RawRecord(
            source_id=(
                self.publications_source_id
                if protected and self.publications_source_id is not None
                else self.source_id
            ),
            content_hash=content_hash,
            # Without an issuer the document has no safe identity.
            raw_designation=identity.designation if issuer is not None else "",
            raw_issuer=issuer,
            raw_title=identity.title,
            edition=edition,
            full_text="\n".join(lines) if permitted else None,
            language="de",
            raw_references=references if issuer is not None else [],
            fetched_at=datetime.now(timezone.utc),
        )
        if self.docling_markdown_dir is not None:
            export_document_markdown(
                document,
                source_path=pdf_path,
                content_hash=content_hash,
                output_dir=self.docling_markdown_dir,
                rights_rule=self.classify_rights(record),
            )
        return record

    def _unread(self, content_hash: str, designation: str) -> RawRecord:
        """A record without text, which the runner hands to review."""
        return RawRecord(
            source_id=self.source_id,
            content_hash=content_hash,
            raw_designation=designation,
            raw_issuer="DGUV",
            raw_title=None,
            full_text=None,
            language="de",
            fetched_at=datetime.now(timezone.utc),
        )

    @staticmethod
    def _front_matter(items: list[tuple[str, object]]) -> list[str]:
        """The leading lines, up to the first paragraph or the page limit."""
        front: list[str] = []
        for text, item in items:
            pages = _pages(item)
            if pages and min(pages) > _MAX_FRONT_PAGE:
                break
            for line in _logical_lines(_canonical(text)):
                if _HEADING_PATTERN.match(line) and not _CONTENTS_LINE.search(line):
                    return front
                front.append(line)
                if len(front) >= _MAX_FRONT_LINES:
                    return front
        return front

    def _identity(
        self,
        items: list[tuple[str, object]],
        hint_kind: str | None,
        hint_designation: str | None,
    ) -> _Identity:
        return _identify(
            self._front_matter(items),
            [_canonical(text) for text, _ in items],
            hint_kind,
            hint_designation,
        )

    def _without_copies(self, read: list[tuple[Path, RawRecord]]) -> list[RawRecord]:
        """
        Drop repeated copies of one publication.

        Carriers hand out DGUV publications with their own cover and article
        number. Such a file differs in its hash but not in its sections, and
        indexing it again would double every search hit. If the sections do
        differ, two texts claim one identity, and that is for a person to
        decide: the later record loses its designation and goes to review.

        A record without an edition would be filed under any edition of its
        designation, so it is compared with all of them, after the dated ones.
        """
        known: dict[tuple[str | None, str], list[tuple[Path, RawRecord]]] = {}
        records: list[RawRecord] = []
        for path, record in sorted(read, key=lambda entry: not entry[1].edition):
            if not record.raw_designation or record.full_text is None:
                records.append(record)
                continue
            others = known.setdefault((record.raw_issuer, record.raw_designation), [])
            rivals = [
                (other_path, other)
                for other_path, other in others
                if not record.edition or other.edition == record.edition
            ]
            label = f"{record.raw_designation} ({record.raw_issuer}, {record.edition})"
            texts = self._section_texts(record) if rivals else []
            copy_of = next((p for p, other in rivals if self._section_texts(other) == texts), None)
            if copy_of is not None:
                print(f"skipping {path}: same text as {copy_of}, {label}", file=sys.stderr)
                continue
            if rivals:
                print(f"review {path}: differs from {rivals[0][0]}, both {label}", file=sys.stderr)
                records.append(replace(record, raw_designation="", raw_references=[]))
                continue
            others.append((path, record))
            records.append(record)
        return records

    def _section_texts(self, record: RawRecord) -> list[tuple[str | None, str]]:
        sections = [(s.heading, s.text) for s in self.extract_structure(record)]
        # The cover may differ between copies, the sections may not.
        headed = [section for section in sections if section[0] is not None]
        return headed or sections

    def extract_structure(self, record: RawRecord) -> list[RawSection]:
        if not record.full_text or not record.full_text.strip():
            return []
        # An unidentified record never reaches this point through the runner;
        # treating it as a Vorschrift keeps the strictest heading rules.
        protected = _kind(record.raw_designation) not in (None, VORSCHRIFT)
        preamble, sections = _split_sections(
            record.full_text.splitlines(),
            _is_publication_heading if protected else _is_vorschrift_heading,
        )
        if not sections:
            # No recognisable heading: one section, never zero. An empty
            # result would drop the text without anybody noticing.
            return [
                RawSection.from_blocks(
                    sequence_number=1, heading=None, blocks=record.full_text.splitlines()
                )
            ]

        found: list[tuple[str | None, list[str]]] = list(sections)
        introduction = _informative_preamble(preamble, record)
        if introduction:
            found.insert(0, (None, introduction))
        return [
            RawSection.from_blocks(sequence_number=number, heading=heading, blocks=blocks)
            for number, (heading, blocks) in enumerate(found, start=1)
        ]

    def classify_rights(self, record: RawRecord) -> RightsRule | None:
        kind = _kind(record.raw_designation)
        if record.raw_designation.endswith(GUIDANCE_SUFFIX):
            # Durchführungsanweisungen explain a Vorschrift without being one.
            # Whether they are official works is not established, so refuse.
            return None
        if kind == VORSCHRIFT:
            return RightsRule(
                jurisdiction="DE", may_process=True, may_index_fulltext=True,
                may_cite_passages=True, may_export_free=True,
                legal_basis_reference="§ 5 UrhG — amtliches Werk (DGUV-Vorschrift)",
            )
        if kind is None or self.permission_reference is None:
            return None
        # Usable where the permission applies, but never part of a free export.
        return RightsRule(
            jurisdiction="DE", may_process=True, may_index_fulltext=True,
            may_cite_passages=True, may_export_free=False,
            legal_basis_reference=f"Zustimmung der DGUV: {self.permission_reference}",
        )
