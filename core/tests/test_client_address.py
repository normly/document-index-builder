# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors

from normly_core.client_address import client_origin_address, limit_address, valid_anon_id


def test_the_rightmost_forwarded_entry_is_the_one_the_trusted_proxy_appended():
    assert client_origin_address("6.6.6.6, 10.0.0.7", "172.18.0.5") == "10.0.0.7"


def test_a_single_forwarded_entry_is_used_with_its_spaces_trimmed():
    assert client_origin_address(" 10.0.0.7 ", "172.18.0.5") == "10.0.0.7"


def test_without_a_forwarded_header_the_peer_address_is_used():
    assert client_origin_address(None, "172.18.0.5") == "172.18.0.5"
    assert client_origin_address("", "172.18.0.5") == "172.18.0.5"


def test_without_any_address_the_result_is_unknown():
    assert client_origin_address(None, None) == "unknown"


_ANON_ID = "0b6f3c1e-8d4a-4f2b-9c7e-5a1d2e3f4a5b"


def test_a_uuid_anon_id_is_kept_in_its_canonical_form():
    assert valid_anon_id(_ANON_ID) == _ANON_ID
    assert valid_anon_id(_ANON_ID.upper()) == _ANON_ID


def test_an_anon_id_that_is_no_uuid_is_dropped():
    assert valid_anon_id(None) is None
    assert valid_anon_id("") is None
    assert valid_anon_id("x") is None
    assert valid_anon_id("A" * 5000) is None


def test_an_ipv6_address_is_keyed_by_its_64_prefix():
    assert limit_address("2001:db8:1:2::7") == "2001:db8:1:2::/64"
    assert limit_address("2001:db8:1:2:ffff::1") == "2001:db8:1:2::/64"


def test_an_ipv4_address_and_an_ipv4_mapped_one_are_keyed_alike():
    assert limit_address("192.0.2.7") == "192.0.2.7"
    assert limit_address("::ffff:192.0.2.7") == "192.0.2.7"


def test_a_value_that_is_no_address_is_kept():
    assert limit_address("unknown") == "unknown"
