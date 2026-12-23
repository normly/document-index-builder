# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""Rules for splitting a section; all text is invented, one word is one token."""

import random

import pytest

from normly_core.pipeline.domain import RawSection
from normly_core.pipeline.passages import MODEL_TOKENS, TARGET_TOKENS, split_section


def count(text):
    return len(text.split())


def words(number, start="Wort"):
    return " ".join([start, *("wort" for _ in range(number - 1))]) + "."


def split(*blocks, context=("Vorschrift 9 (XY)", "§ 1 Probe")):
    section = RawSection.from_blocks(sequence_number=1, heading=None, blocks=blocks)
    passages = split_section(
        section.text, context=context, block_starts=section.block_starts, count_tokens=count
    )
    assert passages[0].start == 0 and passages[-1].end == len(section.text)
    assert all(a.end == b.start for a, b in zip(passages, passages[1:]))
    assert all(count(p.embedding_text) <= MODEL_TOKENS for p in passages)
    return section.text, passages


def test_a_short_section_stays_one_passage_named_by_its_origin():
    text, passages = split("Kurzer Text.")
    assert [p.embedding_text for p in passages] == ["Vorschrift 9 (XY) > § 1 Probe\nKurzer Text."]


def test_an_empty_section_still_gets_a_vector():
    _, passages = split("")
    assert [p.embedding_text for p in passages] == ["Vorschrift 9 (XY) > § 1 Probe\n"]


def test_numbered_paragraphs_are_kept_apart():
    text, passages = split(*(f"({n}) {words(200)}" for n in (1, 2, 3)))
    assert [text[p.start :][:3] for p in passages] == ["(1)", "(2)", "(3)"]
    assert passages[1].embedding_text.startswith("Vorschrift 9 (XY) > § 1 Probe > Absatz 2\n(2)")


def test_a_small_numbered_paragraph_joins_its_neighbour():
    text, passages = split(f"(1) {words(300)}", f"(2) {words(20)}", f"(3) {words(300)}")
    assert [text[p.start :][:3] for p in passages] == ["(1)", "(3)"]
    assert "> Absatz 1 bis 2\n" in passages[0].embedding_text


def test_items_repeat_the_sentence_they_hang_on():
    text, passages = split(
        f"(1) {words(30)} Der Unternehmer sorgt für:",
        *(f"{n}. {words(150)}" for n in (1, 2, 3, 4)),
    )
    assert len(passages) == 2
    lines = passages[1].embedding_text.split("\n")
    assert lines[0].endswith("> Absatz 1")
    assert lines[1] == "Der Unternehmer sorgt für:"
    assert lines[2].startswith("3. ")


def test_a_table_is_cut_between_rows_and_repeats_its_header():
    rows = [f"| {n} | {words(60)} |" for n in range(12)]
    text, passages = split("| Nr. | Gruppe |", *rows)
    assert len(passages) > 1
    for passage in passages[1:]:
        assert text[passage.start] == "|"
        assert passage.embedding_text.split("\n")[1] == "| Nr. | Gruppe |"


def test_running_text_is_cut_between_sentences_with_one_sentence_overlap():
    sentences = [words(30, start=f"Satz{n}") for n in range(30)]
    text, passages = split(" ".join(sentences))
    assert len(passages) > 1
    first_words = [text[p.start :].split()[0] for p in passages]
    assert all(word.startswith("Satz") for word in first_words)
    number = int(first_words[1].removeprefix("Satz"))
    assert f"\nSatz{number - 1} " in passages[1].embedding_text


def test_abbreviations_end_no_sentence():
    text, passages = split(" ".join(f"Nach Abs. {n} und z. B. Nr. {n} gilt das Folgende" for n in range(90)))
    assert all(not text[p.start :].startswith(("B. ", "Nr. ")) for p in passages[1:])


def test_a_subheading_names_the_passages_below_it():
    _, passages = split("2.1 Erfundene Pflichten", *(words(250) for _ in range(3)))
    assert "2.1 Erfundene Pflichten" in passages[-1].embedding_text.split("\n")[0]


def test_text_without_any_boundary_is_still_covered():
    _, passages = split("wort " * 3000)
    assert len(passages) > 3000 // TARGET_TOKENS


@pytest.mark.parametrize("seed", range(25))
def test_every_shape_is_covered_within_the_model_limit(seed):
    chance = random.Random(seed)
    starts = ["", "(1) ", "(2) ", "1. ", "2. ", "a) ", "- ", "| ", "1.2 ", "IV. "]
    split(*(chance.choice(starts) + words(chance.randint(1, 700)) for _ in range(chance.randint(1, 40))))
