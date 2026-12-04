"""The vendor installers (§15.16, lotse 131248): an exact version, checked against the
vendor's checksum (and, for Claude Code, its signed manifest) before anything runs; refused
rather than fallen back. No network: vendor answers are recorded or built here."""

from __future__ import annotations

import base64
import gzip
import hashlib
import inspect
import io
import json
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from maity_runner import installers, tools

DATA = Path(__file__).parent / "data" / "claude-code-2.1.325"
needs_gpgv = pytest.mark.skipif(shutil.which("gpgv") is None, reason="gpgv not installed")


def serve(pages: dict[str, bytes]) -> Any:
    """A fake `get`; OpenCode's also passes a `limit`, which `fetch` enforces, not this."""

    def get(url: str, limit: int | None = None) -> bytes:
        if url not in pages:
            raise tools.InstallError("installer_failed", f"HTTP 404 {url}")
        return pages[url]

    return get


def claude_pages(manifest: bytes | None = None) -> dict[str, bytes]:
    base = installers.CLAUDE_BASE + "/2.1.325"
    return {
        installers.CLAUDE_BASE + "/latest": b"2.1.325\n",
        base + "/manifest.json": manifest or (DATA / "manifest.json").read_bytes(),
        base + "/manifest.json.sig": (DATA / "manifest.json.sig").read_bytes(),
    }


@pytest.fixture
def linux_x64(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(platform, "libc_ver", lambda: ("glibc", "2.39"))


def test_the_shipped_release_key_is_the_pinned_one() -> None:
    key = installers.dearmor(installers.CLAUDE_KEY.read_text(encoding="ascii"))
    assert key[:1] == b"\x99"  # an OpenPGP public-key packet
    assert installers.CLAUDE_KEY_FINGERPRINT == "31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE"


def test_claude_code_latest_is_the_vendors_answer() -> None:
    assert installers.ClaudeCode(serve(claude_pages())).latest() == "2.1.325"
    html = serve({installers.CLAUDE_BASE + "/latest": b"<html>blocked</html>"})
    with pytest.raises(tools.InstallError) as refused:
        installers.ClaudeCode(html).latest()
    assert refused.value.reason == "network"


@needs_gpgv
def test_claude_code_takes_the_binary_the_signed_manifest_names(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, str, int | None]] = []

    def download(url: str, into: Path, sha256: str, size: int | None = None) -> None:
        asked.append((url, sha256, size))
        into.write_text("#!/bin/sh\necho '2.1.325 (Claude Code)'\n", encoding="utf-8")

    monkeypatch.setattr(installers, "download", download)
    installer = installers.ClaudeCode(serve(claude_pages()))
    found = installer.install("2.1.325", tmp_path)
    entry = json.loads((DATA / "manifest.json").read_text())["platforms"]["linux-x64"]
    assert asked == [
        (installers.CLAUDE_BASE + "/2.1.325/linux-x64/claude", entry["checksum"], entry["size"])
    ]
    assert found == tmp_path / "bin" / "claude"
    assert installer.version_of(found) == "2.1.325"


@needs_gpgv
def test_claude_code_refuses_a_manifest_the_key_did_not_sign(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(installers, "download", lambda *a, **k: pytest.fail("downloaded"))
    original = (DATA / "manifest.json").read_bytes()
    forged = original.replace(b'"checksum": "0', b'"checksum": "1', 1)
    assert forged != original
    with pytest.raises(tools.InstallError, match="signature") as refused:
        installers.ClaudeCode(serve(claude_pages(forged))).install("2.1.325", tmp_path)
    assert refused.value.reason == "installer_failed"


@needs_gpgv
def test_claude_code_refuses_a_signed_manifest_of_another_version(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replayed older manifest is signed too; it must name the version asked for."""
    monkeypatch.setattr(installers, "download", lambda *a, **k: pytest.fail("downloaded"))
    pages = claude_pages()
    base = installers.CLAUDE_BASE
    pages[base + "/2.1.326/manifest.json"] = pages[base + "/2.1.325/manifest.json"]
    pages[base + "/2.1.326/manifest.json.sig"] = pages[base + "/2.1.325/manifest.json.sig"]
    with pytest.raises(tools.InstallError, match="another version"):
        installers.ClaudeCode(serve(pages)).install("2.1.326", tmp_path)


def test_claude_code_without_gpgv_is_refused(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(installers, "download", lambda *a, **k: pytest.fail("downloaded"))
    with pytest.raises(tools.InstallError, match="gpgv is not installed"):
        installers.ClaudeCode(serve(claude_pages())).install("2.1.325", tmp_path)


@pytest.mark.parametrize("size", ["1234", True, 1234.0, None, -1, 0, (2 << 30) + 1])
def test_claude_code_refuses_a_size_of_the_wrong_type_or_range(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch, size: Any
) -> None:
    """The manifest's size goes to the size check as the manifest states it, never through
    int() first, so "1234", True or 1234.0 is refused rather than taken as a number."""
    monkeypatch.setattr(installers, "verify_signature", lambda *args: None)
    monkeypatch.setattr(installers, "download", lambda *a, **k: pytest.fail("downloaded"))
    manifest = json.dumps({
        "version": "2.1.325",
        "platforms": {"linux-x64": {"checksum": "0" * 64, "size": size}},
    }).encode()  # fmt: skip
    with pytest.raises(tools.InstallError) as refused:
        installers.ClaudeCode(serve(claude_pages(manifest))).install("2.1.325", tmp_path)
    assert refused.value.reason == "installer_failed"
    assert "size" in str(refused.value)


# --- downloads ---------------------------------------------------------------------------


def test_a_download_that_does_not_match_its_checksum_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = b"payload"
    monkeypatch.setattr(installers, "_open", lambda url, hosts=None: io.BytesIO(body))
    good = hashlib.sha256(body).hexdigest()
    installers.download("https://vendor.example/x", tmp_path / "ok", good, len(body))
    assert (tmp_path / "ok").read_bytes() == body
    for sha, size in ((hashlib.sha256(b"other").hexdigest(), None), (good, len(body) - 1)):
        with pytest.raises(tools.InstallError) as refused:
            installers.download("https://vendor.example/x", tmp_path / "bad", sha, size)
        assert refused.value.reason == "installer_failed"
        assert not (tmp_path / "bad").exists()


def test_a_download_past_its_limit_is_refused_without_a_stated_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = b"payload"
    monkeypatch.setattr(installers, "_open", lambda url, hosts=None: io.BytesIO(body))
    good = hashlib.sha256(body).hexdigest()
    with pytest.raises(tools.InstallError, match="larger than stated"):
        installers.download("https://vendor.example/x", tmp_path / "f", good, limit=len(body) - 1)
    assert not (tmp_path / "f").exists()
    installers.download("https://vendor.example/x", tmp_path / "f", good, limit=len(body))


@pytest.mark.parametrize(
    "size, why",
    [
        (True, "no usable size"),
        (0, "no usable size"),
        (-1, "no usable size"),
        (7.0, "no usable size"),
        ("7", "no usable size"),
        ((2 << 30) + 1, "over the limit"),
    ],
)
def test_a_stated_size_must_be_a_positive_int_under_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, size: Any, why: str
) -> None:
    monkeypatch.setattr(installers, "_open", lambda *a, **k: pytest.fail("downloaded"))
    with pytest.raises(tools.InstallError, match=why):
        installers.download("https://vendor.example/x", tmp_path / "f", "0" * 64, size)


def test_only_https_is_fetched() -> None:
    with pytest.raises(tools.InstallError, match="not https"):
        installers.fetch("http://downloads.claude.ai/claude-code-releases/latest")
    with pytest.raises(tools.InstallError, match="not an expected host"):
        installers.fetch("https://elsewhere.example/x", hosts=frozenset({"registry.npmjs.org"}))


def follow(handler: installers._Redirects, to: str) -> Any:
    request = urllib.request.Request("https://registry.npmjs.org/a")
    return handler.redirect_request(request, None, 302, "Found", {}, to)


@pytest.mark.parametrize(
    "url, allowed",
    [
        ("https://registry.npmjs.org/x", True),
        ("https://registry.npmjs.org:443/x", True),
        ("https://registry.npmjs.org:8443/x", False),
        ("https://registry.npmjs.org:abc/x", False),
        ("https:///x", False),
        ("https://user@registry.npmjs.org/x", False),
        ("https://user:secret@registry.npmjs.org/x", False),
        ("https://:secret@registry.npmjs.org/x", False),
        ("http://registry.npmjs.org/x", False),
    ],
)
def test_only_a_plain_https_host_on_the_default_port_is_allowed(url: str, allowed: bool) -> None:
    """Also with no host list: no empty host, no user or password, port 443 or none."""
    assert installers._allowed(url, None) is allowed
    redirects = installers._Redirects(None)
    if allowed:
        follow(redirects, url)
    else:
        with pytest.raises(tools.InstallError, match="redirect refused"):
            follow(redirects, url)


def test_a_redirect_down_to_http_or_off_the_named_hosts_is_refused() -> None:
    anywhere = installers._Redirects(None)
    with pytest.raises(tools.InstallError, match="redirect refused"):
        follow(anywhere, "http://registry.npmjs.org/b")
    with pytest.raises(tools.InstallError, match="redirect refused"):
        follow(anywhere, "file:///etc/passwd")
    # https to another host: allowed where no hosts are named (GitHub's object host for Codex).
    assert follow(anywhere, "https://objects.githubusercontent.example/b").full_url.startswith(
        "https://objects.githubusercontent.example/"
    )
    registry = installers._Redirects(frozenset({"registry.npmjs.org"}))
    assert follow(registry, "https://registry.npmjs.org/b").full_url.endswith("/b")
    for elsewhere in ("https://evil.example/b", "http://registry.npmjs.org/b"):
        with pytest.raises(tools.InstallError, match="redirect refused"):
            follow(registry, elsewhere)


def test_open_follows_redirects_only_through_that_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[tuple[Any, ...]] = []

    class Opener:
        def open(self, request: urllib.request.Request, timeout: float) -> io.BytesIO:
            return io.BytesIO(b"ok")

    def build_opener(*handlers: Any) -> Opener:
        built.append(handlers)
        return Opener()

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    hosts = frozenset({"registry.npmjs.org"})
    assert installers.fetch("https://registry.npmjs.org/x", hosts=hosts) == b"ok"
    ((handler,),) = built
    assert isinstance(handler, installers._Redirects) and handler.hosts == hosts


# --- Codex --------------------------------------------------------------------------------


def codex_tarball(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as bundle:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o755
            bundle.addfile(info, io.BytesIO(data))
    return out.getvalue()


GOOD = {"bin/codex": b"#!/bin/sh\necho 'codex-cli 0.169.0'\n", "codex-path/rg": b"rg"}
NAME = "codex-package-x86_64-unknown-linux-musl.tar.gz"
URL = f"https://github.com/openai/codex/releases/download/rust-v0.169.0/{NAME}"


def codex_release(archive: bytes, **change: Any) -> dict[str, Any]:
    asset = {
        "name": NAME,
        "digest": "sha256:" + hashlib.sha256(archive).hexdigest(),
        "size": len(archive),
        "browser_download_url": URL,
    }
    asset.update(change)
    return {"tag_name": "rust-v0.169.0", "draft": False, "prerelease": False, "assets": [asset]}


def codex_with(
    monkeypatch: pytest.MonkeyPatch, archive: bytes, release: dict[str, Any]
) -> installers.Codex:
    monkeypatch.setattr(installers, "_open", lambda url, hosts=None: io.BytesIO(archive))
    body = json.dumps(release).encode()
    return installers.Codex(
        serve(
            {
                installers.CODEX_API + "/latest": body,
                installers.CODEX_API + "/tags/rust-v0.169.0": body,
            }
        )
    )


def test_a_codex_tag_with_a_trailing_newline_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review A2017 of #2108: `latest` takes `tag_name` unstripped, so the version's fullmatch
    is what refuses "rust-v1.2.3\\n"; and `version_key` gives no key for such a version."""
    release = {"tag_name": "rust-v1.2.3\n", "draft": False, "prerelease": False}
    monkeypatch.setattr(installers.Codex, "_release", lambda self, url: release)
    with pytest.raises(tools.InstallError, match="unexpected release tag"):
        installers.Codex().latest()
    assert tools.version_key("1.2.3\n") is None


def test_codex_unpacks_the_package_whose_digest_github_states(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = codex_tarball(GOOD)
    codex = codex_with(monkeypatch, archive, codex_release(archive))
    assert codex.latest() == "0.169.0"
    found = codex.install("0.169.0", tmp_path)
    assert found == tmp_path / "codex" / "bin" / "codex"
    assert codex.version_of(found) == "0.169.0"
    assert not (tmp_path / NAME).exists()  # the archive does not stay


@pytest.mark.parametrize(
    "change, why",
    [
        ({"digest": None}, "no SHA-256 digest"),
        ({"digest": "sha256:" + "0" * 64}, "checksum does not match"),
        ({"browser_download_url": "https://elsewhere.example/" + NAME}, "unexpected download URL"),
        ({"size": None}, "no usable size"),
        ({"size": True}, "no usable size"),
        ({"size": -1}, "no usable size"),
        ({"size": 0}, "no usable size"),
        ({"size": (2 << 30) + 1}, "over the limit"),
        ({"size": 1}, "larger than stated"),
    ],
)
def test_codex_refuses_what_it_cannot_check(
    tmp_path: Path,
    linux_x64: None,
    monkeypatch: pytest.MonkeyPatch,
    change: dict[str, Any],
    why: str,
) -> None:
    archive = codex_tarball(GOOD)
    codex = codex_with(monkeypatch, archive, codex_release(archive, **change))
    with pytest.raises(tools.InstallError, match=why) as refused:
        codex.install("0.169.0", tmp_path)
    assert refused.value.reason == "installer_failed"
    assert not (tmp_path / "codex").exists()


def test_codex_refuses_an_asset_without_a_size(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = codex_tarball(GOOD)
    release = codex_release(archive)
    del release["assets"][0]["size"]
    with pytest.raises(tools.InstallError, match="no usable size"):
        codex_with(monkeypatch, archive, release).install("0.169.0", tmp_path)


@pytest.mark.parametrize(
    "change",
    [
        {"prerelease": True},
        {"draft": True},
        {"draft": None},
        {"draft": 0},
        {"prerelease": "false"},
        {"draft": "omit"},
        {"prerelease": "omit"},
    ],
)
def test_codex_refuses_a_release_not_stated_as_published(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]
) -> None:
    """`draft` and `prerelease` must both be there and exactly false."""
    archive = codex_tarball(GOOD)
    release = codex_release(archive) | change
    for key, value in change.items():
        if value == "omit":
            del release[key]
    codex = codex_with(monkeypatch, archive, release)
    with pytest.raises(tools.InstallError, match="not a published release"):
        codex.latest()
    with pytest.raises(tools.InstallError, match="not a published release"):
        codex.install("0.169.0", tmp_path)


@pytest.mark.parametrize(
    "assets, why",
    [
        ({"name": NAME}, "not a list"),
        (None, "not a list"),
        (["x"], "not a list"),
        ([], "not exactly one"),
    ],
)
def test_codex_refuses_assets_that_are_no_list_or_lack_the_package(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch, assets: Any, why: str
) -> None:
    archive = codex_tarball(GOOD)
    release = codex_release(archive) | {"assets": assets}
    with pytest.raises(tools.InstallError, match=why):
        codex_with(monkeypatch, archive, release).install("0.169.0", tmp_path)


def test_codex_refuses_a_package_named_twice(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = codex_tarball(GOOD)
    release = codex_release(archive)
    release["assets"] = release["assets"] * 2
    with pytest.raises(tools.InstallError, match="not exactly one"):
        codex_with(monkeypatch, archive, release).install("0.169.0", tmp_path)


def test_codex_refuses_an_archive_that_reaches_outside(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = codex_tarball({**GOOD, "../escaped": b"x"})
    codex = codex_with(monkeypatch, archive, codex_release(archive))
    (tmp_path / "into").mkdir()
    with pytest.raises(tools.InstallError) as refused:
        codex.install("0.169.0", tmp_path / "into")
    assert refused.value.reason == "installer_failed"
    assert not (tmp_path / "escaped").exists()


def test_the_installers_are_registered() -> None:
    assert {"claude-code", "codex", "opencode", "antigravity"} <= set(tools.INSTALLERS)
    assert tools.INSTALLERS["antigravity"] is installers.Antigravity


# --- OpenCode -----------------------------------------------------------------------------

V = "2.4.4"
TARGET = "linux-x64"


def oc_binary(version: str) -> bytes:
    return f"#!/bin/sh\necho {version}\n".encode()


def oc_tarball(
    members: dict[str, bytes], kinds: dict[str, bytes] | None = None
) -> bytes:  # fmt: skip
    """An npm-style tarball; `kinds` names a member's tar type other than a regular file."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as bundle:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.mode = 0o755
            kind = (kinds or {}).get(name)
            if kind is None:
                info.size = len(data)
                bundle.addfile(info, io.BytesIO(data))
            else:
                info.type, info.linkname = kind, data.decode()
                bundle.addfile(info)
    return out.getvalue()


def oc_package(version: str = V) -> bytes:
    return oc_tarball({
        "package/package.json": b'{"name": "@opencode/cli-linux-x64"}',
        "package/bin/opencode": oc_binary(version),
    })  # fmt: skip


def integrity(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


def tarball_url(version: str = V, target: str = TARGET) -> str:
    return f"https://registry.npmjs.org/@opencode/cli-{target}/-/cli-{target}-{version}.tgz"


def meta_url(version: str = V, target: str = TARGET) -> str:
    return f"https://registry.npmjs.org/@opencode%2Fcli-{target}/{version}"


def att_url(version: str = V, target: str = TARGET) -> str:
    """The attestations endpoint, as the registry was seen to answer it (lotse, 2026-12-04)."""
    return f"https://registry.npmjs.org/-/npm/v1/attestations/@opencode%2fcli-{target}@{version}"


SLSA = "https://slsa.dev/provenance/v1"
PUBLISH = "https://github.com/npm/attestation/tree/main/specs/publish/v0.1"
BUNDLE_02 = "application/vnd.dev.sigstore.bundle+json;version=0.2"
BUNDLE_03 = "application/vnd.dev.sigstore.bundle.v0.3+json"


def oc_statement(
    version: str, sha512_hex: str, target: str = TARGET, predicate_type: str = SLSA,
    **workflow: Any,
) -> dict[str, Any]:  # fmt: skip
    """The in-toto statement of an SLSA v1 provenance, as the registry serves it for
    OpenCode; `workflow` replaces fields of `externalParameters.workflow`."""
    return {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [{
            "name": f"pkg:npm/%40opencode/cli-{target}@{version}",
            "digest": {"sha512": sha512_hex},
        }],
        "predicateType": predicate_type,
        "predicate": {
            "buildDefinition": {
                "buildType": "https://slsa-framework.github.io/github-actions-buildtypes/workflow/v1",
                "externalParameters": {"workflow": {
                    "ref": "refs/heads/dev",
                    "repository": "https://github.com/anomalyco/opencode",
                    "path": ".github/workflows/release.yml",
                } | workflow},
            },
        },
    }  # fmt: skip


def oc_entry(
    statement: Any, predicate_type: str = SLSA, media_type: Any = BUNDLE_03,
    payload: str | None = None, payload_type: str = "application/vnd.in-toto+json",
) -> dict[str, Any]:  # fmt: skip
    """One entry of the attestations answer: a Sigstore bundle holding a DSSE envelope."""
    if payload is None:
        payload = base64.b64encode(json.dumps(statement).encode()).decode()
    envelope = {"payload": payload, "payloadType": payload_type,
                "signatures": [{"sig": "not checked", "keyid": ""}]}  # fmt: skip
    return {"predicateType": predicate_type,
            "bundle": {"mediaType": media_type, "dsseEnvelope": envelope}}  # fmt: skip


def oc_attestations(version: str, sha512_hex: str, target: str = TARGET) -> bytes:
    """The registry's answer for a well-attested version: the publish attestation, then the
    SLSA provenance."""
    publish = oc_statement(version, sha512_hex, target, predicate_type=PUBLISH)
    return json.dumps({"attestations": [
        oc_entry(publish, PUBLISH, BUNDLE_02),
        oc_entry(oc_statement(version, sha512_hex, target)),
    ]}).encode()  # fmt: skip


def stated_hex(meta: bytes) -> str | None:
    """The hex SHA-512 a version document states, or None where it states none usable."""
    value = json.loads(meta).get("dist", {}) or {}
    value = value.get("integrity") if isinstance(value, dict) else None
    if not isinstance(value, str) or not value.startswith("sha512-"):
        return None
    try:
        return base64.b64decode(value.removeprefix("sha512-"), validate=True).hex()
    except ValueError:
        return None


def oc_meta(version: str, archive: bytes, target: str = TARGET, **change: Any) -> bytes:
    """The registry's version document; `change` replaces `dist` fields, or top-level ones
    given as `top_<name>`."""
    dist: dict[str, Any] = {
        "integrity": integrity(archive),
        "shasum": hashlib.sha1(archive).hexdigest(),  # noqa: S324 (as the registry states it)
        "tarball": tarball_url(version, target),
        "unpackedSize": 123456789,
        "attestations": {"url": att_url(version, target), "provenance": {"predicateType": SLSA}},
        "signatures": [{"keyid": "SHA256:not-checked", "sig": "not checked"}],
    }
    meta: dict[str, Any] = {"name": f"@opencode/cli-{target}", "version": version, "dist": dist}
    for key, value in change.items():
        (meta if key.startswith("top_") else dist)[key.removeprefix("top_")] = value
    return json.dumps(meta).encode()


def latest_answer(version: str | None = V, **change: Any) -> bytes:
    answer = {"channel": "latest", "name": "cli", "distribution": "npm", "version": version,
              "metadata": {"package": "@opencode/cli"}} | change  # fmt: skip
    return json.dumps(answer).encode()


class Downloads:
    """The tarballs the fake registry serves, and the hosts each download was held to."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, archives: dict[str, bytes]) -> None:
        self.archives = archives
        self.hosts: list[frozenset[str] | None] = []
        self.checks: list[Any] = []
        monkeypatch.setattr(installers, "_open", self.open)

    def open(
        self, url: str, hosts: frozenset[str] | None = None, check: Any = None
    ) -> io.BytesIO:  # fmt: skip
        self.hosts.append(hosts)
        self.checks.append(check)
        if url not in self.archives:
            raise tools.InstallError("installer_failed", f"HTTP 404 {url}")
        return io.BytesIO(self.archives[url])


def opencode_with(
    monkeypatch: pytest.MonkeyPatch, archives: dict[str, bytes], metas: dict[str, bytes],
    latest: str = V,
) -> installers.OpenCode:  # fmt: skip
    """`archives`: tarball URL -> bytes; `metas`: version -> the registry's version document.
    Each version is served the provenance of the SHA-512 its document states."""
    Downloads(monkeypatch, archives)
    pages = {meta_url(v): body for v, body in metas.items()}
    for v, body in metas.items():
        if (hex_digest := stated_hex(body)) is not None:
            pages[att_url(v)] = oc_attestations(v, hex_digest)
    pages[installers.OPENCODE_LATEST] = latest_answer(latest)
    return installers.OpenCode(serve(pages))


def plain(monkeypatch: pytest.MonkeyPatch, archive: bytes, **change: Any) -> installers.OpenCode:
    return opencode_with(monkeypatch, {tarball_url(): archive}, {V: oc_meta(V, archive, **change)})


@pytest.fixture
def avx2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installers, "_avx2", lambda: True)


@pytest.fixture
def into(tmp_path: Path) -> Path:
    """An empty directory to install into, as the runner's staging directory is (tmp_path
    holds the test's own home and temporary directory)."""
    folder = tmp_path / "into"
    folder.mkdir()
    return folder


@pytest.mark.parametrize(
    "system, machine, libc, has_avx2, target",
    [
        ("Linux", "x86_64", "glibc", True, "linux-x64"),
        ("Linux", "x86_64", "glibc", False, "linux-x64-baseline"),
        ("Linux", "x86_64", "", True, "linux-x64-musl"),
        ("Linux", "x86_64", "", False, "linux-x64-baseline-musl"),
        ("Linux", "aarch64", "glibc", False, "linux-arm64"),
        ("Linux", "arm64", "", True, "linux-arm64-musl"),
        ("Darwin", "arm64", "", False, "darwin-arm64"),
        ("Darwin", "x86_64", "", True, "darwin-x64"),
        ("Darwin", "x86_64", "", False, "darwin-x64-baseline"),
    ],
)
def test_opencode_takes_the_package_for_this_machine(
    monkeypatch: pytest.MonkeyPatch, system: str, machine: str, libc: str, has_avx2: bool,
    target: str,
) -> None:  # fmt: skip
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    monkeypatch.setattr(platform, "libc_ver", lambda: (libc, "2.39" if libc else ""))
    monkeypatch.setattr(installers, "_avx2", lambda: has_avx2)
    assert installers.OpenCode().target() == target
    assert installers.OpenCode().package() == f"@opencode/cli-{target}"


def test_opencode_checks_the_system_before_it_probes_the_cpu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(installers, "_avx2", lambda: pytest.fail("probed the CPU"))
    with pytest.raises(tools.InstallError, match="unsupported system"):
        installers.OpenCode().target()


def test_avx2_runs_nothing_on_another_system(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform, "system", lambda: "FreeBSD")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("ran a command"))
    assert installers._avx2() is False


def test_avx2_is_read_from_the_cpu_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    flags = {"text": "processor\t: 0\nflags\t\t: fpu sse2 avx2 bmi2\n"}

    def read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if str(self) != "/proc/cpuinfo":
            raise OSError("not here")
        return flags["text"]

    monkeypatch.setattr(Path, "read_text", read_text)
    assert installers._avx2() is True
    flags["text"] = "flags\t\t: fpu sse2 avx avx512f\n"  # `avx` alone is not AVX2
    assert installers._avx2() is False
    flags["text"] = ""
    assert installers._avx2() is False


def test_opencode_installs_the_tarball_whose_integrity_the_registry_states(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = oc_package()
    downloads = Downloads(monkeypatch, {tarball_url(): archive})
    opencode = installers.OpenCode(serve({
        installers.OPENCODE_LATEST: latest_answer(),
        meta_url(): oc_meta(V, archive),
        att_url(): oc_attestations(V, hashlib.sha512(archive).hexdigest()),
    }))  # fmt: skip
    assert opencode.latest() == V
    found = opencode.install(V, into)
    assert found == into / "bin" / "opencode"
    assert found.stat().st_mode & 0o777 == 0o755
    assert opencode.version_of(found) == V
    # Only the one member is written; the tarball does not stay.
    assert sorted(str(p.relative_to(into)) for p in into.rglob("*")) == [
        "bin", "bin/opencode",
    ]  # fmt: skip
    assert downloads.hosts == [frozenset({"registry.npmjs.org"})]


def test_opencode_installs_a_version_asked_for_that_is_not_the_latest(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = oc_package("2.3.1")
    opencode = opencode_with(
        monkeypatch, {tarball_url("2.3.1"): archive}, {"2.3.1": oc_meta("2.3.1", archive)}
    )
    assert opencode.version_of(opencode.install("2.3.1", tmp_path)) == "2.3.1"


@pytest.mark.parametrize("version", ["1.19.6", "3.0.0", "0.9.0"])
def test_opencode_refuses_any_major_but_2(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    archive = oc_package(version)
    opencode = opencode_with(
        monkeypatch, {tarball_url(version): archive}, {version: oc_meta(version, archive)},
        latest=version,
    )  # fmt: skip
    with pytest.raises(tools.InstallError, match="OpenCode 2 only") as refused:
        opencode.latest()
    assert refused.value.reason == "installer_failed"
    with pytest.raises(tools.InstallError, match="OpenCode 2 only"):
        opencode.install(version, into)  # asked for by version, as a pin would
    assert list(into.iterdir()) == []


@pytest.mark.parametrize(
    "answer",
    [
        latest_answer(distribution="github"),
        latest_answer(distribution=None),
        latest_answer("2.4"),
        latest_answer("v2.4.4"),
        latest_answer("2.4.4\n"),
        latest_answer("2.5.0-beta.1"),
        latest_answer(version=None),
        b"<html>blocked</html>",
        b'["2.4.4"]',
    ],
)
def test_opencode_refuses_an_unexpected_latest_answer(answer: bytes) -> None:
    opencode = installers.OpenCode(serve({installers.OPENCODE_LATEST: answer}))
    with pytest.raises(tools.InstallError):
        opencode.latest()


@pytest.mark.parametrize(
    "integrity_value, why",
    [
        (None, "no SHA-512 integrity"),
        ("sha1-" + base64.b64encode(b"x" * 20).decode(), "no SHA-512 integrity"),
        ("sha256-" + base64.b64encode(b"x" * 32).decode(), "no SHA-512 integrity"),
        ("sha512-" + base64.b64encode(b"x" * 32).decode(), "not a SHA-512"),
        ("sha512-" + base64.b64encode(b"x" * 65).decode(), "not a SHA-512"),
        ("sha512-not*base64", "not base64"),
        ("sha512-" + base64.b64encode(b"x" * 64).decode() + " sha1-abc=", "not base64"),
        ("sha512-" + base64.b64encode(b"x" * 64).decode(), "checksum does not match"),
    ],
)
def test_opencode_refuses_an_integrity_it_cannot_check_or_that_does_not_match(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch,
    integrity_value: Any, why: str,
) -> None:  # fmt: skip
    archive = oc_package()
    with pytest.raises(tools.InstallError, match=why) as refused:
        plain(monkeypatch, archive, integrity=integrity_value).install(V, into)
    assert refused.value.reason == "installer_failed"
    assert list(into.iterdir()) == []


@pytest.mark.parametrize(
    "tarball",
    [
        None,
        "https://registry.npmjs.org/@opencode/cli-linux-x64/-/cli-linux-x64-2.4.3.tgz",
        "https://registry.npmjs.org/@opencode-ai/cli-linux-x64/-/cli-linux-x64-2.4.4.tgz",
        "https://registry.npmjs.org/@opencode/cli-linux-arm64/-/cli-linux-arm64-2.4.4.tgz",
        "http://registry.npmjs.org/@opencode/cli-linux-x64/-/cli-linux-x64-2.4.4.tgz",
        "https://registry.npmjs.org.evil.example/@opencode/cli-linux-x64/-/cli-linux-x64-2.4.4.tgz",
        "https://elsewhere.example/@opencode/cli-linux-x64/-/cli-linux-x64-2.4.4.tgz",
        tarball_url() + "?x=1",
    ],
)
def test_opencode_refuses_a_tarball_url_other_than_the_registrys_own(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch, tarball: Any,
) -> None:  # fmt: skip
    archive = oc_package()
    opencode = plain(monkeypatch, archive, tarball=tarball)
    with pytest.raises(tools.InstallError, match="unexpected tarball URL"):
        opencode.install(V, into)
    assert list(into.iterdir()) == []


@pytest.mark.parametrize(
    "change, why",
    [
        ({"top_name": "@opencode-ai/cli-linux-x64"}, "another package"),
        ({"top_version": "2.4.3"}, "another package"),
        ({"top_deprecated": "use 2.4.5"}, "deprecated"),
        ({"top_deprecated": True}, "deprecated"),
        ({"top_deprecated": 0}, "deprecated"),  # == False, but not False
        ({"top_deprecated": ""}, "deprecated"),
        ({"top_deprecated": []}, "deprecated"),
        ({"top_dist": None}, "no dist"),
    ],
)
def test_opencode_refuses_metadata_of_another_package_or_a_deprecated_one(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch,
    change: dict[str, Any], why: str,
) -> None:  # fmt: skip
    archive = oc_package()
    with pytest.raises(tools.InstallError, match=why):
        plain(monkeypatch, archive, **change).install(V, tmp_path)


@pytest.mark.parametrize("deprecated", [None, False])
def test_opencode_takes_metadata_marked_not_deprecated(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch, deprecated: Any
) -> None:
    archive = oc_package()
    found = plain(monkeypatch, archive, top_deprecated=deprecated).install(V, into)
    assert found == into / "bin" / "opencode"


@pytest.mark.parametrize("version", ["٢.٤.٤", "２.4.4", "2.٤.4"])
def test_opencode_refuses_a_version_in_other_digits(version: str) -> None:
    """Unicode digits are no version, though `\\d` would take them."""
    with pytest.raises(tools.InstallError, match="not a version"):
        installers.OpenCode(serve({})).install(version, Path("/nonexistent"))
    answer = serve({installers.OPENCODE_LATEST: latest_answer(version)})
    with pytest.raises(tools.InstallError, match="unexpected version"):
        installers.OpenCode(answer).latest()


# Provenance: presence and content only (card tsk-jpffh4vavy3z, option E).


def attested(
    monkeypatch: pytest.MonkeyPatch, archive: bytes, answer: bytes | None, **meta_change: Any
) -> tuple[installers.OpenCode, Downloads]:  # fmt: skip
    """OpenCode against a fake registry serving `answer` as the attestations (none: 404)."""
    downloads = Downloads(monkeypatch, {tarball_url(): archive})
    pages = {meta_url(): oc_meta(V, archive, **meta_change)}
    if answer is not None:
        pages[att_url()] = answer
    return installers.OpenCode(serve(pages)), downloads


def answer_of(*entries: dict[str, Any]) -> bytes:
    return json.dumps({"attestations": list(entries)}).encode()


def slsa_with(**workflow: Any) -> Any:
    return lambda h: answer_of(oc_entry(oc_statement(V, h, **workflow)))


def statement_with(change: Callable[[dict[str, Any]], None]) -> Any:
    def build(h: str) -> bytes:
        statement = oc_statement(V, h)
        change(statement)
        return answer_of(oc_entry(statement))

    return build


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


OTHER = hashlib.sha512(b"another tarball").hexdigest()
UNQUOTED = "pkg:npm/@opencode/cli-linux-x64@2.4.4"  # the purl writes the scope's @ as %40
SELF = "https://example.com/self-hosted/v1"
# JSON nesting in well under 1 MiB. Python up to 3.13 raises RecursionError on it; 3.14 checks
# the real stack and parses it, so the tests that need the error raise it themselves.
NESTED = b"[" * 100_000 + b"]" * 100_000


def only_publish(h: str) -> bytes:
    return answer_of(oc_entry(oc_statement(V, h, predicate_type=PUBLISH), PUBLISH, BUNDLE_02))


@pytest.mark.parametrize(
    "build, why",
    [
        # Missing.
        (lambda h: None, "HTTP 404"),
        (lambda h: answer_of(), "provenance: no attestation"),
        (lambda h: b'{"attestations": {}}', "provenance: no attestation"),
        (lambda h: b"{}", "provenance: no attestation"),
        (only_publish, "no SLSA v1 provenance attestation"),
        (lambda h: answer_of(oc_entry(oc_statement(V, h)), oc_entry(oc_statement(V, h))),
         "more than one SLSA v1"),  # fmt: skip
        # Subject.
        (lambda h: answer_of(oc_entry(oc_statement(V, h, target="linux-arm64"))),
         "no single subject pkg:npm/%40opencode/cli-linux-x64@2.4.4"),  # fmt: skip
        (lambda h: answer_of(oc_entry(oc_statement("2.4.3", h))), "no single subject"),
        (statement_with(lambda s: s["subject"][0].update(name=UNQUOTED)), "no single subject"),
        (statement_with(lambda s: s["subject"].append(dict(s["subject"][0]))),
         "no single subject"),  # fmt: skip
        (statement_with(lambda s: s.pop("subject")), "no single subject"),
        (statement_with(lambda s: s.update(subject={"name": "x"})), "no single subject"),
        # Digest.
        (lambda h: answer_of(oc_entry(oc_statement(V, OTHER))), "SHA-512 is not the tarball's"),
        (statement_with(lambda s: s["subject"][0].update(digest={"sha256": "0" * 64})),
         "SHA-512 is not the tarball's"),  # fmt: skip
        (statement_with(lambda s: s["subject"][0].update(
            digest={"sha512": b64(bytes.fromhex(s["subject"][0]["digest"]["sha512"]))})),
         "SHA-512 is not the tarball's"),  # fmt: skip
        # Source and builder.
        (slsa_with(repository="https://github.com/evil/opencode"),
         "not built from https://github.com/anomalyco/opencode"),  # fmt: skip
        (slsa_with(repository="https://github.com/anomalyco/opencode-fork"), "not built from"),
        (slsa_with(repository="github.com/anomalyco/opencode"), "not built from"),
        (slsa_with(repository=None), "not built from"),
        (slsa_with(path=".github/workflows/other.yml"),
         "not built by .github/workflows/release.yml"),  # fmt: skip
        (slsa_with(path=None), "not built by .github/workflows/release.yml"),
        (statement_with(lambda s: s["predicate"]["buildDefinition"].update(buildType=SELF)),
         "not built by a GitHub Actions"),  # fmt: skip
        (statement_with(lambda s: s.pop("predicate")), "not built by a GitHub Actions"),
        (statement_with(lambda s: s.update(predicateType=PUBLISH)), "not SLSA v1 provenance"),
        # The statement's own type and version, checked before any other field.
        (statement_with(lambda s: s.pop("_type")),
         "the statement is not an https://in-toto.io/Statement/v1"),  # fmt: skip
        (statement_with(lambda s: s.update(_type="https://in-toto.io/Statement/v0.1")),
         "not an https://in-toto.io/Statement/v1"),  # fmt: skip
        (statement_with(lambda s: s.update(_type="https://evil.example/not-intoto")),
         "not an https://in-toto.io/Statement/v1"),  # fmt: skip
        (statement_with(lambda s: s.update(_type=["https://in-toto.io/Statement/v1"])),
         "not an https://in-toto.io/Statement/v1"),  # fmt: skip
        (statement_with(lambda s: s.update(_type=None, predicateType=PUBLISH)),
         "not an https://in-toto.io/Statement/v1"),  # fmt: skip
        # Malformed.
        (lambda h: b"<html>blocked</html>", "provenance: npm attestations is not JSON"),
        (lambda h: b"[]", "provenance: npm attestations is not an object"),
        (lambda h: answer_of({"predicateType": SLSA}), "not a known Sigstore bundle"),
        (lambda h: answer_of(oc_entry(oc_statement(V, h), media_type="application/json")),
         "not a known Sigstore bundle"),  # fmt: skip
        (lambda h: answer_of(oc_entry(oc_statement(V, h), media_type=[BUNDLE_03])),
         "not a known Sigstore bundle"),  # fmt: skip
        (lambda h: answer_of(oc_entry(oc_statement(V, h), media_type={BUNDLE_03: 1})),
         "not a known Sigstore bundle"),  # fmt: skip
        (lambda h: answer_of(oc_entry(oc_statement(V, h), payload_type="text/plain")),
         "no in-toto DSSE payload"),  # fmt: skip
        (lambda h: answer_of(oc_entry(None, payload="not*base64")), "not base64 JSON"),
        (lambda h: answer_of(oc_entry(None, payload=b64(b"not json"))), "not base64 JSON"),
        (lambda h: answer_of(oc_entry(None, payload=b64(b"\xff\xfe"))), "not base64 JSON"),
        (lambda h: answer_of(oc_entry(None, payload=b64(b"[]"))), "not an in-toto statement"),
        (lambda h: answer_of({"predicateType": SLSA, "bundle": {
            "mediaType": BUNDLE_03, "dsseEnvelope": {"payloadType": "application/vnd.in-toto+json",
                                                     "payload": 7}}}),
         "no in-toto DSSE payload"),  # fmt: skip
    ],
)
def test_opencode_refuses_a_version_without_the_vendors_provenance(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch, build: Any,
    why: str,
) -> None:  # fmt: skip
    """Before anything is downloaded; the message names what failed."""
    archive = oc_package()
    opencode, downloads = attested(monkeypatch, archive, build(hashlib.sha512(archive).hexdigest()))
    with pytest.raises(tools.InstallError, match=re.escape(why)) as refused:
        opencode.install(V, into)
    # A page that is no JSON at all is the network's (a portal's answer), as for the metadata.
    assert refused.value.reason == ("network" if why.endswith("not JSON") else "installer_failed")
    assert downloads.hosts == [] and list(into.iterdir()) == []


@pytest.mark.parametrize(
    "change, why",
    [
        ({"attestations": None}, "lists no attestations for this version"),
        ({"attestations": {"provenance": {"predicateType": SLSA}}}, "lists no attestations"),
        ({"attestations": {"url": att_url("2.4.3"), "provenance": {"predicateType": SLSA}}},
         "lists no attestations"),  # fmt: skip
        ({"attestations": {"url": att_url(target="linux-arm64"),
                           "provenance": {"predicateType": SLSA}}},
         "lists no attestations"),  # fmt: skip
        ({"attestations": {"url": "https://evil.example/-/npm/v1/attestations/@opencode%2fcli-"
                                  "linux-x64@2.4.4", "provenance": {"predicateType": SLSA}}},
         "lists no attestations"),  # fmt: skip
        # Only the scope's slash may be written otherwise; no other part percent-encoded.
        ({"attestations": {"url": att_url().replace("registry.npmjs.org", "registry%2Enpmjs.org"),
                           "provenance": {"predicateType": SLSA}}},
         "lists no attestations"),  # fmt: skip
        ({"attestations": {"url": att_url().replace("attestations", "attestation%73"),
                           "provenance": {"predicateType": SLSA}}},
         "lists no attestations"),  # fmt: skip
        ({"attestations": {"url": att_url().replace("%2f", "/"),
                           "provenance": {"predicateType": SLSA}}},
         "lists no attestations"),  # fmt: skip
        ({"attestations": {"url": att_url()}}, "lists no SLSA v1 provenance"),
        ({"attestations": {"url": att_url(), "provenance": {"predicateType": PUBLISH}}},
         "lists no SLSA v1 provenance"),  # fmt: skip
    ],
)
def test_opencode_refuses_metadata_that_lists_no_provenance(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch,
    change: dict[str, Any], why: str,
) -> None:  # fmt: skip
    archive = oc_package()
    answer = oc_attestations(V, hashlib.sha512(archive).hexdigest())
    opencode, downloads = attested(monkeypatch, archive, answer, **change)
    with pytest.raises(tools.InstallError, match=why) as refused:
        opencode.install(V, into)
    assert refused.value.reason == "installer_failed"
    assert downloads.hosts == [] and list(into.iterdir()) == []


@pytest.mark.parametrize(
    "stated, workflow",
    [
        (att_url(), {"ref": "refs/tags/v2.4.4"}),  # the ref is not pinned
        (att_url().replace("%2f", "%2F"), {}),  # the registry may write either case
    ],
)
def test_opencode_takes_the_vendors_provenance(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch, stated: str,
    workflow: dict[str, str],
) -> None:  # fmt: skip
    archive = oc_package()
    answer = slsa_with(**workflow)(hashlib.sha512(archive).hexdigest())
    meta = {"attestations": {"url": stated, "provenance": {"predicateType": SLSA}}}
    opencode, downloads = attested(monkeypatch, archive, answer, **meta)
    assert opencode.install(V, into) == into / "bin" / "opencode"
    assert downloads.hosts == [frozenset({"registry.npmjs.org"})]


def registry_pages(archive: bytes) -> dict[str, bytes]:
    return {
        meta_url(): oc_meta(V, archive),
        att_url(): oc_attestations(V, hashlib.sha512(archive).hexdigest()),
        tarball_url(): archive,
    }


def test_opencode_fetches_the_attestations_from_the_registry_only(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the default fetch: every request, the attestations included, held to the
    registry's host."""
    archive = oc_package()
    downloads = Downloads(monkeypatch, registry_pages(archive))
    assert installers.OpenCode().install(V, into) == into / "bin" / "opencode"
    assert downloads.hosts == [frozenset({"registry.npmjs.org"})] * 3


class Reads(io.BytesIO):
    """An answer that records how many bytes each read asked for."""

    def __init__(self, data: bytes, asked: list[int]) -> None:
        super().__init__(data)
        self.asked = asked

    def read(self, size: int | None = -1) -> bytes:
        self.asked.append(-1 if size is None else size)
        return super().read(size)


def test_opencode_reads_no_more_than_1_mib_of_the_attestations(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default fetch stops reading the attestations at 1 MiB and one byte, and refuses
    them as provenance; a larger answer is never read whole (the metadata may be 4 MiB)."""
    archive = oc_package()
    pages = registry_pages(archive)
    pages[att_url()] = b" " * (8 << 20) + pages[att_url()]  # 8 MiB of JSON whitespace first
    asked: dict[str, list[int]] = {}

    def open_(url: str, hosts: frozenset[str] | None = None) -> io.BytesIO:
        if url not in pages:
            raise tools.InstallError("installer_failed", f"HTTP 404 {url}")
        return Reads(pages[url], asked.setdefault(url, []))

    monkeypatch.setattr(installers, "_open", open_)
    capped = r"^provenance: .*larger than 1048576 bytes$"
    with pytest.raises(tools.InstallError, match=capped) as refused:
        installers.OpenCode().install(V, into)
    assert refused.value.reason == "installer_failed"
    assert asked == {meta_url(): [(4 << 20) + 1], att_url(): [(1 << 20) + 1]}
    assert list(into.iterdir()) == []


def test_opencode_still_refuses_attestations_past_the_cap_from_a_get_of_its_own(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `get` that ignores the limit is held to it after the read."""
    archive = oc_package()
    answer = b" " * (1 << 20) + oc_attestations(V, hashlib.sha512(archive).hexdigest())
    opencode, downloads = attested(monkeypatch, archive, answer)
    with pytest.raises(tools.InstallError, match="provenance: attestations larger than 1048576"):
        opencode.install(V, into)
    assert downloads.hosts == [] and list(into.iterdir()) == []


@pytest.mark.parametrize("error", [TypeError("unhashable type: 'list'"), RecursionError()])
@pytest.mark.parametrize("where", ["_provenance_statement", "check_provenance"])
def test_opencode_refuses_what_the_provenance_checks_did_not_foresee_as_provenance(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch,
    error: Exception, where: str,
) -> None:  # fmt: skip
    """The outer handler: a TypeError or RecursionError from reading a hostile answer is a
    provenance refusal with its diagnostic, before the download, not a bare crash."""
    archive = oc_package()
    opencode, downloads = attested(
        monkeypatch, archive, oc_attestations(V, hashlib.sha512(archive).hexdigest())
    )

    def fail(*args: Any) -> Any:
        raise error

    monkeypatch.setattr(installers, where, fail)
    why = f"provenance: unreadable attestations ({type(error).__name__})"
    with pytest.raises(tools.InstallError, match=re.escape(why)) as refused:
        opencode.install(V, into)
    assert refused.value.reason == "installer_failed"
    assert downloads.hosts == [] and list(into.iterdir()) == []


def nested_answer(h: str, where: str) -> bytes:
    """The attestations answer with NESTED as the whole answer, or as the DSSE payload."""
    return NESTED if where == "answer" else answer_of(oc_entry(None, payload=b64(NESTED)))


@pytest.mark.parametrize(
    "where, why",
    [
        ("answer", "provenance: npm attestations is nested too deeply"),
        ("payload", "provenance: the DSSE payload is nested too deeply"),
    ],
)
def test_opencode_refuses_json_the_parser_cannot_nest_that_deep(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch, where: str,
    why: str,
) -> None:  # fmt: skip
    """The parser's RecursionError, raised here for NESTED whatever the Python version, is
    a provenance refusal naming it, before the download."""
    archive = oc_package()
    answer = nested_answer(hashlib.sha512(archive).hexdigest(), where)
    opencode, downloads = attested(monkeypatch, archive, answer)
    loads = json.loads

    def too_deep(data: Any, *args: Any, **kwargs: Any) -> Any:
        if data == NESTED:
            raise RecursionError("maximum recursion depth exceeded")
        return loads(data, *args, **kwargs)

    monkeypatch.setattr(json, "loads", too_deep)
    with pytest.raises(tools.InstallError, match=re.escape(why)) as refused:
        opencode.install(V, into)
    assert refused.value.reason == "installer_failed"
    assert downloads.hosts == [] and list(into.iterdir()) == []


@pytest.mark.parametrize("where", ["answer", "payload"])
def test_opencode_refuses_deeply_nested_json_on_any_python(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """The real parser on NESTED: up to 3.13 it raises RecursionError, 3.14 parses it into a
    list. Either way the install is refused as provenance, never crashes or goes on."""
    archive = oc_package()
    answer = nested_answer(hashlib.sha512(archive).hexdigest(), where)
    opencode, downloads = attested(monkeypatch, archive, answer)
    with pytest.raises(tools.InstallError, match="^provenance: ") as refused:
        opencode.install(V, into)
    assert refused.value.reason == "installer_failed"
    assert downloads.hosts == [] and list(into.iterdir()) == []


def test_opencode_refuses_a_redirect_of_the_attestations_off_the_registry(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real opener and redirect handler: the attestations answer a redirect elsewhere."""
    archive = oc_package()
    pages = registry_pages(archive)

    class Opener:
        def __init__(self, handler: installers._Redirects) -> None:
            self.handler = handler

        def open(self, request: urllib.request.Request, timeout: float) -> io.BytesIO:
            if request.full_url == att_url():
                self.handler.redirect_request(
                    request, None, 302, "Found", {}, "https://evil.example/attestations"
                )
            return io.BytesIO(pages[request.full_url])

    opened: list[frozenset[str] | None] = []

    def build_opener(handler: installers._Redirects) -> Opener:
        opened.append(handler.hosts)
        return Opener(handler)

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    with pytest.raises(tools.InstallError, match="redirect refused: https://evil.example/"):
        installers.OpenCode().install(V, into)
    assert opened == [frozenset({"registry.npmjs.org"})] * 2  # no tarball was asked for
    assert list(into.iterdir()) == []


def truncated(archive: bytes) -> bytes:
    """A .tar.gz cut short, as a download that ended early but whose stated digest is of the
    cut bytes would be."""
    return archive[: len(archive) // 2]


def test_a_truncated_codex_tarball_is_refused(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = truncated(codex_tarball({**GOOD, "codex-path/big": bytes(range(256)) * 512}))
    codex = codex_with(monkeypatch, archive, codex_release(archive))
    with pytest.raises(tools.InstallError) as refused:
        codex.install("0.169.0", tmp_path)
    assert refused.value.reason == "installer_failed"
    assert not (tmp_path / NAME).exists()


def test_a_truncated_opencode_tarball_is_refused(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = truncated(oc_tarball({
        "package/bin/opencode": oc_binary(V),
        "package/big": bytes(range(256)) * 512,
    }))  # fmt: skip
    with pytest.raises(tools.InstallError) as refused:
        plain(monkeypatch, archive).install(V, into)
    assert refused.value.reason == "installer_failed"
    assert list(into.iterdir()) == []


def raw_member(name: str, data: bytes, pax: dict[str, str] | None = None) -> bytes:
    """One regular member's blocks: a pax extended header first when `pax` is given, a GNU
    long-name header first when the name does not fit a plain header."""
    info = tarfile.TarInfo(name)
    info.size, info.mode = len(data), 0o755
    if pax is not None:
        info.pax_headers = pax
        head = info.tobuf(tarfile.PAX_FORMAT, "utf-8", "surrogateescape")
    else:
        head = info.tobuf(tarfile.GNU_FORMAT, "utf-8", "surrogateescape")
    return head + data + b"\0" * (-len(data) % 512)


def raw_global(records: dict[str, str]) -> bytes:
    """A pax global header (type g) with `records`, as tarfile writes one."""
    make = getattr(tarfile.TarInfo, "_create_pax_generic_header")  # noqa: B009
    return bytes(make(records, tarfile.XGLTYPE, "utf-8"))


BULK = 1 << 20  # the reviewers' 16 MiB, scaled to the patched caps below


def raw_tarball(files: dict[str, bytes], shape: str) -> bytes:
    """A .tar.gz built block by block: `files` as regular members, with what tarfile reads
    beyond their declared sizes as `shape` says:
    "plain"     nothing;
    "pax-x"     a pax extended header of BULK bytes before the first member;
    "gnu-long"  a member before the others whose GNU long name is BULK bytes;
    "pax-g-end" a pax global header of BULK bytes after the last member;
    "pax-g-100" 100 chained pax global headers before the first member;
    "small"     4000 one-byte members first, their headers and padding 1024 times their
                declared total."""
    blocks = []
    if shape == "pax-g-100":
        blocks += [raw_global({"comment": str(i)}) for i in range(100)]
    if shape == "gnu-long":
        blocks.append(raw_member("n" * BULK, b""))
    if shape == "small":
        blocks += [raw_member(f"s/{i}", b"s") for i in range(4000)]
    for index, (name, data) in enumerate(files.items()):
        pax = {"comment": "x" * BULK} if shape == "pax-x" and index == 0 else None
        blocks.append(raw_member(name, data, pax))
    if shape == "pax-g-end":
        blocks.append(raw_global({"comment": "x" * BULK}))
    blocks.append(b"\0" * 1024)
    return gzip.compress(b"".join(blocks))


SHAPES = ["pax-x", "gnu-long", "pax-g-end", "pax-g-100", "small"]
OC_FILES = {"package/package.json": b"{}", "package/bin/opencode": oc_binary(V)}


def small_caps(monkeypatch: pytest.MonkeyPatch, files: dict[str, bytes], shape: str) -> None:
    """Caps small enough for a test archive: the files' sizes plus 4 KiB for the members'
    declared sizes (so "small"'s 4000 one-byte members pass it) and 16 KiB of headroom. The
    member count passes "small" too, and is 5 for the chained headers, which count as no
    member: only the cap on the decompressed bytes stops them."""
    total = sum(map(len, files.values())) + 4096
    monkeypatch.setattr(installers, "_OPENCODE_BINARY_LIMIT", total)
    monkeypatch.setattr(installers, "_UNPACKED_LIMIT", total)
    monkeypatch.setattr(installers, "_TAR_HEADROOM", 16384)
    monkeypatch.setattr(installers, "_TAR_MEMBERS", 5 if shape == "pax-g-100" else 4005)


@pytest.mark.parametrize("shape", SHAPES)
def test_opencode_refuses_a_stream_that_decompresses_past_its_cap(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch, shape: str
) -> None:
    small_caps(monkeypatch, OC_FILES, shape)
    # The same package without the extra bytes passes under the same caps.
    assert plain(monkeypatch, raw_tarball(OC_FILES, "plain")).install(V, into).is_file()
    (into / "bin" / "opencode").unlink()
    (into / "bin").rmdir()
    never_listed(monkeypatch)
    with pytest.raises(tools.InstallError, match="decompresses past") as refused:
        plain(monkeypatch, raw_tarball(OC_FILES, shape)).install(V, into)
    assert refused.value.reason == "installer_failed"
    assert list(into.iterdir()) == []  # a binary written before the refusal is gone


@pytest.mark.parametrize("shape", SHAPES)
def test_codex_refuses_a_stream_that_decompresses_past_its_cap(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch, shape: str
) -> None:
    small_caps(monkeypatch, GOOD, shape)
    ok = raw_tarball(GOOD, "plain")
    (tmp_path / "a").mkdir()
    assert codex_with(monkeypatch, ok, codex_release(ok)).install("0.169.0", tmp_path / "a")
    bulky = raw_tarball(GOOD, shape)
    codex = codex_with(monkeypatch, bulky, codex_release(bulky))
    never_listed(monkeypatch)
    (tmp_path / "b").mkdir()
    with pytest.raises(tools.InstallError, match="decompresses past") as refused:
        codex.install("0.169.0", tmp_path / "b")
    assert refused.value.reason == "installer_failed"
    assert list((tmp_path / "b").iterdir()) == []  # what was unpacked before is gone


def chained_globals(files: dict[str, bytes], count: int) -> bytes:
    """`count` chained pax global headers, then `files`: tarfile reads each global header
    by calling itself again, so enough of them exhaust Python's recursion limit."""
    blocks = [raw_global({"comment": str(i)}) for i in range(count)]
    blocks += [raw_member(name, data) for name, data in files.items()]
    return gzip.compress(b"".join(blocks) + b"\0" * 1024)


@pytest.fixture
def shallow_recursion() -> Iterator[None]:
    """A recursion limit low enough for 500 chained headers to exhaust it whatever the
    interpreter's default; restored afterwards."""
    before = sys.getrecursionlimit()
    sys.setrecursionlimit(len(inspect.stack()) + 400)
    try:
        yield
    finally:
        sys.setrecursionlimit(before)


def test_opencode_turns_a_recursion_in_tarfile_into_a_failed_install(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch,
    shallow_recursion: None,
) -> None:  # fmt: skip
    archive = chained_globals(OC_FILES, 500)
    with pytest.raises(tools.InstallError) as refused:
        plain(monkeypatch, archive).install(V, into)
    assert refused.value.reason == "installer_failed"
    assert isinstance(refused.value.__cause__, RecursionError)
    assert list(into.iterdir()) == []


def test_codex_turns_a_recursion_in_tarfile_into_a_failed_install(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch, shallow_recursion: None
) -> None:
    archive = chained_globals(GOOD, 500)
    codex = codex_with(monkeypatch, archive, codex_release(archive))
    with pytest.raises(tools.InstallError) as refused:
        codex.install("0.169.0", tmp_path)
    assert refused.value.reason == "installer_failed"
    assert isinstance(refused.value.__cause__, RecursionError)
    assert not (tmp_path / "codex").exists()


def test_the_capped_reader_counts_readinto_too() -> None:
    reader = installers._Capped(io.BytesIO(b"x" * 10), 8, "t")
    buffer = bytearray(6)
    assert reader.readinto(buffer) == 6
    with pytest.raises(tools.InstallError, match="decompresses past 8 bytes"):
        reader.readinto(buffer)


class Asked(io.BytesIO):
    """A reader that remembers how much each request asked for."""

    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.asked: list[int] = []

    def read(self, size: int | None = -1) -> bytes:
        self.asked.append(-1 if size is None else size)
        return super().read(size)

    def readinto(self, buffer: Any) -> int:
        self.asked.append(len(memoryview(buffer)))
        return super().readinto(buffer)


def test_the_capped_reader_asks_for_no_more_than_the_cap_plus_one() -> None:
    raw = Asked(b"x" * 100)
    reader = installers._Capped(raw, 8, "t")
    assert reader.read(5) == b"xxxxx"
    with pytest.raises(tools.InstallError, match="decompresses past 8 bytes"):
        reader.read(1 << 40)  # a huge request reaches the source as the 4 bytes left
    assert raw.asked == [5, 4]
    raw = Asked(b"x" * 100)
    reader = installers._Capped(raw, 8, "t")
    with pytest.raises(tools.InstallError, match="decompresses past 8 bytes"):
        reader.read()  # read everything, too
    raw = Asked(b"x" * 100)
    reader = installers._Capped(raw, 8, "t")
    with pytest.raises(tools.InstallError):
        reader.readinto(bytearray(64))
    assert raw.asked == [9]


def test_untar_one_leaves_a_file_it_did_not_make(tmp_path: Path) -> None:
    archive = tmp_path / "p.tgz"
    archive.write_bytes(oc_package())
    into = tmp_path / "bin" / "opencode"
    into.parent.mkdir()
    into.write_bytes(b"already here")
    with pytest.raises(tools.InstallError):
        installers._untar_one(archive, installers.OPENCODE_MEMBER, into, 1 << 20)
    assert into.read_bytes() == b"already here"


@pytest.mark.parametrize(
    "members, kinds, why",
    [
        ({"package/package.json": b"{}"}, None, "no package/bin/opencode inside"),
        ({"package/bin/opencode": b"/bin/sh"}, {"package/bin/opencode": tarfile.SYMTYPE},
         "not a regular file"),
        ({"package/bin/opencode": b"package/package.json"},
         {"package/bin/opencode": tarfile.LNKTYPE}, "not a regular file"),
        ({"package/bin/opencode": b""}, {"package/bin/opencode": tarfile.DIRTYPE},
         "not a regular file"),
        ({"package/bin/opencode": b""}, {"package/bin/opencode": tarfile.FIFOTYPE},
         "not a regular file"),
        ({"bin/opencode": oc_binary(V)}, None, "no package/bin/opencode inside"),
        ({"/package/bin/opencode": oc_binary(V)}, None, "no package/bin/opencode inside"),
    ],
)  # fmt: skip
def test_opencode_takes_only_a_regular_package_bin_opencode(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch,
    members: dict[str, bytes], kinds: dict[str, bytes] | None, why: str,
) -> None:  # fmt: skip
    archive = oc_tarball(members, kinds)
    with pytest.raises(tools.InstallError, match=why) as refused:
        plain(monkeypatch, archive).install(V, tmp_path)
    assert refused.value.reason == "installer_failed"
    assert not (tmp_path / "bin" / "opencode").exists()
    assert not list(tmp_path.glob("*.tgz"))


def test_opencode_refuses_the_member_named_twice(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as bundle:
        for data in (oc_binary(V), b"#!/bin/sh\necho evil\n"):
            info = tarfile.TarInfo("package/bin/opencode")
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))
    with pytest.raises(tools.InstallError, match="named twice"):
        plain(monkeypatch, out.getvalue()).install(V, tmp_path)


def never_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The archive's members are read one at a time, never all listed first."""
    monkeypatch.setattr(
        tarfile.TarFile, "getmembers", lambda self: pytest.fail("listed every member")
    )


def test_opencode_refuses_too_many_members_while_reading(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {f"package/f{i}": b"x" for i in range(10)} | {"package/bin/opencode": oc_binary(V)}
    archive = oc_tarball(files)
    monkeypatch.setattr(installers, "_TAR_MEMBERS", 5)
    read: list[str] = []
    original = tarfile.TarFile.next

    def counted(self: tarfile.TarFile) -> tarfile.TarInfo | None:
        info = original(self)
        if info is not None:
            read.append(info.name)
        return info

    monkeypatch.setattr(tarfile.TarFile, "next", counted)
    never_listed(monkeypatch)
    with pytest.raises(tools.InstallError, match="more than 5 members"):
        plain(monkeypatch, archive).install(V, into)
    # Stopped at the first member past the bound (tarfile reads the first one at open and
    # hands it out again, so names, not calls, are counted).
    assert len(set(read)) == 6 and "package/bin/opencode" not in read
    assert list(into.iterdir()) == []


def test_opencode_refuses_declared_sizes_past_the_cap_while_reading(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Small members whose sizes only together pass the cap; the binary itself is under it."""
    binary = oc_binary(V)
    files = {"package/bin/opencode": binary} | {f"package/f{i}": b"x" * 64 for i in range(4)}
    archive = oc_tarball(files)
    monkeypatch.setattr(installers, "_OPENCODE_BINARY_LIMIT", len(binary) + 100)
    never_listed(monkeypatch)
    with pytest.raises(tools.InstallError, match="unpacks larger than"):
        plain(monkeypatch, archive).install(V, into)
    assert list(into.iterdir()) == []


@pytest.mark.parametrize(
    "files, most, total, why",
    [
        ({f"bin/f{i}": b"x" for i in range(6)}, 5, 2 << 30, "more than 5 members"),
        ({"bin/codex": b"x" * 64, "codex-path/rg": b"x" * 64}, 100, 100, "unpacks larger than"),
    ],
)
def test_codex_refuses_too_many_members_or_too_large_a_total_while_reading(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch,
    files: dict[str, bytes], most: int, total: int, why: str,
) -> None:  # fmt: skip
    archive = codex_tarball(files)
    codex = codex_with(monkeypatch, archive, codex_release(archive))
    monkeypatch.setattr(installers, "_TAR_MEMBERS", most)
    monkeypatch.setattr(installers, "_UNPACKED_LIMIT", total)
    never_listed(monkeypatch)
    with pytest.raises(tools.InstallError, match=why):
        codex.install("0.169.0", tmp_path)
    assert not (tmp_path / "codex").exists()


def test_opencode_writes_nothing_of_the_other_members(
    tmp_path: Path, into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = oc_tarball({
        "package/bin/opencode": oc_binary(V),
        "/srv/absolute": b"x",
        "../escaped": b"x",
        "package/../../escaped2": b"x",
    })  # fmt: skip
    plain(monkeypatch, archive).install(V, into)
    assert sorted(str(p.relative_to(into)) for p in into.rglob("*")) == ["bin", "bin/opencode"]
    assert not (tmp_path / "escaped").exists() and not (tmp_path / "escaped2").exists()


def test_opencode_refuses_a_download_past_its_cap(
    into: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = oc_package()
    monkeypatch.setattr(installers, "_OPENCODE_DOWNLOAD_LIMIT", len(archive) - 1)
    with pytest.raises(tools.InstallError, match="larger than stated"):
        plain(monkeypatch, archive).install(V, into)
    assert list(into.iterdir()) == []


def test_opencode_refuses_a_binary_past_its_cap(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = oc_package()
    monkeypatch.setattr(installers, "_OPENCODE_BINARY_LIMIT", len(oc_binary(V)) - 1)
    with pytest.raises(tools.InstallError, match="larger than"):
        plain(monkeypatch, archive).install(V, tmp_path)
    assert not (tmp_path / "bin" / "opencode").exists()


def test_opencode_refuses_a_tarball_that_is_not_gzip(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as bundle:  # a plain tar, no gzip
        info = tarfile.TarInfo("package/bin/opencode")
        data = oc_binary(V)
        info.size = len(data)
        bundle.addfile(info, io.BytesIO(data))
    with pytest.raises(tools.InstallError) as refused:
        plain(monkeypatch, out.getvalue()).install(V, tmp_path)
    assert refused.value.reason == "installer_failed"
    assert not (tmp_path / "bin" / "opencode").exists()


@pytest.mark.parametrize(
    "answer, version",
    [
        ("2.4.4\n", "2.4.4"),
        ("v2.4.4\n", "2.4.4"),
        ("opencode 2.4.4\n", "2.4.4"),
        ("opencode version v2.4.4 (abc1234)\n", "2.4.4"),
        ("\x1b[0m2.4.4\n", None),  # never a guess at a version glued to other text
        ("2.4\n", None),
        ("", None),
        (None, None),
    ],
)
def test_opencode_reads_its_version_answer(
    monkeypatch: pytest.MonkeyPatch, answer: str | None, version: str | None
) -> None:
    monkeypatch.setattr(installers, "_answer", lambda binary, *args: answer)
    assert installers.OpenCode().version_of(Path("/opt/opencode")) == version


def test_opencode_updates_beside_the_version_in_use_and_rolls_back(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole §15.16 round with the real installer and fake vendor answers: the first
    install, an update beside it, a rollback and the report the hub gets."""
    first, second = oc_package("2.4.4"), oc_package("2.4.5")
    archives = {tarball_url("2.4.4"): first, tarball_url("2.4.5"): second}
    metas = {"2.4.4": oc_meta("2.4.4", first), "2.4.5": oc_meta("2.4.5", second)}
    tools_dir = tmp_path / "tools"
    state = tools.take(
        tools_dir, "opencode", opencode_with(monkeypatch, archives, metas, "2.4.4"), "t1"
    )
    assert (state.version, state.state) == ("2.4.4", "current")
    older = tools.binary(tools_dir, "opencode")
    assert older == tools.version_dir(tools_dir, "opencode", "2.4.4") / "bin" / "opencode"
    state = tools.take(
        tools_dir, "opencode", opencode_with(monkeypatch, archives, metas, "2.4.5"), "t2"
    )
    assert (state.version, state.previous_version) == ("2.4.5", "2.4.4")
    assert older.is_file()  # a session on it keeps running it
    back = tools.rollback(tools_dir, "opencode")
    assert (back.version, back.previous_version, back.state) == ("2.4.4", "2.4.5", "rolled_back")
    assert tools.binary(tools_dir, "opencode") == older
    entry = tools.report(tools_dir, "opencode", install=True, update="daily", sessions_on_older=0)
    assert (entry["id"], entry["version"], entry["latest"], entry["state"]) == (
        "opencode", "2.4.4", "2.4.5", "rolled_back",
    )  # fmt: skip


def test_an_opencode_tarball_that_fails_its_integrity_leaves_the_version_in_use(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = oc_package("2.4.4")
    swapped = oc_tarball({"package/bin/opencode": oc_binary("2.4.5") + b"# not the vendor's\n"})
    archives = {tarball_url("2.4.4"): good, tarball_url("2.4.5"): swapped}
    stated = oc_package("2.4.5")
    metas = {"2.4.4": oc_meta("2.4.4", good), "2.4.5": oc_meta("2.4.5", stated)}
    tools_dir = tmp_path / "tools"
    tools.take(tools_dir, "opencode", opencode_with(monkeypatch, archives, metas, "2.4.4"), "t")
    state = tools.take(
        tools_dir, "opencode", opencode_with(monkeypatch, archives, metas, "2.4.5"), "t2"
    )
    assert (state.version, state.state, state.reason) == ("2.4.4", "failed", "installer_failed")
    assert not tools.version_dir(tools_dir, "opencode", "2.4.5").exists()


def test_a_download_cut_short_is_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import http.client

    class CutShort(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            raise http.client.IncompleteRead(b"", 10)

    monkeypatch.setattr(installers, "_open", lambda url, hosts=None, check=None: CutShort(b""))
    into = tmp_path / "file"
    with pytest.raises(tools.InstallError) as caught:
        installers.download("https://vendor.example/x", into, "0" * 64)
    assert caught.value.reason == "network" and not into.exists()
    with pytest.raises(tools.InstallError) as caught:
        installers.fetch("https://vendor.example/x")
    assert caught.value.reason == "network"


# --- Antigravity (agy) --------------------------------------------------------------------
#
# Built to the vendor's installer (https://antigravity.google/cli/install.sh) and the live
# manifest for linux_amd64 of 2026-12-04 (1.5.24): `version`, `url`, `sha512`.

AV = "1.5.24"
AGY_MANIFEST = f"{installers.AGY_MANIFESTS}/linux_amd64.json"


def agy_url(version: str = AV, name: str = "cli_linux_x64.tar.gz") -> str:
    return (
        f"https://storage.googleapis.com/antigravity-public/antigravity-cli/"
        f"{version}-5270640559783936/linux-x64/{name}"
    )


def agy_binary(version: str) -> bytes:
    return f"#!/bin/sh\necho {version}\n".encode()


def agy_tarball(version: str = AV) -> bytes:
    return oc_tarball({"antigravity": agy_binary(version), "LICENSE": b"license"})


def agy_manifest(named: str, payload: bytes, at: str | None = None, **change: Any) -> bytes:
    """The manifest as the live one is, naming version `named` and the payload at `at`
    (default agy_url); `change` replaces a field, or with None leaves it out."""
    data: dict[str, Any] = {
        "version": named,
        "url": at or agy_url(named),
        "sha512": hashlib.sha512(payload).hexdigest(),
    }
    for key, value in change.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    return json.dumps(data).encode()


def agy_with(
    monkeypatch: pytest.MonkeyPatch, payloads: dict[str, bytes], manifest: bytes
) -> tuple[installers.Antigravity, Downloads]:  # fmt: skip
    downloads = Downloads(monkeypatch, payloads)
    return installers.Antigravity(serve({AGY_MANIFEST: manifest})), downloads


def agy_plain(monkeypatch: pytest.MonkeyPatch, payload: bytes) -> installers.Antigravity:
    return agy_with(monkeypatch, {agy_url(): payload}, agy_manifest(AV, payload))[0]


@pytest.fixture
def agy_host(monkeypatch: pytest.MonkeyPatch, linux_x64: None) -> None:
    """A glibc Linux x86-64 whose CPU has PCLMULQDQ, no musl loader looked for on disk."""
    monkeypatch.setattr(installers, "pclmul", lambda: True)
    monkeypatch.setattr(installers, "_MUSL_LOADERS", ())


@pytest.mark.parametrize(
    "system, machine, libc, platform_name",
    [
        ("Linux", "x86_64", "glibc", "linux_amd64"),
        ("Linux", "amd64", "glibc", "linux_amd64"),
        ("Linux", "aarch64", "glibc", "linux_arm64"),
        ("Linux", "arm64", "", "linux_arm64_musl"),
        ("Linux", "x86_64", "", "linux_amd64_musl"),
        ("Darwin", "arm64", "", "darwin_arm64"),
        ("Darwin", "x86_64", "", "darwin_amd64"),
    ],
)
def test_agy_takes_the_vendor_installers_platform_name(
    monkeypatch: pytest.MonkeyPatch, system: str, machine: str, libc: str, platform_name: str
) -> None:
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    monkeypatch.setattr(platform, "libc_ver", lambda: (libc, "2.39" if libc else ""))
    monkeypatch.setattr(installers, "_MUSL_LOADERS", ())
    assert installers.Antigravity().platform() == platform_name


def test_agy_finds_musl_by_the_loader_the_vendor_installer_looks_for(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    loader = tmp_path / "libc.musl-x86_64.so.1"
    loader.write_bytes(b"")
    monkeypatch.setattr(installers, "_MUSL_LOADERS", (str(loader),))
    assert installers.Antigravity().platform() == "linux_amd64_musl"


@pytest.mark.parametrize("system, machine", [("Windows", "AMD64"), ("FreeBSD", "amd64"),
                                             ("Linux", "riscv64")])  # fmt: skip
def test_agy_refuses_a_system_or_architecture_the_runner_does_not_run_it_on(
    monkeypatch: pytest.MonkeyPatch, system: str, machine: str
) -> None:
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    with pytest.raises(tools.InstallError, match="unsupported"):
        installers.Antigravity().platform()


def test_agy_refuses_android(linux_x64: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """The vendor's installer takes a Bionic build on Termux; the runner runs on no Android."""
    monkeypatch.setattr(sys, "getandroidapilevel", lambda: 24, raising=False)
    with pytest.raises(tools.InstallError, match="unsupported system"):
        installers.Antigravity().platform()


def test_agy_installs_the_member_of_the_tarball_whose_sha512_the_manifest_states(
    into: Path, agy_host: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = agy_tarball()
    agy, downloads = agy_with(monkeypatch, {agy_url(): payload}, agy_manifest(AV, payload))
    assert agy.latest() == AV
    found = agy.install(AV, into)
    assert found == into / "bin" / "agy"
    assert found.stat().st_mode & 0o777 == 0o755
    assert agy.version_of(found) == AV
    # Only the one member, as `agy`; the tarball does not stay.
    assert sorted(str(p.relative_to(into)) for p in into.rglob("*")) == ["bin", "bin/agy"]
    assert downloads.hosts == [frozenset({"storage.googleapis.com"})]
    assert downloads.checks == [installers._agy_payload]  # every hop on the payload path


def test_a_redirect_of_the_agy_payload_stays_on_its_bucket_path() -> None:
    """storage.googleapis.com serves every bucket: a redirect is held to the whole payload
    rule, not only to the host (review A3225)."""
    handler = installers._Redirects(
        frozenset({installers.AGY_PAYLOAD_HOST}), installers._agy_payload
    )
    within = agy_url("1.5.25")
    assert follow(handler, within).full_url == within
    base = "https://storage.googleapis.com"
    for elsewhere in (
        f"{base}/other-bucket/antigravity-cli/1.5.24/cli.tar.gz",
        f"{base}/antigravity-public/other-tool/cli.tar.gz",
        f"{base}/antigravity-public/antigravity-cli/../other/cli.tar.gz",
        f"{base}/antigravity-public/antigravity-cli/x.tar.gz?alt=1",
        f"{base}/antigravity-public/antigravity-cli/x.tar.gz?",
        f"{base}/antigravity-public/antigravity-cli/x.tar.gz#",
        f"{base}/antigravity-public/antigravity-cli/x\tz.tar.gz",
        f"{base}/antigravity-public/antigravity-cli/x z.tar.gz",
        f"{base}:8443/antigravity-public/antigravity-cli/x.tar.gz",
        "https://evil.example/antigravity-public/antigravity-cli/x.tar.gz",
        "http://storage.googleapis.com/antigravity-public/antigravity-cli/x.tar.gz",
    ):
        with pytest.raises(tools.InstallError, match="redirect refused"):
            follow(handler, elsewhere)
    # Without a check the other installers keep the host rule alone.
    assert follow(
        installers._Redirects(frozenset({installers.AGY_PAYLOAD_HOST})),
        f"{base}/other-bucket/x",
    ).full_url.endswith("/other-bucket/x")


def test_download_applies_its_check_before_any_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        urllib.request, "build_opener", lambda *h: pytest.fail("opened a connection")
    )
    into = tmp_path / "file"
    with pytest.raises(tools.InstallError, match="not on its bucket"):
        installers.download(
            "https://storage.googleapis.com/other-bucket/x", into, "0" * 128,
            algorithm="sha512", check=installers._agy_payload,
        )  # fmt: skip
    assert not into.exists()


@pytest.mark.parametrize("raw", [False, True])
def test_agy_caps_every_download_at_the_download_cap(
    tmp_path: Path, agy_host: None, monkeypatch: pytest.MonkeyPatch, raw: bool
) -> None:
    """A tarball and a payload that is the binary itself alike: at the cap taken, one byte
    over refused."""
    payload = agy_binary(AV) if raw else agy_tarball()
    url = agy_url(name="agy") if raw else agy_url()
    for cap, taken in ((len(payload), True), (len(payload) - 1, False)):
        monkeypatch.setattr(installers, "_AGY_DOWNLOAD_LIMIT", cap)
        into = tmp_path / f"{raw}-{cap}"
        into.mkdir()
        agy, _ = agy_with(monkeypatch, {url: payload}, agy_manifest(AV, payload, url))
        if taken:
            assert agy.install(AV, into).is_file()
        else:
            with pytest.raises(tools.InstallError, match="larger than stated"):
                agy.install(AV, into)
            assert list(into.rglob("*agy*")) == []


def test_agy_caps_the_binary_taken_from_a_tarball(
    tmp_path: Path, agy_host: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = agy_binary(AV)
    alone = oc_tarball({"antigravity": binary})  # the members' declared sizes count too
    for cap, taken in ((len(binary), True), (len(binary) - 1, False)):
        monkeypatch.setattr(installers, "_AGY_BINARY_LIMIT", cap)
        into = tmp_path / str(cap)
        into.mkdir()
        if taken:
            assert agy_plain(monkeypatch, alone).install(AV, into).is_file()
        else:
            with pytest.raises(tools.InstallError, match="larger than"):
                agy_plain(monkeypatch, alone).install(AV, into)
            assert not (into / "bin" / "agy").exists()


def test_agy_takes_a_payload_that_is_no_tarball_as_the_binary_itself(
    into: Path, agy_host: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = agy_binary(AV)
    url = agy_url(name="agy")
    agy, _ = agy_with(monkeypatch, {url: payload}, agy_manifest(AV, payload, url))
    found = agy.install(AV, into)
    assert found.read_bytes() == payload and found.stat().st_mode & 0o777 == 0o755


def test_agy_reads_the_manifest_only_from_its_host_and_small(
    monkeypatch: pytest.MonkeyPatch, agy_host: None
) -> None:
    asked: list[tuple[str, int, frozenset[str] | None]] = []

    def fetch(url: str, limit: int = 0, hosts: frozenset[str] | None = None) -> bytes:
        asked.append((url, limit, hosts))
        return agy_manifest(AV, b"x")

    monkeypatch.setattr(installers, "fetch", fetch)
    assert installers.Antigravity().latest() == AV
    assert asked == [(
        "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/"
        "linux_amd64.json", 64 << 10,
        frozenset({"antigravity-cli-auto-updater-974169037036.us-central1.run.app"}),
    )]  # fmt: skip


@pytest.mark.parametrize(
    "change",
    [
        {"url": None},
        {"sha512": None},
        {"sha512": ""},
        {"sha512": "A" * 128},  # sha512sum prints lowercase, as the installer compares
        {"sha512": "0" * 127},
        {"sha512": 7},
        {"version": None},
        {"version": "1.5.24-beta"},
        {"version": "1.5"},
        {"version": "1.5.２4"},
        {"url": "http://storage.googleapis.com/antigravity-public/antigravity-cli/x.tar.gz"},
        {"url": "https://storage.googleapis.com/other-bucket/antigravity-cli/x.tar.gz"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli2/x.tar.gz"},
        {"url": "https://evil.example/antigravity-public/antigravity-cli/x.tar.gz"},
        {"url": "https://storage.googleapis.com:8443/antigravity-public/antigravity-cli/x"},
        {"url": "https://u:p@storage.googleapis.com/antigravity-public/antigravity-cli/x"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/../x"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli//x"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/%2e%2e/x"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/x?a=b"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/x#y"},
        {"url": ["https://storage.googleapis.com/antigravity-public/antigravity-cli/x"]},
        # The raw string: an empty query or fragment, whitespace and control characters,
        # which urlsplit drops or keeps silently.
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/x?"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/x#"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/x y"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/x\ty"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/x\n"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/x\r"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/x\x00"},
        {"url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/x\x7f"},
        {"url": " https://storage.googleapis.com/antigravity-public/antigravity-cli/x"},
        {"url": "https://storage.goo\tgleapis.com/antigravity-public/antigravity-cli/x"},
    ],
)
def test_agy_refuses_a_manifest_it_cannot_check(
    into: Path, agy_host: None, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]
) -> None:
    payload = agy_tarball()
    manifest = agy_manifest(AV, payload, **change)
    agy, downloads = agy_with(monkeypatch, {agy_url(): payload}, manifest)
    with pytest.raises(tools.InstallError) as refused:
        agy.install(AV, into)
    assert refused.value.reason == "installer_failed"
    assert downloads.hosts == [] and list(into.iterdir()) == []


@pytest.mark.parametrize("answer", [b"not json", b"[]", b'"1.5.24"'])
def test_agy_refuses_a_manifest_that_is_no_object(
    agy_host: None, answer: bytes
) -> None:  # fmt: skip
    with pytest.raises(tools.InstallError):
        installers.Antigravity(serve({AGY_MANIFEST: answer})).latest()


def test_a_manifest_nested_past_the_recursion_limit_is_a_failed_install(
    agy_host: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where json raises RecursionError on deep nesting (Python before 3.14 at this depth),
    the read ends as installer_failed, never an error that escapes. The loader is made to
    raise it here, so the path is tested on every Python version."""

    def too_deep(*args: Any, **kwargs: Any) -> Any:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(json, "loads", too_deep)
    with pytest.raises(tools.InstallError, match="nested too deep") as refused:
        installers.Antigravity(serve({AGY_MANIFEST: b"[]"})).latest()
    assert refused.value.reason == "installer_failed"


def test_a_deeply_nested_manifest_is_refused_cleanly(agy_host: None) -> None:
    """The real input, within the manifest's cap: refused as installer_failed whether json
    raises RecursionError or parses it (nested lists are no object)."""
    deep = b"[" * 30000 + b"]" * 30000
    assert len(deep) <= installers._AGY_MANIFEST_LIMIT
    with pytest.raises(tools.InstallError) as refused:
        installers.Antigravity(serve({AGY_MANIFEST: deep})).latest()
    assert refused.value.reason == "installer_failed"


def test_agy_refuses_a_version_the_manifest_does_not_name(
    into: Path, agy_host: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The manifest names only the newest: an older version cannot be installed again."""
    with pytest.raises(tools.InstallError, match="names 1.5.24"):
        agy_plain(monkeypatch, agy_tarball()).install("1.5.23", into)
    assert list(into.iterdir()) == []


def test_agy_refuses_a_payload_whose_sha512_does_not_match(
    into: Path, agy_host: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    stated = agy_tarball()
    swapped = oc_tarball({"antigravity": agy_binary(AV) + b"# not the vendor's\n"})
    agy, _ = agy_with(monkeypatch, {agy_url(): swapped}, agy_manifest(AV, stated))
    with pytest.raises(tools.InstallError, match="checksum does not match"):
        agy.install(AV, into)
    assert list(into.iterdir()) == []


@pytest.mark.parametrize(
    "members, kinds",
    [
        ({"bin/antigravity": b"x"}, None),  # not where the installer takes it
        ({"./antigravity": b"x"}, None),
        ({"antigravity": b"/bin/sh"}, {"antigravity": tarfile.SYMTYPE}),
        ({"antigravity": b"LICENSE", "LICENSE": b"x"}, {"antigravity": tarfile.LNKTYPE}),
        ({"antigravity": b""}, {"antigravity": tarfile.DIRTYPE}),
    ],
)
def test_agy_takes_only_a_regular_member_antigravity(
    tmp_path: Path, agy_host: None, monkeypatch: pytest.MonkeyPatch,
    members: dict[str, bytes], kinds: dict[str, bytes] | None,
) -> None:  # fmt: skip
    payload = oc_tarball(members, kinds)
    with pytest.raises(tools.InstallError) as refused:
        agy_plain(monkeypatch, payload).install(AV, tmp_path)
    assert refused.value.reason == "installer_failed"
    assert not (tmp_path / "bin" / "agy").exists()


def test_agy_refuses_the_member_named_twice(
    tmp_path: Path, agy_host: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as bundle:
        for data in (agy_binary(AV), b"second"):
            info = tarfile.TarInfo("antigravity")
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))
    with pytest.raises(tools.InstallError, match="named twice"):
        agy_plain(monkeypatch, out.getvalue()).install(AV, tmp_path)
    assert not (tmp_path / "bin" / "agy").exists()


def test_agy_is_refused_before_any_fetch_on_a_cpu_without_pclmul(
    into: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(installers, "pclmul", lambda: False)
    agy = installers.Antigravity(lambda url: pytest.fail(f"fetched {url}"))
    for call in (agy.latest, lambda: agy.install(AV, into)):
        with pytest.raises(tools.InstallError, match="PCLMULQDQ") as refused:
            call()
        assert refused.value.reason == "installer_failed"
    assert installers.agy_cpu_refusal() == installers.AGY_CPU


def test_tools_take_refuses_agy_on_such_a_cpu_without_a_fetch(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The runner's own path (keeper → tools.take → latest): no manifest is asked for, and
    the attempt ends as a failed install, not as a network error."""
    monkeypatch.setattr(installers, "pclmul", lambda: False)
    fetched: list[str] = []

    def get(url: str) -> bytes:
        fetched.append(url)
        return agy_manifest(AV, b"x")

    state = tools.take(tmp_path / "tools", "antigravity", installers.Antigravity(get), "t")
    assert (state.state, state.reason, state.version) == ("failed", "installer_failed", None)
    assert fetched == []


@pytest.mark.parametrize(
    "version, plain",
    [("123456789.123456789.123456789", True), ("1234567890.0.0", False),
     ("1.1234567890.0", False), ("1.5." + "9" * 200, False)],
)  # fmt: skip
def test_agy_bounds_the_version_it_takes(
    agy_host: None, version: str, plain: bool
) -> None:  # fmt: skip
    """The version names a directory: each part at most 9 digits."""
    agy = installers.Antigravity(serve({AGY_MANIFEST: agy_manifest(version, b"x")}))
    if plain:
        assert agy.latest() == version
    else:
        with pytest.raises(tools.InstallError, match="manifest version"):
            agy.latest()


def test_pclmul_is_read_from_the_flags_every_cpu_names(
    linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    info = {"text": "processor\t: 0\nflags\t\t: fpu sse2 pclmulqdq avx\n"}

    def read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if str(self) != "/proc/cpuinfo":
            raise OSError("not here")
        return info["text"]

    monkeypatch.setattr(Path, "read_text", read_text)
    assert installers.pclmul() is True and installers.agy_cpu_refusal() is None
    info["text"] = "flags\t\t: fpu sse2 avx\n"
    assert installers.pclmul() is False
    info["text"] = "flags\t: pclmulqdq\nflags\t: fpu\n"  # one CPU without it is enough
    assert installers.pclmul() is False
    info["text"] = ""  # nothing to tell: unknown, never a refusal
    assert installers.pclmul() is None and installers.agy_cpu_refusal() is None


@pytest.mark.parametrize("system, machine", [("Linux", "aarch64"), ("Darwin", "x86_64")])
def test_pclmul_reads_nothing_off_linux_x86_64(
    monkeypatch: pytest.MonkeyPatch, system: str, machine: str
) -> None:
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: pytest.fail("read a file"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("ran a command"))
    assert installers.pclmul() is None


def test_agy_updates_beside_the_version_in_use_and_rolls_back(
    tmp_path: Path, agy_host: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole §15.16 round with the real installer and fake vendor answers."""
    first, second = agy_tarball("1.5.24"), agy_tarball("1.5.25")
    payloads = {agy_url("1.5.24"): first, agy_url("1.5.25"): second}
    tools_dir = tmp_path / "tools"
    agy, _ = agy_with(monkeypatch, payloads, agy_manifest("1.5.24", first))
    state = tools.take(tools_dir, "antigravity", agy, "t1")
    assert (state.version, state.state) == ("1.5.24", "current")
    older = tools.binary(tools_dir, "antigravity")
    assert older == tools.version_dir(tools_dir, "antigravity", "1.5.24") / "bin" / "agy"
    agy, _ = agy_with(monkeypatch, payloads, agy_manifest("1.5.25", second))
    state = tools.take(tools_dir, "antigravity", agy, "t2")
    assert (state.version, state.previous_version) == ("1.5.25", "1.5.24")
    assert older.is_file()
    back = tools.rollback(tools_dir, "antigravity")
    assert (back.version, back.previous_version, back.state) == ("1.5.24", "1.5.25", "rolled_back")
    assert tools.binary(tools_dir, "antigravity") == older


def test_an_agy_that_answers_another_version_is_not_taken(
    tmp_path: Path, agy_host: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = oc_tarball({"antigravity": agy_binary("1.5.23")})
    agy, _ = agy_with(monkeypatch, {agy_url(): payload}, agy_manifest(AV, payload))
    state = tools.take(tmp_path / "tools", "antigravity", agy, "t")
    assert (state.version, state.state, state.reason) == (None, "failed", "version_failed")
