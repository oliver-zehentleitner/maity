# Releases

## Readiness is recomputed inside every write that can change it; the announcement is a stored flag

**Id:** ffc30b1f-9412-45f7-94c7-b02c8552c0a7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21 (the release and contract cards slice); accepted in the coordinator's two reviews of PR #30, the freeze at close decided there (2026-10-22)
**See:** https://github.com/oliver-zehentleitner/maity — 098ef90f-83b8-4b38-9c21-1e89c086b6db — as of 2026-10-21
**Revisit when:** the probe writes observations in the background (it must call the same recheck), or a project holds more than one open release

While a release is open, `readiness` is never stored: every read computes
it from the shipped cards, the observed forge state and the checklist.
`release_ready` must still fire once when it turns true, and a read must
not write. So every write that can change an input calls `releases.recheck`
in its own transaction: a card's creation (a release can be ready from the
start), its status, a report, a release `PATCH`, a checklist tick, and a
change of the project's repository. The release keeps `ready_announced`
in its data. The event goes out when computed readiness and the flag
differ in the direction of ready; a turn back resets the flag silently, so
a later turn to ready announces again.

The write that closes a release clears `release_in_flight`, so `recheck`
no longer finds it. That write calls `releases.close` instead. It
announces a release that this very write made ready, then freezes
`pull_requests`, `groups` and `readiness` into the card. A closed release
serves what was frozen: it is the record of what shipped, and later edges,
observations or cards do not change it (docs/api.md §6.7).

Which card write "can change an input" is decided from what the write
touched, in `releases.recheck` (`written`, `edges`). A write rechecks when
it wrote the release card, a card the release ships, or `ships_with`
edges, because groups reach past the release. A write to any other card
returns after the open-release select. The probe, a checklist tick, a
repository change and a GitLab project token set or removed always
recheck. The probe source can also change where nothing rechecks, for
example a source choice made on a read, a transfer, or a token the forge
rejects. For those, the release keeps the last `probe_configured` it saw
(`probe_seen` in its data), and any card write rechecks once that value
differs. That keeps the catch-up the unconditional call gave, at the cost
of one project read. Rejected alternative: call `recheck`
after every card write and compute `_live` once per transaction,
memoised on the connection, for `_refuse_unready`, `close` and `recheck`
to share. A title edit on an unrelated card would still pay for the
whole release, and `_refuse_unready` judges the card as it will be
stored, so it sees another state than `close` does. When in doubt a
write rechecks: a missed `release_ready` costs more than a spare
computation.

**Reason:** the event is written in the same transaction as the change
that caused it, so it is never lost and never doubled, and readiness on
the card cannot drift from what the reader computes.

**Rejected alternatives:**
- Storing readiness as a column: a second source of truth that every
  writer, the probe included, would have to keep in step with the
  computation.
- A background job comparing readiness periodically: a delay, a process
  to run, and a window in which the card says ready and nobody was told.

## The released mark is set where the probe stores a found tag, not in the release round

**Id:** 953b2971-7942-42b1-a71a-7ff9c688213b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of `released_at` (card "hub: released_at for the launch state, its probe hook and the rules text"), 2026-10-29; contract in `docs/api.md` §6.1; narrowed on 2026-11-17 by the owner's decision req-xt164pkgs20b to final versions
**See:** https://github.com/oliver-zehentleitner/maity — de8abccf-94dc-4947-9926-463aa13edd8f — as of 2026-10-29
**See:** releases.md#a-release-cards-version-is-its-tags-version-semver-or-canonical-pep-440-only-a-final-version-marks-the-project-released — 1ef92894-f9b7-4b44-9fe8-6936fc010bd3 — as of 2026-11-17

`probe.observe` sets `released_at` in the same transaction that stores a
tag observation with `found: true`, when the tag is `v<version>` of a
release card of the project, open, done or cancelled, whose version is
final (no pre-release part; since 2026-11-17, see 1ef92894). Migration 0097
fills older projects from the stored tag observations. The cache keeps
only the latest read of each ref, so the time it takes is when the tag
was last seen, not when it was first found. No earlier time is recorded
anywhere.

**Reason:** the contract ties the mark to the first time the probe finds
a final release tag, whether or not the release card is done. A tag can be read
by the release round, by `GET /probe?tag=` or after its card closed. Only
the one place every read passes through sees all of them.

**Rejected alternatives:**
- Setting it in `observe_release`, the open release's round: it never sees
  a tag read for a closed release or through `GET /probe`.
- Setting it when the release card moves to `done`: the contract says
  "whether or not the release card is `done` yet".

## The resume packet carries released_at, so the CLI shows the mark beside the state

**Id:** a6589bbb-c499-4a04-bd57-93ef42ee9a3f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the Grok review of PR #658 (the released mark, 2026-10-29), on how `maity resume` learns of the mark; the packet field agreed with the coordinator the same day; contract in `docs/api.md` §5 and §6.1
**See:** releases.md#the-released-mark-is-set-where-the-probe-stores-a-found-tag-not-in-the-release-round — 953b2971-7942-42b1-a71a-7ff9c688213b — as of 2026-10-29
**Revisit when:** the packet gets a project block of its own for state and marks

The packet's `project` has `released_at` next to `state`, `null` until
the probe sets it. `maity resume` prints `, released` after the state
when the field is set.

**Reason:** the rules text already tells agents that the project is
released. `maity resume`, however, shows the state from the packet's
project block. Without the field there, the CLI cannot show the mark
beside the state the way the dashboard does.

**Rejected alternatives:**
- The CLI parsing "Released since" out of the rules text: that text is
  prose and changes.
- A separate `GET /projects/{owner}/{slug}` on resume: an extra request
  for a field the packet can carry.

## A merge never closes a release card; the releaser closes it after the checklist

**Id:** ea67553d-6a2f-4caf-b731-3cb6c62faebe
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-esy7rhe9qrta ("merged_closes auto closes a release card without the readiness gate and without releases.close"); the lead's decision for option (a), 2026-11-14; contract in `docs/api.md` §6.6 and §6.7
**See:** probe.md#a-merge-closes-the-loop-remembered-on-the-card-per-report-told-by-whoever-sees-it-first — f89f3f4d-28b0-4bda-841a-ddafe87ad18f — as of 2026-11-14
**Revisit when:** one shared close path serves every move to `done` (the G2 refactor card), or a release can close without its checklist

Under `merged_closes: auto` with `done_authority` `holder` or `admin`,
`merged._tell` closed a card in `review` once its reported pull request
was observed merged. On a release card that move skipped the
`release_not_ready` gate, `releases.close` (the frozen release data and a
`release_ready` the closing write made true) and the ticker's release
item. Now `_blocked_by` names `release` for every release card, ready or
not: `task_merged` says `closed: false` with `blocked_by` containing
`release` and still wakes the done authority, and the releaser closes the
card with `PATCH {status: "done"}` after the checklist. `_close` no longer
clears `release_in_flight`, since it never sees a release card.

**Reason:** the §6.7 gate and what closing a release does stay in one
place, the status PATCH. A release waits on its checklist anyway, so a
merge is never the step that finishes it.

**Rejected alternative:** (b) closing a release on the merge only when it
is ready, through the same steps as `PATCH` and report: a second copy of
the §6.7 gate and of `releases.close` that can drift from the first, for a
card the releaser closes after the checklist anyway. A shared `close_card`
for all close paths stays with the G2 refactor card.

## A release card's version is its tag's version, SemVer or canonical PEP 440; only a final version marks the project released

**Id:** 1ef92894-f9b7-4b44-9fe8-6936fc010bd3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's decision on card tsk-2t82evzkxwym, 2026-11-16; the owner's decision req-xt164pkgs20b (option o1), 2026-11-17; contract in `docs/api.md` §6.1 and §6.7
**See:** releases.md#the-released-mark-is-set-where-the-probe-stores-a-found-tag-not-in-the-release-round — 953b2971-7942-42b1-a71a-7ff9c688213b — as of 2026-11-17

A release card's `version` is the version its tag carries, without the `v`:
SemVer as before, or PEP 440 in its canonical form with three numbers and
an optional `a`, `b` or `rc` pre-release (`releases.valid_version`). The tag
the probe looks for stays `v` + version as given. Versions are compared as
text: `0.1.0-alpha.4` and `0.1.0a4` are two releases. Anything else is
refused as `not_a_version`, the code renamed from `not_semver`, which no
document or client named.

Only a final version marks the project released (owner decision,
req-xt164pkgs20b, 2026-11-17): `probe._mark_released` sets `released_at`
only when the found tag is `v` + a version with no pre-release part
(`releases.is_final`: no SemVer `-…`, no PEP 440 `a`, `b` or `rc`). An
alpha, beta or rc tag is still found and shown on its card, but never sets
the mark. Migration 0097, which already ran, is left as it was.

**Reason:** the repository tags its releases PEP 440 (`v0.1.0a8`), so a
SemVer-only card named a tag that never exists and the probe never found
it. Taking the tag's own spelling keeps one string in pyproject, chart,
tag, changelog and card, and changes none of the places that build the
tag. The forge lookup is exact text, so only the canonical spelling is
accepted. Once pre-release tags are found, the released mark must not
follow them: it turns on the released rules and is never cleared.

**Rejected alternatives:**
- (b) A mapping table in the hub (`-alpha.N` → `aN`): rules the contract
  must spell out, cases it cannot answer (`-alpha`, `-dev.…`), a wrong tag
  for projects that tag SemVer, and a card still not showing the release's
  real name.
- All of PEP 440 with normalization: the tag lookup is exact text, so a
  spelling PEP 440 rewrites names a tag that is not there.
- An equivalence rule between the two syntaxes: the mapping table again,
  and the unique key over cancelled and done cards would forbid a
  `0.1.0a8` card beside the old `0.1.0-alpha.8`.
- `.postN` / `.devN` refused for now (the lead's decision); they can be
  added later without breaking anyone.
- Any found release tag marks the project released, the prior behaviour:
  rejected because a pre-release tag such as `v0.1.0a8` would turn on the
  released rules irreversibly, before any final release.
