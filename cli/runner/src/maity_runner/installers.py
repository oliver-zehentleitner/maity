"""The vendor package of each harness tool the runner can install and update (§15.16).

Rules (lotse 131248): the runner never runs a script it has just downloaded; it fetches one
exact version's package straight from the vendor, checks it against the vendor's checksum
before it is unpacked or run, and refuses (InstallError) rather than fall back to anything it
cannot check. Every request and every redirect is https; a download is capped in size. What
each installer verifies, and what it does not, is written beside it and in docs/runners.md.

A tool not listed in INSTALLERS cannot be configured with `install` or `update`.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO, Any, cast

from maity_runner import tools

_TIMEOUT = 60
_CHUNK = 1 << 20
_META_LIMIT = 4 << 20  # manifests, signatures, release metadata
_DOWNLOAD_LIMIT = 2 << 30  # no package is taken larger than this, whatever its vendor states
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+", re.ASCII)  # fullmatch; no Unicode digits


def _allowed(url: str, hosts: frozenset[str] | None) -> bool:
    """https to a named host on the default port, with no user or password in the URL; and
    with `hosts`, one of them."""
    parts = urllib.parse.urlsplit(url)
    try:
        port = parts.port
    except ValueError:  # a port that is no number
        return False
    return (
        parts.scheme == "https"
        and bool(parts.hostname)
        and parts.username is None
        and parts.password is None
        and port in (None, 443)
        and (hosts is None or parts.hostname in hosts)
    )


# A caller's own policy for a URL, applied to the first one and to every redirect before it is
# followed; it raises InstallError for a URL it refuses.
URLCheck = Callable[[str], object]


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to https, and only to `hosts` when the caller names them:
    urllib's own handler would follow an https answer down to http or to any host. With
    `check`, the redirect must pass that too (agy's payload path)."""

    def __init__(self, hosts: frozenset[str] | None, check: URLCheck | None = None) -> None:
        self.hosts, self.check = hosts, check

    def redirect_request(
        self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:  # fmt: skip
        if not _allowed(newurl, self.hosts):
            raise tools.InstallError("installer_failed", f"redirect refused: {newurl}")
        if self.check is not None:
            try:
                self.check(newurl)
            except tools.InstallError as error:
                raise tools.InstallError("installer_failed", f"redirect refused: {error}") from None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str, hosts: frozenset[str] | None = None, check: URLCheck | None = None) -> Any:
    """`url` over https, every redirect https as well; with `hosts`, the URL and every
    redirect on one of them; with `check`, the URL and every redirect passing it."""
    if not url.startswith("https://"):
        raise tools.InstallError("installer_failed", f"not https: {url}")
    if not _allowed(url, hosts):
        raise tools.InstallError("installer_failed", f"not an expected host: {url}")
    if check is not None:
        check(url)
    request = urllib.request.Request(  # noqa: S310 (https only, checked above)
        url, headers={"User-Agent": "maity-runner"}
    )
    opener = urllib.request.build_opener(_Redirects(hosts, check))
    try:
        return opener.open(request, timeout=_TIMEOUT)
    except urllib.error.HTTPError as error:
        raise tools.InstallError("installer_failed", f"{url}: HTTP {error.code}") from error
    except (urllib.error.URLError, OSError) as error:
        raise tools.InstallError("network", f"{url}: {error}") from error


def fetch(url: str, limit: int = _META_LIMIT, hosts: frozenset[str] | None = None) -> bytes:
    """A small document, refused when larger than `limit`."""
    with _open(url, hosts) as response:
        try:
            data = response.read(limit + 1)
        except (OSError, http.client.HTTPException) as error:  # a truncated answer, too
            raise tools.InstallError("network", f"{url}: {error}") from error
    if len(data) > limit:
        raise tools.InstallError("installer_failed", f"{url}: larger than {limit} bytes")
    return bytes(data)


def _size(value: object) -> int:
    """A vendor's stated size: a positive int (never a bool) no larger than the download
    limit, else refused."""
    if type(value) is not int or value <= 0:
        raise tools.InstallError("installer_failed", f"no usable size stated: {value!r}")
    if value > _DOWNLOAD_LIMIT:
        raise tools.InstallError("installer_failed", f"stated size {value} over the limit")
    return value


_TAR_MEMBERS = 4096  # Codex's package holds a handful of files, OpenCode's npm package fewer
_UNPACKED_LIMIT = 2 << 30  # the declared sizes of all members of Codex's package together
# What reading a damaged .tar.gz can raise: tarfile's own errors, EOFError for a gzip stream
# cut short, zlib.error for a corrupt one, OSError (BadGzipFile among them), RecursionError
# for chained pax global headers, which tarfile reads by calling itself once per header.
_ARCHIVE_ERRORS = (tarfile.TarError, EOFError, zlib.error, OSError, RecursionError)
# What a tar stream may hold beyond its members' declared sizes: headers, pax and GNU
# extension records, padding to 512-byte blocks and the closing record. The decompressed
# stream is capped at the members' cap plus this.
_TAR_HEADROOM = 64 << 20


class _Capped:
    """A binary reader over `raw` that refuses (InstallError) once more than `cap` bytes
    have been read through it: tarfile parses headers, pax and GNU records and padding
    before it yields a member, so only a cap on the decompressed bytes bounds that. Each
    request is clamped to what is left under the cap plus one byte, so no single read
    decompresses past the cap before the count trips."""

    def __init__(self, raw: Any, cap: int, name: str) -> None:
        self.raw, self.cap, self.name, self.count = raw, cap, name, 0

    def _left(self, size: int) -> int:
        left = self.cap - self.count + 1  # one byte more than allowed, so going over shows
        return left if size < 0 or size > left else size

    def _counted(self, n: int) -> int:
        self.count += n
        if self.count > self.cap:
            raise tools.InstallError(
                "installer_failed", f"{self.name}: decompresses past {self.cap} bytes"
            )
        return n

    def read(self, size: int = -1) -> bytes:
        data: bytes = self.raw.read(self._left(size))
        self._counted(len(data))
        return data

    def readinto(self, buffer: Any) -> int:
        view = memoryview(buffer).cast("B")
        return self._counted(self.raw.readinto(view[: self._left(len(view))]))

    def close(self) -> None:
        self.raw.close()

    def __enter__(self) -> _Capped:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _tar_stream(archive: Path, cap: int) -> _Capped:
    """The gzip tarball's decompressed bytes, capped; open it with tarfile mode "r|"."""
    return _Capped(gzip.GzipFile(archive, "rb"), cap, archive.name)


def _members(
    bundle: tarfile.TarFile, name: str, most: int, total: int
) -> Iterator[tarfile.TarInfo]:  # fmt: skip
    """The archive's members one at a time, as tarfile reads them, refused as soon as there
    are more than `most` or their declared sizes add up past `total` bytes; never a list of
    all members built first (tarfile keeps only what it has read up to the refusal)."""
    count = declared = 0
    for info in bundle:
        count += 1
        declared += info.size
        if count > most:
            raise tools.InstallError("installer_failed", f"{name}: more than {most} members")
        if declared > total:
            raise tools.InstallError("installer_failed", f"{name}: unpacks larger than {total}")
        yield info


def download(
    url: str, into: Path, digest_hex: str, size: int | None = None, *,
    algorithm: str = "sha256", limit: int = _DOWNLOAD_LIMIT,
    hosts: frozenset[str] | None = None, check: URLCheck | None = None,
) -> None:  # fmt: skip
    """Stream `url` to `into` and refuse it unless its `algorithm` digest is `digest_hex`
    (and its size `size`, when the vendor states one). Never more than `limit` bytes, or
    `size` when that is smaller. With `check`, the URL and every redirect must pass it. A
    refused file is removed."""
    digest = hashlib.new(algorithm)
    written = 0
    cap = min(_size(size), limit) if size is not None else limit
    try:
        # The two-argument call unless a check is given: the other installers' path unchanged.
        with (
            _open(url, hosts) if check is None else _open(url, hosts, check)
        ) as response, open(into, "wb") as out:  # fmt: skip
            while chunk := response.read(_CHUNK):
                written += len(chunk)
                if written > cap:
                    raise tools.InstallError("installer_failed", f"{url}: larger than stated")
                digest.update(chunk)
                out.write(chunk)
    except tools.InstallError:
        into.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, ConnectionError, TimeoutError,
            http.client.HTTPException) as error:  # fmt: skip
        # a reset, a timeout, or a body cut short (IncompleteRead); a full disk stays OSError
        into.unlink(missing_ok=True)
        raise tools.InstallError("network", f"{url}: {error}") from error
    if (size is not None and written != size) or digest.hexdigest() != digest_hex:
        into.unlink(missing_ok=True)
        raise tools.InstallError("installer_failed", f"{url}: checksum does not match")


def _answer(binary: Path, *args: str) -> str | None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("MAITY_")}
    try:
        done = subprocess.run(  # noqa: S603 (our own installed binary)
            [str(binary), *args], capture_output=True, text=True, timeout=30, env=env
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _musl() -> bool:
    libc, _ = platform.libc_ver()
    return platform.system() == "Linux" and libc != "glibc"


def _arch() -> str:
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "x64"
    if machine in ("arm64", "aarch64"):
        return "arm64"
    raise tools.InstallError("installer_failed", f"unsupported architecture {machine}")


# --- Claude Code ------------------------------------------------------------------------
#
# Verified: the release's manifest.json carries a detached OpenPGP signature
# (manifest.json.sig); gpgv checks it against Anthropic's release key shipped with maity
# (claude-code-release.asc, fingerprint below), never one fetched at install time. The
# manifest must name the requested version, and the binary must match the manifest's
# SHA-256 and size for this platform. No gpgv on the host: refused.
# Not verified: nothing beyond the signed manifest (no reproducible build).

CLAUDE_BASE = "https://downloads.claude.ai/claude-code-releases"
CLAUDE_KEY_FINGERPRINT = "31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE"
CLAUDE_KEY = Path(__file__).with_name("claude-code-release.asc")


def dearmor(armored: str) -> bytes:
    """The binary key out of an ASCII-armored OpenPGP block."""
    lines = armored.strip().splitlines()
    try:
        start = lines.index("") + 1
    except ValueError as error:
        raise tools.InstallError("installer_failed", "release key is not armored") from error
    body = [line for line in lines[start:] if line and not line.startswith(("=", "-----"))]
    return base64.b64decode("".join(body))


def verify_signature(data: bytes, signature: bytes, key: bytes, fingerprint: str) -> None:
    """Refuse `data` unless `signature` is a valid signature over it by `fingerprint`."""
    with tempfile.TemporaryDirectory(prefix="maity-gpgv-") as folder:
        keyring, signed, sig = (Path(folder) / n for n in ("key.gpg", "data", "data.sig"))
        keyring.write_bytes(key)
        signed.write_bytes(data)
        sig.write_bytes(signature)
        try:
            done = subprocess.run(  # noqa: S603, S607
                ["gpgv", "--keyring", str(keyring), "--status-fd", "1", str(sig), str(signed)],
                capture_output=True,
                text=True,
                timeout=60,
                env={"PATH": os.environ.get("PATH", ""), "LC_ALL": "C"},
            )
        except FileNotFoundError as error:
            raise tools.InstallError("installer_failed", "gpgv is not installed") from error
        except (OSError, subprocess.SubprocessError) as error:
            raise tools.InstallError("installer_failed", f"gpgv: {error}") from error
    valid = [
        line.split()[2]
        for line in done.stdout.splitlines()
        if line.startswith("[GNUPG:] VALIDSIG ") and len(line.split()) > 2
    ]
    if done.returncode != 0 or fingerprint not in valid:
        raise tools.InstallError("installer_failed", "manifest signature does not verify")


class ClaudeCode:
    def __init__(self, get: Callable[[str], bytes] = fetch) -> None:
        self.get = get

    def platform(self) -> str:
        system = platform.system()
        if system == "Linux":
            return f"linux-{_arch()}" + ("-musl" if _musl() else "")
        if system == "Darwin":
            return f"darwin-{_arch()}"
        raise tools.InstallError("installer_failed", f"unsupported system {system}")

    def latest(self) -> str:
        version = self.get(f"{CLAUDE_BASE}/latest").decode("utf-8", "replace").strip()
        if not _VERSION.fullmatch(version):
            raise tools.InstallError("network", "the vendor did not answer with a version")
        return version

    def install(self, version: str, into: Path) -> Path:
        if not _VERSION.fullmatch(version):
            raise tools.InstallError("installer_failed", f"not a version: {version!r}")
        manifest = self.get(f"{CLAUDE_BASE}/{version}/manifest.json")
        signature = self.get(f"{CLAUDE_BASE}/{version}/manifest.json.sig")
        key = dearmor(CLAUDE_KEY.read_text(encoding="ascii"))
        verify_signature(manifest, signature, key, CLAUDE_KEY_FINGERPRINT)
        try:
            data = json.loads(manifest)
            entry = data["platforms"][self.platform()]
            checksum, stated = str(entry["checksum"]), entry["size"]
        except (ValueError, KeyError, TypeError) as error:
            raise tools.InstallError("installer_failed", "manifest lacks this platform") from error
        if data.get("version") != version or not re.fullmatch(r"[0-9a-f]{64}", checksum):
            raise tools.InstallError("installer_failed", "manifest names another version")
        size = _size(stated)  # as the manifest states it: a string, bool or float is refused
        found = into / "bin" / "claude"
        found.parent.mkdir()
        download(f"{CLAUDE_BASE}/{version}/{self.platform()}/claude", found, checksum, size)
        found.chmod(0o755)
        return found

    def version_of(self, binary: Path) -> str | None:
        out = _answer(binary, "--version")  # "2.1.325 (Claude Code)"
        return out.split()[0] if out and out.split() else None


# --- Codex ------------------------------------------------------------------------------
#
# Verified: the package tarball's SHA-256 and size against the `digest` and `size` GitHub's
# release API states for that asset (the release tagged rust-v<version>, `draft` and
# `prerelease` both exactly false); unpacked only with the tarfile "data" filter (no links or
# paths out of its directory), its members together no larger than the download limit.
# Not verified: the asset's sigstore bundle (the runner carries no sigstore verifier), so the
# trust is GitHub's and the vendor's release account, over HTTPS.

CODEX_API = "https://api.github.com/repos/openai/codex/releases"


def published_release(get: Callable[[str], bytes], url: str) -> dict[str, Any]:
    """A GitHub release's metadata, refused unless it says it is published: `draft` and
    `prerelease` both present and exactly false (a missing flag or another value refuses)."""
    try:
        release = json.loads(get(url))
    except ValueError as error:
        raise tools.InstallError("network", "release metadata is not JSON") from error
    if (
        not isinstance(release, dict)
        or release.get("draft") is not False
        or release.get("prerelease") is not False
    ):
        raise tools.InstallError("installer_failed", "not a published release")
    return release


def release_asset(release: dict[str, Any], name: str) -> dict[str, Any]:
    """The one asset of the release named `name`; refused when the assets are no list of
    objects, or when it is missing or named twice."""
    assets = release.get("assets")
    if not isinstance(assets, list) or not all(isinstance(a, dict) for a in assets):
        raise tools.InstallError("installer_failed", "release assets are not a list")
    found: list[dict[str, Any]] = [a for a in assets if a.get("name") == name]
    if len(found) != 1:
        raise tools.InstallError("installer_failed", f"{name}: not exactly one such asset")
    return found[0]


class Codex:
    def __init__(self, get: Callable[[str], bytes] = fetch) -> None:
        self.get = get

    def target(self) -> str:
        system, arch = platform.system(), _arch()
        cpu = "x86_64" if arch == "x64" else "aarch64"
        if system == "Linux":
            return f"{cpu}-unknown-linux-musl"
        if system == "Darwin":
            return f"{cpu}-apple-darwin"
        raise tools.InstallError("installer_failed", f"unsupported system {system}")

    def _release(self, url: str) -> dict[str, Any]:
        return published_release(self.get, url)

    def latest(self) -> str:
        tag = str(self._release(f"{CODEX_API}/latest").get("tag_name", ""))
        version = tag.removeprefix("rust-v")
        if not tag.startswith("rust-v") or not _VERSION.fullmatch(version):
            raise tools.InstallError("network", f"unexpected release tag {tag!r}")
        return version

    def install(self, version: str, into: Path) -> Path:
        if not _VERSION.fullmatch(version):
            raise tools.InstallError("installer_failed", f"not a version: {version!r}")
        release = self._release(f"{CODEX_API}/tags/rust-v{version}")
        name = f"codex-package-{self.target()}.tar.gz"
        asset = release_asset(release, name)
        digest = str(asset.get("digest") or "")
        url = str(asset.get("browser_download_url") or "")
        if not digest.startswith("sha256:") or not re.fullmatch(r"[0-9a-f]{64}", digest[7:]):
            raise tools.InstallError("installer_failed", f"{name}: no SHA-256 digest")
        prefix = f"https://github.com/openai/codex/releases/download/rust-v{version}/"
        if url != prefix + name:
            raise tools.InstallError("installer_failed", f"{name}: unexpected download URL")
        size = _size(asset.get("size"))  # stated, positive and under the limit, or refused
        archive = into / name
        # https on every hop; GitHub answers from its own object host, so no host list here.
        download(url, archive, digest[7:], size)
        if not hasattr(tarfile, "data_filter"):
            raise tools.InstallError("installer_failed", "this Python cannot unpack safely")
        # One pass in stream mode, every member bounded as it is read and extracted; the
        # decompressed bytes themselves capped, headers and padding included. A refusal
        # removes what was extracted before it, when this call made the folder.
        fresh = not (into / "codex").exists()
        try:
            with (
                _tar_stream(archive, _UNPACKED_LIMIT + _TAR_HEADROOM) as stream,
                tarfile.open(fileobj=cast(IO[bytes], stream), mode="r|") as bundle,
            ):
                members = _members(bundle, name, _TAR_MEMBERS, _UNPACKED_LIMIT)
                bundle.extractall(into / "codex", members=members, filter="data")
        except tools.InstallError:
            if fresh:
                shutil.rmtree(into / "codex", ignore_errors=True)
            raise
        except _ARCHIVE_ERRORS as error:  # a truncated gzip raises EOFError, not a TarError
            if fresh:
                shutil.rmtree(into / "codex", ignore_errors=True)
            raise tools.InstallError("installer_failed", f"{name}: {error}") from error
        finally:
            archive.unlink(missing_ok=True)
        found = into / "codex" / "bin" / "codex"
        if not found.is_file():
            raise tools.InstallError("installer_failed", f"{name}: no bin/codex inside")
        return found

    def version_of(self, binary: Path) -> str | None:
        out = _answer(binary, "--version")  # "codex-cli 0.169.0"
        return out.split()[-1] if out and out.split() else None


# --- OpenCode ---------------------------------------------------------------------------
#
# OpenCode 2 from the npm registry, the owner's decision (context: cli/context/runner.md, the
# OpenCode installer). The version is the one opencode.ai's update endpoint names for the npm
# distribution, or the one asked for; any major but 2 is refused, since the runner's starts
# need OpenCode 2 (`--standalone`). Verified: the registry's metadata for exactly
# `@opencode/cli-<target>@<version>` (name and version as asked, not deprecated), the tarball
# only from the registry URL that metadata must name, and its SHA-512 against the metadata's
# `dist.integrity`. The registry states no tarball size (`dist.unpackedSize` is the unpacked
# one), so the download is capped instead. Of the tarball only the regular file
# `package/bin/opencode` is taken, its bytes capped as well.
#
# Provenance, presence-and-content only, not cryptographic verification (card
# tsk-jpffh4vavy3z, option E; context: cli/context/runner.md): before the download, the
# metadata's `dist.attestations` must name the registry's attestations endpoint for exactly
# this package and version with an SLSA v1 provenance, and that endpoint, fetched under the
# metadata's host rules and read no further than 1 MiB, must hold exactly one SLSA v1
# provenance entry whose DSSE payload is an in-toto Statement v1 (its `_type`) for
# `pkg:npm/%40opencode/cli-<target>@<version>` with the
# tarball's SHA-512, built by the GitHub Actions workflow `.github/workflows/release.yml` of
# github.com/anomalyco/opencode (the ref is not pinned: the vendor releases from a branch).
# No signature, certificate or transparency-log entry is checked: the runner is standard
# library only and has no verifier for them. So this refuses a version published without
# provenance or with provenance naming another source, but trusts the registry for what it
# serves, over HTTPS.

OPENCODE_LATEST = "https://opencode.ai/update/api/latest/cli/npm"
NPM_HOST = "registry.npmjs.org"
NPM_REGISTRY = f"https://{NPM_HOST}"
OPENCODE_SCOPE = "@opencode"
OPENCODE_MAJOR = 2
OPENCODE_MEMBER = "package/bin/opencode"
_OPENCODE_DOWNLOAD_LIMIT = 512 << 20  # the tarball, which the registry states no size for
_OPENCODE_BINARY_LIMIT = 1 << 30  # the one member taken from it
# The attestations answer: two Sigstore bundles, a few KiB each. The fetch itself stops
# reading after this many bytes (plus one, to tell a larger answer), not only a check after it.
_ATTESTATIONS_LIMIT = 1 << 20
IN_TOTO_STATEMENT_V1 = "https://in-toto.io/Statement/v1"
SLSA_PROVENANCE_V1 = "https://slsa.dev/provenance/v1"
GITHUB_WORKFLOW_BUILD = "https://slsa-framework.github.io/github-actions-buildtypes/workflow/v1"
OPENCODE_SOURCE = "https://github.com/anomalyco/opencode"
OPENCODE_WORKFLOW = ".github/workflows/release.yml"
IN_TOTO_PAYLOAD = "application/vnd.in-toto+json"
# The Sigstore bundle versions the registry was seen to serve (2026-12-04); both carry the
# DSSE envelope at `dsseEnvelope`. Any other is refused rather than guessed at.
SIGSTORE_BUNDLES = frozenset({
    "application/vnd.dev.sigstore.bundle+json;version=0.2",
    "application/vnd.dev.sigstore.bundle.v0.3+json",
})  # fmt: skip


def _avx2() -> bool:
    """Whether this x86-64 CPU has AVX2, which OpenCode's plain x64 build needs; False when
    it cannot be read, so the `baseline` build (any x86-64) is taken then. Read on Linux and
    macOS only; any other system answers False without running anything."""
    system = platform.system()
    if system == "Linux":
        try:
            info = Path("/proc/cpuinfo").read_text(encoding="ascii", errors="replace")
        except OSError:
            return False
        return any(
            line.startswith("flags") and "avx2" in line.split(":", 1)[-1].split()
            for line in info.splitlines()
        )
    if system != "Darwin":
        return False
    try:
        done = subprocess.run(  # noqa: S603 (the system's own sysctl, by its path)
            ["/usr/sbin/sysctl", "-n", "machdep.cpu.leaf7_features"],
            capture_output=True, text=True, timeout=10,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and "AVX2" in done.stdout.upper().split()


def _npm_fetch(url: str, limit: int = _META_LIMIT) -> bytes:
    """The default fetch for OpenCode: the registry's answers stay on the registry's host,
    redirects included; anything else is https on every hop. At most `limit` bytes are
    read (one more, to refuse a larger answer)."""
    on_registry = urllib.parse.urlsplit(url).hostname == NPM_HOST
    return fetch(url, limit=limit, hosts=frozenset({NPM_HOST}) if on_registry else None)


def _json_object(data: bytes, what: str) -> dict[str, Any]:
    try:
        found = json.loads(data)
    except RecursionError as error:  # nesting deeper than the parser's stack, not a ValueError
        raise tools.InstallError("installer_failed", f"{what} is nested too deeply") from error
    except ValueError as error:
        raise tools.InstallError("network", f"{what} is not JSON") from error
    if not isinstance(found, dict):
        raise tools.InstallError("installer_failed", f"{what} is not an object")
    return found


def _opencode_version(version: str) -> str:
    """`version` when it is a plain X.Y.Z of major 2; a prerelease (`2.5.0-beta.1`) is no
    plain version and refused as well, since the runner cannot order it."""
    if not _VERSION.fullmatch(version):
        raise tools.InstallError("installer_failed", f"not a version: {version!r}")
    if int(version.split(".", 1)[0]) != OPENCODE_MAJOR:
        raise tools.InstallError(
            "installer_failed", f"OpenCode {version}: the runner takes OpenCode 2 only"
        )
    return version


def _sha512_hex(integrity: object) -> str:
    """The hex SHA-512 of an npm `dist.integrity` (`sha512-<base64 of 64 bytes>`); refused
    for any other algorithm, several values, or a value that is not exactly 64 bytes."""
    if not isinstance(integrity, str) or not integrity.startswith("sha512-"):
        raise tools.InstallError("installer_failed", "no SHA-512 integrity")
    try:
        raw = base64.b64decode(integrity.removeprefix("sha512-"), validate=True)
    except ValueError as error:
        raise tools.InstallError("installer_failed", "integrity is not base64") from error
    if len(raw) != hashlib.sha512().digest_size:
        raise tools.InstallError("installer_failed", "integrity is not a SHA-512")
    return raw.hex()


def _provenance_refused(what: str) -> tools.InstallError:
    return tools.InstallError("installer_failed", f"provenance: {what}")


def _field(found: object, *path: str) -> object:
    """`found[path[0]][path[1]]...`, or None where a step is missing or not an object."""
    for key in path:
        if not isinstance(found, dict):
            return None
        found = found.get(key)
    return found


def attestations_url(package: str, version: str) -> str:
    """The registry's attestations endpoint of exactly `package@version`, written as the
    registry was seen to answer it (`@opencode%2fcli-<target>@<version>`)."""
    scope, name = package.split("/", 1)
    return f"{NPM_REGISTRY}/-/npm/v1/attestations/{scope}%2f{name}@{version}"


def _provenance_statement(answer: bytes) -> dict[str, Any]:
    """The in-toto statement of the one SLSA v1 provenance entry in the registry's
    attestations answer; refused when there is none, several, or it cannot be read."""
    if len(answer) > _ATTESTATIONS_LIMIT:  # a `get` of the caller's own may read more
        raise _provenance_refused(f"attestations larger than {_ATTESTATIONS_LIMIT} bytes")
    entries = _json_object(answer, "provenance: npm attestations").get("attestations")
    if not isinstance(entries, list) or not entries:
        raise _provenance_refused("no attestation")
    slsa = [e for e in entries if _field(e, "predicateType") == SLSA_PROVENANCE_V1]
    if not slsa:
        raise _provenance_refused("no SLSA v1 provenance attestation")
    if len(slsa) > 1:
        raise _provenance_refused("more than one SLSA v1 provenance attestation")
    bundle = _field(slsa[0], "bundle")
    media_type = _field(bundle, "mediaType")  # a JSON list or object is unhashable
    if not (isinstance(media_type, str) and media_type in SIGSTORE_BUNDLES):
        raise _provenance_refused("not a known Sigstore bundle")
    envelope = _field(bundle, "dsseEnvelope")
    if _field(envelope, "payloadType") != IN_TOTO_PAYLOAD:
        raise _provenance_refused("no in-toto DSSE payload")
    payload = _field(envelope, "payload")
    if not isinstance(payload, str):
        raise _provenance_refused("no in-toto DSSE payload")
    try:
        statement = json.loads(base64.b64decode(payload, validate=True))
    except RecursionError as error:  # nesting deeper than the parser's stack
        raise _provenance_refused("the DSSE payload is nested too deeply") from error
    except ValueError as error:  # binascii.Error, UnicodeDecodeError and JSON errors alike
        raise _provenance_refused("the DSSE payload is not base64 JSON") from error
    if not isinstance(statement, dict):
        raise _provenance_refused("the DSSE payload is not an in-toto statement")
    return statement


def check_provenance(statement: dict[str, Any], package: str, version: str, sha512: str) -> None:
    """Refuse unless the statement is an in-toto Statement v1 of SLSA v1 provenance of
    exactly `package@version` with the tarball's SHA-512 (hex), built by the vendor's
    release workflow from its repository. Content only: nothing here proves who signed it.
    The statement's `_type` is checked first: the other fields mean what is read here only
    in that version of the layout."""
    if statement.get("_type") != IN_TOTO_STATEMENT_V1:
        raise _provenance_refused(f"the statement is not an {IN_TOTO_STATEMENT_V1}")
    if statement.get("predicateType") != SLSA_PROVENANCE_V1:
        raise _provenance_refused("the statement is not SLSA v1 provenance")
    scope, name = package.split("/", 1)
    subject_name = f"pkg:npm/%40{scope.removeprefix('@')}/{name}@{version}"
    subjects = statement.get("subject")
    if not isinstance(subjects, list):
        subjects = []
    named = [s for s in subjects if _field(s, "name") == subject_name]
    if len(named) != 1:
        raise _provenance_refused(f"no single subject {subject_name}")
    if _field(named[0], "digest", "sha512") != sha512:
        raise _provenance_refused("the subject's SHA-512 is not the tarball's")
    build = _field(statement, "predicate", "buildDefinition")
    if _field(build, "buildType") != GITHUB_WORKFLOW_BUILD:
        raise _provenance_refused("not built by a GitHub Actions workflow")
    workflow = _field(build, "externalParameters", "workflow")
    if _field(workflow, "repository") != OPENCODE_SOURCE:
        raise _provenance_refused(f"not built from {OPENCODE_SOURCE}")
    if _field(workflow, "path") != OPENCODE_WORKFLOW:
        raise _provenance_refused(f"not built by {OPENCODE_WORKFLOW}")


class OpenCode:
    def __init__(self, get: Callable[[str, int], bytes] = _npm_fetch) -> None:
        """`get(url, limit)`: the document at `url`, refused past `limit` bytes."""
        self.get = get

    def target(self) -> str:
        """This machine's package suffix: `<os>-<arch>`, then `-baseline` on an x86-64
        without AVX2, then `-musl` on a Linux without glibc. The system is checked first, so
        nothing is probed on one OpenCode is not built for."""
        system = platform.system()
        if system not in ("Linux", "Darwin"):
            raise tools.InstallError("installer_failed", f"unsupported system {system}")
        arch = _arch()
        baseline = "-baseline" if arch == "x64" and not _avx2() else ""
        if system == "Linux":
            return f"linux-{arch}{baseline}" + ("-musl" if _musl() else "")
        return f"darwin-{arch}{baseline}"

    def package(self) -> str:
        return f"{OPENCODE_SCOPE}/cli-{self.target()}"

    def latest(self) -> str:
        answer = _json_object(self.get(OPENCODE_LATEST, _META_LIMIT), "the latest-version answer")
        version = answer.get("version")
        if answer.get("distribution") != "npm" or not isinstance(version, str):
            raise tools.InstallError("network", "the vendor did not answer with an npm version")
        if not _VERSION.fullmatch(version):
            raise tools.InstallError("network", f"unexpected version {version!r}")
        return _opencode_version(version)

    def metadata(self, package: str, version: str) -> dict[str, Any]:
        """The registry's metadata of exactly this package and version, not deprecated."""
        quoted = urllib.parse.quote(package, safe="@")  # @opencode%2Fcli-<target>
        page = self.get(f"{NPM_REGISTRY}/{quoted}/{version}", _META_LIMIT)
        meta = _json_object(page, "npm metadata")
        if meta.get("name") != package or meta.get("version") != version:
            raise tools.InstallError("installer_failed", "npm metadata names another package")
        deprecated = meta.get("deprecated")  # absent, None or exactly False; 0 and "" refuse
        if not (deprecated is None or deprecated is False):
            raise tools.InstallError("installer_failed", f"{package}@{version} is deprecated")
        if not isinstance(meta.get("dist"), dict):
            raise tools.InstallError("installer_failed", "npm metadata has no dist")
        return meta

    def provenance(self, dist: dict[str, Any], package: str, version: str, sha512: str) -> None:
        """Refuse unless the registry lists, and serves, SLSA v1 provenance of exactly this
        package, version and SHA-512 from the vendor's release workflow (content only)."""
        url = attestations_url(package, version)
        stated = _field(dist, "attestations", "url")
        # The registry may write the scope's slash as %2f or %2F; nothing else may differ.
        if stated not in (url, url.replace("%2f", "%2F")):
            raise _provenance_refused("the metadata lists no attestations for this version")
        if _field(dist, "attestations", "provenance", "predicateType") != SLSA_PROVENANCE_V1:
            raise _provenance_refused("the metadata lists no SLSA v1 provenance")
        try:
            answer = self.get(url, _ATTESTATIONS_LIMIT)
        except tools.InstallError as error:  # its reason kept, its message named provenance
            raise tools.InstallError(error.reason, f"provenance: {error}") from error
        try:
            check_provenance(_provenance_statement(answer), package, version, sha512)
        except (TypeError, RecursionError) as error:
            # What the checks do not foresee in a hostile answer still refuses as provenance,
            # with its diagnostic, rather than escaping as a bare TypeError or RecursionError.
            name = type(error).__name__
            raise _provenance_refused(f"unreadable attestations ({name})") from error

    def install(self, version: str, into: Path) -> Path:
        version = _opencode_version(version)
        package = self.package()
        dist = self.metadata(package, version)["dist"]
        sha512 = _sha512_hex(dist.get("integrity"))
        name = package.split("/", 1)[1]  # cli-<target>
        expected = f"{NPM_REGISTRY}/{package}/-/{name}-{version}.tgz"
        if dist.get("tarball") != expected:
            raise tools.InstallError("installer_failed", f"{package}: unexpected tarball URL")
        self.provenance(dist, package, version, sha512)
        archive = into / f"{name}-{version}.tgz"
        download(
            expected, archive, sha512, algorithm="sha512", limit=_OPENCODE_DOWNLOAD_LIMIT,
            hosts=frozenset({NPM_HOST}),
        )  # fmt: skip
        found = into / "bin" / "opencode"
        try:
            _untar_one(archive, OPENCODE_MEMBER, found, _OPENCODE_BINARY_LIMIT)
        finally:
            archive.unlink(missing_ok=True)
        found.chmod(0o755)
        return found

    def version_of(self, binary: Path) -> str | None:
        """The version in the tool's answer: its first word of the form 1.2.3 (a leading `v`
        dropped), wherever it stands, so "2.4.4", "v2.4.4" and "opencode 2.4.4" all
        answer 2.4.4; None when it names none."""
        return _version_in(_answer(binary, "--version"))


def _version_in(out: str | None) -> str | None:
    """The first word of `out` of the form 1.2.3, a leading `v` dropped; None when none is."""
    for word in (out or "").split():
        if _VERSION.fullmatch(word.removeprefix("v")):
            return word.removeprefix("v")
    return None


# --- Antigravity (agy) ------------------------------------------------------------------
#
# As Google's own installer checks it, the owner's decision (req-d0y0e1cgkk90; context:
# cli/context/runner.md, the agy installer). That installer
# (https://antigravity.google/cli/install.sh) reads `<base>/manifests/<platform>.json` from
# one fixed host, takes its `version`, `url` and `sha512`, refuses a manifest without `url` or
# `sha512`, downloads `url`, refuses it unless its SHA-512 is the manifest's, and takes the
# member `antigravity` of a .tar.gz (else the download is the binary itself) as `agy`.
# Verified here: the same, with the manifest only from that host and the payload only from
# Google's bucket path the live manifest names, https on every hop; the manifest must name the
# version asked for, a plain X.Y.Z; caps on the manifest, the download and the binary; of a
# tarball only the regular file `antigravity`. Not verified: who made the binary. Google signs
# nothing; the SHA-512 comes from the same vendor's servers as the binary, so it shows the
# download is the one the manifest names, not that the manifest is Google's beyond HTTPS.
# The manifest names only the newest version: an older one cannot be installed again (the
# kept version stays for a rollback). The installer's own last step, `agy install` (shell
# setup), is not run: the runner keeps its tools in its own directory.

AGY_MANIFEST_HOST = "antigravity-cli-auto-updater-974169037036.us-central1.run.app"
AGY_MANIFESTS = f"https://{AGY_MANIFEST_HOST}/manifests"
AGY_PAYLOAD_HOST = "storage.googleapis.com"
AGY_PAYLOAD_PREFIX = "/antigravity-public/antigravity-cli/"
AGY_MEMBER = "antigravity"
_AGY_MANIFEST_LIMIT = 64 << 10  # three short strings in the live manifest
_AGY_DOWNLOAD_LIMIT = 512 << 20  # the manifest states no size
_AGY_BINARY_LIMIT = 1 << 30
# The vendor's installer looks for these to tell a musl Linux (besides `ldd /bin/ls`).
_MUSL_LOADERS = ("/lib/libc.musl-x86_64.so.1", "/lib/libc.musl-aarch64.so.1")
AGY_CPU = (
    "agy needs a CPU with the PCLMULQDQ instruction (flag `pclmulqdq` in /proc/cpuinfo), which "
    "this one lacks; agy fails on it"
)


def _linux_cpu_flags() -> set[str] | None:
    """The `flags` of /proc/cpuinfo, None when it cannot be read or names none."""
    try:
        info = Path("/proc/cpuinfo").read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    flags = [
        set(line.split(":", 1)[-1].split()) for line in info.splitlines()
        if line.startswith("flags")
    ]  # fmt: skip
    return set.intersection(*flags) if flags else None


def pclmul() -> bool | None:
    """Whether this CPU has PCLMULQDQ, which agy needs (it failed on a host without it): read
    on a Linux x86-64 only, from /proc/cpuinfo; None there when it cannot be read, and None on
    any other system or architecture, where nothing is read."""
    if platform.system() != "Linux" or platform.machine().lower() not in ("x86_64", "amd64"):
        return None
    flags = _linux_cpu_flags()
    return None if flags is None else "pclmulqdq" in flags


def agy_cpu_refusal() -> str | None:
    """AGY_CPU where this CPU is known to lack PCLMULQDQ; None where it has it or is unknown."""
    return AGY_CPU if pclmul() is False else None


# A plain X.Y.Z, each part at most 9 digits: the version names a directory (tools.take).
_AGY_VERSION = re.compile(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}", re.ASCII)


def _agy_version(version: str) -> bool:
    return _AGY_VERSION.fullmatch(version) is not None


def _agy_cpu_gate() -> None:
    """InstallError where this CPU is known to lack PCLMULQDQ: agy would not run here."""
    refusal = agy_cpu_refusal()
    if refusal is not None:
        raise tools.InstallError("installer_failed", refusal)


def _agy_fetch(url: str) -> bytes:
    """The default fetch for agy: only its manifest host, redirects included, capped small."""
    return fetch(url, _AGY_MANIFEST_LIMIT, hosts=frozenset({AGY_MANIFEST_HOST}))


def _agy_payload(url: object) -> str:
    """The manifest's `url`, refused unless it is https to Google's bucket under the agy CLI's
    prefix, on the default port, with no user, query, fragment, escape or dot segment. The raw
    string is checked first: printable ASCII with no space, and no `?`, `#`, `%` or `\\` at
    all, so an empty query or fragment, or a character urlsplit strips, is refused too."""
    if not isinstance(url, str) or not url:
        raise tools.InstallError("installer_failed", "the agy manifest names no url")
    if not re.fullmatch(r"[!-~]+", url) or any(c in url for c in "?#%\\"):
        raise tools.InstallError("installer_failed", f"agy payload url not plain: {url!r}")
    parts = urllib.parse.urlsplit(url)
    segments = parts.path.split("/")[1:]
    if (
        not _allowed(url, frozenset({AGY_PAYLOAD_HOST}))
        or not parts.path.startswith(AGY_PAYLOAD_PREFIX)
        or any(s in ("", ".", "..") for s in segments)
    ):  # fmt: skip
        raise tools.InstallError("installer_failed", f"agy payload not on its bucket: {url!r}")
    return url


class Antigravity:
    def __init__(self, get: Callable[[str], bytes] = _agy_fetch) -> None:
        self.get = get

    def platform(self) -> str:
        """The vendor installer's platform name: `linux_<arch>`, then `_musl` on a musl
        Linux, or `darwin_<arch>`, `<arch>` `amd64` or `arm64`. Android (the installer's
        Termux build) and any other system are refused, as the runner runs on neither."""
        system = platform.system()
        if system not in ("Linux", "Darwin") or hasattr(sys, "getandroidapilevel"):
            raise tools.InstallError("installer_failed", f"unsupported system {system}")
        arch = "amd64" if _arch() == "x64" else "arm64"
        if system == "Darwin":
            return f"darwin_{arch}"
        musl = _musl() or any(Path(p).exists() for p in _MUSL_LOADERS)
        return f"linux_{arch}" + ("_musl" if musl else "")

    def manifest(self) -> tuple[str, str, str]:
        """The manifest's `version`, payload `url` and `sha512` for this platform, each
        checked; refused when one is missing, as the vendor's installer refuses it."""
        data = _json_object(self.get(f"{AGY_MANIFESTS}/{self.platform()}.json"), "agy manifest")
        version, sha512 = data.get("version"), data.get("sha512")
        if not isinstance(version, str) or not _agy_version(version):
            raise tools.InstallError("installer_failed", f"agy manifest version {version!r}")
        if not isinstance(sha512, str) or not re.fullmatch(r"[0-9a-f]{128}", sha512):
            raise tools.InstallError("installer_failed", "the agy manifest names no SHA-512")
        return version, _agy_payload(data.get("url")), sha512

    def latest(self) -> str:
        _agy_cpu_gate()  # tools.take asks this first: no fetch on a CPU agy fails on
        return self.manifest()[0]

    def install(self, version: str, into: Path) -> Path:
        if not _agy_version(version):
            raise tools.InstallError("installer_failed", f"not a version: {version!r}")
        _agy_cpu_gate()  # also for a call that did not ask `latest` first
        named, url, sha512 = self.manifest()
        if named != version:  # the manifest names only the newest
            raise tools.InstallError("installer_failed", f"the agy manifest names {named}")
        found = into / "bin" / "agy"
        # Every transfer under the download cap, and every hop, redirects included, on the
        # payload path (_agy_payload), not only on its host, which serves other buckets too.
        fetched: dict[str, Any] = {
            "algorithm": "sha512", "hosts": frozenset({AGY_PAYLOAD_HOST}), "check": _agy_payload,
        }  # fmt: skip
        if not urllib.parse.urlsplit(url).path.endswith(".tar.gz"):  # the binary itself
            found.parent.mkdir()
            limit = min(_AGY_DOWNLOAD_LIMIT, _AGY_BINARY_LIMIT)  # a transfer and the binary
            download(url, found, sha512, limit=limit, **fetched)
            found.chmod(0o755)
            return found
        archive = into / "agy.tar.gz"
        download(url, archive, sha512, limit=_AGY_DOWNLOAD_LIMIT, **fetched)
        try:
            _untar_one(archive, AGY_MEMBER, found, _AGY_BINARY_LIMIT)
        finally:
            archive.unlink(missing_ok=True)
        found.chmod(0o755)
        return found

    def version_of(self, binary: Path) -> str | None:
        """The first word of the form 1.2.3 in `agy --version`, a leading `v` dropped."""
        return _version_in(_answer(binary, "--version"))


def _untar_one(archive: Path, member: str, into: Path, limit: int) -> None:
    """Write the one regular file `member` of the gzip tarball `archive` to `into` (a new
    file), at most `limit` bytes; refused when it is missing, named twice, or anything but a
    regular file (a link, a hard link, a directory, a device). The archive is read once, in
    stream mode, to its end: its decompressed bytes capped at `limit` plus `_TAR_HEADROOM`,
    its members within `_TAR_MEMBERS` and `limit` declared bytes in all. The member is
    written when it is reached and removed again if a second one or any later refusal
    follows. Nothing else is written, and a refusal removes `into` and its folders only
    when this call made them."""
    created = False
    folders: list[Path] = []  # the folders above `into` this call made, deepest first

    def undo() -> None:
        if created:
            into.unlink(missing_ok=True)
        for folder in folders:
            try:
                folder.rmdir()
            except OSError:
                break

    try:
        with (
            _tar_stream(archive, limit + _TAR_HEADROOM) as stream,
            tarfile.open(fileobj=cast(IO[bytes], stream), mode="r|") as bundle,
        ):
            found = False
            for info in _members(bundle, archive.name, _TAR_MEMBERS, limit):
                if info.name != member:
                    continue
                if found:
                    raise tools.InstallError("installer_failed", f"{member}: named twice")
                found = True
                if not info.isreg():
                    raise tools.InstallError("installer_failed", f"{member}: not a regular file")
                if info.size > limit:
                    raise tools.InstallError("installer_failed", f"{member}: larger than {limit}")
                source = bundle.extractfile(info)  # the current member: stream mode allows it
                if source is None:
                    raise tools.InstallError("installer_failed", f"{member}: unreadable")
                folders = [f for f in (into.parent, *into.parent.parents) if not f.exists()]
                into.parent.mkdir(parents=True, exist_ok=True)
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                written = 0
                with source:
                    descriptor = os.open(into, flags, 0o700)  # fails on anything already there
                    created = True
                    with os.fdopen(descriptor, "wb") as out:
                        while chunk := source.read(_CHUNK):
                            written += len(chunk)
                            if written > limit:
                                raise tools.InstallError("installer_failed", f"{member}: too large")
                            out.write(chunk)
            if not found:
                raise tools.InstallError("installer_failed", f"no {member} inside")
    except tools.InstallError:
        undo()
        raise
    except _ARCHIVE_ERRORS as error:
        undo()
        raise tools.InstallError("installer_failed", f"{archive.name}: {error}") from error


tools.INSTALLERS.update({
    "claude-code": ClaudeCode, "codex": Codex, "opencode": OpenCode, "antigravity": Antigravity,
})  # fmt: skip
INSTALLERS_REGISTERED = True
