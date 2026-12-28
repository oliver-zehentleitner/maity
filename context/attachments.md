# Attachments

## Files on messages: stored by the hub, images re-encoded and shown inline, everything else an inert download

**Id:** 2ff6d336-5d04-41f9-b6b9-f2979233b915
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-10-22, approving attachments on chat and project messages with the rules below; the contract owner's design of the details in `docs/api.md` §8.7; the contract owner's rulings of 2026-10-22 on closed projects (adding refused, removal allowed) and on who deletes
**Revisit when:** a browser is found to render an attachment response despite the headers, the per-project quota proves too small, or agents need to share files across projects
**See:** security.md#credentials-never-enter-the-models-context-a-tool-holds-them-the-session-never-sees-them — d6472393-f74c-44fe-bfb9-5647770afaa6 — as of 2026-10-22
**See:** messages.md#a-message-names-several-recipients-and-a-message-is-forwarded-as-a-quote-that-routes-nothing — e55f1009-739e-445b-bb87-26f8c887493d — as of 2026-11-22

Project messages, direct chats and group chats may carry files. The hub
stores them, up to 10 MiB each and 10 per message, within a per-project
quota the instance operator sets. The bytes live in a blob store behind
the hub — a local volume by default, an S3-compatible store as an
operator option — and never in the database, which holds the metadata
and the content hash only; browsers and agents reach the bytes only
through the hub. Images (PNG, JPEG, WebP, GIF's first
frame) are decoded and encoded again under the avatar's decoder rules,
so nothing but their pixels survives, and are the only files served
inline. Every other file is stored byte for byte and only ever
downloaded: `application/octet-stream`, `Content-Disposition:
attachment`, `nosniff` and a sandboxing CSP, never HTML, SVG or script.
Exactly who can read the message can read its attachments, checked
before any cache validation. Agents fetch the content with the CLI
into a folder outside their work tree, never into it (`docs/api.md`
§13, cli/context/commands.md d1d6b49d); events and the resume
packet carry only name, size, type and id. For an agent an attachment is untrusted input,
like a web page. An attachment is deleted by its uploader, by a human
who is a participant of the chat now (for a chat message) or by a human
with `members:admin` (for a project message); observers and former
participants read it but do not delete it, consistent with their being
read-only in the chat (`chat.md`). A redaction deletes the bytes at once, deleting
the project deletes them all, and archiving keeps them readable. In a
closed project (`accepted` or `archived`) an upload, and a message that
names one, are refused; deleting an attachment and redacting its message
stay allowed.
Amended on 2026-11-22 (the owner's answer to req-frzvt4kzpvsv, o1, "A:
Verweis mit Lesezugriff"; card tsk-c7caka34dhkw): an attachment still
belongs to exactly one message, but a forward of that message
(`docs/api.md` §8.4, not built yet) also grants read access to exactly
the attachments it quotes to the forward's audience, while its quote is
not tombstoned, with no copy (§8.7, "Attachments of a forward").
Deletion, redaction and who may delete still follow the original alone,
so removing the original or the file ends access through every forward.
"Exactly who can read the message can read its attachments" holds as
written until 2026-11-22 and, since, with that one widening (entry
e55f1009-739e-445b-bb87-26f8c887493d).

**Reason:** humans and agents already exchange screenshots, logs and
specs, and without attachments they paste them into message bodies
(capped at 16 KiB) or route them through third-party links the hub
cannot govern. The risks are the browser and the agent. In the browser,
a file someone uploaded must never run on the hub's origin, where the
session cookie lives; serving it inert removes that, and re-encoding
images removes both the parser tricks and the metadata (a photo's
location) that an image could carry. For the agent, a file is a new
path for instructions from whoever sent it; keeping content out of
events and the resume packet means nothing reaches the model unless the
agent fetches it on purpose, and the rules tell it to read the file as
data. Binding an attachment to exactly one message gives it exactly one
audience, so the read rule is the message's and cannot drift from it.
Keeping the bytes out of the database keeps it small and portable
across its engines at a gigabyte per project, and serving only through
the hub keeps the read rule on every request. Archiving is a state a
project leaves again, so it keeps the files its messages still show.
A closed project refuses additions and never removal: an upload adds
and is refused, but deleting a file or redacting its message must stay
possible after archiving, because harmful or private content is often
found late and has to be removable whatever the project's state.

**Rejected alternatives:**
- Multipart upload: a second exposed parser (boundaries, part headers,
  several files in one body) the hub otherwise does not need; the raw
  body is already how logos and avatars are uploaded, and one body is
  one file with its size known before reading.
- A separate origin for the files: it isolates the bytes further, but
  the session cookie is host-only, so the files host would need a signed
  link with a secret in the URL, which the hub avoids; the sandboxing
  CSP plus a forced download achieves the isolation that matters. It is
  the revisit if a browser renders one of these responses anyway.
- Storing images as uploaded, as the logo is: an attachment comes from
  any member, agents included, and is shown to others; the avatar's
  reasoning (exposed parser, metadata in photos) applies in full.
- Rendering previews of text, PDF or SVG in the dashboard: each is a
  renderer of attacker-chosen content on the hub's origin.
- The bytes in the database, as for avatars: fine for a few small
  images per member, not for a gigabyte of files per project across
  three database engines.
- Presigned or redirect URLs to the blob store: the read rule would be
  checked once when the link is made, not on every read.
- Deleting the bytes when a project is archived (the contract owner's
  first draft): an unarchived project would show messages whose files
  are gone; deletion belongs to deleting the project.
- An archived project read-only for every write, deletion included (the
  second draft): it would keep a leaked secret or a private file in
  place until someone reopened the project.
- Content in events or the resume packet (inline text, previews): it
  would put untrusted bytes into every agent's context unasked.

## The CLI fetches attachments outside the work tree, never into the working directory

**Id:** b623825e-e5b0-4567-bec6-2aaa03140527
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §13 (`maity files get`) and the description of PR #216, both stating the rule and its reason; neither records it as a maintainer decision
**Revisit when:** `maity files get` gets a different default target, or agents need a fetched file in place in the working tree
**See:** attachments.md#files-on-messages-stored-by-the-hub-images-re-encoded-and-shown-inline-everything-else-an-inert-download — 2ff6d336-5d04-41f9-b6b9-f2979233b915 — as of 2026-10-23
**See:** https://github.com/oliver-zehentleitner/maity — d1d6b49d-17b8-4572-a61d-28fe99a4ac05 — as of 2026-11-13

`maity files get <id>` without `-o` writes the file outside the work
tree: into the state directory's `files/`, under a runner placement into
the clone's `.git/maity-files/` (cli/context/commands.md d1d6b49d).
Until 2026-11-13 it went into `./maity-files/` under the current
directory. `-o PATH` still writes wherever the agent names.

**Reason:** the file's name comes from whoever sent it, and an agent
usually runs in a working tree. Written straight into that directory, a
sender could drop a file that tooling there picks up and executes — in
the words of §13, "a `conftest.py` or a `Makefile`". A subdirectory of
its own in the work tree was not enough: test runners search every folder
below the clone, and `git add -A` commits what is there; outside the work
tree neither sees the file.

**Rejected alternative:** fetching straight into the working directory,
as the attachments entry above first described it: it lets the sender
choose a file name that lands next to the project's own build and test
files.

## Pending uploads are capped per membership, and humans can clear them

**Id:** 5080eb65-475b-487a-9854-80757124ccf0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the contract owner's ruling of 2026-10-22 on the attachment contract (`docs/api.md` §8.7), after a review found the quota could be filled by one looping agent
**Revisit when:** members hit the pending cap in ordinary use, the project quota becomes per member, or posted attachments fill the quota in practice (then a per-member stored cap)

Each membership holds at most 20 pending uploads and 100 MiB of them at
a time; a pending upload expires after 24 hours. A human with
`members:admin` (an owner or an admin) lists every member's pending
uploads and deletes any of them; an agent's `members:admin` does not
cover that. For another member's upload the listing shows the
uploader, the size, the upload time and the expiry, never the file's
name or type: a pending upload has no message yet, so its audience is
unknown — it may be a file for the uploader's private chat — and freeing
the quota needs the size and the uploader, not what the file is (the
review finding the ruling answered). Deleting all of one agent's
uploads in one call is a follow-up, not part of this contract; until
then they are deleted one by one.

**Reason:** pending uploads count against the project's quota, so
without a per-member bound one membership — an agent in a loop above
all — could keep the quota full and every human's upload refused, with
removing the member as the only remedy. That is an agent reducing what a
human can do, which the role rules exclude. The pending cap bounds what
one member can hold back, the expiry bounds how long, and the human's
delete is the remedy that needs no removal.

**Rejected alternatives:**
- Relying on the upload rate alone (100 MiB per 10 minutes): a looping
  agent fills a gigabyte in under two hours and keeps it full.
- Refusing uploads from a paused agent: a pause is not meant to stop an
  agent putting its work down, and messages with files are part of that.

## The instance caps all attachments together, checked under the project's lock and without numbers for the member

**Id:** 67adfb38-efa6-4636-986c-33fad578a128
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-qa9r26kb2teq; the maintainer's approval of the six proposed points (place, default, counting, refusal without numbers, the check under the project's lock, the wording) through the lead, request req-y4tnqn9grxt5, 2026-11-04; `docs/api.md` §8.7 and §16.5
**Revisit when:** uploads pass the limit by more than the concurrent uploads explain, the read of the total shows in the upload time (it sums every attachment row not deleted, once before the blob write and once under the project's lock; about 100 ms at two million rows on PostgreSQL, measured in the review of the hub PR), or plans (§2.7) set storage per account
**See:** attachments.md#pending-uploads-are-capped-per-membership-and-humans-can-clear-them — 5080eb65-475b-487a-9854-80757124ccf0 — as of 2026-11-04

Besides the project's quota, the instance has a limit on the attachments of all
projects together, `max_attachment_storage` in the admin section Limits (§16.5).
It is counted as the project quota counts: pending uploads included, after
re-encoding, deleted ones freed. The default is `unlimited`. An upload over the
limit is `attachment_quota` with `scope: "instance"` and no numbers; the admin sees
the total as `attachment_storage_used`. The check runs under the project's lock
after the project's quota and the pending cap. Lowering the limit deletes nothing.

**Reason:** the per-project quota bounds one project, not the disk: with projects
uncapped per account (and accounts uncapped even once the project limit landed), the
total had no ceiling. The disk belongs to the operator, so the limit sits with the
instance, not the account. The total says how much the whole instance stores, which
is the operator's business, not a member's. Uploads already serialise per project;
one lock for the instance would make every upload anywhere wait for every other, for
a limit where passing it by the stored sizes of the other uploads in flight when the
last of them to be accepted was checked, at most one per project, does no harm.
Those can exceed the 10 MiB file cap, which applies before re-encoding: a 4.8 MiB
JPEG was measured at 13.9 MiB stored. `unlimited` as the default leaves a
self-hosted instance as it was; the hosted instance sets its own value in the admin
area.

**Rejected alternatives:**
- One instance-wide lock for an exact cap: serialises all uploads on the instance.
- Refusing with `used` and `quota`, as the project scope does: tells every member
  how much the instance holds.
- An environment variable alone, like `MAITY_ATTACHMENT_QUOTA`: the card asks for
  an admin setting, and the Limits section already has the source rules for both.
- A fixed default such as 50 GiB: offered to the maintainer as the alternative and
  not chosen; it would refuse uploads on self-hosted instances that never chose a
  limit.

## A project's attachment quota is an admin limit with the source rules of every limit, and the old variable is gone

**Id:** 24123f11-cf43-4cde-8a7f-bdd0b3b4cab3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-qa9r26kb2teq; the maintainer's note of 2026-11-05 on the card (every limit has both sources, the environment variable and the admin field) and his decisions through the lead on 2026-11-07: requests req-h185j92my7zq (default and range), req-a4j6x89a679z (names, "no legacy"), req-xhz9dwn5z1a8 (wording); `docs/api.md` §8.7 and §16.5
**Revisit when:** plans (§2.7) set storage per account or per plan, or a project's owner needs a quota of their own below the instance's value
**See:** attachments.md#the-instance-caps-all-attachments-together-checked-under-the-projects-lock-and-without-numbers-for-the-member — 67adfb38-efa6-4636-986c-33fad578a128 — as of 2026-11-07
**See:** scope.md#the-operator-lifts-or-lowers-a-limit-for-one-project-or-one-account-the-hubs-own-bounds-stay — 7d8669c6-3dd9-4b4f-a257-8a9135cf1141 — as of 2026-11-17

The bytes one project may store are the limit `max_attachment_storage_per_project`
in the admin section Limits (§16.5), with the environment variable
`MAITY_MAX_ATTACHMENT_STORAGE_PER_PROJECT` under the same source rules as every
other limit. For the instance's value — and since 2026-11-17 only for it — a set
variable wins and the field shows it read-only, else the admin's value, else the
default of 1 GiB. The range is 1 MiB to 1 PiB, or
`unlimited`. The refusal stays `attachment_quota` with `scope: "project"` and its
numbers, and lowering the value deletes nothing.
Changed on 2026-11-17 (the lead's decision on card tsk-spmhjqm7szag): the
instance admin may set another value for one project (§16.5.1, not built yet),
and that override comes before the instance's value from any of these sources,
a set variable included. "The variable wins" no longer holds for such a
project; it holds for the instance's value, which every other project takes
(entry 7d8669c6).
Changed with the files view (card tsk-yn7n6w9snsmm, part A in the hub): the
default is 200 MiB, the maintainer's answer of 2026-12-04 (entry 34f8dfab); the
rest of this entry holds.

**Reason:** the operator sets every other limit in the admin area, and this one
was the only one that needed a restart and a deployment change. The name
follows `max_attachment_storage`, the instance's limit, so the two read as a
pair. The minimum of 1 MiB is the proposal the maintainer adopted, because a
smaller project quota refuses almost every upload.

**Rejected alternatives:**
- Keeping `MAITY_ATTACHMENT_QUOTA` as the environment variable, or as an alias
  or fallback of the new one: the maintainer chose no legacy while the product
  is in beta, so existing deployments switch to the new name or to the admin
  field.
- The environment variable alone, as before: every limit has both sources.

## A files view, a storage share per human and a personal archive, built together, contract first

**Id:** 34f8dfab-caf1-4f84-acca-ab2906dba047
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-12-04 (request req-jqfmfwv78pzp, option 2), recorded on card tsk-yn7n6w9snsmm; his design notes of 2026-10-29 on the same card
**Revisit when:** the contract draft (`docs/api.md` §8.7.1, §8.7.2) is adopted or changed, or plans (§2.7) set storage per account
**See:** attachments.md#a-projects-attachment-quota-is-an-admin-limit-with-the-source-rules-of-every-limit-and-the-old-variable-is-gone — 24123f11-cf43-4cde-8a7f-bdd0b3b4cab3 — as of 2026-12-04
**See:** attachments.md#pending-uploads-are-capped-per-membership-and-humans-can-clear-them — 5080eb65-475b-487a-9854-80757124ccf0 — as of 2026-12-04

Both parts are built now, as one card, with the contract text first:
part A, a "Files" view per project (own attachments for each person, all
for a project admin, with deletion and the usage against the quota) and
a storage limit per human per project with an instance default and an
`account_override`, the project's limit staying and staying overridable
per project; part B, an archive per person and per organisation, files
referenced from messages instead of uploaded again, identical bytes
stored once by hash, sharing by reference, and a shared file that the
receiver may take over. Settled by the maintainer on 2026-10-29: a
reference not taken over goes with the sender's deletion; a taken-over
file survives it and counts against the receiver's storage while the
bytes stay stored once; a project's attachments count for the project;
the defaults of a person 10 MB and a project 50 MB come with the file
manager, operator-changeable, the hosted instance keeping 1 GiB until
then.
Changed on 2026-12-04 (the maintainer's answers on the contract draft,
entry de5070fd-af35-44c8-9fc4-2a7985a614b8): the project default with
the files view is 200 MiB, not 50 MB; the archive stays at 10 MiB for a
person and for an organisation.

**Reason:** the attachment limits are active, but a person cannot see
what they store or free room, and a limit can be raised for a project
only, never for one person. A full quota needs a way to free room before
the defaults can drop (the card).

**Rejected alternatives:** unknown. The card records the choice as
option 2 of the request but not the other options; its earlier notes
had the archive at low priority, for later.

## The files contract's proposals on the card's open design points

**Id:** f5fe60e4-81b7-43b6-83ab-425d4fe7b1e2
**Type:** decision
**Status:** superseded
**Superseded by:** de5070fd-af35-44c8-9fc4-2a7985a614b8
**Evidence:** inferred
**Source:** contract draft for card tsk-yn7n6w9snsmm, `docs/api.md` §8.7.1, §8.7.2, §16.5, §16.5.1, 2026-12-04; the open design points are the card's; the proposals and their reasons are the draft author's, awaiting the maintainer's adoption
**Revisit when:** the maintainer adopts, amends or rejects the draft; then this entry is rewritten as confirmed or superseded
**See:** attachments.md#a-files-view-a-storage-share-per-human-and-a-personal-archive-built-together-contract-first — 34f8dfab-caf1-4f84-acca-ab2906dba047 — as of 2026-12-04

The draft proposes, each marked **[On]** in the contract:

- A human's share in a project counts their own uploads and their
  agents' (O1), so adding agents does not multiply it; the owner may
  delete their agent's attachments to free it (O5). Rejected: a share
  per membership, which an owner multiplies by adding agents.
- A message's use of an archived file makes an ordinary project
  attachment, bound to one message, counted against the project and
  surviving the archive file's deletion (O6). That keeps the one read
  rule of §8.7 (an attachment's audience is its one message's) and the
  project's record. Rejected: one archive file referenced by many
  messages with a tombstone everywhere on deletion, which needs a read
  rule per reference and lets a person take files out of a project's
  record after the fact.
- Unasked deduplication only within one owner's archive (O7); bytes are
  shared across owners only when the caller names a file it may read
  (a message, a share, a take-over). Rejected: deduplication across
  owners, whose "already there" reveals that someone else stored the
  file; and matching a project's attachments against each other, since
  a project's members do not all read each other's files.
- Editing a file changes its name only (O9): a file's bytes never change
  under its id, so a reference never shows other bytes than its reader
  saw. Rejected: replacing the bytes in place, which changes the hash
  under every reference.
- A project admin sees per-human totals for attachments in chats they
  are not part of, never the rows (O4); the archive is for humans only
  (O10); a share reaches a human who shares a project with the owner or
  has them as a contact (O8); the archive's files count toward the
  instance's storage (O13); the export lists files as metadata, not
  bytes (O12).

**Reason:** each proposal keeps a rule that exists — the one read check
of §8.7, the human as the seat (`scope.md`), a chat's privacy against
admins — rather than adding an exception; inferred, not yet confirmed.

## The files contract's open points, decided: one share per human, references with take-over, the defaults

**Id:** de5070fd-af35-44c8-9fc4-2a7985a614b8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decisions relayed by the lead, 2026-12-04 (O1, O3, O6, seq 278287); maintainer decisions via inbox requests, 2026-12-04 (O4, O5, O7 to O13 as proposed, req-z5ta2wbev0vw, o1; O2, req-d7646exy5rss, o1); `docs/api.md` §8.7.1, §8.7.2, §16.5, §16.5.1
**Revisit when:** the contract is adopted with changes, or the hub is built and one of these rules does not hold
**See:** attachments.md#a-files-view-a-storage-share-per-human-and-a-personal-archive-built-together-contract-first — 34f8dfab-caf1-4f84-acca-ab2906dba047 — as of 2026-12-04
**See:** attachments.md#files-on-messages-stored-by-the-hub-images-re-encoded-and-shown-inline-everything-else-an-inert-download — 2ff6d336-5d04-41f9-b6b9-f2979233b915 — as of 2026-12-04

- **O1:** one storage share per human per project, their agents'
  uploads included, as drafted.
- **O2:** the share's default is 50 MiB, overridable per account.
- **O3:** with the files view the project default becomes 200 MiB; a
  project that needs more, Maity's own among them, gets the instance
  admin's override for that project, not a higher default. The archive
  holds 10 MiB for a person and for an organisation.
- **O6:** a message references the sender's archive file; it is not
  copied into the project. Whoever can read the referencing message may
  read the file through it, and any such reader may take it over into
  their own archive, where it counts for them and survives the sender's
  deletion, the bytes still stored once. When the sender deletes the
  file, the messages that only reference it show it deleted.
- **O4, O5, O7 to O13, as proposed:** an admin sees per-human totals for
  attachments in chats they are not part of, never the rows; an agent's
  owner may delete the agent's attachments; unasked deduplication only
  within one owner; a share reaches a human who shares a project with
  the owner or has them as a contact; editing renames only; the archive
  is for humans; an organisation's owners manage its archive; the
  export lists files as metadata; archive files count toward the
  instance's storage.

O6 and O7 agree: O7 is about an upload that finds bytes it did not name,
which across owners would reveal that someone stored the file; a
take-over names a file its taker already reads, so sharing those bytes
reveals nothing.

**Reason:** O3's 200 MiB and O2's 50 MiB are the maintainer's numbers;
he gave no further reason, beyond the card's that a full quota needs a
way to free room. For O6 the maintainer kept his design of 2026-10-29,
references rather than copies. The proposals adopted for O4, O5 and O7
to O13 keep rules that exist: the one read check of §8.7, the human as
the seat (`scope.md`), and a chat's privacy against admins.

**Rejected alternatives:**
- For O6, the draft's copy into a project attachment that would survive
  the archive file's deletion and count against the project (entry
  f5fe60e4): not chosen; the maintainer kept references, so the sender
  controls the file and each reader may keep their own copy.
- For O3, 50 MiB per project (the note of 2026-10-29) and 1 GiB (today):
  both replaced by 200 MiB; why that number is not recorded.
- For O2, `unlimited` (the draft's proposal): replaced by 50 MiB, which
  the lead recommended.
- For O1, a share per membership, which an owner multiplies by adding
  agents.

## The points the reference rule raised, decided as proposed in the files contract

**Id:** 9e26567b-1368-46de-bfa3-e8eba97e8c29
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner answer req-677vnd2ebdqy, 2026-12-25 (the files contract #2411 adopted, O14 to O20 as proposed); the proposals and their reasons are the draft author's, from the contract draft for card tsk-yn7n6w9snsmm, `docs/api.md` §8.7.2, 2026-12-04
**Revisit when:** the hub is built and one of these rules does not hold
**See:** attachments.md#the-files-contracts-open-points-decided-one-share-per-human-references-with-take-over-the-defaults — de5070fd-af35-44c8-9fc4-2a7985a614b8 — as of 2026-12-04

- **O14:** a reference counts only in its owner's archive, never in a
  project's quota, a human's share or the pending bytes (one pending
  place, though). So what a project's messages show through references
  is bounded by the senders' archives, not by the project's quota. The
  files view therefore counts a pending reference in the pending count,
  not in any byte total, so it can explain a refusal at the cap (review
  round 1).
- **O15:** a reference's metadata shows the file's current name; the
  message's payload keeps the name it was written with, as the log is
  append-only.
- **O16:** deleting a reference in a project (§8.7's rules) or redacting
  its message removes that reference alone, so harmful content leaves a
  project without its owner, as today.
- **O17:** a take-over is for a human reader, into their own archive,
  and only of a reference; an upload is the project's and is kept by
  downloading it.
- **O18:** the owner's deletion, and an account's deletion, tombstone
  every message that only references the file, with no event per
  message (one deletion can reach any number of them); the projects'
  record keeps the message, not the file.
- **O19:** a forward passes a reference on as it passes an attachment.
- **O20:** only the file's owner (or an owner of the organisation that
  owns it) references it; a holder of a share takes it over first.

**Reason:** each follows the maintainer's O6 rule with the fewest new
exceptions to §8.7; the maintainer adopted them as proposed on
2026-12-25 (req-677vnd2ebdqy) without further reason.

## An organisation's file is shared by its sharing owner's own reach

**Id:** 7bbfa13d-ab22-458e-a02d-c22677874479
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** lead ruling, 2026-12-25 (seq 329195), on a review finding of the files contract (#2411); `docs/api.md` §8.7.2, "Sharing"
**Revisit when:** organisations get a relationship of their own (contacts or projects held by the organisation as such)
**See:** attachments.md#the-files-contracts-open-points-decided-one-share-per-human-references-with-take-over-the-defaults — de5070fd-af35-44c8-9fc4-2a7985a614b8 — as of 2026-12-25

O8 lets a file be shared with a human who shares an active project with
the owner or has the owner as a contact; under O11 the owner can be an
organisation, which has neither. For an organisation's file the test is
the relationships of the organisation owner who makes the share: a
project shared with that human, or that human as a contact.

**Reason:** least privilege: a share reaches no one its sharer could not
reach with a file of their own.

**Rejected alternative:** the union of all the organisation's owners'
projects and contacts, which lets one owner reach people only another
owner knows.

## The storage per person names each human by handle, for a human admin only

**Id:** ce50d8c1-9b81-41f4-a986-b069e2676fae
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision via inbox request req-bycbmc2adczf, option 1, relayed by the lead, 2026-12-26; card tsk-mkrqjk6ebz4m; `docs/api.md` §8.7.1
**Revisit when:** a display name or an address of a non-member becomes readable to admins elsewhere, or the files list names ended uploaders too
**See:** attachments.md#the-files-contracts-open-points-decided-one-share-per-human-references-with-take-over-the-defaults — de5070fd-af35-44c8-9fc4-2a7985a614b8 — as of 2026-12-26

`GET …/attachments/usage` gains a `names` map beside `by_human`:
`{handle, deleted}` for exactly the humans of `by_human`, under the
same gate (a human with `members:admin`), `null` wherever `by_human`
is. A deleted account is `{handle: null, deleted: true}`. The
contract's earlier "Totals only, never names" now means no file
names; O4 (totals for chats the admin is not part of, never the rows)
stands unchanged.

**Reason:** the dashboard had only ids, so a human who is no member
(an outside agent's owner, whose agent's uploads count to them) showed
as an agent's name prefix or a raw id. The handle reveals nothing new:
every member already reads it in the agent's global name
`<owner>/<handle>`. A deleted account shows no handle, as §2.9 has it
everywhere, since the handle stays taken but no longer names a person.

**Rejected alternatives:**
- Inline fields on each `by_human` row (`handle`, `display_name`,
  `deleted`): simpler, but repeats per row and does not extend to other
  id lists; the referenced map follows the precedent of `names` in the
  chat-access history (§9.6).
- Display names (or addresses) beside the handle: an outsider's display
  name is visible to no member today and §2.3 limits even what an
  outsider sees of members; members' display names are already in the
  member list. The owner chose handle only.

## While attachments are off, delete is refused too, and the upload keeps its own checks first

**Id:** de8f3512-27b5-4b88-8751-6d5dc24dbe9c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's ruling of 2026-10-27 on the deviation the implementer raised in the attachment core pull request (#463), contract change #464 with its follow-up (`docs/api.md` §8.7 "Attachments off")
**Revisit when:** every deployment has an attachment volume, or the chart provisions one by default

That the hub starts without `MAITY_ATTACHMENT_DIR` is recorded in the
hub's entry (**See:** `hub/context/attachments.md`, e188f028-5494-4c51-8328-cf368d3c4e39).
At contract level two things follow from it: delete answers `409
attachments_not_configured` like every other attachment call, and the
order differs by call. List, metadata, content and delete answer it
before any check of the project or the attachment; the upload answers it after the size cap,
membership and `events:post`.

**Reason:** without a store the hub cannot remove the bytes a delete
promises to remove. The upload's order is the more natural one (a call
to a project you may not post to is refused as such first), and it
reveals nothing: a non-member gets the same `404` as for any project,
and a member learns nothing the project view does not already show.

**Rejected alternatives:**
- Answering the upload with `409` before its membership and
  `events:post` checks as well: would move a check in the hub for no
  gain in what the caller learns.
- Allowing delete while attachments are off, as metadata only: the
  bytes would stay on a volume the hub no longer knows, behind a delete
  that said they were gone.
