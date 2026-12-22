# Ticker

## A ticker item is an event, its dedupe key a row of its own, and it is shaped per reader where every event view is made

**Id:** 746b5971-1a29-458f-90da-a8243a4f2848
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §17 (items, audience, subscriptions, dedupe, listing, shaping per reader); the coordinator's card for the hub side (tsk-0wtpcjkdhgq8) and its agreed split into three pull requests, 2026-10-23; the implementation of the first, 2026-10-23
**Revisit when:** a second read path returns events without `event_views.event_views`, or a project's ticker grows so long that the listing's `for=me`, `area` and `since` filters and the resume packet's counts, which scan its ticker events, are slow
**See:** events.md#the-long-poll-waits-on-an-asyncio-event-never-on-the-database — 6310ef59-6010-4fa5-95d5-30f20bc00117 — as of 2026-10-23

An item is an event of kind `ticker` (`maity_hub.ticker.write`). Its
audience is computed once, when it is written, and the members' follow
and mute are applied then. Its dedupe key goes into `ticker_dedupe`
under a unique (project, key), checked under the project lock that
`events.emit` takes anyway. The shaping per reader happens in
`event_views.event_views`, which every read path already goes through:
`detail` added, `reasons` and `audience` reduced for everyone but human
owners and admins. A decision the reader may not read now is dropped in
`events.readable_by`, from a set computed once per batch beside the
humans-only tombstones (`hidden_redactions`); a decision is found by its
subject, which its tombstone keeps, so a redacted one is withheld too.
The tombstone of an item is shaped like the item. Its `event_redacted`
keeps the item's audience (§8.5), is shaped like it, is withheld with a
withheld decision, and never wakes: the long-poll skips a notice whose
subject is a ticker item. Waking for `ticker` goes by the reader's
`reasons` entry, never by `all`; humans get `wake: false` but keep their
`member:` token, which names them for their notifications (§18.1). The read side
lives in `ticker_read`, which imports neither `events` nor `event_views`, so
both use it without a cycle; who reads a decision is the project route's
`inbox.may_read_in_project`, which `ticker_read` imports where it calls it,
as `inbox` reads `events` through `proposals`. The listing and the packet read the same
events through the same functions; their filters work on the stored row
and only a page becomes views, but `for=me`, `area`, `since` and the
packet's counts still scan the project's ticker events. A member's
subscription is read and written under the project lock.

**Reason:** §17.1 makes an item an event and §17.5 requires the same
shaping on every path. Putting it where the event view is built covers
`GET /events`, the long-poll, the resume packet and the listing without a
second implementation that could drift. The dedupe key needs a unique
constraint (§17.7) that a JSON field in the event row cannot carry. The
decision check needs the request as it is now, so it is read per batch,
the way the redaction check already works. The notice keeps §8.5's
audience so that whoever received the item is told it is gone; its `all`
would wake every session, so waking is decided by the subject's kind.

**Rejected alternative:** a table of ticker items beside the event log:
it would hold the same facts twice and need its own read paths for the
shaping. Filtering decisions after reading, in each route: easy to miss on
one path, which would show a decision to a member who may not read its
request. Storing `detail` with the item: §17.5 adds it at read time, so a
renamed request title shows as it is now.

## Merges are read by the probe from the moment the ticker is switched on, and contract sections come from the diff against the file at the merge

**Id:** 66053e8f-9e9b-447b-896d-be37f8007724
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** docs/api.md §17.3 (contract sections, linked cards, the 300-file cap) and §17.4 (the probe, every 2 minutes, nothing older than the switch); the agreed second part of the hub card (tsk-0wtpcjkdhgq8), 2026-10-23; the implementation, 2026-10-23
**Revisit when:** the webhook (part 3) makes the probe look sooner, or a forge other than GitHub is observed
**See:** ticker.md#a-ticker-item-is-an-event-its-dedupe-key-a-row-of-its-own-and-it-is-shaped-per-reader-where-every-event-view-is-made — 746b5971-1a29-458f-90da-a8243a4f2848 — as of 2026-10-23

`ticker_source.merges_since` holds the moment `settings.ticker.enabled`
was switched on. The probe worker runs a merge round every 2 minutes,
beside its 5-minute sweep: for each project with a source row and an
observable repository, it reads the pull requests closed against the
default branch, most recently updated first, page by page until a page
reaches back before what has been read already (`scanned_until`, or the
switch-on), since a merge updates its pull request and nothing older can
follow. A round reads at most 20 pages; when that cuts it, the next round
goes on from the next page (`resume_page`), and once an interval has been
read to its end `scanned_until` moves to the moment that scan began, so
later rounds stop there. It keeps those updated after that bound and
merged after `merges_since` that have no `merge:<n>` key yet: a pull
request merged before the bound but updated after it (a comment while a
cut scan was under way moves it to page 1, past the pages still to be
read) is read again rather than lost, and the key keeps it to one item.
The bound is floored to its second for both the admission and the
early stop, since the forge's `updated_at` has whole seconds: an update
in the bound's own second is read again, never lost. The switch-on is
floored the same way for `merged_at`: a merge in the switch-on second
counts. It
reads each one's files (at most 300; a rename counts
for its old and its new path, and a renamed contract file is a contract
change), and for a contract file that file at the merge commit and at the
base. The sections come from the unified diff: added lines are looked up
in the file at the merge commit, deleted lines in the file at the base.
Each item is written in a short transaction of its own, under the
project lock, only if the ticker is still on, `merges_since` is the one
the round started from, and the repository and branch are the same;
otherwise the round ends. Without a patch, or for a file over 1 MiB, the
sections are unknown and every implementer applies. A project that had
the ticker on before this part arrived got the upgrade's moment from the
migration (0020); a project that is switched on afterwards gets its moment
from the PATCH that switches it on, and there is no other way to be on.
§17.4 also discards a merge the probe did not see while it happened
when `merged_at` is more than one hour before delivery. Exactly one
hour old is still delivered. This scan applies that bound before the
pull request's files are read, and again when the item would be written
(the entry on the two checks).

**Reason:** §17.4 announces nothing older than the switch, so the moment
has to be stored; the dedupe key alone would announce the whole history
the first time. Reading the forge with no connection held is the probe's
rule (§11). The diff names exactly the changed lines, and the two files
give the heading above each of them, as §17.3 defines a section. A
separate cadence keeps the reports' and releases' sweep at its interval.

**Rejected alternative:** a cursor of the last announced merge instead of
the scan's own start: merges come back in the forge's "updated" order,
not in merge order, so the last one announced says nothing about what is
still behind. Reading the whole backlog in one round: unbounded on a busy
repository. Stopping at a page bound and only logging the cut: the
merges behind it would never be announced. Admitting by the merge time
after the bound: a merge that moved up the list while a cut scan read
on would fall between its pages and the next interval for good.
Reading only the files' names and taking every section of a touched
contract file: it would wake every implementer for a one-line change.

## A missed merge older than one hour is not an item; the scan cursor still moves

**Id:** 9be48060-e975-4c7f-b8e5-529162d15ce6
**Type:** constraint
**Status:** superseded
**Superseded by:** 111bf1fe-97b6-4a1b-9453-c89e1921108f
**Evidence:** inferred
**Source:** docs/api.md §17.4 (the one-hour catch-up); the parent decision, 2026-11-05; `announce_merges` as it stands
**Revisit when:** the merge scan applies the one-hour bound
**See:** https://github.com/oliver-zehentleitner/maity — 4568f24f-ff82-42da-9891-99ba2ff7794e — as of 2026-11-05

The contract now discards a merge the probe did not see while it
happened when `merged_at` is more than one hour before the delivery
moment: no ticker item, no wake, no notification, no card link and no
count, while `scanned_until` and the round's progress still advance.
The parent records why (confirmed there). The merge scan above still
admits every pull request merged after `merges_since` that has no
`merge:<n>` key yet; it does not compare `merged_at` with the delivery
moment. That reading of the scan is from the code (inferred).

**Reason:** the cursor has to move for a discarded merge, or the gap is
read again on every round. Recording the bound here, while the scan
still admits the whole interval after the switch-on, keeps the contract
from being read as what this scan already does.

**Rejected alternative:** treat the switch-on cursor as enough, and
announce every missed merge whenever the forge can be read again: that
is the scan as it stands, and it is what the one-hour bound rules out.

## A missed merge is checked against the hour before the pull request's files are read and again at delivery

**Id:** 111bf1fe-97b6-4a1b-9453-c89e1921108f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §17.4 (at most one hour before delivery; discarding still advances the scan); card tsk-sw419rrp4vb8; the plan agreed for the hub part of that card
**Revisit when:** the one-hour bound changes, or a discarded merge should still be read from the forge
**See:** ticker.md#a-missed-merge-older-than-one-hour-is-not-an-item-the-scan-cursor-still-moves — 9be48060-e975-4c7f-b8e5-529162d15ce6 — as of 2026-11-11
**See:** https://github.com/oliver-zehentleitner/maity — 4568f24f-ff82-42da-9891-99ba2ff7794e — as of 2026-11-11

`announce_merges` discards a pull request whose `merged_at` is more than
one hour before `clock.now()`. Exactly one hour old is still delivered.
The check runs before the pull request's files are read, so a discarded
merge costs no forge read, and again inside the write transaction, at
the moment the item would be written: those reads can take long enough
for a merge that was inside the hour to fall outside it, and that one
is not written either. Either way the round still ends in `scan_done`,
so `scanned_until` and the round's progress move and the gap is not
read again. The first run after the ticker is switched on is unchanged:
it still starts at that moment and announces nothing older. A round the
webhook triggers is the same function, so the bound applies there too.

**Reason:** the parent decision discards a catch-up older than one hour
and still moves the cursor. Checking before the forge reads keeps a
discarded merge from spending a read. Checking again at delivery covers
the time those reads take. The bound is inclusive because the contract
delivers a merge that is at most one hour old.

**Rejected alternatives:**
- Check only at delivery: a discarded merge would still be read from
  the forge.
- Check only before the forge reads: a merge inside the hour at the
  read can be older than the hour by the time it is written, and would
  be announced late.
- Treat exactly one hour as too old: the contract delivers a merge
  that is at most one hour old.

## The forge webhook is answered in the middleware, limited and checked before its body is read, and only ever triggers the probe

**Id:** e0fc2208-24e8-40f9-9042-293637043187
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §17.4 (signature, limits before the body, refusals alike, the body a trigger never a fact); the third part of the hub card (tsk-0wtpcjkdhgq8), 2026-10-23; the implementation, 2026-10-23; the review of PR #235 and the contract owner's rulings on the buckets, on the held-back body (second round) and on treating every slug alike before the body (third round), 2026-10-23
**Revisit when:** a forge other than GitHub signs deliveries, or the hub runs more than one replica (the limits are in-process)
**See:** packaging.md#cryptography-for-the-secrets-the-hub-stores-held-to-one-major-release — 2ea5c41e-7128-4205-91dc-04ff6110b338 — as of 2026-10-23

`POST /api/v1/projects/{owner}/{slug}/forge/webhook` never reaches the API's
routes: `maity_hub.forge_webhook.handle` answers it from the middleware,
before the middleware would read the body. Every slug is treated the
same until a signature verifies. Every request first takes a place in
the bucket of its source address and in the bucket of its slug and
address, and is answered `rate_limited` at once when either is full. A
missing, repeated or over-1-MiB `Content-Length` is
`payload_too_large`. Then the declared body is read, at most 1 MiB, for
every slug, and only then is the request refused (no project, no
secret, a secret the key does not open, no or a wrong signature, more
than one signature header) or verified with HMAC-SHA256 in constant
time. Only a verified delivery gives both places back; then it charges
the project's bucket of verified deliveries.

A verified delivery only queues work on the probe worker: a closed pull
request makes it look for merges now, a deployment status makes it read
that deployment. A body that is not a JSON object is `invalid`. The
delivery id is kept as `origin.delivery` only in the shape
`[A-Za-z0-9-]{1,64}`, and only on the merge the delivery named; the
other merges the same scan finds are the probe's own. A sealed secret
is bound to its field and project and never reads as empty when the key
cannot open it: the view shows `configured: false`, each delivery logs
an error, and the hub logs at startup how many stored secrets it cannot
open.

What remains apart, accepted: a known slug's request also opens the
secret and computes the HMAC, a few microseconds. The cost of treating
every slug alike: failing requests from one forge address can delay a
verified delivery from the same address, since it takes its places
before it verifies; the probe catches that delivery up on its interval.
There is no replay protection, since GitHub signs no timestamp; a replayed
delivery only makes the probe read again, and the probe announces only
what it observes.

**Reason:** §17.4 wants the limits and the existence check before any
body is read, but the middleware reads every body first to scan it for
credentials, so the route layer comes too late. A trigger that only
queues a read keeps the forge's claims out of the item: the hub
announces what its own read observed. Answering every slug the same way,
with the same limits and the same body read, is what keeps the path from
telling whether a project exists.

**Rejected alternative:** a FastAPI route with a dependency for the
limits: the body would already have been read by then. Writing the item
from the delivery's body: a forged or replayed body could announce a
merge that never happened, which §17.4 rules out. Charging the buckets
differently by slug — the per-address bucket only after a failed
verification for a known slug, before the body for an unknown one, so
that a forge's shared address pool never delays a verified delivery:
it told a known slug from an unknown one, a held-back request hanging
for one and answered at once for the other once the address had sixty
refusals, and the 61st request after sixty held ones answered
differently depending on the held slug (the second security review of
#235). Treating every slug the same before the body closes both, at the
accepted cost above.

**Condition:** the credential scan of the middleware does not run on this
path. That holds only while the delivery body is never stored, echoed or
logged: it is parsed for the deployment id and dropped, and only the
forge's delivery id from the header is kept (`origin.delivery`). Should
any part of the body ever be stored (in an event, a log line, an
idempotency record), the scan has to run on it first, or that part is
not stored.

## An outsider's agent reads a ticker item by the public page's own function, and is taken out of every audience where the item is written

**Id:** 79c78d5e-3547-40fb-a870-34a0a02fc318
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-a8cv7rms9nxe, the lead's rulings of 2026-11-29; `public_snapshot.shows` and `entry_of`, `events._outside_ticker`, `events.readable_by`, `ticker.write`, `event_views.event_views`, `access.OUTSIDE_AGENT_READS`
**Revisit when:** the public page's ticker rule changes, or a second read path returns ticker items without `events.readable_by` and `event_views.event_views`
**See:** https://github.com/oliver-zehentleitner/maity — fa6fcf5a-95ff-4e8e-a654-77c7e4e3f6a0 — as of 2026-11-29
**See:** joins.md#an-outsiders-agent-reads-at-most-what-its-owner-reads-from-outside-plus-its-own-cards-a-hidden-card-is-taken-from-it-and-its-joins-are-bounded — ca6ae088-db3e-4689-9f5a-48e08912ad4b — as of 2026-11-29

Which ticker items an agent with trust `outside` reads is decided by
`public_snapshot.shown_seqs`, the same selection (`_shown_rows`: `shows`,
the page's 7 days and its 20 items) the project's page renders its
"Recently" entries from, asked per batch in `events._outside_ticker`
(with `public_projects.public_for_outsiders`) and marked
`outside_ticker:<seq>`; a bridge's read (`carried`, also `ticker._readable`
from `Membership.bridged`) gets none. `readable_by` then answers such an item
for that reader before the audience rules, since a decision item names
no `all`; an old item that holds the agent (`held:<id>`) stays unread.
`event_views.event_views` serves it `public_snapshot.entry_of`, the page's own
entry, with no actor, no `wakes` and `audience: ["all"]`; the listing
turns that entry into its form (`ticker._page_compact`) and filters on it
(`_page_places`), never on the stored paths or contract, and for such a
reader the wake check (`events` on `ticker`), the packet's `for_me` and
`for=me` ignore whatever an item stored before names. `ticker.write` drops every
member with trust `outside` from the audience and the readers, so no
item names or wakes one. `GET …/ticker` is on `OUTSIDE_AGENT_READS`; the
listing and the resume packet read through the same two functions
(`me_session._from_outside` no longer empties the packet's `ticker`).
The manual post's gate (`gate_manual`, its call of `chat_gate.gate` and
`chat_request.note_held_by(…, "ticker", …)`) is gone.

**Reason:** one function for the page and the agent keeps "reads at most
what its owner reads from outside" true as the page's rule changes. Taking
the agent out where the item is written covers every computed reason,
a linked card's holder included, in one place.

**Rejected alternatives:** a second copy of the page's rule in
`ticker_read`: two rules would drift apart. Filtering the agent's
`member:` token at read time instead of at the write: it would still sit
in the stored audience and `reasons`, which human owners see in full;
the read-time checks are kept beside it only for items stored before
(the review round of PR 2278). Filtering the listing on the stored
fields: `area` over the paths and `type=contract` answered questions
about fields the agent does not read (the same review).

## GitLab's merged merge requests are read newest update first

**Id:** 2e92f07e-4cc3-4bae-9db0-7d24df72d09a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-qqrdw7v42fzb (GitLab 6/8), 2026-12-12; `gitlab.GitLab.merged_requests`, which card 2 wrote oldest update first; `forge.Forge.merged_pulls` (GitHub, newest first); `hub/tests/test_gitlab_client.py` (`test_merged_requests_ask_for_the_target_since_a_time`)
**Revisit when:** GitLab gets a list of merges ordered by `merged_at`, or the scan stops paging across rounds
**See:** ticker.md#merges-are-read-by-the-probe-from-the-moment-the-ticker-is-switched-on-and-contract-sections-come-from-the-diff-against-the-file-at-the-merge — 66053e8f-9e9b-447b-896d-be37f8007724 — as of 2026-12-12

`merged_requests` asks GitLab for `state=merged`, the target branch and `updated_after`,
`order_by=updated_at&sort=desc`. The reader takes the scan's lower bound and the switch-on
to their whole second, as GitHub's scan does, and a scan cut at its page bound goes on from
the next page in the next round.

**Reason:** the scan pages across rounds. Newest first, a merge request updated meanwhile
moves to the front, so later pages shift back and one entry is read twice, which the dedupe
key keeps to one item. Oldest first, an entry updated meanwhile moves to the end, and the
entries behind it shift forward onto a page already read: one not yet read is skipped, and
since its update is older than the round's start, the next interval never reads it either.

**Rejected alternative:** keeping card 2's oldest-first order: the skip above.

## A GitLab merge: a fork's branch links no card, and sections the hub cannot read are unknown

**Id:** 00812409-e888-4cb6-9214-9ff524618716
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-qqrdw7v42fzb (GitLab 6/8), 2026-12-12; contract `docs/api.md` §17.3 ("Linked cards", "Changed paths", "Contract sections"), §17.4.1 "The merge scan" and `head_repo`; the readings are the coder's where the contract is silent, listed as such in the PR; `hub/tests/test_gitlab_merge_scan.py` (`test_only_the_projects_own_branch_links_a_card_by_its_checkpoint`, `test_sections_the_hub_cannot_tell_are_unknown`, `test_a_diff_list_gitlab_does_not_give_is_truncated`)
**Revisit when:** the contract settles any of the readings below
**See:** probe.md#a-forks-merge-request-is-a-fork-even-when-the-projects-token-cannot-see-the-fork — 638beed7-0bb3-44d8-bda9-c55db13a9e28 — as of 2026-12-12

- A merge request whose source project is not the project's own (a fork, or no source
  named) has no head branch for §17.3's link by a checkpoint: a fork's branch of a name is
  another branch than the project's of that name. It is still linked by a report that
  names its iid.
- A contract file whose diff GitLab withholds (`too_large`, `collapsed`) or sends empty,
  and one whose merge request names no diff base (`diff_refs.base_sha`, read only for a
  merge that touches the contract), has its sections unknown; a raw file over 1 MiB too.
- A diff list GitLab does not give (a 404, as an older GitLab without the list answers) and
  an entry without a path make `paths_truncated` true; past 300 files the list is not read
  on.

**Reason:** every one of them errs to more reach, never less, as §17.3 does for a merge
the hub cannot see in full, and as §17.4.1 does for a fork's head (`mismatch`).

**Rejected alternatives:** a fork's source branch as the head, as GitHub's scan takes
`head.ref` whatever its repository: a card checkpointed on the project's branch of the same
name would be linked to a stranger's merge and its holder woken. The merge commit's first
parent as the base: no base for a squash or fast-forward merge. Deleted lines ignored
without a base (GitHub's reading when it has none): a section touched only by deletions
would name nobody.

**Added after the first review of PR #2619:** the file reads are bounded whatever the forge
answers. Every entry the forge returns counts toward the 300, one that names no path
included. On GitLab an empty page that names a next one ends the read, and at most
`gitlab.MAX_PAGES` (10) pages are asked for (`gitlab_probe.DIFF_PAGES`); each of these
leaves the list incomplete. Ten pages, not `300 / 100 + 1`, so that a proxy or an
instance setting that cuts GitLab's pages below the 100 asked for still reads all 300 paths
down to 30 a page; below that the merge is truncated and reaches more members. The same
ceiling bounds the head's statuses. GitHub's `forge.Forge.pull_files` counts every entry
the same way, so it asks for at most `cap / 100` pages (3): before, full pages of entries
that named no file kept it reading. The diff base is asked at most once per merge request,
and not at all for a merge without a merge sha or a file without a patch, whose sections
are unknown anyway. Rejected: `cap / 100 + 1` pages (a short page size would truncate a
list that is complete), no ceiling beside the count (pages of nothing that each name a
next one).

**Added after the third review of PR #2619:**
- **A GitLab list's completeness.** GitLab cuts a merge request's diffs at the instance's
  diff limits, which an admin may set below 300, and the pages then simply end. So a list
  that ends within the cap is whole only when the merge request's own `changes_count` is
  ASCII digits alone, equal to the entries seen. Missing, `N+` (GitLab's form for a count
  over its limit), another number or anything else leaves it incomplete.
- **How the count is read.** It costs one read of the merge request, only for a list that
  ended within the cap, since GitLab's list of merge requests does not carry the count.
  That read's `diff_refs.base_sha` is kept for `merge_base`, so a merge that touches the
  contract still reads the merge request once.
- **GitHub needs no such count.** Its files list is exact up to 3000 files, and the hub
  reads at most 300.
- **Signals not used.** The diff versions' `state` and the deprecated `/changes`
  `overflow` would each cost a read more, and say no more than `N+`.
- **The source of this reading.** GitLab's documentation could not be fetched in the
  session that wrote it. The reading rests on the API as the coder knows it.
- **Deleted lines with no base file.** When the file at the base is not there (a 404, or no
  base named), the sections of a patch that deletes lines are unknown, on GitHub as on
  GitLab. Leaving those lines out named fewer sections than the merge touched (a section
  replaced by another named only the new one). A patch that only adds lines (a new
  contract file) reads every changed line in the file at the merge, and its sections stay
  known.
- **An empty path.** An empty `filename` (GitHub) or `new_path` (GitLab) names no file, as
  a missing one does: it counts toward the cap and leaves the list incomplete.
- **A 404 on the merged list.** A 404 on GitLab's list of merged merge requests, on any page,
  is no answer (`ForgeUnavailableError`), never an empty list. The project read just before
  it answered, so the list's absence says nothing about merges. Taken as empty, the scan
  would move `scanned_until` past merges it never saw. A 200 with `[]` still moves it.
