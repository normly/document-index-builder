# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""
The Unfallversicherungsträger (statutory accident insurers) that adopt
DGUV-Vorschriften as their own law.

A carrier's text is a separate document from DGUV's model text, so the adapter
needs a stable issuer name per carrier. The table maps the name printed in a
publication to that issuer. A regional Unfallkasse missing here is still
recognised by its printed name (see `find_carriers`).
"""

from __future__ import annotations

import re

_CARRIER_NAMES: dict[str, tuple[str, ...]] = {
    "BG BAU": ("Berufsgenossenschaft der Bauwirtschaft", "BG BAU"),
    "BG ETEM": (
        "Berufsgenossenschaft Energie Textil Elektro Medienerzeugnisse",
        "BG ETEM",
    ),
    "BG RCI": ("Berufsgenossenschaft Rohstoffe und chemische Industrie", "BG RCI"),
    "BG Verkehr": (
        "Berufsgenossenschaft Verkehrswirtschaft Post-Logistik Telekommunikation",
        "Berufsgenossenschaft für Transport und Verkehrswirtschaft",
        "BG Verkehr",
    ),
    "BGHM": ("Berufsgenossenschaft Holz und Metall", "BGHM"),
    "BGHW": ("Berufsgenossenschaft Handel und Warenlogistik", "BGHW"),
    "BGN": ("Berufsgenossenschaft Nahrungsmittel und Gastgewerbe", "BGN"),
    "BGW": (
        "Berufsgenossenschaft für Gesundheitsdienst und Wohlfahrtspflege",
        "BGW",
    ),
    "VBG": ("Verwaltungs-Berufsgenossenschaft", "VBG"),
    "UVB": ("Unfallversicherung Bund und Bahn", "UVB"),
    "KUVB": ("Kommunale Unfallversicherung Bayern", "KUVB"),
}


def _compact(text: str) -> str:
    """Drop commas and hyphens, which vary between printed carrier names."""
    return " ".join(re.sub(r"[,\-‐‑–/]", " ", text).split())


_PATTERNS = [
    (
        issuer,
        re.compile(
            r"(?<!\w)(?:" + "|".join(re.escape(_compact(n)) for n in names) + r")(?!\w)"
        ),
    )
    for issuer, names in _CARRIER_NAMES.items()
]

# "Unfallkasse Nordrhein-Westfalen", "Feuerwehr-Unfallkasse Mitte",
# "Gemeinde-Unfallversicherungsverband Oldenburg". One capitalised place name,
# with its hyphenated continuation kept.
_REGIONAL_PATTERN = re.compile(
    r"(?<!\w)((?:Feuerwehr-|Landes)?[Uu]nfallkasse|Gemeinde-Unfallversicherungsverband)"
    r"\s+((?!Der\b|Die\b|Das\b|Und\b)[A-ZÄÖÜ][\wäöüß]+(?:-[A-ZÄÖÜ][\wäöüß]+)*)"
)


def find_carriers(text: str) -> set[str]:
    """Return the issuer name of every carrier `text` names."""
    normalized = " ".join(text.split())
    compact = _compact(normalized)
    found = {issuer for issuer, pattern in _PATTERNS if pattern.search(compact)}
    found.update(
        f"{match.group(1)} {match.group(2)}"
        for match in _REGIONAL_PATTERN.finditer(normalized)
    )
    return found
