# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""Bucket policies and the check that proves them, against a small S3 stand-in.

The stand-in evaluates the policies itself, as documented for StorageGRID: a
matching Deny wins, a key of the project may do everything else, a service
account only what is allowed to it. It does not check signatures.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from urllib.parse import unquote, urlsplit

import pytest

ROOT = Path(__file__).parents[1]
GROUP = "urn:sgws:identity::123:group/"
URNS = {
    "ADMINKEY": GROUP + "build-admin",
    "OTHERKEY": GROUP + "default",
    "BUILDERKEY": "urn:sgws:identity::123:user/knowledge-build",
    "BUILDGROUPKEY": GROUP + "knowledge-build",
}


class Store:
    def __init__(self):
        self.buckets = {"src": {}, "rel": {}, "app": {}}
        self.policies = {}

    def allowed(self, who, action, bucket, resource):
        allowed = who.startswith(GROUP)
        for rule in json.loads(self.policies.get(bucket, '{"Statement": []}'))["Statement"]:
            principal = rule.get("Principal") or rule["NotPrincipal"]
            named = principal["AWS"] if isinstance(principal["AWS"], list) else [principal["AWS"]]
            if (who in named) != ("Principal" in rule):
                continue
            if not self.matches(rule, action):
                continue
            if not any(re.fullmatch(r.replace("*", ".*"), resource) for r in rule["Resource"]):
                continue
            if rule["Effect"] == "Deny":
                return False
            allowed = True
        return allowed

    def handle(self, method, target, who, body):
        url = urlsplit(target)
        bucket, _, name = unquote(url.path).lstrip("/").partition("/")
        objects = self.buckets[bucket]
        resource = f"urn:sgws:s3:::{bucket}" + (f"/{name}" if name else "")
        if url.query == "policy=":
            action = "s3:PutBucketPolicy" if method == "PUT" else "s3:GetBucketPolicy"
        elif not name:
            action = "s3:ListBucket"
        else:
            action = {"GET": "s3:GetObject", "PUT": "s3:PutObject", "DELETE": "s3:DeleteObject"}[method]
        if not self.allowed(who, action, bucket, resource):
            return 403, b""
        # Without a rule about it, whoever may write may also replace.
        if action == "s3:PutObject" and name in objects:
            if self.denied(who, "s3:PutOverwriteObject", bucket):
                return 403, b""
        if action == "s3:PutBucketPolicy":
            self.policies[bucket] = body.decode()
            return 204, b""
        if action == "s3:GetBucketPolicy":
            if bucket in self.policies:
                return 200, self.policies[bucket].encode()
            return 404, b"<Code>NoSuchBucketPolicy</Code>"
        if action == "s3:ListBucket":
            return 200, "".join(f"<Contents><Key>{n}</Key></Contents>" for n in objects).encode()
        if method == "PUT":
            objects[name] = body
            return 200, b""
        if method == "DELETE":
            objects.pop(name, None)
            return 204, b""
        return (200, objects[name]) if name in objects else (404, b"")

    @staticmethod
    def matches(rule, action):
        if "NotAction" in rule:
            return action not in rule["NotAction"]
        return rule["Action"] == "s3:*" or action in rule["Action"]

    def denied(self, who, action, bucket):
        rules = json.loads(self.policies.get(bucket, '{"Statement": []}'))["Statement"]
        return any(
            r["Effect"] == "Deny" and self.matches(r, action) and r.get("Principal") == {"AWS": who}
            for r in rules
        )


@pytest.fixture()
def cloud(tmp_path):
    store = Store()

    class Handler(BaseHTTPRequestHandler):
        def answer(self):
            if self.path.startswith("/latest/"):
                status, content = 200, b'{"AccessKeyId": "BUILDERKEY", "SecretAccessKey": "s"}'
            else:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                key = re.search(r"Credential=(\w+)/", self.headers.get("Authorization") or "")
                who = URNS[key[1]] if key else "anonymous"
                status, content = store.handle(self.command, self.path, who, body)
            self.send_response(status)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = do_PUT = do_DELETE = answer

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    tools = tmp_path / "tools"
    tools.mkdir()
    remotes = {
        name: {"type": "s3", "access_key_id": key, "secret_access_key": "s"}
        for name, key in (("mine", "ADMINKEY"), ("old", "OTHERKEY"), ("build", "BUILDGROUPKEY"))
    }
    (tools / "rclone").write_text(f"#!/bin/sh\necho '{json.dumps(remotes)}'\n")
    (tools / "rclone").chmod(0o755)
    url = f"http://127.0.0.1:{server.server_port}"
    env = dict(
        os.environ,
        PATH=f"{tools}{os.pathsep}{os.environ['PATH']}",
        NORMLY_S3_ENDPOINT=url,
        NORMLY_METADATA_URL=url,
        NORMLY_POLICY_DELAY="0",
        NO_PROXY="127.0.0.1",
        no_proxy="127.0.0.1",
    )

    def run(command, *arguments):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts/stackit-buckets"), command, "src", "rel", *arguments],
            env=env,
            capture_output=True,
            text=True,
        )

    yield store, run
    server.shutdown()


def _apply(run, admin=URNS["ADMINKEY"], key="mine"):
    return run("apply", "--key", key, "--admin", admin, "--builder", URNS["BUILDERKEY"])


ADMIN = ("--role", "admin", "--key", "mine")
OTHER = ("--role", "other", "--key", "old", "--control", "app")
BUILDER = ("--role", "builder", "--service-account", "build@example.org")


def test_policies_close_the_buckets_and_the_check_proves_it(cloud):
    store, run = cloud
    result = _apply(run)
    assert result.returncode == 0, result.stderr
    for role in (ADMIN, OTHER, BUILDER):
        result = run("check", *role)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "WRONG" not in result.stdout
    store.buckets["src"]["sha256/real.pdf"] = b"kept"
    assert run("clean", "--key", "mine").returncode == 0
    assert store.buckets["src"] == {"sha256/real.pdf": b"kept"}
    assert store.buckets["rel"] == {}


def test_a_credentials_group_as_builder_is_held_to_the_same_rights(cloud):
    _, run = cloud
    run("apply", "--key", "mine", "--admin", URNS["ADMINKEY"], "--builder", URNS["BUILDGROUPKEY"])
    for role in (ADMIN, OTHER, ("--role", "builder", "--key", "build")):
        result = run("check", *role)
        assert result.returncode == 0, result.stdout + result.stderr


def test_the_check_fails_while_a_project_key_still_reaches_the_buckets(cloud):
    _, run = cloud
    assert run("check", *ADMIN).returncode == 0
    result = run("check", *OTHER)
    assert result.returncode == 1
    assert "WRONG src: read should be refused, HTTP 200" in result.stdout
    assert "upload no real file" in result.stderr


def test_a_key_that_works_nowhere_proves_nothing(cloud):
    store, run = cloud
    _apply(run)
    run("check", *ADMIN)
    store.policies["app"] = store.policies["src"].replace(":::src", ":::app")
    result = run("check", *OTHER)
    assert result.returncode == 1
    assert "no proof" in result.stderr


def test_a_first_policy_needs_empty_buckets(cloud):
    store, run = cloud
    store.buckets["rel"]["file"] = b"x"
    result = _apply(run)
    assert result.returncode == 1
    assert "rel must be empty" in result.stderr
    assert store.policies == {}


def test_a_wrong_operator_group_is_reported_at_once(cloud):
    _, run = cloud
    result = _apply(run, admin=GROUP + "typo")
    assert result.returncode == 1
    assert "no longer reaches src" in result.stderr


def test_a_later_policy_must_keep_the_same_operator(cloud):
    store, run = cloud
    _apply(run)
    store.buckets["src"]["real.pdf"] = b"x"
    assert _apply(run).returncode == 0
    before = dict(store.policies)
    result = _apply(run, admin=GROUP + "typo")
    assert result.returncode == 1
    assert "does not name" in result.stderr
    assert store.policies == before
