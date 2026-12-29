# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""The source manifest: what it accepts and what a build receives from it."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from normly_core.pipeline.build_config import load_build_config

ROOT = Path(__file__).parents[1]
TODAY = "2026-12-01"


def _entry(content=b"synthetic one", **changes):
    entry = {
        "file": "baua_trgs_1.pdf",
        "adapter": "baua",
        "sha256": hashlib.sha256(content).hexdigest(),
        "origin": "https://example.org/one.pdf",
        "retrieved": TODAY,
        "rights": "official-work",
        "rights_reference": "Invented fixture",
    } | changes
    lines = ["[[source]]"]
    for key, value in entry.items():
        if value is not None:
            is_date = key in ("retrieved", "valid_until")
            lines.append(f"{key} = {value if is_date else json.dumps(value)}")
    return "\n".join(lines) + "\n"


def _write(tmp_path, *entries, head="format = 1\n"):
    path = tmp_path / "sources.toml"
    path.write_text(head + "\n".join(entries))
    return path


@pytest.fixture()
def run(tmp_path):
    """Run the script with an rclone that copies between local directories."""
    tools = tmp_path / "tools"
    tools.mkdir()
    rclone = tools / "rclone"
    rclone.write_text(f"""#!{sys.executable}
import shutil, sys
from pathlib import Path
command, *rest = sys.argv[1:]
paths = [a for a in rest if not a.startswith('--')]
if command == 'copy':
    names, source, target = paths
    Path(target).mkdir(parents=True, exist_ok=True)
    for name in Path(names).read_text().split():
        if (Path(source) / name).exists():
            shutil.copy(Path(source) / name, Path(target) / name)
else:
    source, target = map(Path, paths)
    assert command == 'copyto' and '--immutable' in rest
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(source, target)
""")
    rclone.chmod(0o755)
    env = dict(os.environ, PATH=f"{tools}{os.pathsep}{os.environ['PATH']}")

    def call(*arguments):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts/source-manifest"), *map(str, arguments)],
            env=env,
            capture_output=True,
            text=True,
        )

    return call


def _store(remote, content, name=None):
    path = remote / "sha256" / f"{name or hashlib.sha256(content).hexdigest()}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def test_a_correct_manifest_passes(tmp_path, run):
    manifest = _write(
        tmp_path,
        _entry(),
        _entry(b"two", file="dguv_two.pdf", adapter="dguv", rights="licensed", valid_until="2999-01-01"),
    )
    result = run("check", manifest)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "2 files, 1 of them for the build\n"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"rights_reference": None}, "rights_reference is missing"),
        ({"rights_reference": "  "}, "rights_reference must be a text"),
        ({"right": "typo"}, "right is unknown"),
        ({"adapter": "din"}, "adapter must be one of"),
        ({"file": "TRGS 900.pdf"}, "file must be a lower-case name"),
        ({"file": "../baua_x.pdf"}, "file must be a lower-case name"),
        ({"file": "trgs_900.pdf"}, "file must start with baua_"),
        ({"sha256": "abc"}, "sha256 must have 64"),
        ({"rights": "unclear"}, "rights must be one of"),
        ({"retrieved": '"2026-12-01"'}, "retrieved must be a date"),
        ({"retrieved": "2999-01-01"}, "retrieved lies in the future"),
        ({"valid_until": "2020-01-01"}, "the right to use it ended on 2020-01-01"),
    ],
)
def test_a_wrong_entry_is_named(tmp_path, run, changes, message):
    result = run("check", _write(tmp_path, _entry(**changes)))
    assert result.returncode == 1
    assert "entry 1 (" in result.stderr
    assert message in result.stderr


def test_the_same_name_or_content_twice_is_refused(tmp_path, run):
    result = run("check", _write(tmp_path, _entry(), _entry()))
    assert result.returncode == 1
    assert "entry 2 (baua_trgs_1.pdf): file is already used by entry 1" in result.stderr
    assert "sha256 is already used by entry 1" in result.stderr


def test_another_format_is_refused(tmp_path, run):
    result = run("check", _write(tmp_path, _entry(), head="format = 2\n"))
    assert result.returncode == 1
    assert "format must be 1" in result.stderr


def test_add_records_the_hash_and_keeps_the_manifest_if_the_entry_is_wrong(tmp_path, run):
    pdf = tmp_path / "Original Name.pdf"
    pdf.write_bytes(b"synthetic one")
    manifest = tmp_path / "sources.toml"
    arguments = [
        "add", manifest, pdf, "--name", "baua_trgs_1.pdf", "--adapter", "baua",
        "--origin", 'https://example.org/"ü"', "--retrieved", TODAY,
        "--rights", "official-work", "--rights-reference", "§ 5 UrhG",
    ]  # fmt: skip
    result = run(*arguments)
    assert result.returncode == 0, result.stderr
    before = manifest.read_text()
    assert hashlib.sha256(b"synthetic one").hexdigest() in before
    assert run("check", manifest).returncode == 0
    assert run(*arguments).returncode == 1
    assert manifest.read_text() == before
    assert not (tmp_path / "sources.toml.new").exists()


def test_upload_takes_listed_files_only_and_names_missing_ones(tmp_path, run):
    local, remote = tmp_path / "local", tmp_path / "remote"
    local.mkdir()
    (local / "any name.pdf").write_bytes(b"synthetic one")
    (local / "unlisted.pdf").write_bytes(b"unlisted")
    manifest = _write(tmp_path, _entry(), _entry(b"two", file="baua_trgs_2.pdf"))
    result = run("upload", manifest, local, remote)
    assert result.returncode == 0, result.stderr
    digest = hashlib.sha256(b"synthetic one").hexdigest()
    assert [p.name for p in (remote / "sha256").iterdir()] == [f"{digest}.pdf"]
    assert "baua_trgs_2.pdf" in result.stderr


def test_fetch_prepares_what_the_builder_accepts(tmp_path, run):
    remote, output = tmp_path / "remote", tmp_path / "work"
    _store(remote, b"synthetic one")
    _store(remote, b"law")
    _store(remote, b"licensed")
    manifest = _write(
        tmp_path,
        _entry(),
        _entry(b"law", file="eur_lex_law.pdf", adapter="eur-lex"),
        _entry(b"licensed", file="baua_trgs_9.pdf", rights="licensed"),
    )
    result = run("fetch", manifest, remote, output, "--version", "2026.12.1")
    assert result.returncode == 0, result.stderr
    assert sorted(str(p.relative_to(output)) for p in output.rglob("*.pdf")) == [
        "inputs/baua/baua_trgs_1.pdf",
        "inputs/eur-lex/eur_lex_law.pdf",
    ]
    assert not (output / "download").exists()
    # The paths are those inside the container, where the inputs are mounted.
    text = (output / "build.json").read_text()
    (output / "build.json").write_text(text.replace("/inputs", str(output / "inputs")))
    config = load_build_config(output / "build.json")
    assert config.output_version == "2026.12.1"
    assert config.source_manifest_sha256 == hashlib.sha256(manifest.read_bytes()).hexdigest()


def test_fetch_refuses_missing_and_changed_files(tmp_path, run):
    remote = tmp_path / "remote"
    _store(remote, b"changed", name=hashlib.sha256(b"synthetic one").hexdigest())
    manifest = _write(tmp_path, _entry(), _entry(b"two", file="baua_trgs_2.pdf"))
    result = run("fetch", manifest, remote, tmp_path / "work", "--version", "2026.12.1")
    assert result.returncode == 1
    assert "content differs from the manifest: baua_trgs_1.pdf" in result.stderr
    assert "not in the bucket: baua_trgs_2.pdf" in result.stderr
    assert not (tmp_path / "work/build.json").exists()
