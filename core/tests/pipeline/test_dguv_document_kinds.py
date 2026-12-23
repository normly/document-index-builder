# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""
DGUV carrier versions, editions, rights per kind and structure.

The documents are invented and handed over as Docling items, so these tests
check the adapter's decisions, not Docling's layout model.
"""

import uuid
from types import SimpleNamespace

import pytest

from normly_core.graph.domain import EdgeType, LegalBasisCategory, TdmOptOutResult
from normly_core.graph.postgres.repositories import (
    PostgresDocumentRepository,
    PostgresEdgeRepository,
    PostgresIdentityResolutionRepository,
    PostgresSegmentRepository,
    PostgresSourceRepository,
)
from normly_core.pipeline.adapters import dguv
from normly_core.pipeline.adapters.dguv import DguvAdapter
from normly_core.pipeline.adapters.dguv_carriers import find_carriers
from normly_core.pipeline.cli import build_adapter
from normly_core.pipeline.runner import run_adapter

CONSENT = "synthetic consent 2026"

MODEL_TEXT = [
    "DGUV Vorschrift 2",
    "Erfundene Betreuung im Betrieb",
    "Mustertext",
    "Fassung: November 2024",
    "§ 1 Geltungsbereich",
    "Diese Vorschrift gilt für erfundene Betriebe.",
    "§ 2 Bestellung",
    "Der Unternehmer bestellt erfundene Fachleute.",
    "Anlage 1 (zu § 2 Absatz 2 DGUV Vorschrift 2)",
    "Erfundene Tabelle der Einsatzzeiten.",
]
CARRIER_TEXT = [
    "Erfundene Betreuung im Betrieb",
    "Unfallverhütungsvorschrift (DGUV Vorschrift 2)",
    "Berufsgenossenschaft für Gesundheitsdienst und Wohlfahrtspflege",
    "Fassung: November 2024",
    "§ 1 Geltungsbereich",
    "Diese Vorschrift gilt für erfundene Betriebe.",
    "§ 8 In-Kraft-Treten und Außer-Kraft-Treten",
    "Die Vorschrift tritt in Kraft. Gleichzeitig tritt die DGUV Vorschrift 9 "
    "vom 1. Januar 2011 außer Kraft.",
    "Die Vertreterversammlung hat die Vorschrift am 11. Dezember 2025 beschlossen.",
]
INFORMATION = [
    "DGUV Information 299-001",
    "Erfundenes Klima im Büro",
    "Ausgabe: Dezember 2025",
    ("1 Einleitung", "section_header"),
    "Erfundener erster Text.",
    ("2 Aufgaben", "section_header"),
    "Erfundener zweiter Text nach § 5 Absatz 1.",
    "Anhang 1 Erfundene Checkliste",
    "Erfundener Anhangstext.",
]


@pytest.fixture()
def publish(tmp_path, monkeypatch):
    """Write a placeholder file whose extraction returns the given items."""
    documents: dict[str, list] = {}
    opened: list[str] = []

    def extract(path):
        opened.append(path.name)
        items = []
        for entry in documents[path.name]:
            entry = entry if isinstance(entry, tuple) else (entry, "text")
            text, label, page = (*entry, 1)[:3]
            prov = [SimpleNamespace(page_no=page)]
            if isinstance(text, list):
                grid = [[SimpleNamespace(text=cell) for cell in row] for row in text]
                items.append((SimpleNamespace(label=label, prov=prov, data=SimpleNamespace(grid=grid)), 0))
            else:
                items.append((SimpleNamespace(text=text, label=label, prov=prov), 0))
        # What Docling keeps out of the reading order is only in `texts`.
        body = [entry for entry in items if entry[0].label != "page_footer"]
        return SimpleNamespace(
            iterate_items=lambda: iter(body),
            texts=[item for item, _ in items if getattr(item, "text", None)],
        )

    monkeypatch.setattr(dguv, "extract_document", extract)

    def write(name, lines):
        documents[name] = lines
        (tmp_path / name).write_bytes(repr((name, lines)).encode())

    write.directory = tmp_path
    write.opened = opened
    return write


@pytest.fixture()
def fake_embeddings(monkeypatch):
    class Model:
        def count_tokens(self, text):
            return len(text.split())

        def embed(self, _text):
            return [1.0] + [0.0] * 1023

    monkeypatch.setattr("normly_core.pipeline.runner.EmbeddingModel", Model)


def _adapter(publish, *, consent=None):
    return DguvAdapter(
        directory=publish.directory,
        source_id=uuid.uuid4(),
        publications_source_id=uuid.uuid4() if consent else None,
        permission_reference=consent,
    )


def _only(adapter):
    records = list(adapter.fetch())
    assert len(records) == 1
    return records[0]


# --- rights ---------------------------------------------------------------


def test_vorschrift_is_free_and_needs_no_permission(publish):
    publish("dguv_vorschrift_2.pdf", MODEL_TEXT)
    adapter = _adapter(publish)
    record = _only(adapter)
    assert adapter.classify_rights(record).may_export_free is True
    assert record.source_id == adapter.source_id


@pytest.mark.parametrize("kind", ["Regel", "Information", "Grundsatz"])
def test_protected_kinds_are_refused_unread_without_permission(publish, kind):
    name = f"dguv_{kind.lower()}_299-001.pdf"
    publish(name, [f"DGUV {kind} 299-001", "Erfundener Titel"])
    adapter = _adapter(publish)
    record = _only(adapter)
    assert publish.opened == []
    assert record.full_text is None
    assert record.raw_designation == f"DGUV {kind} 299-001"
    assert adapter.classify_rights(record) is None


def test_a_protected_kind_behind_a_neutral_file_name_keeps_no_text(publish):
    publish("dguv_datei.pdf", INFORMATION)
    adapter = _adapter(publish)
    record = _only(adapter)
    assert record.full_text is None
    assert adapter.classify_rights(record) is None


@pytest.mark.parametrize("kind", ["Regel", "Information", "Grundsatz"])
def test_protected_kinds_are_fully_processed_under_a_permission(publish, kind):
    publish(f"dguv_{kind.lower()}.pdf", [f"DGUV {kind} 299-001", *INFORMATION[1:]])
    adapter = _adapter(publish, consent=CONSENT)
    record = _only(adapter)
    rule = adapter.classify_rights(record)
    assert (rule.may_process, rule.may_index_fulltext, rule.may_cite_passages) == (True,) * 3
    assert rule.may_export_free is False
    assert CONSENT in rule.legal_basis_reference
    assert record.source_id == adapter.publications_source_id


def test_unknown_kind_is_not_classified(publish):
    publish("dguv_datei.pdf", ["Ein erfundenes Faltblatt"])
    adapter = _adapter(publish, consent=CONSENT)
    record = _only(adapter)
    assert record.raw_designation == ""
    assert adapter.classify_rights(record) is None


def test_permission_and_source_belong_together(tmp_path):
    with pytest.raises(ValueError):
        DguvAdapter(directory=tmp_path, source_id=uuid.uuid4(), permission_reference="x")


# --- identity -------------------------------------------------------------


def test_carrier_cover_names_designation_title_issuer_and_edition(publish):
    publish("dguv_bgw.pdf", CARRIER_TEXT)
    record = _only(_adapter(publish))
    assert record.raw_designation == "DGUV Vorschrift 2"
    assert record.raw_title == "Erfundene Betreuung im Betrieb"
    assert record.raw_issuer == "BGW"
    assert record.edition == "2024-11"


def test_covers_merged_into_one_item_read_the_same(publish):
    publish("dguv_bgw.pdf", [" ".join(CARRIER_TEXT[:4]), *CARRIER_TEXT[4:]])
    record = _only(_adapter(publish))
    assert (record.raw_designation, record.raw_title, record.raw_issuer, record.edition) == (
        "DGUV Vorschrift 2", "Erfundene Betreuung im Betrieb", "BGW", "2024-11",
    )
    (publish.directory / "dguv_bgw.pdf").unlink()
    publish("dguv_information.pdf", [" ".join(INFORMATION[:3]), *INFORMATION[3:]])
    record = _only(_adapter(publish, consent=CONSENT))
    assert (record.raw_title, record.edition) == ("Erfundenes Klima im Büro", "2025-12")


def test_model_text_is_issued_by_dguv(publish):
    publish("dguv_vorschrift_2.pdf", MODEL_TEXT)
    record = _only(_adapter(publish))
    assert (record.raw_issuer, record.edition) == ("DGUV", "2024-11")
    assert record.raw_title == "Erfundene Betreuung im Betrieb"
    assert record.raw_references == []


def test_competing_designations_go_to_review(publish):
    publish("dguv_datei.pdf", ["DGUV Vorschrift 2", "DGUV Vorschrift 3", "§ 1 Zweck", "Text."])
    assert _only(_adapter(publish)).raw_designation == ""


def test_file_name_resolves_but_never_invents_a_designation(publish):
    publish("dguv_vorschrift_3.pdf", ["DGUV Vorschrift 2", "DGUV Vorschrift 3", "§ 1 Zweck", "Text."])
    assert _only(_adapter(publish)).raw_designation == "DGUV Vorschrift 3"
    publish("dguv_vorschrift_3.pdf", ["DGUV Vorschrift 2", "§ 1 Zweck", "Text."])
    assert _only(_adapter(publish)).raw_designation == ""


def test_a_cited_designation_is_not_the_publications_own(publish):
    publish("dguv_datei.pdf", [
        "Erläuterungen zur DGUV Vorschrift 9", "DGUV Vorschrift 2", "§ 1 Zweck", "Text.",
    ])
    assert _only(_adapter(publish)).raw_designation == "DGUV Vorschrift 2"


@pytest.mark.parametrize("name, lines", [
    # A resolution by a carrier's assembly, but no carrier named.
    ("dguv_vorschrift_2.pdf", [*MODEL_TEXT, "Die Vertreterversammlung hat dies beschlossen."]),
    # Two carriers on the cover.
    ("dguv_vorschrift_2.pdf", ["DGUV Vorschrift 2", "BGHM", "BGW", "§ 1 Zweck", "Text."]),
    # The file name claims a carrier the text does not show.
    ("dguv_vorschrift_2_bgw.pdf", MODEL_TEXT),
])
def test_an_unclear_carrier_is_not_filed_as_the_model_text(publish, name, lines):
    publish(name, lines)
    record = _only(_adapter(publish))
    assert record.raw_designation == ""
    assert record.raw_issuer is None


@pytest.mark.parametrize("text, expected", [
    ("Berufsgenossenschaft Energie Textil Elektro\nMedienerzeugnisse", {"BG ETEM"}),
    ("Verwaltungs-Berufsgenossenschaft", {"VBG"}),
    ("Unfallkasse Nordrhein-Westfalen", {"Unfallkasse Nordrhein-Westfalen"}),
    ("Deutsche Gesetzliche Unfallversicherung e.V.", set()),
    ("Ihre Berufsgenossenschaft oder Unfallkasse", set()),
])
def test_find_carriers(text, expected):
    assert find_carriers(text) == expected


@pytest.mark.parametrize("line, expected", [
    ("Fassung: November 2024", "2024-11"),
    ("Ausgabe Dezember 2025", "2025-12"),
    ("Ausgabe 05/2020", "2020-05"),
    ("Fassung vom 1. Januar 2011", "2011-01-01"),
    ("2024.11", "2024-11"),
    ("Januar 2026", "2026-01"),
    ("Beschlossen am 11. Dezember 2025", None),
    ("Genehmigt Bonn, 13. April 2026", None),
    ("Stand 05/2026", None),
    ("Ausgabe 13/2020", None),
])
def test_edition_forms(publish, line, expected):
    publish("dguv_vorschrift_2.pdf", ["DGUV Vorschrift 2", line, "§ 1 Zweck", "Text."])
    assert _only(_adapter(publish)).edition == expected


def test_edition_values_sort_chronologically():
    values = ["2011-01-01", "2013-11", "2013-11-01", "2024-11", "2025-01-15"]
    assert sorted(values) == values


def test_spelling_variants_of_a_designation(publish):
    publish("DGUV_Information_299-001_Titel.pdf", [
        "299-001 DGUV-Information 299–001 Erfundenes Klima", "1 Zweck",
    ])
    record = _only(_adapter(publish, consent=CONSENT))
    assert record.raw_designation == "DGUV Information 299-001"
    assert record.raw_title == "Erfundenes Klima"


# --- relations ------------------------------------------------------------


def test_carrier_version_refers_to_the_same_edition_of_the_model_text(publish):
    publish("dguv_bgw.pdf", CARRIER_TEXT)
    adopted, replaced = _only(_adapter(publish)).raw_references
    assert (adopted.target_issuer, adopted.edge_type, adopted.target_edition) == (
        "DGUV", EdgeType.ADOPTED_FROM, "2024-11",
    )
    # "In-Kraft-Treten", and the predecessor belongs to the same carrier.
    assert (replaced.target_issuer, replaced.target_designation, replaced.target_edition) == (
        "BGW", "DGUV Vorschrift 9", "2011-01-01",
    )


def test_model_text_and_older_editions_come_first(publish):
    publish("dguv_a_bgw.pdf", CARRIER_TEXT)
    publish("dguv_b.pdf", MODEL_TEXT)
    publish("dguv_c.pdf", [
        "DGUV Vorschrift 2", "Fassung vom 1. Januar 2011", "§ 1 Zweck", "Alter Text.",
    ])
    order = [(r.raw_issuer, r.edition) for r in _adapter(publish).fetch()]
    assert order == [("DGUV", "2011-01-01"), ("DGUV", "2024-11"), ("BGW", "2024-11")]


def _run(publish, session, *, consent=None):
    adapter = build_adapter(
        "dguv", directory=publish.directory, session=session, permission_reference=consent
    )
    return run_adapter(adapter, session)


def test_adoption_edge_never_reaches_another_edition(db_session, publish, fake_embeddings):
    documents = PostgresDocumentRepository(db_session)
    publish("dguv_muster_2024.pdf", MODEL_TEXT)
    _run(publish, db_session)
    # The old model text arrives later, so it is the most recent insertion.
    publish("dguv_muster_2011.pdf", [
        "DGUV Vorschrift 2", "Fassung vom 1. Januar 2011", "§ 1 Zweck", "Alter Text.",
    ])
    _run(publish, db_session)
    publish("dguv_bgw.pdf", CARRIER_TEXT)
    _run(publish, db_session)

    model = documents.find_by_designation("DGUV", "DGUV Vorschrift 2", edition="2024-11")
    carrier = documents.find_by_designation("BGW", "DGUV Vorschrift 2", edition="2024-11")
    assert model.id != carrier.id
    assert model.work_id == carrier.work_id
    adopted = [
        edge.to_document_id
        for edge in PostgresEdgeRepository(db_session).list_edges_for_jurisdiction(carrier.id, "DE")
        if edge.edge_type == EdgeType.ADOPTED_FROM
    ]
    assert adopted == [model.id]


def test_missing_model_edition_is_a_review_case_not_a_wrong_edge(
    db_session, publish, fake_embeddings
):
    publish("dguv_muster_2011.pdf", [
        "DGUV Vorschrift 2", "Fassung vom 1. Januar 2011", "§ 1 Zweck", "Alter Text.",
    ])
    publish("dguv_bgw.pdf", CARRIER_TEXT)
    _run(publish, db_session)
    carrier = PostgresDocumentRepository(db_session).find_by_designation(
        "BGW", "DGUV Vorschrift 2", edition="2024-11"
    )
    edges = PostgresEdgeRepository(db_session).list_edges_for_jurisdiction(carrier.id, "DE")
    assert not [e for e in edges if e.edge_type == EdgeType.ADOPTED_FROM]
    cases = PostgresIdentityResolutionRepository(db_session).list_pending_cases()
    assert "reference_target_not_found" in {case.reason for case in cases}


def test_a_new_carrier_edition_replaces_only_that_carriers_own(
    db_session, publish, fake_embeddings
):
    old = ["Fassung vom 1. Januar 2011", "§ 1 Zweck", "Alter Text."]
    publish("dguv_bgw_alt.pdf", ["DGUV Vorschrift 2", "BGW", *old])
    publish("dguv_bghm_alt.pdf", ["DGUV Vorschrift 2", "BGHM", *old])
    publish("dguv_bgw_neu.pdf", CARRIER_TEXT)
    _run(publish, db_session)
    documents = PostgresDocumentRepository(db_session)
    new = documents.find_by_designation("BGW", "DGUV Vorschrift 2", edition="2024-11")
    own = documents.find_by_designation("BGW", "DGUV Vorschrift 2", edition="2011-01-01")
    replaced = [
        edge.to_document_id
        for edge in PostgresEdgeRepository(db_session).list_edges_for_jurisdiction(new.id, "DE")
        if edge.edge_type == EdgeType.REPLACES
    ]
    assert replaced == [own.id]


# --- structure ------------------------------------------------------------


def _sections(publish, name, lines, *, consent=None):
    publish(name, lines)
    adapter = _adapter(publish, consent=consent)
    return [(s.heading, s.text) for s in adapter.extract_structure(_only(adapter))]


def test_vorschrift_sections_appendices_and_preamble(publish):
    lines = [
        *MODEL_TEXT[:4],
        "Dieser erfundene Einleitungssatz steht vor dem ersten Paragraphen der Vorschrift.",
        "Erstes Kapitel: Allgemeine Vorschriften",
        *MODEL_TEXT[4:],
        "Anlage 2 Erfundene Übersicht",
        "Zweite Tabelle.",
    ]
    sections = _sections(publish, "dguv_vorschrift_2.pdf", lines)
    assert [heading for heading, _ in sections] == [
        None, "§ 1 Geltungsbereich", "§ 2 Bestellung",
        "Anlage 1 (zu § 2 Absatz 2 DGUV Vorschrift 2)", "Anlage 2 Erfundene Übersicht",
    ]
    assert "Einleitungssatz" in sections[0][1]
    assert sections[1][1].startswith("Erstes Kapitel: Allgemeine Vorschriften")
    assert sections[2][1] == "Der Unternehmer bestellt erfundene Fachleute."


def test_a_sentence_about_an_appendix_is_not_a_heading(publish):
    sections = _sections(publish, "dguv_vorschrift_2.pdf", [
        "DGUV Vorschrift 2", "§ 1 Zweck", "Text.", "Anlage 1 Absatz 2 gilt entsprechend.",
        "Anlage 1 ist zu beachten.",
    ])
    assert [heading for heading, _ in sections] == ["§ 1 Zweck"]
    assert "ist zu beachten" in sections[0][1]


def test_table_of_contents_creates_no_sections(publish):
    sections = _sections(publish, "dguv_vorschrift_2.pdf", [
        "DGUV Vorschrift 2", "Erfundener Titel",
        "§ 1 Zweck ........ 4", "§ 2 Pflichten ........ 5",
        "§ 1 Zweck", "§ 2 Pflichten",
        "§ 1 Zweck", "Erster Text.", "§ 2 Pflichten", "Zweiter Text.",
    ])
    assert sections == [("§ 1 Zweck", "Erster Text."), ("§ 2 Pflichten", "Zweiter Text.")]


def test_numbered_publication_sections_and_appendix(publish):
    sections = _sections(publish, "dguv_information.pdf", INFORMATION, consent=CONSENT)
    assert sections == [
        ("1 Einleitung", "Erfundener erster Text."),
        ("2 Aufgaben", "Erfundener zweiter Text nach § 5 Absatz 1."),
        ("Anhang 1 Erfundene Checkliste", "Erfundener Anhangstext."),
    ]


@pytest.mark.parametrize("name, first", [
    ("dguv_vorschrift_2.pdf", "DGUV Vorschrift 2"),
    ("dguv_regel.pdf", "DGUV Regel 199-001"),
])
def test_text_without_headings_is_one_section_never_none(publish, name, first):
    sections = _sections(publish, name, [first, "Nur Fließtext."], consent=CONSENT)
    assert len(sections) == 1
    assert "Nur Fließtext." in sections[0][1]


# --- copies ---------------------------------------------------------------


def test_a_copy_with_another_cover_is_indexed_once(db_session, publish, fake_embeddings, capsys):
    publish("dguv_information_299-001.pdf", INFORMATION)
    publish("dguv_information_299-001_kopie.pdf", [
        *INFORMATION[:3], "Überreicht durch VBG, Artikelnummer 12-34", *INFORMATION[3:],
    ])
    summary = _run(publish, db_session, consent=CONSENT)
    assert (summary.documents_created, summary.segments_created) == (1, 3)
    assert "same text" in capsys.readouterr().err


def test_a_differing_text_under_the_same_identity_goes_to_review(publish, capsys):
    publish("dguv_a.pdf", MODEL_TEXT)
    publish("dguv_b.pdf", [*MODEL_TEXT, "Ein abweichender Satz."])
    records = list(_adapter(publish).fetch())
    assert [r.raw_designation for r in records].count("") == 1
    assert "differs" in capsys.readouterr().err


# --- source register ------------------------------------------------------


def test_protected_works_get_their_own_register_entry(db_session, publish, fake_embeddings):
    publish("dguv_vorschrift_2.pdf", MODEL_TEXT)
    publish("dguv_information_299-001.pdf", INFORMATION)
    first = build_adapter(
        "dguv", directory=publish.directory, session=db_session, permission_reference=CONSENT
    )
    again = build_adapter(
        "dguv", directory=publish.directory, session=db_session, permission_reference=CONSENT
    )
    sources = PostgresSourceRepository(db_session)
    official = sources.get_source(first.source_id)
    protected = sources.get_source(first.publications_source_id)
    assert (official.legal_basis_category, protected.legal_basis_category) == (
        LegalBasisCategory.A, LegalBasisCategory.C,
    )
    assert protected.contract_reference == CONSENT
    for source in (official, protected):
        assert source.tdm_opt_out_result == TdmOptOutResult.OPT_OUT_PRESENT
        assert source.tdm_opt_out_checked_at is not None
    assert again.publications_source_id == first.publications_source_id
    assert again.source_id == first.source_id


def test_full_run_indexes_both_kinds_and_exports_only_the_free_one(
    db_session, publish, fake_embeddings
):
    publish("dguv_vorschrift_2.pdf", MODEL_TEXT)
    publish("dguv_information_299-001.pdf", INFORMATION)
    summary = _run(publish, db_session, consent=CONSENT)
    assert (summary.records_failed, summary.records_enqueued_for_review) == (0, 0)

    documents = PostgresDocumentRepository(db_session)
    protected = documents.find_by_designation(
        "DGUV", "DGUV Information 299-001", edition="2025-12"
    )
    segments = PostgresSegmentRepository(db_session).list_segments_for_jurisdiction(
        protected.id, "DE"
    )
    assert len(segments) == 3
    exportable = {d.id for d in documents.list_exportable_documents_for_jurisdiction("DE")}
    assert protected.id not in exportable
    assert documents.find_by_designation("DGUV", "DGUV Vorschrift 2").id in exportable


def test_without_permission_nothing_of_a_protected_work_is_stored(
    db_session, publish, fake_embeddings
):
    publish("dguv_information_299-001.pdf", INFORMATION)
    summary = _run(publish, db_session)
    assert (summary.records_enqueued_for_review, summary.documents_created) == (1, 0)
    # The later permission belongs to another source, so the refused delivery
    # does not block the same file from being processed then.
    assert _run(publish, db_session, consent=CONSENT).documents_created == 1


def test_permission_is_refused_for_other_adapters(db_session, tmp_path):
    with pytest.raises(ValueError):
        build_adapter(
            "baua", directory=tmp_path, session=db_session, permission_reference=CONSENT
        )


# --- shapes found in published Vorschriften, retold with invented text -------


def test_table_rows_are_part_of_their_section(publish):
    lines = [
        *MODEL_TEXT[:9],
        ([["Gruppe", "Stunden"], ["§ 3 Erfundene Gruppe", "2,5"]], "table"),
        ([["§ 1 Geltungsbereich", "4"]], "document_index"),
    ]
    sections = _sections(publish, "dguv_vorschrift_2.pdf", lines)
    assert sections[-1] == (
        "Anlage 1 (zu § 2 Absatz 2 DGUV Vorschrift 2)",
        "| Gruppe | Stunden | | § 3 Erfundene Gruppe | 2,5 |",
    )


def test_a_reprinted_law_is_cited_through_its_appendix(publish):
    lines = [
        *MODEL_TEXT,
        "Anhang 1",
        "§ 1 Grundsatz", "Erfundenes Gesetz, erster Paragraph.",
        "§ 7 Anforderungen", "Erfundenes Gesetz, siebter Paragraph.",
    ]
    headings = [h for h, _ in _sections(publish, "dguv_vorschrift_2.pdf", lines)]
    assert headings[-3:] == ["Anhang 1", "Anhang 1, § 1 Grundsatz", "Anhang 1, § 7 Anforderungen"]


def test_citations_and_running_headers_open_no_section(publish):
    lines = [
        *MODEL_TEXT,
        "Anlage 2", "Erste Seite.", "Anlage 2", "Zweite Seite.",
        "§ 2", "Abs. 1 bleibt unberührt.",
        "§ 22 Phantasieschutzgesetz lautet:", "Erfundenes Zitat.",
    ]
    sections = _sections(publish, "dguv_vorschrift_2.pdf", lines)
    assert [h for h, _ in sections][-2:] == ["Anlage 1 (zu § 2 Absatz 2 DGUV Vorschrift 2)", "Anlage 2"]
    assert sections[-1][1] == (
        "Erste Seite. Zweite Seite. § 2 Abs. 1 bleibt unberührt. "
        "§ 22 Phantasieschutzgesetz lautet: Erfundenes Zitat."
    )


def test_marker_and_title_on_separate_lines_and_untitled_paragraphs(publish):
    lines = [
        *MODEL_TEXT[:4],
        ("§ 1", "section_header"), ("Geltungsbereich", "section_header"), "Erfundener Text.",
        "§ 2 (1) Erfundener erster Absatz.",
    ]
    assert _sections(publish, "dguv_vorschrift_2.pdf", lines)[-2:] == [
        ("§ 1 Geltungsbereich", "Erfundener Text."),
        ("§ 2", "(1) Erfundener erster Absatz."),
    ]


@pytest.mark.parametrize(
    "evidence",
    [
        "Auszug für die Unfallkasse Hessen aus der Klassifikation der Wirtschaftszweige",
        "Unfallkasse Hessen",
    ],
)
def test_a_carrier_shown_only_as_a_logo_is_found_in_the_text(publish, evidence):
    cover = ["DGUV Vorschrift 2", "November 2024", "Gültig ab 1. Oktober 2025"]
    publish("dguv_vorschrift_2.pdf", [*cover, *MODEL_TEXT[4:], evidence])
    record = _only(_adapter(publish))
    assert (record.raw_issuer, record.edition) == ("Unfallkasse Hessen", "2024-11")
    assert record.raw_references[0].target_edition == "2024-11"


def test_a_date_of_entry_into_force_without_a_carrier_goes_to_review(publish):
    publish("dguv_vorschrift_2.pdf", ["DGUV Vorschrift 2", "Gültig ab 1. Oktober 2025", *MODEL_TEXT[4:]])
    assert _only(_adapter(publish)).raw_designation == ""


def test_a_date_of_entry_into_force_stands_in_for_the_edition_only(publish):
    publish(
        "dguv_vorschrift_2.pdf",
        ["DGUV Vorschrift 2", "Berufsgenossenschaft Holz und Metall", "Gültig ab 1. April 2025", *MODEL_TEXT[4:]],
    )
    record = _only(_adapter(publish))
    assert (record.raw_issuer, record.edition) == ("BGHM", "2025-04-01")
    assert record.raw_references[0].target_edition is None


def test_cover_text_outside_the_reading_order_identifies_but_is_no_body_text(publish):
    body = [(text, "text", 3) for text in ["Erfundene Betreuung im Betrieb", *MODEL_TEXT[4:]]]
    footer = [(text, "page_footer") for text in ["DGUV Vorschrift 2", "vom 1. Juni 2001", "Juni 2001"]]
    publish("vorschrift2.pdf", [*body, *footer])
    record = _only(_adapter(publish))
    assert (record.raw_designation, record.edition, record.raw_title) == (
        "DGUV Vorschrift 2", "2001-06-01", "Erfundene Betreuung im Betrieb",
    )
    assert "Juni 2001" not in record.full_text


def test_doubled_cover_lines_and_soft_hyphens(publish):
    publish(
        "dguv_vorschrift_2.pdf",
        [
            "Erfundene Be\u00adtreuung im Betrieb Erfundene Be\u00adtreuung im Betrieb",
            "November 2024 November 2024", "DGUV Vorschrift 2 DGUV Vorschrift 2", *MODEL_TEXT[4:],
        ],
    )
    record = _only(_adapter(publish))
    assert (record.raw_title, record.edition) == ("Erfundene Betreuung im Betrieb", "2024-11")


def test_implementing_guidance_is_neither_the_vorschrift_nor_classified(publish):
    publish("vorschrift3da.pdf", ["DGUV Vorschrift 3 DA", "Durchführungsanweisungen", "Erfundener Text."])
    adapter = _adapter(publish)
    record = _only(adapter)
    assert record.raw_designation == "DGUV Vorschrift 3 DA"
    assert adapter.classify_rights(record) is None


@pytest.mark.parametrize("consent", [None, CONSENT])
def test_a_file_holding_several_works_is_refused_unread(publish, consent):
    publish("DGUV_Vorschrift_2_und_Regel_199-001.pdf", MODEL_TEXT)
    adapter = _adapter(publish, consent=consent)
    record = _only(adapter)
    assert publish.opened == []
    assert record.full_text is None and adapter.classify_rights(record) is None


def test_a_second_cover_inside_a_vorschrift_keeps_no_text(publish):
    publish("dguv_vorschrift_2.pdf", [*MODEL_TEXT, "DGUV Regel 199-001", "Erfundene Erläuterung."])
    adapter = _adapter(publish)
    record = _only(adapter)
    assert record.full_text is None and adapter.classify_rights(record) is None


def test_portal_file_names_subdirectories_and_identical_files(publish, capsys):
    publish("vorschrift2.pdf, inline.pdf", MODEL_TEXT)
    publish("199-001.pdf, inline.pdf", ["DGUV Regel 199-001"])
    nested = publish.directory / "Kopien"
    nested.mkdir()
    (nested / "vorschrift2.pdf, inline.pdf").write_bytes(
        (publish.directory / "vorschrift2.pdf, inline.pdf").read_bytes()
    )
    records = list(_adapter(publish).fetch())
    assert {r.raw_designation for r in records} == {"DGUV Regel 199-001", "DGUV Vorschrift 2"}
    assert len(publish.opened) == 1
    assert "same file as" in capsys.readouterr().err


def test_list_numbers_and_block_starts_reach_the_section(publish, monkeypatch):
    publish("dguv_vorschrift_2.pdf", MODEL_TEXT[:5])
    original = dguv.extract_document

    def with_list(path):
        document = original(path)
        items = [item for item, _ in document.iterate_items()]
        prov = [SimpleNamespace(page_no=1)]
        for marker, enumerated, text in [("(1)", True, "Erster Absatz."), ("-", False, "Punkt.")]:
            items.append(SimpleNamespace(
                text=text, label="list_item", prov=prov, marker=marker, enumerated=enumerated,
            ))
        return SimpleNamespace(iterate_items=lambda: ((item, 0) for item in items), texts=items)

    monkeypatch.setattr(dguv, "extract_document", with_list)
    adapter = _adapter(publish)
    section = adapter.extract_structure(_only(adapter))[-1]
    assert section.text == "(1) Erster Absatz. Punkt."
    assert [section.text[start:][:3] for start in section.block_starts] == ["(1)", "Pun"]


# --- a Regel that carriers issue themselves ---------------------------------


def _regel_100_002(*preface, edition="November 2024", body="Erfundener Text."):
    return [
        "DGUV Regel 100-002", "Erfundene Erläuterungen", edition,
        "Herausgegeben von: Deutsche Gesetzliche Unfallversicherung e.V.",
        *([("Vorbemerkung", "section_header"), *preface] if preface else []),
        ("1 Zweck", "section_header"), body,
    ]


PLACEHOLDER = "[Regelungen des jeweiligen Unfallversicherungsträgers einsetzen]"


@pytest.mark.parametrize("name, lines, issuer", [
    ("regel.pdf", _regel_100_002("Erfunden.", body=PLACEHOLDER), "DGUV"),
    ("regel.pdf", _regel_100_002("Diese Fassung gilt für die VBG."), "VBG"),
    ("regel.pdf", _regel_100_002("Fassung der Unfallkasse Rheinland-Pfalz."), "Unfallkasse Rheinland-Pfalz"),
    # Neither a carrier nor an open place, two carriers, or both signs at once.
    ("regel.pdf", _regel_100_002("Erfunden."), None),
    ("regel.pdf", _regel_100_002("Erfunden von VBG und BGN."), None),
    ("regel.pdf", _regel_100_002("Diese Fassung gilt für die VBG.", body=PLACEHOLDER), None),
    ("regel_bgn.pdf", _regel_100_002("Diese Fassung gilt für die VBG."), None),
])
def test_regel_100_002_is_told_apart_by_its_preface(publish, name, lines, issuer):
    publish(f"dguv_{name}", lines)
    record = _only(_adapter(publish, consent=CONSENT))
    assert record.raw_issuer == issuer
    assert record.raw_designation == ("DGUV Regel 100-002" if issuer else "")


def test_carrier_versions_of_regel_100_002_stay_separate_documents(
    db_session, publish, fake_embeddings
):
    publish("dguv_regel_a.pdf", _regel_100_002("Diese Fassung gilt für die VBG.", body="Erfunden A."))
    publish("dguv_regel_b.pdf", _regel_100_002("Diese Fassung gilt für die BGN.", body="Erfunden B."))
    publish("dguv_regel_c.pdf", _regel_100_002("Erfunden.", body=PLACEHOLDER))
    summary = _run(publish, db_session, consent=CONSENT)
    assert (summary.documents_created, summary.records_enqueued_for_review) == (3, 0)
    documents = PostgresDocumentRepository(db_session)
    model, vbg, bgn = (
        documents.find_by_designation(issuer, "DGUV Regel 100-002", edition="2024-11")
        for issuer in ("DGUV", "VBG", "BGN")
    )
    assert model.work_id == vbg.work_id == bgn.work_id
    assert vbg.id not in {d.id for d in documents.list_exportable_documents_for_jurisdiction("DE")}


def test_regel_100_002_stays_unread_without_permission(publish):
    publish("dguv_regel_100-002.pdf", _regel_100_002("Diese Fassung gilt für die VBG."))
    adapter = _adapter(publish)
    assert adapter.classify_rights(_only(adapter)) is None
    assert publish.opened == []


def test_other_publications_keep_their_number_as_identity(publish):
    publish("dguv_information.pdf", [*INFORMATION[:3], "Herausgegeben von: BG RCI", *INFORMATION[3:]])
    record = _only(_adapter(publish, consent=CONSENT))
    assert (record.raw_issuer, record.raw_designation) == ("DGUV", "DGUV Information 299-001")


def test_an_undated_text_is_not_merged_into_a_dated_one(publish, capsys):
    undated = [line for line in MODEL_TEXT if not line.startswith("Fassung")]
    publish("dguv_a.pdf", [*undated, "Ein abweichender Satz."])
    publish("dguv_b.pdf", MODEL_TEXT)
    publish("dguv_c.pdf", undated)
    records = list(_adapter(publish).fetch())
    assert sorted((r.raw_designation, r.edition) for r in records if r.raw_designation) == [
        ("DGUV Vorschrift 2", "2024-11")
    ]
    assert len(records) == 2
    errors = capsys.readouterr().err
    assert "review" in errors and "same text" in errors
