# The account export

Why `GET /me/export` (`docs/api.md` §2.9, `maity_hub/export.py`) is built
the way it is.

## A created card shows the text as its creator wrote it

**Id:** 679e3238-26d0-47a2-979d-1e4807ba67b3
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §2.9 ("what is about the caller or written by them, and nothing that is only another person's"); implementation of the export

`cards_created` takes the title and body from the card's `created` history
entry (§6.15), redacted when that entry is redacted, and the card's current
title only as the title of the thing, while the caller may read the project.

**Rejected alternative:** the card's current `title` and `body`. Rejected
because another member may have edited them since, and their text would then
leave the hub in the creator's export as if it were the creator's.

**Consequence:** a card made before the history existed has no `created`
entry; its `as_created` is `null` rather than a guess.

## A person's chat verdicts: every one they gave is exported, and they stay with a deleted account

**Id:** 79c2a1d3-ed63-4550-ade1-2c1e186399c9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §2.9 (the export holds "what is about the caller or written by them"; the deletion keeps the projects' record), §9.7; the review lead's ruling on #1818 that verdicts belong in the export with no exception in the contract

`chat_verdicts` in the export lists each `chat_verdict` event the person
wrote: as a member, and as an owner reading a group chat along from outside
the project (found through the projects their agents are in). Each item has
its chat, the message's seq, the value and the sentence. A redacted one is
exported as redacted. The message is named by its seq and never by its text,
which is another person's. The `chat_verdict` table, the current verdict, is
not read for it. On account deletion the verdicts stay in the project, as the
chat messages they answer do.

**Reason:** a verdict and its sentence are written by the person, so §2.9
puts them in the export. Every change is written by them, not only the
current one, and the events hold every change, while the table holds only
the latest. A verdict is part of a chat's record, like a reply, so the
deletion keeps it like the person's messages. Someone who wants a sentence
gone redacts it first, which also clears the stored sentence.
That verdicts go into the export is the review lead's ruling. Exporting the
history, and keeping verdicts on deletion, are inferred from §2.9 and not
stated anywhere.

**Rejected alternatives:**
- Leaving verdicts out of the export, since §2.9's list did not name them:
  rejected in review, because the list is the rule's instances and not its
  limit.
- Exporting only the current verdicts from the table: it leaves out the
  sentences of earlier changes, which the person also wrote.
- Deleting a deleted account's verdicts: a chat's history would then lose
  answers that its messages keep.

## The export carries every record about the person and every text they wrote; a project's, an agent's or a runner's state stays out by name

**Id:** 49432eed-dc2b-4c6e-9d1b-a6081e87bcb3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision, 2026-12-05, on the contract proposal for §2.9 (tsk-ne6hk5m95dr4); the lead's rulings of the same day on the go request (the membership rule; "the account's own data, never another person's"); the schema test's list of tables the export skipped
**Revisit when:** a new table names a human and the schema test asks for a decision, or the account records start to hold a secret or another person's text
**See:** export.md#a-persons-chat-verdicts-every-one-they-gave-is-exported-and-they-stay-with-a-deleted-account — 79c2a1d3-ed63-4550-ade1-2c1e186399c9 — as of 2026-12-05

The export also carries the account's records (`account_records`, the
audit records of §18.1 with their data), the project invitations and the
agent joins the person issued (`invitations`, `join_links`: metadata and
the note or briefing they gave, picked column by column so that no token,
code or hash of one is ever read, and nothing of an invitee, neither the
address or handle nor who used it), every version of the souls of their
agent profiles (`soul_versions`) and of their preferences
(`preferences_versions`), and the memory entries they wrote as a human
member (`memory_entries`, text with project; a deleted one as its
tombstone, its reason only when they deleted it). Named as left out, each
with its reason in §2.9 and in `EXPORT_LEAVES_OUT`: a project's former
names (`project_alias`, the project's), a completed registration's record
(`account_registration`, its address already in the account), and an
agent instance's attachments, placements and runner attachments (the
agents' and runners' working state beyond what the profiles and runners
already give).

Two refinements on the same day keep another person's data and other
projects out of these sections. A record about another account
(`registration_pending`, which names the registrant) stays out whole, and
the `by` (an admin's handle or id) and `note` (an admin's text) keys of
the other records are dropped; the account's own sign-in address stays.
A preference version's `proposed_by`, and a record's project, request,
card or message references, are kept only where the account is an active
member of that project when exporting (the export's `readers`, the same
active memberships every title in the export is read through);
elsewhere `proposed_by` is its kind alone and the record keeps its type.
A `restricted_changed` record is the one exception to keeping the type:
it is exported only while the account reads the event it names (in the
set and on the event's private list, read through the bell's own
`RestrictedNotices`), and otherwise left out whole, out of the set, off
the list or out of the project alike.

A record's data is shown by an allow-list of keys per type
(`_RECORD_FIELDS` in `export.py`); a type or key not on it stays out.
Every stored key that is the account's own and no secret is on it, the
second factor's counters (`recovery_codes_left`, and the daily limit's
`day`, `unlocks`, `password_generation`) included, as the lead ruled.
The document is read in one transaction at REPEATABLE READ
(`db.snapshot`, the notifications' snapshot), so a record committed after
a membership ended cannot be judged by the membership read before it.

**Reason:** the schema test listed tables the export skipped only because
§2.9 did not name them, while the rule is "what is about the caller or
written by them". These records are about the account or are the
person's own text, so they belong in it; the left-out tables are someone
else's or working state, and naming them with a reason keeps the test
from treating the gap as an oversight.

**Rejected alternatives:**
- Keeping the tables out until §2.9 named them one by one: this is the
  reading the chat verdicts entry already rejected, the list being the
  rule's instances and not its limit.
- Exporting an invitation or a join row whole: it holds the hash of its
  token (and a join the hash of its code), which never leaves the hub.
- Exporting the memory entries a person only confirmed: the text is the
  proposing agent's.
- Exporting the records and invitations as stored: they would carry a
  registrant's id and handle, an admin's handle and note, and an
  invitee's address or handle, which are other people's data.
- Dropping every record with another person in it, rather than its
  fields: of the record types only `registration_pending` is about
  another account; for the rest, leaving out `by` and `note` keeps the
  person's own security history. Leaving the fields out was the simpler
  option.
- Keeping a `restricted_changed` record with its references stripped, as
  the other records are: even its type and time tell a member outside the
  set that a restricted text changed, which §6.4 tells only the set; the
  bell drops such a notice, so the export does too (review on the pull
  request).
- Dropping only the keys known to name another person (`by`, `note`)
  and passing the rest: a writer that adds a field later would add it to
  the export unseen. With seventeen record types and a handful of keys
  each, the allow-list is small, and an omission costs a field, not a
  leak (review on the pull request).
- The engine's READ COMMITTED for the export: each statement sees what
  is committed when it runs, so the memberships read first and the
  records read later could be of two moments.
- Past membership as the test for naming a project: an account that left
  a project no longer reads it, and the export's titles already follow
  current membership.

Not decided by this: `account_deletion` and `handle_alias` stay out under
the old reason ("not in §2.9's list"), though §2.9 names the aliases in
the account; the lead keeps them out of this change, and the aliases
have a card of their own.
