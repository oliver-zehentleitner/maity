"""The vendor installers (§15.16, lotse 131248): an exact version, checked against the
vendor's checksum (and, for Claude Code, its signed manifest) before anything runs; refused
rather than fallen back. No network: vendor answers are recorded or built here."""

from __future__ import annotations

import hashlib
import io
import json
import platform
import shutil
import tarfile
import zipfile
from pathlib import Path
from typing import Any

import pytest
from maity_runner import installers, tools

DATA = Path(__file__).parent / "data" / "claude-code-2.1.325"
needs_gpgv = pytest.mark.skipif(shutil.which("gpgv") is None, reason="gpgv not installed")


def serve(pages: dict[str, bytes]) -> Any:
    def get(url: str) -> bytes:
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


# --- downloads ---------------------------------------------------------------------------


def test_a_download_that_does_not_match_its_checksum_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = b"payload"
    monkeypatch.setattr(installers, "_open", lambda url: io.BytesIO(body))
    good = hashlib.sha256(body).hexdigest()
    installers.download("https://vendor.example/x", tmp_path / "ok", good, len(body))
    assert (tmp_path / "ok").read_bytes() == body
    for sha, size in ((hashlib.sha256(b"other").hexdigest(), None), (good, len(body) - 1)):
        with pytest.raises(tools.InstallError) as refused:
            installers.download("https://vendor.example/x", tmp_path / "bad", sha, size)
        assert refused.value.reason == "installer_failed"
        assert not (tmp_path / "bad").exists()


def test_only_https_is_fetched() -> None:
    with pytest.raises(tools.InstallError, match="not https"):
        installers.fetch("http://downloads.claude.ai/claude-code-releases/latest")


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
    monkeypatch.setattr(installers, "_open", lambda url: io.BytesIO(archive))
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


def test_codex_refuses_a_draft_or_prerelease(
    tmp_path: Path, linux_x64: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = codex_tarball(GOOD)
    release = codex_release(archive) | {"prerelease": True}
    with pytest.raises(tools.InstallError, match="not a published release"):
        codex_with(monkeypatch, archive, release).latest()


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
    assert {"claude-code", "codex", "opencode"} <= set(tools.INSTALLERS)
    assert "antigravity" not in tools.INSTALLERS  # its verification is still to be decided


# --- OpenCode -----------------------------------------------------------------------------

OC_NAME = "opencode-linux-x64.tar.gz"


def oc_url(version: str, name: str = OC_NAME) -> str:
    return f"https://github.com/anomalyco/opencode/releases/download/v{version}/{name}"


def oc_binary(version: str) -> bytes:
    return f"#!/bin/sh\necho {version}\n".encode()


def oc_zip(members: dict[str, bytes], link: str | None = None) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as bundle:
        for name, data in members.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o100755 << 16) if name != link else (0o120777 << 16)
            bundle.writestr(info, data)
    return out.getvalue()


def oc_release(version: str, archive: bytes, name: str = OC_NAME, **change: Any) -> bytes:
    asset = {
        "name": name,
        "digest": "sha256:" + hashlib.sha256(archive).hexdigest(),
        "size": len(archive),
        "browser_download_url": oc_url(version, name),
    }
    asset.update(change)
    desktop = {"name": "opencode-desktop-linux-x64.deb", "digest": None}
    release = {"tag_name": f"v{version}", "draft": False, "prerelease": False,
               "assets": [desktop, asset]}  # fmt: skip
    return json.dumps(release).encode()


def opencode_with(
    monkeypatch: pytest.MonkeyPatch, archives: dict[str, bytes], releases: dict[str, bytes],
    latest: str,
) -> installers.OpenCode:  # fmt: skip
    """`archives`: download URL -> bytes; `releases`: version -> the release's API answer."""

    def opened(url: str) -> io.BytesIO:
        if url not in archives:
            raise tools.InstallError("installer_failed", f"HTTP 404 {url}")
        return io.BytesIO(archives[url])

    monkeypatch.setattr(installers, "_open", opened)
    pages = {installers.OPENCODE_API + f"/tags/v{v}": body for v, body in releases.items()}
    pages[installers.OPENCODE_API + "/latest"] = releases[latest]
    return installers.OpenCode(serve(pages))


@pytest.fixture
def avx2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installers, "_avx2", lambda: True)


@pytest.mark.parametrize(
    "system, machine, libc, has_avx2, name",
    [
        ("Linux", "x86_64", "glibc", True, "opencode-linux-x64.tar.gz"),
        ("Linux", "x86_64", "glibc", False, "opencode-linux-x64-baseline.tar.gz"),
        ("Linux", "x86_64", "", True, "opencode-linux-x64-musl.tar.gz"),
        ("Linux", "x86_64", "", False, "opencode-linux-x64-baseline-musl.tar.gz"),
        ("Linux", "aarch64", "glibc", False, "opencode-linux-arm64.tar.gz"),
        ("Linux", "arm64", "", True, "opencode-linux-arm64-musl.tar.gz"),
        ("Darwin", "arm64", "", False, "opencode-darwin-arm64.zip"),
        ("Darwin", "x86_64", "", True, "opencode-darwin-x64.zip"),
        ("Darwin", "x86_64", "", False, "opencode-darwin-x64-baseline.zip"),
    ],
)
def test_opencode_takes_the_vendors_package_for_this_machine(
    monkeypatch: pytest.MonkeyPatch, system: str, machine: str, libc: str, has_avx2: bool,
    name: str,
) -> None:  # fmt: skip
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    monkeypatch.setattr(platform, "libc_ver", lambda: (libc, "2.39" if libc else ""))
    monkeypatch.setattr(installers, "_avx2", lambda: has_avx2)
    assert installers.OpenCode().asset() == name


def test_opencode_on_another_system_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(installers, "_avx2", lambda: True)
    with pytest.raises(tools.InstallError, match="unsupported system"):
        installers.OpenCode().asset()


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


def test_opencode_installs_the_tarball_whose_digest_github_states(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = codex_tarball({"opencode": oc_binary("1.19.6")})
    opencode = opencode_with(
        monkeypatch, {oc_url("1.19.6"): archive}, {"1.19.6": oc_release("1.19.6", archive)},
        "1.19.6",
    )  # fmt: skip
    assert opencode.latest() == "1.19.6"
    found = opencode.install("1.19.6", tmp_path)
    assert found == tmp_path / "opencode" / "opencode"
    assert opencode.version_of(found) == "1.19.6"
    assert not (tmp_path / OC_NAME).exists()  # the archive does not stay


def test_opencode_installs_from_a_zip_on_macos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    name = "opencode-darwin-arm64.zip"
    archive = oc_zip({"opencode": oc_binary("1.19.6"), "extra/../../escaped": b"x"})
    opencode = opencode_with(
        monkeypatch, {oc_url("1.19.6", name): archive},
        {"1.19.6": oc_release("1.19.6", archive, name)}, "1.19.6",
    )  # fmt: skip
    (tmp_path / "into").mkdir()
    found = opencode.install("1.19.6", tmp_path / "into")
    assert found == tmp_path / "into" / "opencode" / "opencode"
    assert found.stat().st_mode & 0o111  # a zip keeps no mode: the runner sets it
    assert opencode.version_of(found) == "1.19.6"
    assert sorted(p.name for p in (tmp_path / "into").rglob("*")) == ["opencode", "opencode"]
    assert not (tmp_path / "escaped").exists()  # only the one member is taken


@pytest.mark.parametrize(
    "members, link, why",
    [
        ({"opencode": b"/bin/sh"}, "opencode", "not a plain file"),
        ({"bin/opencode": oc_binary("1.19.6")}, None, "no opencode inside"),
    ],
)
def test_opencode_refuses_a_zip_without_a_plain_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, members: dict[str, bytes],
    link: str | None, why: str,
) -> None:  # fmt: skip
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    name = "opencode-darwin-arm64.zip"
    archive = oc_zip(members, link)
    opencode = opencode_with(
        monkeypatch, {oc_url("1.19.6", name): archive},
        {"1.19.6": oc_release("1.19.6", archive, name)}, "1.19.6",
    )  # fmt: skip
    with pytest.raises(tools.InstallError, match=why) as refused:
        opencode.install("1.19.6", tmp_path)
    assert refused.value.reason == "installer_failed"
    assert not (tmp_path / "opencode" / "opencode").exists()


@pytest.mark.parametrize(
    "change, why",
    [
        ({"digest": None}, "no SHA-256 digest"),
        ({"digest": "sha512:" + "0" * 128}, "no SHA-256 digest"),
        ({"digest": "sha256:" + "0" * 64}, "checksum does not match"),
        ({"size": 1}, "larger than stated"),
        ({"browser_download_url": "https://elsewhere.example/" + OC_NAME},
         "unexpected download URL"),
        # The old repository name redirects, but the URL must be the release's own.
        ({"browser_download_url": "https://github.com/sst/opencode/releases/download/v1.19.6/"
          + OC_NAME}, "unexpected download URL"),
        ({"browser_download_url": oc_url("1.19.5")}, "unexpected download URL"),
    ],
)  # fmt: skip
def test_opencode_refuses_what_it_cannot_check(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch,
    change: dict[str, Any], why: str,
) -> None:  # fmt: skip
    archive = codex_tarball({"opencode": oc_binary("1.19.6")})
    urls = {oc_url("1.19.6"): archive, "https://elsewhere.example/" + OC_NAME: archive}
    opencode = opencode_with(
        monkeypatch, urls, {"1.19.6": oc_release("1.19.6", archive, **change)}, "1.19.6"
    )
    with pytest.raises(tools.InstallError, match=why) as refused:
        opencode.install("1.19.6", tmp_path)
    assert refused.value.reason == "installer_failed"
    assert not (tmp_path / "opencode").exists()
    assert not (tmp_path / OC_NAME).exists()


def test_opencode_refuses_a_release_of_another_tag_a_draft_or_a_prerelease(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = codex_tarball({"opencode": oc_binary("1.19.6")})
    other = json.loads(oc_release("1.19.6", archive))
    other["tag_name"] = "v1.19.5"
    opencode = opencode_with(
        monkeypatch, {oc_url("1.19.6"): archive}, {"1.19.6": json.dumps(other).encode()},
        "1.19.6",
    )  # fmt: skip
    with pytest.raises(tools.InstallError, match="another version"):
        opencode.install("1.19.6", tmp_path)
    for flag in ("draft", "prerelease"):
        release = json.loads(oc_release("1.19.6", archive)) | {flag: True}
        opencode = opencode_with(
            monkeypatch, {oc_url("1.19.6"): archive}, {"1.19.6": json.dumps(release).encode()},
            "1.19.6",
        )  # fmt: skip
        with pytest.raises(tools.InstallError, match="not a published release"):
            opencode.latest()
        with pytest.raises(tools.InstallError, match="not a published release"):
            opencode.install("1.19.6", tmp_path)


@pytest.mark.parametrize("tag", ["1.19.6", "v1.19", "v1.19.6\n", "v1.19.6-beta.1", "opencode"])
def test_opencode_refuses_an_unexpected_tag(monkeypatch: pytest.MonkeyPatch, tag: str) -> None:
    body = json.dumps({"tag_name": tag, "draft": False, "prerelease": False}).encode()
    opencode = installers.OpenCode(serve({installers.OPENCODE_API + "/latest": body}))
    with pytest.raises(tools.InstallError, match="unexpected release tag") as refused:
        opencode.latest()
    assert refused.value.reason == "network"


def test_opencode_refuses_an_archive_that_reaches_outside(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = codex_tarball({"opencode": oc_binary("1.19.6"), "../escaped": b"x"})
    opencode = opencode_with(
        monkeypatch, {oc_url("1.19.6"): archive}, {"1.19.6": oc_release("1.19.6", archive)},
        "1.19.6",
    )  # fmt: skip
    (tmp_path / "into").mkdir()
    with pytest.raises(tools.InstallError) as refused:
        opencode.install("1.19.6", tmp_path / "into")
    assert refused.value.reason == "installer_failed"
    assert not (tmp_path / "escaped").exists()


@pytest.mark.parametrize(
    "answer, version",
    [
        ("1.19.6\n", "1.19.6"),
        ("v1.19.6\n", "1.19.6"),
        ("opencode 1.19.6\n", "1.19.6"),
        ("opencode version v1.19.6 (abc1234)\n", "1.19.6"),
        ("\x1b[0m1.19.6\n", None),  # never a guess at a version glued to other text
        ("1.19\n", None),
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
    first, second = (codex_tarball({"opencode": oc_binary(v)}) for v in ("1.19.6", "1.19.7"))
    archives = {oc_url("1.19.6"): first, oc_url("1.19.7"): second}
    releases = {"1.19.6": oc_release("1.19.6", first), "1.19.7": oc_release("1.19.7", second)}
    tools_dir = tmp_path / "tools"
    state = tools.take(
        tools_dir, "opencode", opencode_with(monkeypatch, archives, releases, "1.19.6"), "t1"
    )
    assert (state.version, state.state) == ("1.19.6", "current")
    older = tools.binary(tools_dir, "opencode")
    assert older == tools.version_dir(tools_dir, "opencode", "1.19.6") / "opencode" / "opencode"
    state = tools.take(
        tools_dir, "opencode", opencode_with(monkeypatch, archives, releases, "1.19.7"), "t2"
    )
    assert (state.version, state.previous_version) == ("1.19.7", "1.19.6")
    assert older.is_file()  # a session on it keeps running it
    back = tools.rollback(tools_dir, "opencode")
    assert (back.version, back.previous_version, back.state) == ("1.19.6", "1.19.7", "rolled_back")
    assert tools.binary(tools_dir, "opencode") == older
    entry = tools.report(tools_dir, "opencode", install=True, update="daily", sessions_on_older=0)
    assert (entry["id"], entry["version"], entry["latest"], entry["state"]) == (
        "opencode", "1.19.6", "1.19.7", "rolled_back",
    )  # fmt: skip


def test_an_opencode_tarball_that_fails_its_checksum_leaves_the_version_in_use(
    tmp_path: Path, linux_x64: None, avx2: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = codex_tarball({"opencode": oc_binary("1.19.6")})
    swapped = codex_tarball({"opencode": oc_binary("1.19.7") + b"# not the vendor's\n"})
    archives = {oc_url("1.19.6"): good, oc_url("1.19.7"): swapped}
    stated = codex_tarball({"opencode": oc_binary("1.19.7")})
    releases = {"1.19.6": oc_release("1.19.6", good), "1.19.7": oc_release("1.19.7", stated)}
    tools_dir = tmp_path / "tools"
    tools.take(tools_dir, "opencode", opencode_with(monkeypatch, archives, releases, "1.19.6"), "t")
    state = tools.take(
        tools_dir, "opencode", opencode_with(monkeypatch, archives, releases, "1.19.7"), "t2"
    )
    assert (state.version, state.state, state.reason) == ("1.19.6", "failed", "installer_failed")
    assert not tools.version_dir(tools_dir, "opencode", "1.19.7").exists()


def test_a_download_cut_short_is_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import http.client

    class CutShort(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            raise http.client.IncompleteRead(b"", 10)

    monkeypatch.setattr(installers, "_open", lambda url: CutShort(b""))
    into = tmp_path / "file"
    with pytest.raises(tools.InstallError) as caught:
        installers.download("https://vendor.example/x", into, "0" * 64)
    assert caught.value.reason == "network" and not into.exists()
    with pytest.raises(tools.InstallError) as caught:
        installers.fetch("https://vendor.example/x")
    assert caught.value.reason == "network"
