# Packaging

## `src/` layout, one package `maity_hub`, all three database drivers as plain dependencies

**Id:** dc0b5562-83c6-4182-b541-16869cfb7313
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21

The hub is the distribution `maity-hub` with the import package
`maity_hub` under `hub/src/`, built with hatchling. Everything the server
needs at run time is inside the package: the migrations and the `/help`
text as package data. psycopg and PyMySQL are ordinary dependencies, so
`pip install maity-hub` connects to any of the three supported engines,
and `postgresql://`, `mysql://` and `mariadb://` URLs are rewritten to
name those drivers.

**Reason:** with the `src/` layout the tests import the installed
package, not the working directory, so a file missing from the wheel —
a migration, `help.md` — fails in the tests instead of in the image.
Shipping the drivers by default keeps "start it with the database you
already have" a one-command install, which the database-agnostic decision
promises self-hosters; the two wheels are small.

**Rejected alternatives:**
- A flat layout (`hub/maity_hub/`) — simpler paths, but the tests then
  pass against the source tree even when packaging drops a data file.
- Drivers as extras (`maity-hub[postgresql]`, `[mysql]`) — a smaller
  install, but a self-hoster who picks the wrong extra gets a driver
  import error at startup, and SQLAlchemy's default for a bare
  `postgresql://` is psycopg2, which the hub does not use.

## The image runs on SQLite in a data volume when no database is configured

**Id:** a736c1bb-dc19-4a8a-8322-88207f5d53e1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review of the hub skeleton, 2026-10-21; implementation session, 2026-10-21

The image sets `MAITY_DATABASE_URL=sqlite:////app/data/maity-hub.db` and
declares `/app/data` as a volume owned by the hub's user, so `docker run
<image> migrate` and `serve` work without any configuration. Compose and
Kubernetes override the URL with a server database. The review found the
unwritable default and offered both options below; the choice and its
reason are the implementation session's.

**Reason:** the hub's own default, a relative SQLite file, points into a
directory the unprivileged user cannot write, so the image failed on its
first command. A writable default keeps "try it in minutes" true for the
image too, and the volume keeps the data across container restarts.

**Rejected alternative:** no default in the image — refuse to start and
name `MAITY_DATABASE_URL` in one line. Clear, but the image would then be
the one way to run the hub that cannot start without configuration, and
a quick look would need a server database first.

## The tested set pinned in hashed requirements files from `uv pip compile --universal`

**Id:** c43481ca-facf-4f92-bac4-df5c6468cde8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-22 (the constraints task)
**See:** packaging.md — dc0b5562-83c6-4182-b541-16869cfb7313 — as of 2026-10-22
**Revisit when:** pip installs from a standard lock file (`pylock.toml`) without uv, or the hub needs a dependency without wheels for some platform the image or CI uses

`pyproject.toml` keeps lower bounds. The exact versions CI tests and the
image ships live in `hub/requirements/` as pip requirements files with a
hash for every distribution. There are five: runtime, dev (constrained by
runtime), build (hatchling and `editables`, constrained by dev), tools
(uv and pip-audit) and release (build and twine, with the build pins).
`uv pip compile --universal` generates them for Python 3.12 or newer
on every platform. They are installed with plain
`pip install --require-hashes`, and the hub itself goes on top with
`--no-deps`, so nothing is resolved twice. The wheel and the editable
install are built without build isolation from the pinned backend.
`make lock-check` recompiles in CI with the pinned uv, from copies whose
hash lines are dropped first so every hash is fetched again, and fails on
any difference.

**Reason:** the image should contain what CI proved, and every download
should be checked against a hash recorded in review. Requirements files
with hashes give both with pip alone, so neither the image nor a
self-hoster needs uv at install time. The universal resolution keeps one
file for Python 3.12 (the image) and 3.13 (the wheel job) instead of one
file per interpreter.

**Rejected alternatives:**
- A constraints file (`pip install -c constraints.txt -e .`): pins the
  same versions, but either way it falls short. With hashes, pip 26
  switches to hash-checking mode, which refuses the editable install of
  the hub (there is no single file to hash). Without hashes, a dependency
  missing from the file is resolved to the newest release without a word.
- `uv lock` with `uv.lock`: a full project lock, but pip cannot read it,
  and the image and CI would depend on uv for installing, not only for
  locking.
- pip-tools' `pip-compile`: produces the same file format, but resolves
  for the running interpreter only, so 3.12 and 3.13 would need separate
  files.

## Pillow is held below 13 for now

**Id:** df3c7ee6-6fd3-4350-8d03-aad7d3011a66
**Type:** decision
**Status:** superseded
**Superseded by:** 5e7e2eb3-d38f-4810-b43b-4ae477d62798
**Evidence:** inferred
**Source:** adding the avatar decoder (contract #136), 2026-10-22
**Revisit when:** Pillow 13 has been out for some weeks, or a security release reaches only 13

`pillow>=12.3,<13`: the avatar decoder reads bytes from any agent
credential, so the first release taken is one that has been out for
months (12.3.0, July 2026) rather than the major release of the week
(13.0.0, 2026-10-16).

**Reason:** a new major version of the hub's most exposed parser
deserves its own change, tested on its own, not one folded into the
feature that introduced the dependency.

**Alternatives:** the newest release, 13.0.0. It brings whatever it
fixes, but it is six days old and a major version.

## Pillow 13 for the avatar decoder, and the size read before Pillow

**Id:** 5e7e2eb3-d38f-4810-b43b-4ae477d62798
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the review of PR #218 and the contract owner's ruling, 2026-10-23

`pillow>=13.0,<14`. The `Revisit when` of the 12.x pin fired within a
week: advisories published 2026-10-20 to 22 are fixed only in 13.0.0, and
12.3.0 got no patch release. One of them, GHSA-5xm2-6676-qcp9, is
reachable from the decoder. An APNG claiming a huge canvas makes 12.x
allocate it inside `Image.open`, before any size check. Others need code
the decoder does not run:
- `draft()`/`thumbnail()` for the JPEG heap overflow GHSA-8g5g-8vmr-9782;
- `seek()` past the first frame for GHSA-v9pv-5gc8-w2m6;
- `getexif()` on a PNG for GHSA-g4qv. The EXIF orientation is applied to
  JPEGs only.

Independently of the version, the decoder now reads width and height from
the file's header itself and refuses past 4096 before Pillow opens the
bytes.

**Reason:** the most exposed parser of the hub does not stay on a version
with a known, reachable flaw because the fix came in a new major. The
header check is the control that does not depend on the library's own
order of checks, now or in a later version.

**Rejected alternative:** staying on 12.3 with the header check as the
only control for GHSA-5xm2. It closes the reachable flaw, but leaves the
others one code change away.


## cryptography for the secrets the hub stores, held to one major release

**Id:** 2ea5c41e-7128-4205-91dc-04ff6110b338
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §16.2 and §17.4 (AES-256-GCM with `MAITY_SECRET_KEY`); the coordinator's go for adding it with the webhook (tsk-0wtpcjkdhgq8), 2026-10-23
**Revisit when:** cryptography 51 has been out for some weeks, or a security release reaches only a newer major release

`cryptography>=50.0.2,<51`, with `cffi` and `pycparser` that it pulls in,
in the runtime and dev locks. `maity_hub.secretbox` is the only module that
uses its `AESGCM`: a random 96-bit nonce per value and the field name as
associated data. The forge webhook's secret uses it first; the mail
settings' SMTP password reuses it, and the notification positions seal
through it with the human's id and their purpose as the field. `secretbox`
also holds the one `HKDF` derivation of a purpose key (`derive`,
`purpose_key`), which the positions, the per-address lock and the known
sources take their keys from. Outside `secretbox`, two modules use its RSA:
`github_app` signs the GitHub App's JWT, and `auth.oauth_providers` checks
the signature of a provider's ID token. 50.0.2 is the newest release; the
50 line has been out since July.

**Reason:** the contract prescribes AES-256-GCM, which the standard
library does not have; `cryptography` is the maintained, audited binding
the Python world uses for it, with wheels for every platform the image
builds. One major release at a time, as with Pillow, so an upgrade is a
decision with its own review.

**Rejected alternative:** PyNaCl (libsodium): a different cipher than the
contract names. A pure-Python AES: slower and not audited. Deriving a key
stream from HMAC in the standard library: a home-made cipher.

## The wheel carries the dashboard

**Id:** df58484e-1f02-4949-bd3c-3d32456fb57a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's ruling on the local quickstart card, 2026-10-25; docs/install/quickstart.md
**Revisit when:** the dashboard gets a build step, its own release cadence, or a second server that serves it

The `maity-hub` wheel carries `web/index.html`, `css/`, `js/`
and `brand/` as `maity_hub/web`, the same way it already carries
`docs/join-page.md` (since 2026-11-05 through `hub/hatch_build.py`,
which also puts them into the sdist; see c36f4a54). web/'s `fixtures/`, `tools/` and `context/`
stay in the checkout. `checkout_web_dir()` still prefers `web/` beside
`hub/` in a checkout, and otherwise falls back to the packaged
directory. The image keeps `MAITY_WEB_DIR=/app/web`. `serve` prints
the dashboard's address, or that it serves the API alone.

**Reason:** the quickstart installs the hub with pipx and ends with the
dashboard open. Without the dashboard in the wheel, an installed hub
served the API alone. The dashboard is static files with no build step,
the API serves it, and both change together, so one distribution keeps
them at one version.

**Rejected alternatives:**
- A separate dashboard package: a second install line, and versions
  that can drift apart from the API they call.
- Pointing `MAITY_WEB_DIR` at a checkout: an extra clone and an
  environment variable in a path meant to take five minutes.

## A hub test holds the image's dockerignore allowlist to what the wheel build reads

**Id:** db4cb20a-6023-4d18-9546-cb6d80b41a31
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the jour fixe of 2026-11-06 (round jfx-nerr4n29p2ce), card tsk-4x5fmke93m1r: `hub/hatch_build.py` became a build input in #1424 and was missing from the image's context until the image job failed; `hub/tests/test_image_context.py`
**Revisit when:** the image's build stage reads a file the test does not collect (a new `COPY`, a requirements file named outside the Dockerfile), `hub/pyproject.toml` takes up a key the test refuses as unread (`force-include`, `include`, `shared-data`, another build or metadata hook, `license-files`, a version `path`) or reads files through a key or file the test neither collects nor refuses, or BuildKit's context walker changes its parent rule, Docker's patternmatcher changes how `.dockerignore` patterns match, or the build stops using `deploy/Dockerfile.dockerignore`

`deploy/Dockerfile.dockerignore` is an allowlist: `*`, then a `!` line for each thing the build needs. A new
build input nobody adds there is missing from the context, and only the image job noticed: in #1424 it failed
about ten seconds after it started, but only once the pull request was pushed.
`hub/tests/test_image_context.py` collects what the build stage reads from the files the build reads it from:
the `hub/requirements/*.txt` that `deploy/Dockerfile` names, `hub/pyproject.toml` with its `readme`, a `license`
given as a file, hatchling's default license files in `hub/` when it names none (`LICEN[CS]E*`, `COPYING*`,
`NOTICE*`, `AUTHORS*`), its wheel `packages` and custom build hook, and the keys of `hatch_build.py`'s `BUNDLED` (read from its syntax tree, as the
hook imports hatchling). These keys of `hub/pyproject.toml`, through which hatchling would read further files and
which the test does not follow, fail it by name: `project.license-files`, `tool.hatch.version.path`, any
`tool.hatch.build` key but `targets`, `hooks` and `exclude`, any build hook but `custom`, any wheel-target key but
`packages` and `exclude`, and any metadata hook; so does a tracked `hub/hatch.toml`, which hatchling lays over
`tool.hatch`. It runs every git-tracked file of those through a port of what BuildKit
applies when it sends the context: moby's `ignorefile` and `patternmatcher` (v0.6) read the file (lines end at LF,
a CR before it, a BOM and a `#` in the first column dropped, Go's white-space trim, each pattern cleaned of `.` and
`..` and trimmed and cleaned once more with its `!`), and `*` and `?` stop at `/`, `**/` matches zero or more
directories, a leading `**` with nothing wild after it is a suffix, a trailing one a prefix, and a regular
expression matches the whole name. fsutil's walker decides as `MatchesUsingParentResults` does: each directory on
the way down and then the file is matched, a pattern that matched a parent counts below it but one that was not
evaluated there does not, and the last matching pattern decides. A lone `!` or `!/`, a trailing `\` and an
unclosed `[` are refused, as Docker refuses them. It names each excluded
file; an input with no tracked file fails too, and so does a checkout without `deploy/Dockerfile` or the ignore
file (only a tree without git, an sdist, skips it). When it was written, the port picked exactly the files a real
`docker build` context held (Docker 29.9.2: a `FROM scratch` build with `COPY . /ctx`, exported with
`--output type=local`, compared with the port over every file of the author's working tree): 722 with the
allowlist, 721 without `!hub/hatch_build.py`, and the same for each of the edge cases above, the parent rule's
included. A change to the ignore file alone does not start the hub jobs; the image job, which it does start,
builds the real context. Its own cases pin
them; a pattern form none of them covers (an escape before a letter, for one) is not claimed.

**Reason:** the jour fixe wanted the gap found before a push, not in CI: the hub's tests run in CI on every hub
change and locally with `make -C hub test`, and need neither Docker nor a network.

**Rejected alternatives:**
- A `docker build` of the context inside the test: needs a Docker daemon, which neither the hub's test jobs nor
  most contributors' machines have, and the image job already does it.
- The `docker` Python package's `exclude_paths` as the matcher: a new test dependency, pinned with hashes, for
  about sixty lines of matching rules.
- A fixed list of the build inputs in the test: the next new input would be missing from it, as `hatch_build.py`
  was from the allowlist.

## The image sets MALLOC_ARENA_MAX=2, because the process grew with every request through fragmented arenas

**Id:** a20c28f6-6b1d-48c1-b60e-7fc9191e90df
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** measurements on 2026-10-28 for the card on the hub's growing memory (258 to 419 MiB in five hours on 2 vCPU), with and without the setting, on a real hub process
**Revisit when:** the hub's memory still grows after a deploy with it, or the image gets another allocator
**Reason:** a small drift and a lower baseline, at no cost that shows. Against a real hub process (`hub/scripts/measure_arenas.py`, SQLite, 8 CPUs, Python 3.12.3, glibc 2.39, 8 concurrent clients, environment cleaned of `GLIBC_TUNABLES`, `LD_PRELOAD` and `MALLOC_*`, every request answered: 0 failed in all four runs) the process size after the burst of 2,400 requests and then 6,000 more went from 118.0 to 119.7 and from 118.8 to 119.7 MiB with glibc's default, and from 114.8 to 114.9 and from 114.8 to 115.1 MiB with `MALLOC_ARENA_MAX=2`, which also starts 3 to 4 MiB lower; throughput (136 and 138 against 140 and 135 requests a second) and latency (p50 9 to 11 ms; p95 and p99 the same within the noise of two runs each) did not change. That is a drift of about 0.1 to 0.3 KiB a request without the setting and next to none with it. A first probe through the test client had shown about 1 KiB a request; the real hub shows less, so that number was too high and is not used. The measurement is limited: eight clients on eight CPUs against SQLite say nothing certain about a pod with 40 request threads on 2 vCPU and a server database. With 16 clients, 1 to 2 of 2,400 requests were answered `503` in several runs (SQLite makes every transaction wait for the write lock, `BEGIN IMMEDIATE`, and a request can wait past its 5-second limit), with either setting; those runs are marked invalid by the script and not used.

This is not the explanation of the 32 MiB an hour seen in production: that is about 12 KiB a request, a hundred times the drift measured here. The Python heap did not grow either (189 KiB over about 400 requests under `tracemalloc`, nothing standing out), and every in-process structure that grows with input is bounded (the long-poll registry holds one waiter a credential, the rate limiters forget keys past their window, the nonce window holds at most 10,000 entries). What the probes do not exercise is the real network and long-polls, the background workers (forge probe, images, mail, Keep the Why reads) and a server-database driver; the pod's own memory curve and a heap profile from the running hub are what is left.

**Rejected alternatives:**
- Bounding more caches (LRU or TTL): none of the structures the card names grew in the probe.
- `jemalloc` in the image: another package in a pinned image for what a setting does.
- Fewer worker threads: it would cut concurrency for a cost the allocator setting avoids (and the measured throughput did not change).

## The image is published only from main and v* tags, through an environment, and signed keyless

**Id:** dd54e1f8-29a5-434e-abbe-f08d61d293fe
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** hardening card tsk-ngx42j6r0jke (the maintainer, 2026-11-04; plan approved by the team lead); `.github/workflows/publish-image.yml`, `deploy/helm/maity-hub/README.md`
**Revisit when:** the image is pushed with a token that only the `ghcr` environment holds, or the chart starts checking signatures itself

`publish-image.yml` runs on a `v*` tag alone (until 2026-11-16 also by
hand from `main`, 5b3e0b46). Its build job stops unless the ref is a
`v*` tag; the signing job runs only after it. Both run in the environment `ghcr`, which the repository's
settings open to `main` and `v*` tags only; who may create or move those tags is a repository rule. Both
the `if` and the environment are in the workflow file, so they keep
this file from running elsewhere, not a changed copy of it on a branch:
the push uses the run's `GITHUB_TOKEN`, whose `packages: write` the file
itself asks for. After the push a second job, the only one with
`id-token: write`, signs the pushed digest with cosign, keyless: the
certificate names `publish-image.yml` and the ref the run was on.
The chart README tells operators to check that identity with
`cosign verify` before they pin a digest.

**Since the maintainer's decision of 2026-11-14 (req-5x293t6ntn8q):** the identity the chart README checks is
`refs/tags/v*` alone. A run from `main` still builds and signs, after
the same gate as a tag, but its `refs/heads/main` signature is refused
by that check, because every deploy is a release (9c3f6a1e).

**Since the maintainer's decision of 2026-11-16 (req-ry02xngnedjq):**
there is no run from `main` any more. `publish-image.yml` runs on a
`v*` tag alone, and both jobs' `if` admit only a `v*` tag (5b3e0b46).
The environment's list of refs is the repository's setting and is
unchanged by that.

**Reason:** the image is what every installation runs, so only
reviewed code, on `main` or a release tag, should become one. What
holds that is the signature with the tag rule: a run from a branch,
even with an edited file, gets `refs/heads/<branch>` in its
certificate, which the README's `cosign verify` refuses, and only
those the rule allows create `v*` tags. The `if` and the environment
keep the unchanged file from pushing from elsewhere. The signature
lets an operator check where a digest came from without trusting the
registry alone.

**Rejected alternatives:**
- The `if` alone, without the environment: the environment adds the
  repository's own list of refs, which a later approval rule can
  extend. Neither stops an edited copy of the file on a branch (above).
- Pushing with a token that only the `ghcr` environment holds, which
  would stop an edited file on a branch from pushing at all: needs a
  stored long-lived token; kept as a further step if needed.
- A signing key stored as a secret: a long-lived key that can leak.
  Keyless needs none, and the identity is the workflow and ref.

## The image is built without a build cache shared with other refs

**Id:** 5b7e2c94-1d3a-4f6e-9a08-c2e71f4d8b36
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-6zh891gy6cvz, point 1 (release chain hardening, 2026-11-13); `.github/workflows/publish-image.yml`
**Revisit when:** `publish-image.yml` gains a trigger other than a `v*` tag, or a release build becomes too slow without a cache

Builds for a release tag use no build cache shared with other refs
(until 2026-11-16 also a hand-started run from `main`, 5b3e0b46).
`publish-image.yml` runs only for a `v*` tag, so neither
build step of its `image` job names `cache-from` or `cache-to`: the build
for the check runs with `no-cache` in a builder that `setup-buildx-action`
creates for the job, and the push build after it reuses only what that
build left there. Nothing else in the workflow restores a cache: the
`gate` job's `setup-python` has no `cache:`, and the Dockerfile has no
cache mounts and installs with `pip --no-cache-dir`.

**Reason:** an image that installations run should consist of what its
own run built from the tagged commit, not of layers another ref's run
stored. The push build keeps the job's own builder cache so that the
pushed layers are the ones the check just ran, not a second build.

**Rejected alternatives:**
- A cache scope per ref (`scope=` on `type=gha`): a tag runs once, so a
  scope of its own is never hit, and a hand start from main would still
  share main's scope.
- `no-cache` on the push build as well: a second build from nothing, so
  the pushed image would not be the image the check ran.

## A hand-started image build runs the same release gate as a tag build, and only a tag's signature is accepted

**Id:** 9c3f6a1e-7b42-4d85-a0e9-3e5d8b17c4f2
**Type:** decision
**Status:** superseded
**Superseded by:** 5b3e0b46-aa2f-47be-ac53-b7d5cc4b7a96
**Evidence:** confirmed
**Source:** card tsk-6zh891gy6cvz, point 2 (release chain hardening, 2026-11-13); the maintainer's answer to req-5x293t6ntn8q, 2026-11-14, relayed by the team lead (every deploy is a `v*` release, the deploy description in this file stays, the identity drops `refs/heads/main`); `.github/workflows/publish-image.yml`, `tools/release_gate.py`, `tools/test_release_gate.py`, `deploy/helm/maity-hub/README.md`
**Revisit when:** a deploy runs an image no tag built, or the gate starts needing something a hand start does not have (a tag, a version)
**See:** https://github.com/oliver-zehentleitner/maity — ea58fdd2-6e3f-45df-ae48-4ce6825cafde — as of 2026-11-13
**See:** packaging.md#the-image-is-published-only-from-main-and-v-tags-through-an-environment-and-signed-keyless — dd54e1f8-29a5-434e-abbe-f08d61d293fe — as of 2026-11-13
**See:** packaging.md#every-deploy-of-maityteam-is-a-release-a-version-bump-as-the-last-merge-then-the-maintainers-v-tag — 1555765c-85df-41a5-9929-2ee3479ce1fc — as of 2026-11-16

The `gate` job of `publish-image.yml` runs on a hand start from `main`
as on a `v*` tag, and the `image` job needs it to have passed in both
cases; a skipped gate no longer lets a build through.
`tools/release_gate.py` needs only the full commit id: on a hand start
that is the head of `main` the run started on, and it asks the same two
things of it (ci-ok of the push to main, hub-mariadb on the same hub
files), waiting while they still run.

The documented signing identity, in the chart README's `cosign verify`,
accepts only `refs/tags/v*`; `refs/heads/main` is no longer in it. A
hand start from `main` still builds, signs and pushes, but the
signature it gets is one the documented check refuses, so its image is
not deployed. Of the two deploy descriptions that disagreed, the one in
this file (1555765c: every deploy is a release built by the
maintainer's tag) stays; the root context's overnight deploy entry,
which deployed the image from the publish workflow on `main`, is
superseded.

**Reason:** the gate, because a commit should not become a signed image
without the checks a release has, however the run was started; it needs
no tag, so the hand start runs it unchanged. Dropping `heads/main`, by
the maintainer's decision that every deploy is a release: with no deploy
path left for an image built from `main`, accepting its signature would
only widen what an operator trusts. The two together answer the card's
point both ways.

**Rejected alternatives:**
- Keeping `heads/main` in the identity with the gate alone: chosen
  first, while images built from `main` were still a documented deploy
  path and it was open which deploy description stays; dropped once the
  maintainer settled that every deploy is a release.
- Leaving the hand start ungated as the maintainer's own build: a signed
  image of an unchecked commit in the public registry.
- Removing the hand start from `main` altogether: not part of the
  maintainer's answer, so it stays; whether it is still wanted is left
  to the maintainer's review of this change.

## The image is built only for a v* tag; the hand start from main is removed

**Id:** 5b3e0b46-aa2f-47be-ac53-b7d5cc4b7a96
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision on req-ry02xngnedjq, 2026-11-16 ("remove it, only the `v*` tag"), card tsk-xz5rdgdy0srk; `.github/workflows/publish-image.yml`, `tools/test_release_gate.py`, `deploy/helm/maity-hub/README.md`
**Revisit when:** a deploy needs an image no tag built, or a tag build has to be started again in a way a re-run of its own run cannot
**See:** packaging.md#a-hand-started-image-build-runs-the-same-release-gate-as-a-tag-build-and-only-a-tags-signature-is-accepted — 9c3f6a1e-7b42-4d85-a0e9-3e5d8b17c4f2 — as of 2026-11-16
**See:** packaging.md#the-image-is-published-only-from-main-and-v-tags-through-an-environment-and-signed-keyless — dd54e1f8-29a5-434e-abbe-f08d61d293fe — as of 2026-11-16

`publish-image.yml` has one trigger, a push of a `v*` tag; the
`workflow_dispatch` trigger is gone. The `if` of the `gate` and the
`image` job admit only a `v*` tag, no longer `refs/heads/main`, and the
`image` job still needs the gate to have passed. The release gate is
unchanged: it asks of the tagged commit what it asked before.
`tools/test_release_gate.py` fails when the workflow gains another
trigger, a `workflow_dispatch` or a branch, or when either job's `if`
admits a branch.

**Reason:** since 9c3f6a1e the documented `cosign verify` refuses an
image signed as `refs/heads/main`, so a hand start from `main` built,
signed and pushed an image that was never deployed. Removing the
trigger leaves one way to an image, the one every deploy takes, and one
fewer kind of signed image in the public registry that an operator must
learn to refuse.

**Rejected alternatives:**
- Keeping `workflow_dispatch` but admitting it only on a `v*` tag ref
  (a job `if` on `refs/tags/v`): a second way to start the same tag
  build, with a run that differs only in its event. A failed tag build
  is started again with "Re-run jobs" on its own run, which keeps the
  tag's ref and commit, so nothing needs the dispatch.
- Keeping the hand start from `main` with the gate (9c3f6a1e): its image
  had no use once every deploy is a release.

## The chart pulls by digest by default; a tag is an explicit opt-in

**Id:** b62d9e4a-3c17-4a8f-9e50-d4a1f7c28b93
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-6zh891gy6cvz, point 4 (release chain hardening, 2026-11-13); `deploy/helm/maity-hub/templates/_helpers.tpl`, `values.yaml`, `values.schema.json`, `README.md`, `deploy/helm/check.sh`, `deploy/helm/kind-smoke.sh`
**Revisit when:** the chart gets an image other than the hub's, or installs need a moving tag on purpose (a channel)
**See:** packaging.md#the-image-is-published-only-from-main-and-v-tags-through-an-environment-and-signed-keyless — dd54e1f8-29a5-434e-abbe-f08d61d293fe — as of 2026-11-13
**See:** packaging.md#every-deploy-of-maityteam-is-a-release-a-version-bump-as-the-last-merge-then-the-maintainers-v-tag — 1555765c-85df-41a5-9929-2ee3479ce1fc — as of 2026-11-13

The chart's image is `repository@digest`, and `image.digest` is
required. A tag is used only with `image.allowTag: true` and an
explicit `image.tag` (and no digest); the chart's `appVersion` is no
longer a default tag, so an install that sets neither stops at render
with a message naming both ways. `appVersion` still names the version
label when no tag is set. `values.yaml` no longer calls a tag
immutable. Installs that already pin a digest (maity.team,
`deploy/k3s-single/hub-values.yaml`) render the same; an install by
tag or by the `appVersion` default has to set the digest, or opt in to
the tag, at its next upgrade. `kind-smoke.sh` opts in, since its image
is a local build loaded into kind, which has no registry digest.

**Reason:** the signature an operator checks is for a digest, and a
tag names whatever the registry points it at when the pod starts, so a
default by tag would deploy bytes nobody checked. The `appVersion`
default was the case where nobody chose a tag at all.

**Rejected alternatives:**
- Keeping the `appVersion` default behind the opt-in: the opt-in should
  name the tag it pulls, not inherit one from the chart.
- Removing the tag path entirely: a local or air-gapped build without a
  registry digest (the kind smoke test) would have no way in.
- A digest default in `values.yaml` per chart release: the chart would
  need a bump for every image, and the digest exists only after the
  workflow ran.

## The deploy script verifies the image signature before it deploys a digest

**Id:** 4e8b2d71-a6c3-4f19-8d5e-71b0c9e3a6d4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-6zh891gy6cvz, point 3 (release chain hardening, 2026-11-13); `deploy/scripts/helm-upgrade.sh`, `deploy/scripts/test-helm-upgrade.sh`, `deploy/helm/maity-hub/README.md`
**Revisit when:** the chart or the cluster checks signatures itself (an admission policy), the signing identity changes, or deploys stop going through `helm-upgrade.sh`
**See:** packaging.md#the-image-is-published-only-from-main-and-v-tags-through-an-environment-and-signed-keyless — dd54e1f8-29a5-434e-abbe-f08d61d293fe — as of 2026-11-13
**See:** packaging.md#the-image-is-built-only-for-a-v-tag-the-hand-start-from-main-is-removed — 5b3e0b46-aa2f-47be-ac53-b7d5cc4b7a96 — as of 2026-11-16

`deploy/scripts/helm-upgrade.sh` renders the upgrade first
(`helm upgrade --dry-run=client` with the caller's own arguments), takes every
image it would run (an `image` key, also as a list item's first key or
quoted, its value plain or quoted; an empty value is skipped), and requires
each to be pinned by digest and to pass `cosign verify` with the issuer and
identity regexp of the chart README's install step 2 (the stub test holds
the script's issuer and identity equal to the README's). An image key in any
other form (a flow mapping, a block scalar, an anchor or alias) stops the
script: an image the check cannot read is not deployed. So does any
mapping key, whatever it spells, that the reader cannot decode exactly: a
quoted key that is not plain letters, digits and `._/-` (an escape such as
`"\x69mage"` is the same key as `image` in YAML), a plain key with a
backslash, a tag, anchor or alias (a merge key `<<: *x` too), an explicit
`? ` key, or a quoted scalar or flow collection that does not end on its
line. All of this
happens before the dump (and its CronJob lookup), the migrate Job and the
scale-down, so a refusal changes nothing. A missing cosign is a refusal
too. `NO_SIGNATURE_CHECK=1`
is the only way past the check, for an image someone built themselves,
and the script prints a warning when it is set. The rendering stays a
dry run: Helm takes the last `--dry-run` it is given, so a caller's
`--dry-run=false` would make it the real upgrade before any image is
checked. Every `--dry-run` among the caller's arguments is refused (exit 2)
before anything runs, and the script puts its own `--dry-run=client` before
and after the caller's arguments. The image reader covers containers,
initContainers and ephemeralContainers in any key order, in hook workloads
too; `test-helm-upgrade.sh` also runs real Helm 3 or 4 (when one is
installed) against a loopback API stand-in that refuses writes, and CI's
`helm` job sets `REQUIRE_REAL_HELM=1`, so there a missing Helm fails the
test instead of skipping that part.

**Reason:** the README asked operators to verify before they pin a
digest, but the script that deploys did not, so nothing held the
deployed digest to the signature. Rendering with the same arguments
finds the image exactly as Helm will, whether it comes from a values
file, `--set` or `--reuse-values`. A tag is refused because the
signature is for a digest and a tag can move between the check and the
pull.

**Rejected alternatives:**
- Skipping the check silently when cosign is missing: a deploy host
  without cosign would never check, and nobody would notice.
- Taking the image from an extra argument or variable: it could differ
  from what the values make Helm deploy.
- Decoding YAML escapes in the awk reader, or a YAML parser (yq, PyYAML):
  a decoder in awk is easy to get subtly wrong, and a parser is one more
  tool on the deploy host. Refusing what the reader cannot decode is
  exact, and the stock chart's rendering has no such key.
- Only the script's own `--dry-run` last: a caller's flag that ends the
  list waiting for a value would take it as its value. Only first: a
  caller's later `--dry-run=false` wins. Hence both, and the refusal.
- `helm template` for the rendering: it does not accept every
  `helm upgrade` flag (`--reuse-values`, `--install`), so it would fail
  or render something else for those calls.

## The hub is published to PyPI as `maity-hub` from the same `v*` tag as the image, built from a hashed lock

**Id:** 843b8d35-45c7-4b91-827f-7109f470ca54
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-yb8ceadp1gpw (the maintainer, 2026-11-05: versioned PyPI installs instead of the Git URL; plan and the `v*` tag approved by the team lead); `.github/workflows/release-hub.yml`, `hub/requirements/release.in`, `hub/Makefile`, `hub/scripts/check_dist.py`
**Revisit when:** the hub and the CLI start sharing one version, the image and the package stop releasing together, or PyPI's trusted publishing starts attesting how the files were built
**See:** https://github.com/oliver-zehentleitner/maity — 227cd75c-bfc7-4cd8-9ba8-cf877cd3bf21 — as of 2026-11-05
**See:** https://github.com/oliver-zehentleitner/maity — a8dd1473-5aff-4f32-a3fe-89c0498a208d — as of 2026-11-05
**See:** packaging.md#the-sdist-carries-the-dashboard-and-the-join-page-under-bundled — c36f4a54-432f-4fe2-82ab-377690759268 — as of 2026-11-05
**See:** https://github.com/oliver-zehentleitner/maity — ea58fdd2-6e3f-45df-ae48-4ce6825cafde — as of 2026-11-09

A tag `v<version>` runs `release-hub.yml` beside `publish-image.yml`, so
one tag gives the package and the image the same version. The workflow
stops unless the tag names the version in `hub/pyproject.toml`, which
is the only place it is written (`__version__` reads the package
metadata). Versions were pre-releases (`0.1.0a1`, …) up to 0.1.0, as
the CLI's were; after 0.1.0 only final versions ship (the root context's
entry 3c7cf11d-3633-4476-9862-71440d25c437). As in the CLI's release, a `check` job (which ran the
hub's checks with the hashed dev lock until 2026-11-09 and now holds the
tag to ci's result on its commit and to a green hub-mariadb run on a
commit of main with the same hub files, the entry
ea58fdd2-6e3f-45df-ae48-4ce6825cafde in the root context), a `build` job installs only
`hub/requirements/release.txt` (build, twine and hatchling, compiled
with the `build.txt` pins as constraints) into a fresh environment and
builds without isolation (`make release-build`), and `publish` uploads
that job's artifact with trusted publishing from the `pypi`
environment. Before the upload, `make release-check` proves the files:
the wheel carries the dashboard and the join page byte for byte, a
wheel rebuilt from the sdist is the same, and the wheel installed
outside the checkout from the hashed runtime lock migrates SQLite,
serves its page and every file the page names. The `hub-dist` job of
ci.yml runs the same two targets on every pull request that touches
`hub/`, `web/` or the join page, so a tag never finds them broken.

**Reason:** the quickstart installs the hub from the Git URL, so the
version a person runs is whatever main holds that day and cannot be
named or pinned. The image already releases on `v*`, and its check
holds the tag to the version the hub reports; a second tag prefix for
the package would give one hub version two tags that can point at
different commits. The release lock follows the CLI's: what PyPI gets
is built only with reviewed, hashed tools. The proof runs before the
upload because a file on PyPI cannot be replaced under the same
version.

The name was taken on PyPI with a final `0.0.0` placeholder. pip
prefers any final release to pre-releases, so while `0.0.0` stands,
`pipx install maity-hub` installs the placeholder, not `0.1.0a1`
(checked with pip against a local index holding both); a yanked
release is skipped unless pinned exactly, so the placeholder is yanked
before the first tag. For the same reason the quickstart keeps the Git
URL until `0.1.0a1` is on PyPI: merging the workflow publishes nothing,
and `pipx install maity-hub` before the first release installs the
placeholder, which has no `maity-hub` command (the review of this change).
The quickstart switches to `pipx install maity-hub` in a pull request of
its own once the release is verified.

**Since 2026-11-09:** `0.1.0a1` is on PyPI, the maintainer removed the
`0.0.0` placeholder the same day (deleted rather than yanked, so the
simple index lists only `0.1.0a1`), and the quickstart installs with the
plain `pipx install maity-hub`, as `pipx install maity` for the CLI.
(Source: card tsk-g5me3qzet9dp. Before the removal, the index listed
`0.0.0` with `yanked: false`, and in a throwaway pipx home the plain line
failed building the placeholder's sdist, while `--pip-args=--pre` and
`==0.1.0a1` installed `0.1.0a1`. After it, the plain line installed
`0.1.0a1` without pip's cache.) Rejected: `--pip-args=--pre` as the
documented line (it worked with the placeholder, but it is a flag every
reader has to carry, and pip would then also prefer later pre-releases
to finals); a pinned `==0.1.0a1` as the main line (stale with the next
release, and kept only as the way to pin); and keeping the Git URL (no
version to name, and the package path stays untested).

**Rejected alternatives:**
- A tag prefix of its own, `hub-v*`, as the CLI has `cli-v*`: two tags
  for one hub version, and the image and the package could name the
  same version for different code.
- Installing from the Git URL for good: no version to name or pin, and
  nobody tests the path most users take.
- Uploading the wheel alone: the sdist is what a source build or a
  platform without the wheel uses; it is kept and proven instead.
- An API token stored as a repository secret: a long-lived credential;
  trusted publishing needs none.

## The hub's build backend is pinned exactly in `[build-system]`, as the CLI's

**Id:** afbc9bc4-712e-4d6e-bf22-1a97ddb98c97
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** clean-up card tsk-kgkh3gz3mkfz (audit tsk-hgnbapyw7hnh, area 15, item A15-9; the exact pin decided by the team lead, 2026-11-30, over the card's open question whether the floor was on purpose); `hub/pyproject.toml`, `hub/requirements/build.in`, `hub/Makefile` (`lock-check`), `tools/lock_check.py`
**Revisit when:** the hub changes its build backend, the sdist stops being uploaded, or PyPI's trusted publishing starts attesting how the files were built
**See:** packaging.md#the-hub-is-published-to-pypi-as-maity-hub-from-the-same-v-tag-as-the-image-built-from-a-hashed-lock — 843b8d35-45c7-4b91-827f-7109f470ca54 — as of 2026-11-30
**See:** https://github.com/oliver-zehentleitner/maity — a8dd1473-5aff-4f32-a3fe-89c0498a208d — as of 2026-11-30
**See:** https://github.com/oliver-zehentleitner/maity — e52a6fdf-3d3f-4ab9-b166-e1a117b7df5e — as of 2026-11-30

`[build-system]` in `hub/pyproject.toml` requires `hatchling==1.32.4`, the version
`requirements/build.txt` locks, and `requirements/build.in` pins the same line.
`make lock-check` fails when the two differ (`tools/lock_check.py pins`). Until
2026-11-30 both said `hatchling>=1.25`, while the CLI's `[build-system]` already
named its locked setuptools exactly and its lock-check compared the pins.

**Reason:** the release is built without isolation from the hashed release lock,
but a build from the sdist (pip on a platform without the wheel, a packager, a
plain `python -m build`) runs in an isolated environment and takes whatever
`[build-system]` allows. With only a floor that was the newest hatchling of the
day, not the one the release and its rebuild check were made with. Pinned, the
sdist names the tested backend; the hash is still not checked there, which no
`[build-system]` line can do. No entry or README text gave a reason for the floor
beyond calling it the hub's choice.

**Rejected alternatives:**
- Keeping the floor and recording why: no reason was found, and the CLI already
  had the exact pin for the same sdist case.
- Pinning only `[build-system]` and leaving `build.in` a floor: `make lock-upgrade`
  would move `build.txt` away from the pin, and nothing would compare them.

**Consequence:** a hatchling bump changes `build.in` and `[build-system]` together,
then `make lock`; a `lock-upgrade` alone no longer moves hatchling.

## Every deploy of maity.team is a release: a version bump as the last merge, then the maintainer's `v*` tag

**Id:** 1555765c-85df-41a5-9929-2ee3479ce1fc
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** card tsk-9xqcg0n6f7g7 (the maintainer, 2026-11-10, from deploy 6 on, relayed by the team lead; the Helm `appVersion` in the same bump and redoing the fold before the final MERGE-READY set by the team lead); the maintainer's answer to req-k3acfg3wva0g, 2026-11-10 (fold the changelog at every release); the log of the `v0.1.0a1` run of publish-image (job 129086565903); `.github/workflows/publish-image.yml`; `hub/pyproject.toml`, `deploy/helm/maity-hub/Chart.yaml`, `hub/README.md` § Releases
**Revisit when:** a deploy runs an image no tag built, the deploy stops being a manual step on the maintainer's command, or the hub reaches its beta and leaves the `0.1.0aN` pre-releases
**See:** packaging.md#the-hub-is-published-to-pypi-as-maity-hub-from-the-same-v-tag-as-the-image-built-from-a-hashed-lock — 843b8d35-45c7-4b91-827f-7109f470ca54 — as of 2026-11-10
**See:** packaging.md#the-chart-pulls-by-digest-by-default-a-tag-is-an-explicit-opt-in — b62d9e4a-3c17-4a8f-9e50-d4a1f7c28b93 — as of 2026-11-14

Until deploy 5, maity.team ran images built from main by commit, and
only `0.1.0a1` was ever tagged. From deploy 6 on, every deploy also
publishes `maity-hub` on PyPI, with the image's version. Each deploy goes
through the same steps:

1. A pull request raises `version` in `hub/pyproject.toml` to the next
   pre-release (after 0.1.0: the next final version, the root context's
   entry 3c7cf11d-3633-4476-9862-71440d25c437). It also raises `appVersion` in the Helm chart to match,
   together with the chart's own `version`, and folds `changelog.d/` into
   `CHANGELOG.md` with `tools/changelog.py release <version>` in a commit of
   its own. That pull request is the last merge before the deploy, and the
   fold is redone on the newest main right before its final MERGE-READY.
   Since 2026-11-15 it also adds the version's upgrade page and a docs pass
   (process.md, eb6ffcd4-28b0-4413-bc51-db3ead6cefb5).
2. ci passes on the push of that merge.
3. The maintainer pushes `v<version>` on that commit, and nobody else
   pushes a `v*` tag. The tag builds the package and the image, gated as
   in 843b8d35.
4. Ops deploys the image that tag built.

The deployment itself (manual approvals, the maintainer's command) does
not change. The chart's `appVersion` follows the bump, so `Chart.yaml`
and the `app.kubernetes.io/version` label name the release. Until
2026-11-13 it also gave the chart's default image tag, so that the
default named the image the release tag builds; since then the chart
pulls by digest and has no default tag (see b62d9e4a). It had stayed at
`0.1.0.dev0`, which was never published. For that tagged image to exist,
`publish-image.yml` tags the image with `type=pep440` rather than
`type=semver`. The pinned metadata-action drops a PEP 440 pre-release such
as `0.1.0a1` as invalid SemVer, so the
`v0.1.0a1` run logged `v0.1.0a1 is not a valid semver` and pushed only
the commit-SHA tag (found in the review of this change). The deploy of
maity.team pins the image by digest, so the default tag only mattered to
a chart install that set neither `image.tag` nor `image.digest`. The
`app.kubernetes.io/version` label shows `appVersion` unless a tag is set.

**Reason:** this is the maintainer's decision; no reason beyond it was
stated.

**Rejected alternatives:**
- Deploying images built from main by commit and tagging releases
  separately: the status quo until deploy 5. What maity.team runs then
  has no version a person could install.

Every hub release folds the changelog (the maintainer, 2026-11-10,
req-k3acfg3wva0g: the tidiest way). `v0.1.0a1` was tagged without a fold,
so the fold for `0.1.0a2` takes in every fragment since the start. The
fold has to be redone on the newest main because fragments of pull
requests merged after it would otherwise stay in `changelog.d/` and miss
the release they shipped in. The fold is a commit of its own, with the
command in its message, so a reviewer can rerun the tool and compare.

The fold had a rejected alternative: leaving the fragments unfolded, as
at `v0.1.0a1`. The maintainer chose the fold as the tidier way, and no
further reason was stated.

## The sdist carries the dashboard and the join page under `bundled/`

**Id:** c36f4a54-432f-4fe2-82ab-377690759268
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-yb8ceadp1gpw (2026-11-05): on main, a wheel built from the hub's sdist failed with `Forced include not found: …/docs/join-page.md`; `hub/hatch_build.py`
**Revisit when:** the dashboard gets a build step or a package of its own, or hatch can name files outside the project root in an sdist
**See:** packaging.md#the-wheel-carries-the-dashboard — df58484e-1f02-4949-bd3c-3d32456fb57a — as of 2026-11-05

The wheel's extra files (`docs/join-page.md`, and `web/index.html`,
`css/`, `js/`, `brand/`, `vendor/`) live outside `hub/`. A build hook,
`hub/hatch_build.py`, names them in one table: building from the
checkout it takes them from the repository root; building the sdist it
puts them under `bundled/`; building from an unpacked sdist, where
`bundled/` exists, it takes them from there. The wheel from either path
has the same files with the same bytes (`make release-check`), and the
editable install keeps the copies it had before.

**Reason:** the wheel's `force-include` in `pyproject.toml` pointed at
`../docs` and `../web`, which an sdist built in `hub/` does not hold, so
pip could not install the hub from its sdist. The image and CI build
the wheel from the checkout and never noticed. One table in the hook
keeps the list in one place for both targets.

**Rejected alternatives:**
- Uploading only the wheel: leaves a broken sdist or none.
- Copying `web/` into `hub/` in the repository: a second copy that
  drifts from the one the dashboard's checks test.
- A second, sdist-only `force-include` table in `pyproject.toml`: the
  wheel's table would still name `../` paths, which the unpacked sdist
  does not have.

## The kind smoke's PostgreSQL is ready only over TCP, and the smoke waits until psql reaches its socket

**Id:** e4784670-e8f7-4fb5-8fe1-343273a775d2
**Type:** workaround
**Status:** active
**Evidence:** inferred
**Source:** card tsk-gwf46fr5kj8p; CI's `helm` job on PR #2341 (run 46759512259, 2026-12-01 22:58Z): the rollout done at 22:58:23.83 and the first `psql` failing at 22:58:24.02 with "connection to server on socket … failed: No such file or directory"; `deploy/helm/kind-smoke.sh`
**Revisit when:** the postgres image's entrypoint stops running a socket-only server for its init, or the smoke runs PostgreSQL some other way (a chart, an operator)
**See:** packaging.md#the-chart-pulls-by-digest-by-default-a-tag-is-an-explicit-opt-in — b62d9e4a-3c17-4a8f-9e50-d4a1f7c28b93 — as of 2026-12-02

The smoke's PostgreSQL Deployment is ready when `pg_isready -h 127.0.0.1`
answers, over TCP. After the rollout, the smoke runs `psql -c 'SELECT 1'`
in the pod over the socket, 2 s apart, before its first real `psql`. No
new attempt starts after 60 s of elapsed time (bash `SECONDS`). Each
attempt runs under `timeout -k 5 10` and the log fetch on the way out
under `timeout -k 5 15`: TERM at the deadline, KILL 5 s later, so a stuck
or TERM-deaf `exec` or `psql` cannot hold the job. The readiness
section, its diagnostic included, ends within about 97 s (60 s of tries,
then at most a 2 s sleep, a 15 s attempt and 20 s of logs); on failure
it says so and prints the pod's last 40 log lines (review A3121).

**Reason:** the postgres image's entrypoint first runs a temporary server
for its init that listens on the socket only, then stops it and starts
the real one. A readiness probe over the socket can pass against the
temporary server, and the next `psql` lands in the gap, with no socket.
The temporary server never listens on TCP, so a TCP probe is ready only
for the real server. That this is the cause is inferred from the timing
and the error, not seen in a log of the failing run. The loop guards the
same `psql` path the roles use, so a cause other than the init restart
still waits instead of failing the job.

**Rejected alternatives:**
- A fixed `sleep` after the rollout: either too short on a slow runner or
  wasted on a fast one.
- The bounded loop alone, with the socket probe kept: the rollout would
  still finish against the temporary server, and the loop would carry
  every such run.
- Retrying the roles' `psql` itself: it is not idempotent to retry blindly
  after a partial run, and a failure would read like a script error.
- A count of attempts as the bound (the first version): it bounds only
  attempts that return, so one stuck `exec` could hold the whole CI job
  without the diagnostic, and thirty quick failures were 58 s, not the
  60 s the message named (review A3121).
- `timeout` with TERM alone (the second version): a process that ignores
  TERM keeps `timeout` waiting, so the bound did not hold (A3121's
  closure round).
