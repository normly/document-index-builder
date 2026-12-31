# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""The build run on a private machine, with rclone, docker and cosign replaced."""

import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

ROOT = Path(__file__).parents[1]
PDF = b"synthetic source"
DIGEST = "sha256:" + "d" * 64

TOOL = f"""#!{sys.executable}
import fnmatch, json, os, shutil, sys
from pathlib import Path
name, args = Path(sys.argv[0]).name, sys.argv[1:]
with open(os.environ['CALLS'], 'a') as log:
    log.write(json.dumps([name, *args]) + '\\n')
if name == 'cosign':
    if os.environ.get('BAD_SIGNATURE'): sys.exit(1)
    print(json.dumps([{{'critical': {{'image': {{'docker-manifest-digest': '{DIGEST}'}}}}}}]))
if name == 'docker':
    if args[0] == 'info': print('/')
    if args[:2] == ['image', 'inspect']: print('sha256:local-id')
    leaked = [k for k in os.environ if 'SECRET_ACCESS_KEY' in k and k in ' '.join(args)]
    if leaked: sys.exit('credentials reach the container')
    if 'run' in args:
        if os.environ.get('BUILD_FAILS'): sys.exit(9)
        mounts = {{a.split(':')[1]: a.split(':')[0] for a in args if a.endswith((':ro', ':rw'))}}
        version = json.loads(Path(mounts['/config/build.json']).read_text())['output_version']
        release = Path(mounts['/outputs']) / version
        (release / 'tables').mkdir(parents=True)
        for file in ('tables/part-0000.parquet', 'manifest.json', 'manifest.json.sig'):
            (release / file).write_text('synthetic')
if name == 'rclone':
    command, rest = args[0], [a for a in args[1:] if a != '--immutable']
    if command == 'lsf':
        if os.environ.get('LISTING_FAILS'): sys.exit(1)
        if not Path(rest[0]).exists(): sys.exit(3)
        print(*os.listdir(rest[0]), sep='\\n')
    elif command == 'copy' and rest[0] == '--files-from':
        for file in Path(rest[1]).read_text().split():
            Path(rest[3]).mkdir(parents=True, exist_ok=True)
            shutil.copy(Path(rest[2]) / file, Path(rest[3]) / file)
    elif command == 'copy':
        shutil.copytree(rest[2], rest[3], ignore=shutil.ignore_patterns('manifest.json*'))
    elif command == 'copyto':
        shutil.copy(*rest)
"""


@pytest.fixture()
def machine(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("rclone", "docker", "cosign"):
        (tools / name).write_text(TOOL)
        (tools / name).chmod(0o755)
    digest = hashlib.sha256(PDF).hexdigest()
    sources = tmp_path / "sources/sha256"
    sources.mkdir(parents=True)
    (sources / f"{digest}.pdf").write_bytes(PDF)
    (tmp_path / "releases").mkdir()
    (tmp_path / "key.pem").write_text("test placeholder")
    (tmp_path / "sources.toml").write_text(
        "format = 1\n[[source]]\n"
        f'file = "baua_trgs_1.pdf"\nadapter = "baua"\nsha256 = "{digest}"\n'
        'origin = "https://example.org"\nretrieved = 2026-12-01\n'
        'rights = "official-work"\nrights_reference = "Invented fixture"\n'
    )
    (tmp_path / "meminfo").write_text("MemTotal: 16000000 kB\nMemAvailable: 12000000 kB\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("NORMLY_")}
    env |= {
        "PATH": f"{tools}{os.pathsep}{env['PATH']}",
        "CALLS": str(tmp_path / "calls.jsonl"),
        "NORMLY_SOURCES_REMOTE": str(tmp_path / "sources"),
        "NORMLY_RELEASES_REMOTE": str(tmp_path / "releases"),
        "NORMLY_BUILDER_VERSION": "0.1.1",
        "NORMLY_BUILD_HOME": str(tmp_path / "home"),
        "NORMLY_BUILD_DISK_GB": "0",
        "NORMLY_MEMINFO": str(tmp_path / "meminfo"),
    }

    def run(version="2026.12.1", **changes):
        result = subprocess.run(
            [
                str(ROOT / "scripts/run-knowledge-build"),
                str(tmp_path / "sources.toml"),
                version,
                str(tmp_path / "key.pem"),
            ],
            env=env | changes,
            capture_output=True,
            text=True,
        )
        log = tmp_path / "calls.jsonl"
        calls = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        return result, calls

    return run


def _released(tmp_path):
    return sorted(
        str(p.relative_to(tmp_path / "releases"))
        for p in (tmp_path / "releases").rglob("*")
        if p.is_file()
    )


def test_a_run_uploads_the_release_and_leaves_no_sources_behind(tmp_path, machine):
    result, calls = machine()
    assert result.returncode == 0, result.stderr
    assert _released(tmp_path) == [
        "kb/2026.12.1/manifest.json",
        "kb/2026.12.1/manifest.json.sig",
        "kb/2026.12.1/tables/part-0000.parquet",
    ]
    assert not (tmp_path / "home/work").exists()
    copies = [c for c in calls if c[0] == "rclone" and c[1].startswith("copy")]
    assert copies[-1][-1].endswith("/manifest.json")
    assert not any("latest" in argument for c in copies for argument in c)
    downs = [i for i, c in enumerate(calls) if "down" in c and "--volumes" in c]
    build = next(i for i, c in enumerate(calls) if c[0] == "docker" and "run" in c)
    assert downs[0] < build < downs[-1]


def test_the_builder_is_pinned_to_the_digest_whose_signature_was_checked(machine):
    _, calls = machine()
    verify = next(c for c in calls if c[0] == "cosign")
    assert any(a.endswith("images.yml@refs/tags/v0.1.1") for a in verify)
    inspect = next(c for c in calls if c[:3] == ["docker", "image", "inspect"])
    assert inspect[-1].endswith("/builder@" + DIGEST)


@pytest.mark.parametrize(
    "changes",
    [{"BAD_SIGNATURE": "1"}, {"NORMLY_BUILDER_VERSION": ""}, {"NORMLY_BUILDER_VERSION": "latest"}],
)
def test_no_build_without_a_verified_builder(tmp_path, machine, changes):
    result, calls = machine(**changes)
    assert result.returncode != 0
    assert not any(c[0] == "docker" and "run" in c for c in calls)
    assert _released(tmp_path) == []


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"NORMLY_BUILD_MEMORY_GB": "10"}, "of memory available"),
        ({"NORMLY_BUILD_DISK_GB": "99999999"}, "GB free at"),
    ],
)
def test_no_build_when_other_services_would_run_short(machine, changes, message):
    result, calls = machine(**changes)
    assert result.returncode == 1
    assert message in result.stderr
    assert not any(c[0] == "docker" and "run" in c for c in calls)


def test_a_failed_build_uploads_nothing_and_removes_the_sources(tmp_path, machine):
    result, calls = machine(BUILD_FAILS="1")
    assert result.returncode == 9
    assert _released(tmp_path) == []
    assert not (tmp_path / "home/work").exists()
    assert "down" in calls[-1]


def test_an_existing_release_is_not_touched(tmp_path, machine):
    assert machine()[0].returncode == 0
    marker = tmp_path / "releases/kb/2026.12.1/manifest.json"
    marker.write_text("kept")
    result, _ = machine()
    assert result.returncode == 1
    assert "exists already" in result.stderr
    assert marker.read_text() == "kept"


def test_a_listing_that_fails_is_not_taken_for_a_free_version(tmp_path, machine):
    result, calls = machine(LISTING_FAILS="1")
    assert result.returncode == 1
    assert "cannot list" in result.stderr
    assert not any(c[0] == "docker" and "run" in c for c in calls)


def test_keys_come_from_the_metadata_service_and_are_renewed_before_the_upload(machine):
    asked = []

    class Metadata(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"AccessKeyId": "ID", "SecretAccessKey": "s3cret-value"}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Metadata)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        result, calls = machine(
            NORMLY_SERVICE_ACCOUNT="build@example.org",
            NORMLY_METADATA_URL=f"http://127.0.0.1:{server.server_port}",
        )
    finally:
        server.shutdown()
    assert result.returncode == 0, result.stderr
    path = "/latest/meta-data/iam/security-credentials/build@example.org"
    assert asked == [path, path]
    assert "s3cret-value" not in result.stdout + result.stderr + json.dumps(calls)
