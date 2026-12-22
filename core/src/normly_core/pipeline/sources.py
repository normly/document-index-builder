# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

"""
The source registry the pipeline ingests from.

Every source needs a register entry with a legal-basis category before a single
byte of it may be processed ("Every source needs a register entry with a
category"). This module is where that entry is declared for the adapters the
CLI ships with, and `resolve_source` is what turns the declaration into the
`Source` row every delivery's lineage points at.

Resolution is keyed on publisher and legal basis, not on a hardcoded UUID: a second run
finds the row the first run wrote instead of creating a duplicate.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from normly_core.graph.domain import (
    LegalBasisCategory,
    Source,
    SourceRepository,
    TdmOptOutResult,
)


@dataclass(frozen=True)
class SourceRegistryEntry:
    publisher: str
    retrieval_path: str
    legal_basis_category: LegalBasisCategory
    jurisdiction: str
    reviewed_at: date
    responsible_person: str
    tdm_opt_out_checked_at: date | None = None
    tdm_opt_out_result: TdmOptOutResult | None = None


# Placeholder until a real responsible role is recorded for a source. The public
# dump publishes the role "normly maintainers" instead of any name anyway.
RESPONSIBLE_PERSON_PLACEHOLDER = "Nicht bekannt (Platzhalter)"

SOURCE_REGISTRY: dict[str, SourceRegistryEntry] = {
    "eur-lex": SourceRegistryEntry(
        publisher="EUR-Lex",
        retrieval_path="https://single-market-economy.ec.europa.eu",
        # Commission summary lists of harmonised standards are amtliche Werke
        # (official works): the list itself is published by the Union, no
        # standard full text is part of it.
        legal_basis_category=LegalBasisCategory.A,
        jurisdiction="EU",
        reviewed_at=date(2026, 1, 15),
        responsible_person=RESPONSIBLE_PERSON_PLACEHOLDER,
    ),
    "dguv": SourceRegistryEntry(
        publisher="DGUV",
        retrieval_path="https://www.dguv.de/publikationen",
        # DGUV-Vorschriften (DGUV regulations) are amtliche Werke under § 5 UrhG.
        # This entry covers those only; see DGUV_PUBLICATIONS_SOURCE.
        legal_basis_category=LegalBasisCategory.A,
        jurisdiction="DE",
        reviewed_at=date(2026, 1, 15),
        responsible_person=RESPONSIBLE_PERSON_PLACEHOLDER,
        # The site-wide reservation in section 2 of
        # https://publikationen.dguv.de/nutzungsbestimmungen. Section 7.2
        # exempts the text of DGUV-Vorschriften from copyright.
        tdm_opt_out_checked_at=date(2026, 12, 21),
        tdm_opt_out_result=TdmOptOutResult.OPT_OUT_PRESENT,
    ),
    "baua": SourceRegistryEntry(
        publisher="BAuA",
        retrieval_path="https://www.baua.de/DE/Angebote/Regelwerk",
        # TRGS/TRBS/TRBA are official announcements of a higher
        # federal authority (BAuA in the GMBl) -- § 5 UrhG, like the DGUV and
        # EUR-Lex entries. See design spec, "Legal basis: category A".
        legal_basis_category=LegalBasisCategory.A,
        jurisdiction="DE",
        reviewed_at=date(2026, 9, 1),
        responsible_person=RESPONSIBLE_PERSON_PLACEHOLDER,
    ),
}

# DGUV Regeln, Informationen and Grundsätze are protected works. DGUV's terms
# require prior consent in text form and reserve text and data mining, so this
# collection rests on a permission (category C) that the operator names per
# run. It is deliberately not a key of SOURCE_REGISTRY: it is no adapter of its
# own and cannot be selected without going through the DGUV adapter's gate.
DGUV_PUBLICATIONS_SOURCE = SourceRegistryEntry(
    publisher="DGUV",
    retrieval_path="https://publikationen.dguv.de/regelwerk/",
    legal_basis_category=LegalBasisCategory.C,
    jurisdiction="DE",
    reviewed_at=date(2026, 12, 21),
    responsible_person=RESPONSIBLE_PERSON_PLACEHOLDER,
    tdm_opt_out_checked_at=date(2026, 12, 21),
    tdm_opt_out_result=TdmOptOutResult.OPT_OUT_PRESENT,
)


def resolve_source(repository: SourceRepository, key: str) -> Source:
    """
    Return the registry's `Source` row for `key`, creating it on first use.

    Idempotent: a second call resolves to the same row.

    The insert is not guarded by a unique constraint on `source.publisher`,
    because a publisher may legitimately hold several registry entries (see
    `find_by_publisher`). Two ingestion runs racing on a publisher's very first
    registration could therefore both insert; the pipeline is run sequentially,
    and a duplicate registry entry is a review finding, not data loss.
    """
    try:
        entry = SOURCE_REGISTRY[key]
    except KeyError:
        raise ValueError(f"unknown source: {key!r}") from None

    return _resolve_entry(repository, entry)


def resolve_dguv_publications_source(
    repository: SourceRepository, permission_reference: str
) -> Source:
    """Return the category C row for DGUV's protected works under a permission."""
    if not permission_reference.strip():
        raise ValueError("a DGUV permission reference must not be empty")
    return _resolve_entry(
        repository,
        DGUV_PUBLICATIONS_SOURCE,
        contract_reference=permission_reference.strip(),
    )


def _resolve_entry(
    repository: SourceRepository,
    entry: SourceRegistryEntry,
    *,
    contract_reference: str | None = None,
) -> Source:
    # The category is part of the key: one publisher may hold an official-works
    # entry and a contractual one, and mixing them up would attach protected
    # texts to the wrong legal basis.
    existing = repository.find_by_publisher(
        entry.publisher,
        legal_basis_category=entry.legal_basis_category,
        contract_reference=contract_reference,
    )
    if existing is not None:
        return existing

    return repository.create_source(
        publisher=entry.publisher,
        retrieval_path=entry.retrieval_path,
        legal_basis_category=entry.legal_basis_category,
        jurisdiction=entry.jurisdiction,
        reviewed_at=entry.reviewed_at,
        responsible_person=entry.responsible_person,
        contract_reference=contract_reference,
        tdm_opt_out_checked_at=entry.tdm_opt_out_checked_at,
        tdm_opt_out_result=entry.tdm_opt_out_result,
    )
