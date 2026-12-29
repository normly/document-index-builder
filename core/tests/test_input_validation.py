# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

import pytest
from pydantic import BaseModel, ValidationError

from normly_core.input_validation import JurisdictionCode, single_line_text


class _Form(BaseModel):
    name: single_line_text(10) | None = None
    code: JurisdictionCode | None = None


@pytest.mark.parametrize("value", ["", "Zoë", "李 O'Brien", "A" * 10, "👩‍💻"])
def test_single_line_text_keeps_ordinary_text(value):
    assert _Form(name=value).name == value


@pytest.mark.parametrize(
    "value", ["A" * 11, "a\x00b", "a\nb", "a\tb", "a\rb", "a\x7fb", "a\x85b", "a\ud800b"],
)
def test_single_line_text_refuses_overlong_text_and_control_characters(value):
    with pytest.raises(ValidationError):
        _Form(name=value)


@pytest.mark.parametrize("value", ["DE", "XX"])
def test_jurisdiction_code_accepts_any_well_formed_code(value):
    assert _Form(code=value).code == value


@pytest.mark.parametrize("value", ["", "de", "DEU", "D\x00", "DE\n"])
def test_jurisdiction_code_refuses_malformed_codes(value):
    with pytest.raises(ValidationError):
        _Form(code=value)
