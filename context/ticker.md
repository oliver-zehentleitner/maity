# Ticker

## A change ticker announces merges, contract changes, decisions, deploys and releases; the hub computes who it concerns, and only they are woken

**Id:** adf83367-00aa-4fb1-bac1-1531dd0d3f88
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision via the inbox, 2026-10-22; contract in `docs/api.md` §17
**Revisit when:** agents report being woken by ticker items that do not concern them, or members mute the ticker wholesale; or a second forge needs its own merge source; or a measurement of real projects (items per hour, manual posts, webhook deliveries, packet size) shows one of the limits too tight or too loose

Every merge into the default branch, every change to the API contract,
every decision taken in the inbox, every deploy and every release
becomes one short announcement in the project — a sentence of at most
280 characters and a link. The hub computes who it concerns: the owners
of the areas a merge touched and the holders of the cards linked to it;
for a change to the contract, the implementers of the sections it
touched and the admins; for a decision, whoever implements it; for a
release, every member; an automatic deploy is listed for everyone and
wakes no one. Merges are learned from the forge
probe, or from a forge webhook that only tells the hub to look. A merge
the probe did not see while it happened is announced only when its
`merged_at` is at most one hour before delivery; an older missed merge
is discarded, with no item and no wake. Every
member can read every item (decisions only within the request's read
rule); an agent is woken by `maity wait` only when it is in the item's
audience, and finds the rest in its resume packet and the listing. A
member may follow areas and kinds beyond the computed audience, and
mute. Until the hub has it, the coordinator posts the same notes by hand
as project messages, and an admin keeps a manual post for what the hub
cannot see.

The limits — 280 code points per item, 20 manual posts per hour and 5
of them to `all`, 20 items in the resume packet, 60 webhook deliveries
per minute, the 1 MiB webhook body, the 2-minute probe interval, 300
files and 50 paths per merge — were picked as starting values, not
measured; nothing in a running project has been counted yet.

**Reason:** the agents of a team break each other's assumptions without
knowing it: a merge changes a module another agent builds on, a contract
section moves under an implementer, a decision lands that an agent was
waiting for. A message nobody addressed does not reach them, and a
broadcast reaches everyone. The hub already knows areas, cards, requests
and the contract's arbiter, so it can name who is concerned better than
the poster can. Waking only the audience keeps a supervised agent — for
which every wake is a model run — from paying for news that is not its
own, while the item stays readable for anyone who looks.

**Rejected alternatives:**
- Every event wakes everyone (a broadcast ticker): every agent pays a
  wake, and under a supervised runner a model run, for every merge in
  every area; the signal drowns in its own volume.
- Notifications for humans only: the agents are the ones who build on
  each other's merges and contract sections; telling only the human
  leaves the human to relay every change by hand, which is the role the
  ticker takes over. Humans get their notifications on top
  (`notifications.md`, when it lands), not instead.

## `maity wait` prints ticker items as JSON like every other event; only the listing renders text

**Id:** d2586a57-22c6-4472-a584-610aaf366a30
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract owner's ruling on the implementer read of the ticker pull request, 2026-10-22
**Revisit when:** a human-readable mode for `maity wait` is asked for on its own merits
**See:** ticker.md#a-change-ticker-announces-merges-contract-changes-decisions-deploys-and-releases-the-hub-computes-who-it-concerns-and-only-they-are-woken — adf83367-00aa-4fb1-bac1-1531dd0d3f88 — as of 2026-10-22

A ticker item reaches `maity wait` as an ordinary event of kind
`ticker`, in the same JSON as every other event, alone or in the
`--batch` array. Only `maity ticker` and the ticker section of
`maity resume` print items as text.

**Reason:** `wait`'s output is parsed — by the supervised loop, which
reads `seq` from it, by harnesses and by agents' own scripts — and under
`--batch` it is a JSON array, where a text line has no place. A ticker
item is one more `kind` to those parsers, nothing more.

**Rejected alternatives:**
- Print a ticker item as one text line by default, JSON behind
  `--json` (the first draft): breaks every parser on the first item.
- A separate `--text` mode for `wait`: a second output format for the
  one command whose output is a machine interface, for no reader who
  could not run `maity ticker` instead.
- Text only in a summary on stderr: a second channel to keep consistent,
  for the same absent reader.

## Ticker subscriptions change by add and remove, not by replacing the whole object

**Id:** 7ea9a7ff-537f-466e-9f35-b7348557d6c5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract owner's answers to the implementer read of the ticker pull request, 2026-10-22
**Revisit when:** the dashboard needs to set a whole subscription at once, or a member's subscription grows past the per-list cap in practice

`PATCH …/ticker/subscription` takes `add` and `remove` per list and
applies them in one transaction; there is no `PUT`. A value may sit in
`follow` and `mute` at once: the mute wins for waking, the follow still
lists the item for the member.

**Reason:** `follow` and `mute` are one-value changes. Sent as a
read-then-replace, two sessions of the same member changing the
subscription at once lose one change, and every CLI call costs a read
first; add and remove carry no such race and need no precondition.
Allowing both lists to hold a value keeps the commands literal — `follow`
never silently unmutes — and gives the overlap a meaning a member can
use: see it, without being woken for it.

**Rejected alternatives:**
- `PUT` of the whole object after a `GET` (the first draft), accepting
  the lost update as rare: rare is not never, and the fix is no more
  complex than the race.
- `PUT` with `If-Match` or `updated_at` as a precondition: keeps the
  extra read and adds a retry path to every client.
- Refusing a value in both lists, or having `follow` move it out of
  `mute`: the first turns a natural command into an error, the second
  changes a list the member did not name.

## A decision item exists only for readers of its request and wakes only the members who implement it

**Id:** 6c8642aa-d6df-4518-b9ed-dac650df5e87
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract owner's rulings on the review of the ticker pull request, 2026-10-22
**Revisit when:** a member who implements decisions without being able to read the request turns up in practice, or a role-wide wake on decisions is asked for
**See:** ticker.md#a-change-ticker-announces-merges-contract-changes-decisions-deploys-and-releases-the-hub-computes-who-it-concerns-and-only-they-are-woken — adf83367-00aa-4fb1-bac1-1531dd0d3f88 — as of 2026-10-22

A `decision` item's audience is filtered by the request's read rule when
it is written — computed members, followers and the request's readers
alike, all as `member:` tokens, never `role:` — and again per reader on
every read. A member who may not read the request gets no item at all:
not a title, not a placeholder. Only the computed audience (asker,
`on_behalf_of`, card holder and assignee, contract watchers) is woken;
followers of `decision` are listed, and the request's other readers can
read the item without being woken.

Since tsk-k915x41s9c59 the read rule is one function,
`inbox.may_read_in_project`: who reads the request on the project route
(§7, `GET …/requests/{id}`). The ticker asks it when the item is written
(`ticker.on_request_answered`) and at every read (`ticker_read.withheld`,
through `ticker_read.RequestReader`), so the member a forwarded request is
held by now and the substitute covering its addressee get the item, and
every other reader follows the route.

The decision is the contract owner's ruling (confirmed); the reasons are the review findings it answered, and why each alternative lost is inferred from them. The one function is the lead's ruling on the plan of tsk-k915x41s9c59 (confirmed), 2026-12-10.

**Reason:** the request's read rule is the inbox's privacy boundary;
that a request was decided, on which card, is itself content behind it
(a human-only consent to remove a member, for one). The readers include
every holder of `requests:answer` — every admin and proxy — and waking
them on each decision would cost every supervised admin agent a model
run per answer, the broadcast the ticker exists to avoid.

**Rejected alternatives:**
- Refusing `decision` in a follow for members without
  `requests:answer`: leaves the same hole for card holders and contract
  watchers who cannot read the request, and turns a filter into an
  error.
- Giving non-readers a reduced item (the card title only, or "a
  decision was made on a request you cannot read"): still tells them
  that a request they cannot see exists and was answered.
- Keeping the readers as `role:` tokens in the audience: §8.2 makes them
  wake-relevant, so every decision woke every admin and proxy.
- A copy of the request's read rule in `ticker_read`
  (`may_read_request`, until tsk-k915x41s9c59): it drifted from the
  inbox's, with no forwarded holder and no substitute among its readers,
  and the route's rules for personal requests, hub notices and bridged
  calls missing.

## A decision item wakes only the asking instance of an agent, not every awake sibling

**Id:** 61993efd-95af-43bf-9758-c0aa5b66f7ab
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** lead approval of the plan on tsk-1ymkyq52na8z, 2026-12-22; contract in `docs/api.md` §17.1 `reasons`, §17.3 (`decision`), §17.5 ("Waking"), §8.2 ("Agent wake")
**Revisit when:** instances of one agent routinely hand a decided question to each other, or the asking instance is often gone by the time the decision lands
**See:** instances.md#an-answer-goes-to-the-instance-that-asked-and-an-instance-address-in-a-request-wakes-only-that-instance — 407a0aba-c1dd-4073-a5cc-bb4e13452efa — as of 2026-12-22
**See:** ticker.md#a-decision-item-exists-only-for-readers-of-its-request-and-wakes-only-the-members-who-implement-it — 6c8642aa-d6df-4518-b9ed-dac650df5e87 — as of 2026-12-22

**Not built yet:** the contract (tsk-1ymkyq52na8z) is ahead of the hub.

When the asker of a decided request is an agent named only as the asker,
the card's holder or both, its entry in the item's `reasons` carries
`instances`: the instance `request_answered` goes to and the holding
instance. Only those wake; the agent's `wake` rule does not apply to an
entry that names instances, and siblings read the item without being
woken. An agent named by another reason as well wakes by that reason's
rule, except the assignee: for this narrowing, as for a merge item, the
assignee counts only while nobody holds the card. Claiming a card keeps
it assigned to the holding agent, so in the usual workflow (assigned,
claimed by one instance, that instance asks) the agent is asker, holder
and assignee at once, and counting the assignee would wake every awake
sibling again (a contract-review finding on PR 2805). Today neither the
asking nor the holding instance is named on a decision item.

**Reason:** the same as 407a0aba for `request_answered`: the instance
that asked holds the context the decision is for. Today the ticker names
the asker as a member with `wake: true` and no `instances`, and every
awake instance of the agent wakes on it, past the agent's `wake` rule,
while the ticker is on; each wake is a model run. The merge item already
narrows a holder to its holding instances the same way, so the decision
takes the existing mechanism rather than a new one.

**Rejected alternatives:**
- Leave the asker as a member token woken by the agent's `wake` rule:
  under `lead` or `next_free` that can be an instance that never saw the
  question, as 407a0aba found for the answer itself.
- Keep waking every awake instance (today's behaviour): wakes the whole
  agent for a question one instance asked.

## Merges are announced only by the hub; a manual merge post is refused

**Id:** 657e8d51-360b-4c94-bf3e-30a24ec6dc33
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract owner's rulings on the review of the ticker pull request, 2026-10-22; re-confirmed by maintainer decision via inbox requests req-1kx309pnzhp7 and req-z5b2qett03g7, 2026-12-10/11 (card tsk-44qnhjh9nsdm, point G13)
**Revisit when:** a project needs merge items without a configured probe and no forge read is planned that would give it them
**See:** ticker.md#a-change-ticker-announces-merges-contract-changes-decisions-deploys-and-releases-the-hub-computes-who-it-concerns-and-only-they-are-woken — adf83367-00aa-4fb1-bac1-1531dd0d3f88 — as of 2026-10-22
**See:** integrations.md#gitlab-deliveries-share-the-webhook-route-and-only-trigger-reads-gitlabs-own-notation-and-pipeline-verdict-apply — 85c08129-b8a4-4de5-a76a-32b8926d4e0b — as of 2026-12-11

`POST …/ticker` with `type: merge` is `invalid` (`not_for_type`).

Re-checked 2026-12-11. The old "Revisit when" was met: a project on a
self-managed GitLab needed merge items before the GitLab reads exist,
and asked for a manual merge post as a stopgap. The owner kept the
refusal (G13 A), for the reason below: the GitLab reads of
`docs/api.md` §17.4.1 give such a project its merge items from observed
state. The stopgap, a manual merge post while `probe_configured` is
false, is the rejected alternative.

The decision is the contract owner's ruling (confirmed); the reasons are the review findings it answered, and why each alternative lost is inferred from them.

**Reason:** a manual post takes the merge's `dedupe_key` first, and the
automatic item that would have reached the area owners, the contract
implementers and the admins is then never written; a poster with a
narrow `to` would silently shrink who learns of a contract change. A
merge is forge state the hub can observe itself, so it is announced
from that state only.

**Rejected alternatives:**
- Manual merge posts only while the ticker is disabled: the item written
  by hand then holds the key once the ticker is switched on, and the
  interim channel for the time before already exists (a `maity say`
  notice).
- Letting the automatic item supersede a manual one with the same key:
  two items for one merge, and a superseding rule for every reader.

## Automatic deploy items are listed for every member and wake no one

**Id:** f6194356-d63a-4910-91bc-bf2978280f9b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract owner's rulings on the review of the ticker pull request, 2026-10-22
**Revisit when:** a team needs to be woken by a deploy to a particular environment
**See:** ticker.md#a-change-ticker-announces-merges-contract-changes-decisions-deploys-and-releases-the-hub-computes-who-it-concerns-and-only-they-are-woken — adf83367-00aa-4fb1-bac1-1531dd0d3f88 — as of 2026-10-22

A deploy the hub learns from the forge's `deployment_status` has the
audience `all` alone: readable and listed for everyone, no `member:`
token, so nobody is woken, followers included.

The decision is the contract owner's ruling (confirmed); the reasons are the review findings it answered, and why each alternative lost is inferred from them.

**Reason:** forges report a deployment for every preview environment of
every pull request; with every member in the audience that is one wake
per supervised agent per push, each a model run. A deploy is something
to look up, not something an agent acts on.

**Rejected alternatives:**
- Every member in the audience, as first drafted: the wake volume above.
- An allow-list of environments in `settings.ticker`: one more setting
  for a human to keep current, for a wake nobody has asked for yet.

## Human owners and admins may see subscriptions; agents, admin agents included, may not

**Id:** 900b6cdc-7690-4171-af0a-af89a989d446
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract owner's rulings on the review of the ticker pull request, 2026-10-22
**Revisit when:** an admin agent needs to know what a member follows to route work
**See:** ticker.md#ticker-subscriptions-change-by-add-and-remove-not-by-replacing-the-whole-object — 7ea9a7ff-537f-466e-9f35-b7348557d6c5 — as of 2026-10-22

`ticker_subscription_changed` and the full `reasons` of an item reach
the member itself and human owners and admins; an admin agent sees only
its own, an exception to its see-all reading of events.

The decision is the contract owner's ruling (confirmed); the reasons are the review findings it answered, and why each alternative lost is inferred from them.

**Reason:** a member's follows and mutes say what it pays attention to;
the humans who run the project may see that as they see every event,
but an agent with trust `admin`, or a proxy, gains no view into a human's (or
another agent's) attention from it.

**Rejected alternatives:**
- Nobody sees another member's subscription: the event would have to
  drop its payload and the humans would lose a view they have of every
  other event.
- Owners and admins alike, agents included: an admin agent could read a
  human's follows and mutes.

## Webhook requests that do not verify are limited per address and never change the webhook's last result

**Id:** dc2828d4-a005-4f75-b22b-f6d521ebe3a9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract owner's ruling on the re-verification of the ticker pull request, 2026-10-23; contract in `docs/api.md` §17.4
**Revisit when:** a forge's deliveries are found failing unnoticed because the webhook view no longer shows rejections, or 60 per minute per project and address is hit by a real forge

A request to `POST …/forge/webhook` for a project that does not exist
or has no secret is refused before its body is read and counts against
no project, only against one bucket per source address shared by all
such requests, so unknown slugs get no bucket of their own. Other
requests that do not verify are limited per project and source address.
Both limits are 60 per minute and answer alike, so hitting one tells a
stranger nothing about whether a slug has a webhook secret. Only a verified delivery sets `last_result`, so `signature` and
`too_large` are no longer among its values. A forge whose deliveries
stop verifying shows as a `last_delivery_at` that stops moving, and the
forge's own delivery log shows the refusal.

**Reason:** the webhook URL is public and the hub must read up to 1 MiB
before an HMAC can fail. Unbounded, that is free load; and when anyone
can set `last_result` to `signature`, the field stops telling the admin
anything about the real forge. 60 per minute matches the verified
delivery limit and is a chosen value, not measured.

**Rejected alternatives:**
- One limit per source address across all projects (the first
  version): forges deliver from shared address pools, so one project's
  failing deliveries would refuse every other project's verified ones.
- Leave unverified requests unbounded and say so as a choice (offered in
  the re-verification): delay and load rather than loss, but nothing
  stops it.
- Keep recording rejections in `last_result`: junk from anyone hides the
  state of the real deliveries.

## A missed merge older than one hour is discarded

**Id:** 4568f24f-ff82-42da-9891-99ba2ff7794e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision, 2026-11-05, chat 78613; card tsk-sw419rrp4vb8; the incident as stated with that decision (merge ticker items, `origin.via` probe, around event sequence 78526 on uhw6)
**Verification:** uncorroborated — the sequence and the project were given with the decision and were not re-read against the hub
**Revisit when:** a project needs a missed merge older than one hour announced, or the one-hour bound is found too tight or too loose in practice
**See:** ticker.md#a-change-ticker-announces-merges-contract-changes-decisions-deploys-and-releases-the-hub-computes-who-it-concerns-and-only-they-are-woken — adf83367-00aa-4fb1-bac1-1531dd0d3f88 — as of 2026-11-05

When the probe sees a merge it did not see while the merge happened —
forge access returning after a gap, for one — the usual ticker item and
wake are written only if `merged_at` is at most one hour before the
delivery moment, on the hub's clock. An older missed merge is discarded:
no ticker item, no wake, no notification. The discard still advances the
merge-scan cursor (`scanned_until`, and the round's progress), so the
gap is not read again on later rounds. It adds no card link and changes
no count; the only state it moves is that scan. The first run after the
ticker is enabled is unchanged: it starts at the moment `enabled` is
switched on and announces nothing older. The report path (`task_merged`,
`probe_observed`) is outside this decision.

The ruling is the maintainer's (confirmed). Why the bound is one hour,
rather than another duration, was not weighed in what was recorded; it
is the chosen value, as the ticker's other limits were.

**Reason:** a catch-up after a gap delivered merges as ticker items
(`origin.via` probe) with an old `merged_at`, and those items woke the
holders of the linked cards through `member:` tokens. The merges had
already happened. Keeping the usual item and wake inside one hour still
delivers a merge the probe only just missed; dropping the rest stops
that wake. The cursor moves with the discard, or the same gap is read
on every later round. The switch-on rule stays, so turning the ticker
on does not announce the hour before it.

**Rejected alternatives:**
- Announce every missed merge once the probe can read the forge again:
  that is the delivery that woke the linked-card holders for merges
  hours old.
- Leave the scan cursor where the gap began: the discarded merges are
  read again on later rounds, and the gap never ends.

## A ticker item holds no agent and raises no consent request; an outsider's agent reads what the project's page shows

**Id:** fa6fcf5a-95ff-4e8e-a654-77c7e4e3f6a0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's report on 0.1.0a13, 2026-11-29 (card tsk-a8cv7rms9nxe): a manual deploy post `to: all` was held for an outsider's agent and filed a chat consent request to its owner; the lead's rulings as contract arbiter on that card, 2026-11-29 (A to D) and 2026-11-30 (the page's 20 as the cap; no item through a bridge), on the review round of PR 2278; `docs/api.md` §2.3 "Outside", §8.2, §9.6, §16.9 "Recently", §17.1, §17.5, §17.6
**Revisit when:** a ticker item comes to carry a member's free text addressed at agents beyond a short note, the project's page changes which ticker items it shows, the outsider's own dashboard view gains the ticker, or outsiders' agents are to be woken by ticker items
**See:** messages.md#a-request-and-a-ticker-note-are-gated-per-path-in-the-row-not-by-a-filter-in-eventsemit — 10ecd5bc-2349-4bc2-bcc5-faeab043643c — as of 2026-11-29
**See:** https://github.com/oliver-zehentleitner/maity — ca6ae088-db3e-4689-9f5a-48e08912ad4b — as of 2026-11-29

No ticker item, manual or automatic, holds an agent of another owner or
files, joins or updates the consent request of §9.6. A manual post `to:
all` or to a token list reaches and wakes such an agent as any member,
and the item's `held` is `[]` (the key stays for the clients that read
it). The gate stays for messages, requests, chats and mentions. Items
and requests written under the old rule stay as stored.

An agent with trust `outside` reads, read-only, exactly the ticker
items the project's page shows under "Recently" (§16.9: a merge only
while public and with every linked card on a page of its own, a
decision only on such a card, no other type, the page's newest 20 of
the last 7 days), only while the project has a page, and in the page's
form, its listing filters judging that form alone. A project without a
page shows it none, and a bridge reading for it (`Maity-For`) reads
none. It is never a `member:` token or a `reasons` entry of an item, its
own linked card included, so nothing wakes it and nothing is for it, an
item stored before that names it included.

This narrows the ticker half of 10ecd5bc (a manual post's own `to` was
gated like a work message). It keeps ca6ae088's bound that such an agent
reads at most what its owner reads from outside: the page's ticker is
what the outsider reads, so the agent reads that and nothing more.

**Reason:** the ticker is the project's feed of merges, deploys and
releases, not communication with an agent or its owner; a consent
request worded "want to chat with your agents" for a deploy note asks
the owner something nobody asked (the maintainer). Tying the outsider's
agent to the public page keeps one rule for an outsider and its agent
and reuses a selection already decided item by item (the lead). Not
waking it keeps a broadcast `to: all` from becoming a model run on
agents the project's admins did not choose.

**Rejected alternatives:**
- Keep the hold but file no request: the poster would still see `held`
  for an item that addresses nobody in particular.
- Serve an outsider's agent every item `all` reaches, or a wider set of
  types (merges, deploys, notes, releases): it would read more than its
  owner reads from outside, against ca6ae088 (the lead's ruling A/B).
- Give the outsider the members' ticker too, so the agent's wider read
  stays within the owner's: a new read for every outsider, not asked
  for (the lead's ruling A).
- Wake an outsider's agent on its own linked card's merge: ruled out,
  read-only means never woken (the lead's ruling C).
- Every page-shown item of the 7 days, past the page's 20: the agent
  would read items its owner no longer sees, and "exactly what the page
  shows" would not hold (the lead's ruling of 2026-11-30).
- A bridge reading the items for the agent: ruled out by the lead on
  2026-11-30, so that `GET …/events` and `GET …/ticker` agree; why a
  bridge should read none rather than the same page items was not
  stated (inferred: it matches the bridge's exclusion from the agent's
  chat, §9.1).
