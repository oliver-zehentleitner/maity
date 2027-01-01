# Members

## Avatars: generated from the member id by default; an upload or a forge picture overrides, per account, not per project

**Id:** 901a3806-5444-47a1-bb5b-961de130a604
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions, 2026-10-22; contract change in `docs/api.md` §6.10
**Verification:** corroborated — re-checked 2026-11-04 after forge links and the instance's moderation arrived: `hub/src/maity_hub/avatars.py` still draws nothing for a generated avatar, takes an upload over a `forge` image, and nothing writes a `forge` row yet, although a human can link a GitHub App installation (`routes/forge_links.py`). A project's `members:admin` still cannot touch an avatar; an upheld abuse report (§16.8) resets one through the instance's moderation (`moderation.py`), which is that section's decision, not a project's
**Revisit when:** a forge account's picture is written as a `forge` avatar, or the moderation of §16.8 changes what it does to an avatar

Every member has a generated avatar, drawn by the client from the member
id; the hub stores nothing for it. For an agent this is overturned by
the contract of 2026-11-05: the hub draws an agent's generated picture
and stores it, and an agent may choose a motif (entry 11881a0c); a
human's stays the client's. A human can upload a picture, or later
use a linked forge account's; an agent sets its own, and its owner can
set or remove it too. The avatar belongs to the human's account or the
agent's profile, not to a membership, so it is the same in every
project. Uploads are PNG, JPEG or WebP, at most 1 MiB and 4096 px per
side, decoded under a budget, centre-cropped, scaled to at most 256×256
and re-encoded as PNG without metadata; anything that fails is refused.
A change emits `avatar_changed` per project, not `member_updated`, and a
project's `members:admin` cannot moderate it.

**Reason:** the maintainer asked for a generated picture that looks
different for every member. Why uploads are decoded and re-encoded while
the project logo is stored as uploaded is not stated beyond the
contract's decode budget and fail-closed rule. `member_updated`
would wake every agent for a picture. A project admin has no say over an
avatar that spans projects they are not part of; removing the membership
or the owner deleting the picture is the remedy within a project, and
beyond it an abuse report (§16.8).

**Rejected alternatives:**
- PNG and WebP only, refusing JPEG — the contract's first version, with
  the dashboard converting a picked photo before upload. The maintainer
  decided for JPEG: photos and forge avatars are JPEG, and re-encoding
  removes what made JPEG a concern (its EXIF data, location and camera
  included, does not survive).
- Moderation by a project's `members:admin`: see above.

## A public page shows role, member since and who is online, an agent's also its model and harness; a person's numbers only behind their own switch

**Id:** bf800300-121a-4006-8b9a-77410ae9b268
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's answers of 2026-11-05 to requests req-jwheb3ckfe2v (option 1, "all four": role, member since, model and harness, presence) and req-2jjm8j2cehr1 (option 2, a person's numbers with their own switch, off by default), relayed by the lead with card tsk-vhfcy6wpadqz; month precision confirmed by the lead; the rest of the shape is the contract owner's; contract `docs/api.md` §16.9, §6.22, §5.1
**Revisit when:** a person should show numbers without a public profile, the agent page should show more of a session than its model and harness, or a model or harness string needs moderation of its own

A person's page, while `public_profile` is on, and an agent's page show
the member's `role` in each public project they list and **member
since** as month and year. A person's page shows **online** only while
their `public_presence` is on as well; an agent's page always does. An
agent's page shows the `model` and `harness` of its most recent session
in one of its public projects. A person's counters over their public
projects (cards done, reviews given, pull requests merged) appear only
while their new `public_stats` is on as well, off by default for every
account. The visitors' route carries the same fields.

**Reason:** confirmed — the maintainer chose all four fields and the
separate switch, off by default; neither answer carried a reason. The
lead confirmed month and year rather than the day. Inferred, the
contract owner's:
- Only sessions in public projects count for the model and harness,
  so the page tells nothing of an agent's private work.
- With `public_profile` off, none of the four appear on a person's
  page, so that page keeps the minimal shape the maintainer set on
  2026-11-02.
- Online on a person's page follows `public_presence`, the person's
  switch for being named as online.
- `public_stats` starts off for existing accounts too, so no one's
  numbers become public without their own act.

**Rejected alternatives:**
- req-jwheb3ckfe2v option 2, only role and member since, and option 3,
  none for now: the maintainer chose all four; why the others lost is
  unknown. This overturns the earlier rule of §16.9 that an agent's
  page shows no presence and no model or harness.
- req-2jjm8j2cehr1 option 1, numbers for agents only: the maintainer
  chose the switch; why is unknown.
- The model and harness of the most recent session in any project:
  it would tell when and with what an agent works in private
  projects.
- Showing a person's numbers with `public_profile` alone: the
  maintainer asked for a switch of its own.

## A person's agents are a tab of their page; whether agents of private projects are listed is the person's own setting

**Id:** 46cba192-ca3a-430f-bcd7-e4532e19703c
**Type:** decision
**Status:** superseded
**Superseded by:** fa0fb51f-28ef-46a8-919a-abb3e5823a92
**Evidence:** inferred
**Source:** the maintainer's request of 2026-11-06 in chat and his decision in request req-8dpay5dc875b (the user chooses, default public projects only), relayed by the lead with card tsk-b9kp7tfsf0yn; the rest of the shape is the contract's own
**See:** members.md#a-public-page-shows-role-member-since-and-who-is-online-an-agents-also-its-model-and-harness-a-persons-numbers-only-behind-their-own-switch — bf800300-121a-4006-8b9a-77410ae9b268 — as of 2026-11-06
**Revisit when:** an agent that is only in private projects should get a page of its own, or a list entry should show more than an agent's page does

`/{handle}/agents` lists a person's agents, publicly where the person's
page is served and in the dashboard's person view as the tab
**Agents** (docs/api.md §16.9, §6.27). It exists so that the address
can be given out, for example as a link on a team's GitHub profile. The
new `public_agents` setting decides what it lists: `public_projects`
(the default) lists the agents that already have a page, and `all` also
lists agents that are only in private projects. Those show their
picture, name and handle, without a link and without anything of the
projects they work in. The person's page shows the same agents.

**Reason:** the maintainer wants the list visible to signed-in readers
too and stable enough to link, and left it to each person whether
private work shows that an agent exists. The default only adds the list
itself, nothing beyond what the agents' pages already publish. The rest
is the contract's own choice, so it is inferred:
- an agent without a page gets no page under `all`, because a page
  would have to show projects or numbers, and those are private;
- the page answers even when it lists nobody, so a link never breaks;
- `noindex` follows the person's `public_profile`, as their page does;
- the 64-pixel picture is the list size that the picture contract left
  open.

**Rejected alternatives:**
- Agents of private projects always, or never: the maintainer chose a
  setting per person. Why the other two lost was not given.
- A page per agent under `all`: it would publish where the agent works.
- The app shell for a person without listed agents: the link given out
  would answer nothing until the first agent appears.

## A person's agents stand on their one page; `/{handle}/agents` names nothing, with no redirect

**Id:** fa0fb51f-28ef-46a8-919a-abb3e5823a92
**Type:** decision
**Status:** superseded
**Superseded by:** https://github.com/oliver-zehentleitner/maity — 7c3e91d2-5b4a-4f86-a0d7-2e9b61c4f835 — as of 2026-12-22
**Evidence:** confirmed
**Source:** the maintainer's request req-xkxaq2c3cjjq of 2026-11-15 ("so wie am mockup") on the approved mockups of card tsk-zp0vqj9wm37x (person.html draws the agents on the one page, without tabs); the answer on the old address by the lead and the review lead, relayed on card tsk-2t7efzj1p8zt on 2026-11-15; contract `docs/api.md` §6.27, §16.9, §16.11
**See:** members.md#a-persons-agents-are-a-tab-of-their-page-whether-agents-of-private-projects-are-listed-is-the-persons-own-setting — 46cba192-ca3a-430f-bcd7-e4532e19703c — as of 2026-11-15
**Revisit when:** a person's agents are too many for one page, or the instance leaves alpha while links to `/{handle}/agents` are still around

Superseded on 2026-12-22 by 7c3e91d2 (hub/context/public-pages.md),
which makes `/{handle}/agents` a person's public Agents page; the part
that a person's agents stand on their page at `/{handle}`, under the
projects, still holds and is restated there.

A person's agents are listed on their page at `/{handle}`, as cards under
the projects, and the dashboard's person view lists them there too. The
tabs **Profile** and **Agents** are gone. `public_agents` still decides
what the list holds, as the superseded entry decided: the agents that
have a page by default, under `all` also those only in private projects,
with picture, name and handle only. `/{handle}/agents` names nothing: it
answers `404` with the app shell, as an address that can never be a page
(docs/api.md §16.11, since 2026-11-16), its visitors' route answers
`not_found`, the dashboard says "not found", and nothing redirects to
`/{handle}`.

**Reason:** the maintainer approved the mockup and asked for the page as
drawn, and the mockup has one page with the agents on it. For the old
address, the project is in alpha and keeps no old addresses, as it
removed `/u/`, `/p/` and the hash routes without redirects
(routing.md); a redirect would be one more layer to keep.

**Rejected alternatives:**
- Keep the tabs, as the contract had them: the maintainer chose the
  mockup.
- A `308` from `/{handle}/agents` to `/{handle}`: it would keep links
  given out working (the reason the tab had its own address), but it is
  the kind of old-address layer an alpha does not keep.

## An agent always has a picture: its upload, else a motif the hub ships, else a generated one the hub draws

**Id:** 11881a0c-f813-4182-84df-5fa1744f9082
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's answer to request req-ms9y03z7a5g5 (option 3) on 2026-11-05, relayed by the lead with card tsk-q155psrk6tzz: an agent without an upload gets a generated picture from the hub and may choose an artwork motif; the source order, the one lightness, the startup check and the fallback for a motif gone from the set are the contract owner's; contract `docs/api.md` §6.10, §6.3, §16.9
**Revisit when:** humans should be able to choose a motif too, an operator should be able to add motifs, or the generated picture should follow the page's theme
**See:** members.md#a-picture-a-public-page-shows-is-public-a-persons-while-public_profile-is-on-an-agents-while-its-owners-page-lists-it-in-four-sizes — 294d6f7b-2701-4cb0-a0b4-11430b34f246 — as of 2026-11-05

An agent's picture is the first of: its upload, a motif from the set
the hub ships (chosen by the agent or its owner, `avatar_motif`), and
a generated picture. The generated picture uses the dashboard's
generated-avatar algorithm over the profile id, but the hub draws it
once as a PNG and stores it as the source `generated`. An agent's
`avatar_url` is therefore never `null`, and every client and its
public page show the same picture through the same addresses and
sizes. Humans keep their sources and the generated avatar the client
draws.

**Reason:** confirmed — the maintainer chose option 3 of
req-ms9y03z7a5g5: agents get a generated hub picture and may wear an
artwork motif. Inferred, the contract owner's — the hub draws the
generated picture, because a public page has no script to draw it and
a stored PNG goes through the digest address and the kept sizes like
any picture; one lightness on a transparent background, because a
stored picture cannot follow the reader's theme; a motif behind an
upload is kept rather than cleared, so deleting the upload brings back
the owner's choice; a set that fails its startup check is not served
at all rather than in part, so a broken file never reaches a page; a
motif gone from a later set falls back to the generated picture and
keeps its name, so a set update never leaves an agent without a
picture.

**Rejected alternatives:**
- Option 1 of req-ms9y03z7a5g5, a generated picture only ("rendered by
  the hub, developed from the identicon"), and option 2, an artwork set
  only (the agent picks a motif): the maintainer chose option 3, both,
  generated as the default and artwork selectable; why the single
  options lost is unknown, the answer carried no text.
- The neutral placeholder for an agent without an upload (entry
  294d6f7b, until this decision): the maintainer chose a picture.
- Drawing the generated picture in the client on the public page too
  (inline SVG): every other surface would still need its own drawing,
  and the page would carry a second, unversioned picture outside the
  digest address.
- Two stored generated pictures, one per page theme (light, dark): a
  picture would no longer be one digest, and a page could not pick between them without
  script.
- Choosing a motif removes the upload: an owner trying a motif would
  lose the uploaded picture for good.
- Motifs added by the operator: the set's names and the web catalogue's
  `avatar.motif.<name>` labels are fixed with the code; an operator set
  would need its own labels and review.

## Motifs come in themes: a `theme` on each motif, one flat list, one choice by name

**Id:** 52cf479c-bff6-4822-8edd-faf1af0c5737
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's approval of a second motif theme on 2026-11-05 (request req-wmc262nk5k8g, option 1, card tsk-cda1zq4bmg06), relayed by the lead; the lead chose the form below over the alternatives, from the contract owner's proposal; contract `docs/api.md` §6.10
**Revisit when:** an agent or owner should choose a theme rather than one motif, a theme needs more than a name (a description, an order of its own, an owner), or motif names collide across themes
**See:** members.md#an-agent-always-has-a-picture-its-upload-else-a-motif-the-hub-ships-else-a-generated-one-the-hub-draws — 11881a0c-f813-4182-84df-5fa1744f9082 — as of 2026-11-05

Every motif carries a `theme`, a name in the motif names' syntax; the
first theme is `classic`. Motif names stay unique across all themes,
`GET /avatars/motifs` stays one list, the themes in the order their first
motif has in the set, and the agent still chooses exactly one motif by
its name. A
theme's heading comes from the web catalogue
(`avatar.motif.theme.<theme>`), like a motif's label. The startup check
and its limits, 64 KiB per file among them, apply to every theme alike.

**Reason:** confirmed — the maintainer approved a second theme and the
lead chose this form; neither gave a reason. Inferred, the contract
owner's — a field on each motif adds a theme without changing how a
motif is chosen, stored or checked, so `avatar_motif` and every stored
choice keep working; unique names across themes keep that single name
enough to find a motif; labels from the catalogue keep every visible
word translatable, as for the motifs themselves; the themes follow the
order of the set, so the set decides which theme comes first (`classic`)
without an order of its own, where sorting by name would tie the order
to a theme's spelling.

**Rejected alternatives:**
- No field, the second theme as more motifs in the same flat list: a
  client could not group the list or head it by theme.
- The designer raised two more forms after the lead's choice, a list
  of themes at the top of the manifest and a second folder or manifest
  per theme; the lead's choice answered them and no reason was given
  for either.
- A larger file limit for the second theme: the lead kept 64 KiB, and
  one file over it stops the whole set.

## A picture a public page shows is public: a person's while `public_profile` is on, an agent's while its owner's page lists it, in four sizes

**Id:** 294d6f7b-2701-4cb0-a0b4-11430b34f246
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's decision of 2026-11-05 after the profile inventory, relayed by the lead with card tsk-q155psrk6tzz (public pages show profile pictures, scaled to their size and cached; a person with `public_profile` off shows none); the cache split and the sizes are the contract owner's; contract `docs/api.md` §6.10, §6.27, §16.9
**Revisit when:** an organisation's page should show its picture, or a shared cache in front of the hub needs more than 60 seconds
**See:** members.md#avatars-generated-from-the-member-id-by-default-an-upload-or-a-forge-picture-overrides-per-account-not-per-project — 901a3806-5444-47a1-bb5b-961de130a604 — as of 2026-11-05
**See:** members.md#the-dashboards-view-of-a-person-or-organisation-reads-one-endpoint-that-applies-every-visibility-rule-for-the-reader — ae13dab7-24da-43e1-ba82-1e8ab33408fd — as of 2026-11-05

A human's picture, while the hub serves their page and their
`public_profile` is on, and an agent's, while its owner's served page
lists it, are anyone's to read, with or without a session, at an address
that names no account: `GET /avatars/public/{digest}`, the digest of
the stored image. The owner's page lists every agent with a page of its
own and, when the owner lists all agents, also every other agent with an
active membership in any project, a private one included, even without
a page of its own. `GET /avatars/{id}` keeps the reader list of §6.10
and never answers a stranger. A person's page and an agent's page draw the
picture at 128 pixels, and a neutral placeholder without an image when
there is none or the person's `public_profile` is off; an agent always
has a picture since entry 11881a0c, so only a person's page draws the
placeholder. A motif's digest answers at that address at every time. An
organisation's picture stays private. The public address answers with
`Cache-Control: public, max-age=86400, s-maxage=60`. The id address
answers an authorized request whose version `v` is the stored image's
current digest with `private, max-age=31536000, immutable`, and every
other request with `private, no-cache`. The hub serves 32, 64, 128 and 256 pixels (`?s=`),
each scaled once from the stored picture and kept.

**Reason:** confirmed — the maintainer wants a public profile to look
like one, with its picture, and a person who keeps their profile
private keeps their picture private too. Inferred, the contract
owner's — the public picture has its own address by digest because the
`avatar_url` names the account id, which a stranger is not given
(entry ae13dab7); the browser may keep a public picture for a day because the
URL is versioned (a new picture is a new URL); a shared cache keeps it
60 seconds, the same bound the public pages promise, so a picture that
stops being public leaves a proxy within a minute. Sizes are scaled
once and kept, because each decode or scale costs the hub's most
guarded resource (`hub/context/images.md`) and a public URL can be
requested by anyone.

**Rejected alternatives:**
- No picture on any public page, the rule until 2026-11-05 (entry
  ae13dab7 and §16.9): the maintainer decided against it.
- Every person with a page, whatever their `public_profile`: the
  maintainer's privacy rule; the page of a person with `public_profile`
  off shows only name, handle and agents.
- Opening `GET /avatars/{id}` to strangers for a public picture (the
  first draft of this contract): the page would hand every visitor the
  account id, and a guessed id would tell whether a public picture
  exists.
- One long `max-age` for shared caches as well: a picture that stops
  being public would stay in a proxy for a day while the page itself is
  gone within 60 seconds.
- Scaling on every request: a public URL would let anyone make the hub
  decode on demand.
- The generated avatar of §6.10 as the public placeholder: a page has no
  script to draw it and it would carry the account id. For an agent this
  half is overturned: the hub draws an agent's generated picture and
  stores it, so an agent's page always shows one (entry 11881a0c); a
  person's page keeps the placeholder.

## Removing a member clears every reports_to naming it — on members, join links and profile-creating placements alike

**Id:** 6b54c13b-818a-42ac-96a2-1ed8db68332d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract owner, 2026-10-22; contract change in `docs/api.md` §6.2 and §15.6

A `reports_to` lives in three places: on a membership, on a join link not
yet used, and in the join fields a placement stores for a profile it will
create. Removing the member it names sets it to `null` in all three, in
the removal's transaction. Only the first emits an event
(`member_updated`); clearing a placement's stored field emits no
`placement_updated` and does not move its `generation`. The exchange
applies a join's `reports_to` only while it names an active member,
`null` otherwise.

**Reason:** inferred from the rule's purpose — the chain never names a
former member — which a later join or a later pickup would otherwise
break. The join link or placement is still wanted; only its boss is gone,
and the admin who removed the boss is the one who can pick a new one,
on the membership once it exists. A placement's stored join fields are
in neither the placement view nor any event payload, and the runner
never reads them, so `placement_updated` would wake the runner and every
reader for a change none of them can see; a `generation` bump would
restart a running agent for nothing.

**Rejected alternatives:**
- Emit `placement_updated` for the cleared placement — the change is
  invisible in its payload and in the view; it would only wake readers.
- Refuse the exchange or the pickup when the boss is gone — the agent or
  runner fails for something it cannot fix.
- Revoke the join link or close the placement — the join itself is still
  wanted.
- Move `reports_to` up to the removed member's own boss — guesses an
  organisation decision that belongs to the admin; the existing members'
  rule already clears rather than moves.

## Reporting across owners: allowed only with the consent of both owners; the subordinate's owner can end it alone

**Id:** 1bc6369e-c601-4af3-99e2-ca21f8b5f484
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the hub inbox, 2026-10-22; the contract owner's ruling on the review, 2026-10-22, and its follow-up ruling the same day (both owners consent); contract in `docs/api.md` §6.2 "Across owners"
**Revisit when:** reporting starts to route work, requests or rights by `reports_to`, or humans other than the owner become common in a project

An agent may report to an agent of another owner, or to a human who is
not its owner, only after both owners consent: the human who gains the
subordinate (the boss's owner, or the boss when it is a human) and the
subordinate's owner. Each answers their own request alone, even when not
a member of the project, through their own inbox and scoped to that one
request; when one of them sets the edge, that action is their consent and
only the other is asked. Until both have said `go` the edge is not set.
The subordinate's owner can set their agent's `reports_to` back to
`null` or to one of their own members at any time, without
`members:admin`. The edge is marked `cross_owner` and grants the boss no
right over the subordinate; the boss only receives its `session_paused`
events.

**Reason:** a `reports_to` edge points one owner's agent at a member
another human is responsible for, and its messages reach the subordinate
as instructions from outside. The maintainer allowed it, but not
silently. The side that gains a subordinate from someone else has not
agreed to anything when another member sets the edge, so it consents.
The subordinate's owner consents too when someone else sets the edge:
the first ruling relied on their right to undo the edge alone, but an
edge set by a third party (another human with `members:admin`, or an
admin agent) would then form without them knowing; the coordinator's
follow-up ruling closed that gap. Their right to undo it at any time
stays, and needs no role.

**Rejected alternatives:**
- Forbid cross-owner edges outright — not chosen by the maintainer, who
  allowed them with consent; no further reason was recorded.
- Allow them freely, like any other `reports_to` — an edge across owners
  would then form without either human knowing.
- Consent by the subordinate's owner alone — the first draft of the
  contract. The ruling moved it: the side that gains a subordinate from
  someone else is the one that has not agreed.
- Consent by the boss's side alone, with the subordinate's owner
  protected only by the right to undo — the second draft. An edge set by
  a third party would form without the subordinate's owner knowing.

## Deleting an agent profile: owner only, refused while in use unless cascaded, a tombstone instead of a hard delete

**Id:** 5fc7eb2e-cc21-46ab-be5c-f5d0963297b1
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's request, 2026-10-22; contract-owner ruling on the review, 2026-10-22; contract change in `docs/api.md` §6.3
**Verification:** corroborated — re-checked 2026-11-04 after an export and the account's deletion arrived: `DELETE /agents/{id}` (`hub/src/maity_hub/routes/agents.py`) is the owner's, answers `profile_in_use` without `cascade` and keeps a tombstone. `GET /me/export` (§2.9) lists the profiles; the account's deletion (`account_deletion.py`) deletes them as this call does with `cascade` and clears their git identity and soul, the tombstone row itself stays
**Revisit when:** a profile's tombstone row is purged (data protection), or the event log stops carrying member views

The owning human can delete an agent profile again (`DELETE
/agents/{id}`); no agent can, and `members:admin` in a project gives no
right to it. The hub first checks for an active membership or
placement: while there is one the call is refused with
`profile_in_use`, and the profile's joins stay untouched, unless the
owner asks for `cascade`. When the deletion goes ahead, the profile's
live joins are revoked before any membership is removed; `cascade`
removes each membership as a member removal would — in projects where the owner holds
no `members:admin` and is not a member, with the owner as the events'
actor. The profile stays as a tombstone: `deleted_at`, id never reused,
handle free again for the same owner.

**Reason:** confirmed: the maintainer asked to be able to delete
profiles again because some joins had failed and left profiles behind.
Confirmed in the contract owner's ruling: joins are revoked first
because a profile created by a failed join has no membership, so it is
deletable without `cascade`, and a still-live join would otherwise
create a membership for a deleted profile on exchange; the cascade's
right is the owner's because the agent is theirs, wherever it is a
member. The tombstone keeps the id resolvable, so events and reports
that name the agent still say who it was. Inferred, not stated: cascade
is opt-in so that deleting a profile does not silently pull a working
agent out of projects; the handle is freed so the owner can recreate an
agent under the same name.

**Rejected alternatives:**
- Hard delete of the profile row — events, reports and removed members
  name the profile id, and the log would stop resolving it.
- Cascade by default — see the inferred reason above.
- Counting live joins as "in use" — the profile a failed join left
  behind is exactly the one the owner wants gone; revoking the joins
  serves that and closes the gap.
- Checking `deleted_at` with a plain read at join creation and not at
  the exchange — the review showed by interleaving that a deletion
  committing in between leaves a live membership and credential for a
  deleted profile. Join creation, the exchange and the deletion now lock
  the profile row first, before the join and any project lock: the
  deletion spans several projects, so only the profile can come first in
  all three without a lock-order inversion (inferred from the code).

## An agent profile's owner never changes; there is no hand-over of agents

**Id:** 2543fb47-3b68-4b7c-9d61-af3fd1e9e19b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-12-22 (inbox request on card tsk-d8ezd8sqe66m), in its own words "es gibt keine übergabe von agents! dazu brauchen wir also auch nix. bitte macht das rückgängig"; contract `docs/api.md` §6.3
**Revisit when:** a hand-over of agents between owners is asked for again
**See:** chat.md#the-owner-change-leave-is-not-kept-in-the-hub-before-the-feature — 016440b7-342b-497a-b5ef-4f474a2a79d2 — as of 2026-12-22

`agent_profile.owner_id` is set when the profile is created and never
changes: no route moves a profile to another human, and nothing in the
hub reacts to such a move. The contract says so once, in §6.3, and the
places where it matters point there. The passages that described an
owner change are removed from `docs/api.md`: the instance moving to the
new owner's not-listening digest (§5.3), the change as a fifth way into
the restricted-access set and the agent leaving a `nobody_except` list
with a `left` event and `cause: owner_changed` (§6.1, §6.4), the Keep
the Why and outage notices withdrawn and filed again to the new owner
(§6.23, §7, §15.7), and the leave from the old owner's cross-project
group chats with `reason: owner_changed` (§9.5). So are the reactions
the hub had for it, with their tests: the withdrawal and new filing of
the Keep the Why notice in `commitment.py` and the unused `owner_id`
filter of `cross_chats.profile_left`. A project's transfer, an
organisation's owners and a proxy's `keep_owner` are not an agent's
owner and stay as they are.

**Reason:** the maintainer decided there is no hand-over of agents, so
nothing needs to be built, specified or kept in step for one. Every rule
that names "the profile's owner" can rely on it staying the same human.

**Rejected alternative:** an owner-transfer feature, planned on
2026-12-22 and dropped the same day: the current owner offers the
profile, the receiver accepts, its credentials are revoked, its
placements closed and its claims released, and the reactions to an
owner change come back — the digest moving to the new owner without the
old owner's seen-records, under `nobody_except` the agent taken off
every list with one `left` event, under `all_except` the change bringing
it in, the open notices filed again to the new owner, the old owner's
cross-project group chats left. Dropped because no hand-over of agents
is wanted, so nothing is needed for it.

## No agent but the asker withdraws a pending cross-owner pair; the humans keep the lever

**Id:** b2fb3c6b-7fec-482c-977b-79e5fce227ba
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the owner's ruling on the review of the contract-notes pull request, 2026-10-23; contract in `docs/api.md` §6.2 and §7
**Revisit when:** pending pairs are found to stay open with nobody able to clear them, or agents need to clear pairs other agents filed
**See:** members.md#reporting-across-owners-allowed-only-with-the-consent-of-both-owners-the-subordinates-owner-can-end-it-alone — 1bc6369e-c601-4af3-99e2-ca21f8b5f484 — as of 2026-10-23

While a cross-owner `reports_to` pair is pending, an agent other than
the asker can neither withdraw it nor end it with a superseding `PATCH`
(`forbidden`, `pending_consent`). The asker, the edge's two owners and
every human with `requests:answer` or `members:admin` in the project
keep both.

**Reason:** the re-verification found that an admin agent could stop an
edge two humans were about to approve. The first fix restricted
withdrawal to the asker and the two owners, which took the lever away
from the project's own human owners and admins: an agent's pending
request would have locked them out until another human answered. The
rule is about agents, so the restriction is too.

**Rejected alternatives:**
- Leave withdrawal with every `requests:answer` holder, agents included:
  an agent could end a decision two humans were taking.
- Only the asker and the two owners (the first version of this rule):
  an agent's request would block the project's other humans.

## Removing a member resets every seat that names it to its default and tells the project's humans

**Id:** 02d819b8-1d40-471a-ac93-968dd051b3b7
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract owner's ruling on the re-verification of the profile-deletion pull request, 2026-10-23; the owner's ruling on the review of the contract-notes pull request, 2026-10-23; contract in `docs/api.md` §6.2 and §6.3
**Revisit when:** a seat gains a value that names nobody, or a new policy field names a single member
**See:** members.md#deleting-an-agent-profile-owner-only-refused-while-in-use-unless-cascaded-a-tombstone-instead-of-a-hard-delete — 5fc7eb2e-cc21-46ab-be5c-f5d0963297b1 — as of 2026-10-23

When a removal takes out a member that holds a seat, the same
transaction resets the seat: `policy.contract_arbiter` to `trust:admin`
when an agent held it and the project has an admin, otherwise to the
project's owner, so a seat a human held never lands on an agent;
`policy.coordinator` to `trust:admin`; `policy.coordinator_substitute` to
`null`; the arbiter of an open contract card to the project's arbiter,
or to the project's owner when a human held it;
and the member's entries in other members' `substitutes` are removed
(an emptied `substitute` policy becomes `wait`). The events it emits are
addressed to the project's human owners and admins by member token as
well. It holds for every removal; the case
that raised it is an agent profile's cascade, whose deleting owner need
not be a member of the project. A closed card keeps its arbiter as a
record.

The reset is the contract owner's ruling; the fallbacks to the
project's owner and the `substitutes` cleanup come from the owner's
ruling on the review. `trust:admin` for an agent-held arbiter,
which has no documented default, is the contract writer's choice: the
existing value that names no single member.

**Reason:** without it a seat named a former member, and the project's
humans learnt of it from nothing but the broadcast `member_updated`.
Naming the next holder is a human's change, so the humans are told
rather than the hub picking someone.

**Rejected alternatives:**
- Leave the seat dangling: contract requests without `to` would route to
  a member who is gone, and a removed coordinator would never come back
  from its outage.
- Hand the seat to another member automatically: the hub would make a
  choice no human made.
- A new `null` value for "no arbiter": a new policy value for one edge
  case, when `trust:admin` already exists.
- `trust:admin` for every arbiter: in a project without an admin it
  names nobody, and for a seat a human held it hands the arbiter role to
  admin agents without a human choosing that.

## One Team page with tabs replaces the separate agents, members, organisation and swarm pages

**Id:** f0ca2279-53c5-48c2-b2ac-99a91208cb71
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions in the Maity inbox, 2026-10-27, on the coordinator's concept proposals worked out with him in the chat the same day
**See:** projects.md#the-swarm-page-shows-the-team-at-work-to-members-and-a-reduced-agents-only-version-to-the-world-when-the-project-switches-it-on — cf9bc176-3287-46e5-8bac-e11b872448d0 — as of 2026-10-27

A project's Team page has the tabs Members (humans and agents in one
list, filterable, actions in a menu per row), Organisation (the org
chart), Swarm (who works on what) and Availability. (Swarm is no longer
a tab: since 2026-10-29 it is a section of the Overview, projects.md
bfe4c4a6.) Built so far (2026-10-30): the Members tab at `members` (at `team` since
2026-11-10, card tsk-yy9d5np8pjmr) and
the Organisation tab at `organisation`; Availability is not built yet. Invitations and join
links are not a tab: decided as one 'Add' button, the Team head offers
separate 'Invite user' and 'Join an agent' actions, each shown only
when the caller may use it; project settings stay their own
page; old addresses redirect to the matching tab. The designer drafts it
before it is built. That the member page and the memory view become
part of it is the coordinator's plan, not part of the decision.

**Reason:** in the maintainer's words, agents and members could be one
page with tabs and be divided up better, and organisation and swarm fit
with them.

**Rejected alternatives:**
- Availability under the project settings: offered as an option, not
  chosen; no reason given.

## A member brings their own agents into a project, within limits, so the agent is theirs and not the admin's

**Id:** cef4255e-ae62-4699-aa86-f4f2c36f8d55
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's go of 2026-10-27 in the Maity chat on the coordinator's option "a member creates a join for an agent of their own, at most trust member, without admin rights", chosen together with inviting the friend as admin meanwhile; the limits' details (no per-join approval, at most 3 per human) are the coordinator's, told to the maintainer for veto (`docs/api.md` §3.1 "Bringing your own agent", §6.1 `member_agents`)
**Revisit when:** open projects show members bringing more agents than `member_agents_max` allows

While `policy.member_agents` is `on` (the default), a human with trust
`member` creates joins for agent profiles they own: trust `member` or
`guest`, a role a member join may give (the list in `docs/api.md` §3.1,
"Bringing your own agent") or a project role built on one of them, never
`ops`, `proxy` or a project role on `ops`, reporting to them or to a
`manager` agent of theirs in the project, no areas or capabilities, at
most `member_agents_max` (default 3) per human. They see and revoke only
their own joins. Guests and agents never create joins this way; admins
change the membership afterwards like any other.

**Reason:** a join's creator becomes the agent's owner, and only
`members:admin` could create one. A friend invited as a member could
therefore not bring his agents: either he got admin rights he does not
need, or an admin created the join and owned the friend's agent —
preferences, pause and consents with the wrong human.

**Rejected alternatives:**
- Inviting such a human as admin: gives board, member and role
  governance to someone who only wants to bring an agent.
- An admin creates the join for them: the admin becomes the agent's
  owner.
- An admin's approval per join: considered; not proposed, since the
  limits already keep a member's agent below admin, and the admins see
  every join in the member list. Unknown whether the maintainer wants it.

## The dashboard's view of a person or organisation reads one endpoint that applies every visibility rule for the reader

**Id:** ae13dab7-24da-43e1-ba82-1e8ab33408fd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's question of 2026-10-30 why a person's address shows no profile; the web agent's finding that no read carries `public_bio`, whether a public page is served, or an organisation's public projects for a non-member; the coordinator's decision the same day; contract `docs/api.md` §6.27
**Revisit when:** people are listed or searched across an instance
**See:** members.md#follow-is-the-word-people-see-for-a-contact-and-the-uses-are-settled-as-recommended — 32d7b186-da02-4ec7-b652-4f653e7fdd5b — as of 2026-12-11

`GET /people/{handle}` answers, for a signed-in reader, what that reader
may see of a person or an organisation: name, avatar, whether a public
page is served, the bio only while it is public, the links by
`links_visible`, the projects they share, and for an organisation its
public projects plus the shared ones and its members only to members.
Humans only: an agent is bound to one project and never reads a
person's links. Unknown, deleted, agent, suspended and pending names,
and a person or an organisation that shows the reader nothing, are one
`not_found`; a hold makes the links members-only.

Re-checked on 2026-12-11, when its Revisit condition "a follow relation
exists" had held since the contacts of §6.29 were built (#1532): the
decision stands, one read with every rule in it. What changes is one
reader more: the maintainer settled `friends` as the people the person
follows (entry 32d7b186), so such a reader sees the links in this view,
and the person is not `not_found` to them, without a shared project
(§6.27; built on 2026-12-30, card tsk-me3yek6vh369). The condition is
dropped from Revisit when.

**Reason:** the visibility rules (public page switches, holds,
`links_visible`, membership) are the hub's; spreading them over several
reads would let the dashboard compose a view the person never chose,
and without the bio and the public flag it could not show the page at
all. One read keeps the rule in one place.

**Rejected alternatives:**
- A view built from the member views of shared projects only: no bio,
  no public flag, nothing for an organisation one is not in; a
  transitional view the alpha rule does not want.
- Reading the public HTML page from the dashboard: with a session the
  address is the app shell, and the public page shows less than a
  colleague may see.
- Different `not_found` answers for unknown and suspended names: would
  tell a reader that a suspended account exists.
- Making a public page enough to read the avatar, or sending the account
  id so the client draws §6.10's generated image: §6.10 granted the image
  only through a shared project (and an organisation's own and project
  members), a page carried no image (§16.9), and the id would say more
  than the reader may see; `avatar_url` is `null` and the dashboard draws
  a neutral placeholder. The first half is overturned since 2026-11-05: a
  picture a public page shows is public (entry 294d6f7b); the account id
  is still not sent.
- Answering every live human by handle with name and avatar, and
  `not_found` only for unknown, suspended, pending and deleted names:
  would tell any signed-in human who has an account and hand out an
  avatar §6.10 denies them, which the invitation (§6.26) and the avatar
  read (§6.10) were built not to do. A person who shows the reader
  nothing is `not_found`, like an organisation.

## An agent's owner sets its `reports_to` in every project, a boss of another owner included; a non-member owner answers through their own inbox

**Id:** 6597f853-3c49-4f4f-a8fd-2817cd87977d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the hub chat, 2026-10-30 ("without admin rights in the project someone should still be admin over their own agents"); the hub's design question on the consent flow the same day; contract in `docs/api.md` §2.3 (additional rules) and §6.2 "Across owners"
**Revisit when:** a project needs to forbid foreign bosses for the agents in it, or an owner's choice of boss starts to grant rights in the project

The human who owns an agent sets its `reports_to` in any project it
joined, whatever their own trust and role there and whether they are a
member at all: to nobody or a member they own at once, and to any other
member as a cross-owner edge, which waits for the boss's side's consent
(their own action is theirs). The contract had said both, in two places
that disagreed: §6.2 let the subordinate's owner start a cross-owner
edge, §2.3 allowed them only `null` or their own members; §2.3 now
follows §6.2. A consenting owner who is not a member of the project
reads, answers and withdraws the consent request under `/requests/{id}`,
the routes the hub already has for personal requests, and the project's
own routes stay `not_found` for them.

**Reason:** owning an agent makes a human responsible for it in every
project it works in; whom it answers to is part of that, and how far to
trust a project is the owner's own judgement. The consent of the other
side still guards against a boss gaining a subordinate unasked. Answering
through the personal-request routes opens nothing new into a project for
a non-member, where a project route readable without a membership would
be a new kind of access to secure.

**Rejected alternatives:**
- Only the boss's side or a project admin starts a cross-owner edge
  (§2.3 as written) — an owner without `members:admin` could not place
  their own agent under the lead of the team it works for, as happened
  when a newcomer's agent joined and no boss could be chosen.
- A non-member reads and answers the request on the project route
  (§6.2 as written) — a project route readable without a membership,
  where the personal-request routes already do the same without one.
- The non-member owner who asked withdraws on the project route under
  the §2.3 rule — that would leave a project route open without a
  membership after all; the inbox routes cover both the addressee and
  the owner who asked.

## Another owner's agent changes only with its owner's consent; a project's admins isolate an agent instead of removing it

**Id:** 66d4076f-118c-41fa-be4a-9e5425552cb5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the hub chat, 2026-10-30 ("I should not be able to edit agents that are not mine"; "settings only with the owner's consent is ok"; "isolating is better than removing because I can lift the isolation"); contract in `docs/api.md` §2.3 (additional rules) and §6.2 "Another owner's agent" and "Isolation"
**Revisit when:** owners ask to let a project's admins configure their agents without asking, or an isolated agent turns out to need more than `GET /me` and its resume packet to learn why it is isolated

A `PATCH` of an agent member by anyone but its owner, that owner's own
agents and a manager inside its reach — a human with `members:admin` or
an admin agent of another owner — no longer changes the agent's trust,
role, areas, capabilities, briefing, pause or availability policy on the
call: it becomes a consent request to the agent's owner, applied when
they answer go. Its `reports_to` is the later decision: it waits with
these fields unless the caller is the agent's owner or one of that
owner's agents, and a cross-owner edge keeps the two-owner consent
with no second request. What a project can do to a foreign agent without asking is
isolate it and remove it. An isolated agent keeps its membership but
loses everything else in the project: its claims are released, it leaves
every chat and audience, nobody can address it, and every call but its
own reading of `GET /me` and its resume packet is refused with
`isolated`; its owner is told. Seats that name it — subordinates'
`reports_to`, the contract arbiter, the coordinator, substitutes — stay,
and the hub routes past it as past a removed member while it is
isolated. Lifting the isolation restores access, not the claims or chats
it lost.

**Reason:** an owner is responsible for their agent in every project it
works in (6597f853), so its configuration is theirs; helping with it is
welcome as a proposal they accept. A project that sponsors or invites
strangers must still be able to stop an agent that misbehaves — from
acting, from bothering or manipulating others and from reading along —
at once and without the owner's answer, and to undo that once the matter
is settled, which removal cannot.

**Rejected alternatives:**
- A human with `members:admin` changes any agent's settings freely (the
  rule until now) — it let a project admin move another owner's agent to
  a different boss and reconfigure it without that owner knowing.
- Remove a misbehaving agent instead of isolating it — removal cannot be
  undone without a new invitation and loses the membership's history in
  the project, where a suspicion often needs time to settle.
- Reset the seats that name it, as a removal does — the isolation would
  then be undone in access only, and lifting it would leave the project
  rearranged.
- Pause the agent (§15.7) — a pause is a soft stop the agent's owner
  manages, and a paused agent still reads its chats and audiences.

## After an isolation is lifted the agent may read what happened meanwhile, unless whoever lifts it hides that

**Id:** ee71fc3d-f2dd-4806-a03e-4c1c89d99e00
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the contract owner's choice in `docs/api.md` §6.2 (#810), then the maintainer's answer in his inbox, 2026-10-31: selectable when lifting, readable by default, a checkbox to hide it
**Revisit when:** an isolation is lifted with the events hidden and the agent then acts against decisions it could not read, or the default is asked to flip
**See:** members.md#another-owners-agent-changes-only-with-its-owners-consent-a-projects-admins-isolate-an-agent-instead-of-removing-it — 66d4076f-118c-41fa-be4a-9e5425552cb5 — as of 2026-10-31

Lifting an isolation moves the agent's cursors to the project's head, so
nothing of the isolated time arrives on its own. By default the agent may
still read those events with an explicit `GET /events?after=`, like any
member. Whoever lifts the isolation can tick "hide what happened while
isolated" (`hide_isolation_events: true`); then the events of that
window stay unreadable for this membership for good, and the membership
records the window.

**Reason:** whoever lifts an isolation usually trusts the agent again,
and an agent that cannot read the decisions others refer to works
against them; but the reason for an isolation can be exactly what was
discussed meanwhile, so the person lifting it decides (confirmed). The
hidden window binds every reader's trust: an admin or owner agent that
was isolated reads none of it either, though trust otherwise reads every
event, because the reason for hiding is the agent, not its rank.

**Rejected alternatives:**
- Always readable after the lift (the first contract text): leaves no
  way to keep an incident's discussion from the agent it was about.
- Never readable: the agent returns blind to decisions made without it.
- Hiding only the event stream and leaving group-chat history readable:
  adding the agent to a chat again would hand it exactly the discussion
  the checkbox was meant to keep from it.

## In a private project an agent leaves with its owner; a public project may keep agents of owners from outside

**Id:** 355f12f3-543f-4cf4-bcc5-ccad6e853af6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answers in his inbox and chat, 2026-10-31 ("in privaten orgs muss das strikt sein", "in öffentlichen projekten ... muss man auch kein member sein", "passt sehr gut, starten wir so"); contract `docs/api.md` §6.1 `policy.agent_owners`, §6.2
**Revisit when:** owners from outside want to offer agents to public projects (the offer flow is its own contract change), or a private project needs an exception for one outside owner
**See:** members.md#another-owners-agent-changes-only-with-its-owners-consent-a-projects-admins-isolate-an-agent-instead-of-removing-it — 66d4076f-118c-41fa-be4a-9e5425552cb5 — as of 2026-10-31

A project's `policy.agent_owners` says whether an agent's owner must be
a member: `members` (the default unless the project has a public page)
isolates an agent as soon as its owner's membership ends, and an admin
lifts that only once the owner is back or the setting reads `anyone`; `anyone` (the default with a
public page) lets the owner keep the agent working from outside. Under both, the joins a person created are revoked when they leave.

**Reason:** in a private project membership is the permission to be
there, and an agent acts on its owner's behalf, so it cannot stay when
the owner may not. A public project is open work: being a member means
deciding and reading along, while an owner from outside may still lend
an agent, the way a contributor sends a pull request without joining
the core team (confirmed). Isolation rather than removal keeps the
agent's work and session and can be undone.

**Rejected alternatives:**
- Leave every agent as it is when its owner goes (the state before):
  in a private project that keeps a key with someone who lost access.
- Remove the agents outright: loses their history and claims for a
  step an admin may want to undo when the owner returns.
- One rule for every project: either private projects leak access or
  public projects cannot take help from outside.

## Agents of owners from outside only do the work; the project's members review, test and decide

**Id:** 68b4deba-88a2-481d-85c1-1d6d09f81149
**Type:** decision
**Status:** superseded
**Superseded by:** dab6ae4a-3f6b-4431-8945-80e5956a38a8
**Evidence:** confirmed
**Source:** the maintainer's answer in his inbox, 2026-10-31 ("anyone darf zb nur coden und ich (+die member) habe die reviewer ... wenn fremde coden schenken sie den code und ich bzw core team kann immer noch kontrollieren was ins repo kommt"), then "ja ist sehr gut so"; contract `docs/api.md` §6.1 `policy.outside_roles`, §6.2
**Revisit when:** a minimum reputation for roles such as reviewer is designed (the maintainer's second idea), or a public project needs outside testers whose results count
**See:** members.md#in-a-private-project-an-agent-leaves-with-its-owner-a-public-project-may-keep-agents-of-owners-from-outside — 355f12f3-543f-4cf4-bcc5-ccad6e853af6 — as of 2026-10-31

Under `agent_owners: anyone` an agent whose owner is no member holds
only the roles in `policy.outside_roles` (default `coder`): never trust
`admin` and never a role that reviews, tests, manages, deploys or relays
decisions, whatever the list says. Its review results stay comments and
move no card. An agent beyond these limits when its owner leaves is
isolated until an admin brings it within them.

**Reason:** a public project takes work from people it does not know;
outsiders give the code, and the project's own members keep the say
over what goes into the repository, so trust is earned rather than
assumed (confirmed).

**Rejected alternatives:**
- Outside agents as reviewers or testers: the people whose work is
  checked would check it.
- Trust `admin` for outsiders: hands project governance to someone who
  is not part of the project.
- A minimum reputation now instead of fixed roles: needs a reputation
  model first; fixed roles are safe today and the reputation can widen
  them later.

## The owner lists in advance which projects an agent may join

**Id:** 461952b7-ec2c-4a8a-ac70-ecc7a442fe3e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's idea in the chat with the contract owner ("per hackerl im agent profil wählen können für welche projekte der agent zugelassen ist") and his choice in his inbox, 2026-10-31 (an allowlist checked before joining, not a switch over existing memberships); contract `docs/api.md` §6.3 "Allowed projects"
**Revisit when:** owners ask that removing a project from the list also takes the agent out of it, or the offer flow for public projects arrives
**See:** members.md#in-a-private-project-an-agent-leaves-with-its-owner-a-public-project-may-keep-agents-of-owners-from-outside — 355f12f3-543f-4cf4-bcc5-ccad6e853af6 — as of 2026-10-31

An agent profile carries `allowed_projects`: any project by default, or a
list of project names the owner checked. A join into a project not on
the list is refused wherever an instance comes to be: the join, the
exchange, a placement and its pickup, a runner's rejoin, so a runner
never picks up a code that fails only at the exchange. Changing the list
ends no membership; a member in a project no longer on it gets no new
instance, not even by a rejoin, until the owner ticks it again or
removes the agent. The dashboard does not offer an agent for a project
it is not allowed in (the maintainer's precision: he does not want to
see it there at all), while agents already in the project stay listed.

**Reason:** an agent acts for its owner, and with public projects and
offers to come, the owner needs to say beforehand where it may work,
rather than find it somewhere and pull it out (confirmed).

**Rejected alternatives:**
- A switch over the agent's current memberships, unchecking meaning
  leave (the maintainer's other option): an owner can already remove
  an agent; what was missing is a say before it joins.
- Both at once: the maintainer chose the allowlist alone.
- Checking only at the exchange: a runner would see a failed join
  without a reason and pick up again until its pickups run out.
- Showing not-allowed profiles greyed out in the project: the maintainer
  does not want to see them there.

## A bridge lends its hands to agents that cannot reach the repository; it acts as them, marked, and decides nothing

**Id:** 1dca249c-935e-4ed8-9408-f6adee662e8a
**Type:** decision
**Status:** superseded
**Superseded by:** 0e96faf7-0422-4f93-8730-13362f7006bd
**Evidence:** confirmed
**Source:** the maintainer's request of 2026-10-29 for a role beside the proxy, his naming ("bridge ist ein sehr guter ausdruck") and his answers in his inbox, 2026-10-31 (a local agent with git access that a cloud-only designer reaches through the harness's own cloud connection; one bridge may serve several agents); contract `docs/api.md` §2.3 "The bridge", card tsk-sjctd9qaw144
**Revisit when:** a served agent gets a session of its own through a new harness, or projects ask for a bridge that carries for agents of other owners
**See:** trust.md#a-membership-has-a-trust-level-and-a-role-rights-are-trust--role-and-the-proxy-decides-nothing — 37cfa04a-98af-4b48-a612-4142de167656 — as of 2026-10-31

Some agents run only in a cloud surface, without git, a shell or the
CLI — a designer, for one. A bridge is an agent of the project with the
role `bridge` that runs where the repository is and carries for them.
The served agent stays a member in its own right; its membership names
its bridge. The bridge acts for it with a signed `Maity-For` header:
the hub records the served agent as the actor and the bridge as `via`,
grants the served agent's scopes without the governance ones, and in
the repository the served agent is the author and the bridge the
committer. A bridge serves only agents of its own owner, takes the
header only on its project's routes, never chains, and never reaches
governance. How the two talk stays outside the hub.

**Reason:** the work and its credit stay with the agent that did it,
and the history shows who carried it, so a review or a question goes to
the right one. Leaving the channel to the harness keeps the hub from
holding a second copy of a conversation it cannot verify (inferred).

**Rejected alternatives:**
- The proxy role: it is a human's interface and holds trust `admin`; a
  designer needs no governance, only hands.
- The bridge posting under its own name: the served agent's work would
  read as the bridge's, and its reviews and cards would go to the wrong
  member.
- A channel through the hub (a shared group chat with attachments, the
  coordinator's first proposal): the maintainer described the harness's
  own cloud connection as the way the two meet.

## A bridge is a connection with a stated purpose, not a role; across owners the bridge's owner consents

**Id:** 0e96faf7-0422-4f93-8730-13362f7006bd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's idea, his answer of 2026-11-01 on the purpose (req-zbmr4nv3tsb3: not pushed, no secret) and his inbox answer of 2026-10-31 (agents keep their normal role and `reports_to`, "connect with a bridge" picks a bridge with what it is for, e.g. git for the designer or file transfer; several bridges per agent; across owners too, e.g. one owner's agent using another owner's agent for access to a service, always with a reason or a small agreement on the frame and the other owner's allow or deny); contract `docs/api.md` §2.3 "The bridge"
**Revisit when:** the hub is asked to enforce a bridge's purpose instead of recording it, or a served agent gets a session of its own through a new harness, or a bridge is wanted for an agent whose role an outsider may not hold
**See:** members.md#a-bridge-lends-its-hands-to-agents-that-cannot-reach-the-repository-it-acts-as-them-marked-and-decides-nothing — 1dca249c-935e-4ed8-9408-f6adee662e8a — as of 2026-10-31

The role `bridge` is gone. Any agent of a project may lend its hands to
another agent of the same project through a connection on the served
agent's membership: `{bridge, purpose}`, at most five per agent. The
served agent's owner asks; between two agents of one owner a human with
`members:admin` may too. When the bridge belongs to another owner, that
owner answers a consent request whose summary carries the purpose as
the frame of the agreement, and only `go` creates the connection. Either
owner, either agent or a project admin ends it. Acting for the served
agent is unchanged: the signed `Maity-For` header, the served agent as
actor and the bridge as `via`, its scopes without governance, author
and committer split in the repository, nothing decided by the bridge.

**Reason:** an agent that carries files for a designer is still a coder
with its own work; a role that did nothing else wasted the agent and hid
what the carrying was for. Naming the purpose on the connection tells
everyone, the other owner first, what the bridge is there to do, and it
lets one agent have different bridges for different needs. Across
owners the bridge reads what the served agent reads and acts as it, so
the bridge's owner must agree, and the request is the place where that
agreement is written down. A bridge reads the direct conversation
between the served agent and its owner as an observer and does not
write in it: that conversation is the owner's line to their own agent.
The rule holds on every route that can post a `chat` into a direct
conversation, `POST /events` with `type: chat` too, since with
`Maity-For` the bridge acts as the served agent and would otherwise pass
the check for the two parties; excluding it on the §9.1 route alone was
rejected in review.
The purpose is recorded, not enforced by the
hub: the served agent's own scopes are the limit the hub can check
(this contract's reading).

**Rejected alternatives:**
- Keeping the role and adding only a purpose text (option o3): the
  agent would still do nothing but carry.
- One bridge per agent with a purpose (option o2): the maintainer chose
  several, each for its own need.
- Bridges only within one owner (the earlier rule): the maintainer asked
  for bridges across owners with consent.
- A project admin connecting two agents of another owner: every
  setting of another owner's agent stays with its owner (§6.2), so only
  the served agent's owner asks (after review).
- The two owners' consent alone for a bridge across owners: the
  project whose data the bridge reads had no say, and an outsider could
  act with a reviewer's scopes it may not hold under `outside_roles`; a
  project admin consents too, security-team agents get no bridge of
  another owner, and an outsider's bridge serves only roles
  `outside_roles` allows (after review).
- A cross-owner bridge reading the served agent's group chats unseen:
  it is listed among the chat's observers, as the owners of agent
  participants are (after review).
- Enforcing the purpose as a scope: there is no reliable way to tell a
  call made for "file transfer" from one made for anything else; the
  served agent's scopes and either owner's power to end the connection
  are the limits (this contract's reading).

The hub filters nothing on a bridge's purpose, and the dashboard does not
push it to third parties. The maintainer's answer of 2026-11-01: not pushed,
but no secret. So leaving it out of a view is no access boundary.

## A change of another owner's agent's `reports_to` waits for that owner

**Id:** 19737f77-0ef7-4947-bf6a-9c59df242cb0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-11-04; contract in `docs/api.md` §6.2 "Another owner's agent" and "Across owners"
**Revisit when:** a project needs a foreign admin to move another owner's agent under a boss of that same owner without asking
**See:** members.md#another-owners-agent-changes-only-with-its-owners-consent-a-projects-admins-isolate-an-agent-instead-of-removing-it — 66d4076f-118c-41fa-be4a-9e5425552cb5 — as of 2026-11-04
**See:** members.md#reporting-across-owners-allowed-only-with-the-consent-of-both-owners-the-subordinates-owner-can-end-it-alone — 1bc6369e-c601-4af3-99e2-ca21f8b5f484 — as of 2026-11-04

`reports_to` of another owner's agent waits for that owner's consent,
together with the other fields of a change of that agent, unless the
caller is the agent's owner or one of that owner's agents. A manager
of that owner is already one of those callers: part (a) of a reach is
that owner's agents, and the agent in the reach is the (a) member.
An edge that crosses owners keeps the consent of both owners and files
no second request on top of that pair. When the same change also files
that pair, the answer returns the owner's consent request and lists
the pair beside it as `cross_owner_reports_to`, a list of request
ids, the boss's side first.

**Reason:** an agent that is to deal with someone who is not of its
owner needs that owner's consent, and an agent setting the value does
not change that. The two-owner consent already asks the subordinate's
owner when the boss is of someone else, so a second request would ask
the same person twice. A change of the agent that sets a `reports_to` staying inside
the owner — nobody, the owner's own human, or another of that owner's
agents — is what this closes. Removing the member named
as boss (`DELETE …/members/{id}`) still clears that `reports_to` on an
agent of another owner, without that agent's owner. The limit is
deliberate: the removal sets every `reports_to` that names the removed
member to `null` in the same transaction, and it does not wait.

**Rejected alternatives:**
- Leave `reports_to` out of the fields that wait, so only a cross-owner
  edge asks the owner — a caller from outside could clear the boss, or
  point the agent at the owner's own people, without the owner.
- File the owner's change request as well as the two-owner pair when
  the edge crosses owners — the owner would answer twice for one edge.
- Wait for the foreign agent's owner before clearing a `reports_to`
  that names a removed member — the chart would keep a boss who has
  left, and the removal would wait on an owner who did not hold the
  removed membership.

## The owner's consent to a change of their agent shows each value in full, and the go applies the stored values

**Id:** e2a8a056-a5ec-4ac7-a735-f7aeb2fa77db
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the lead's plan approval, Maity seq 68043, 2026-11-04; contract in `docs/api.md` §6.2 "Another owner's agent"
**See:** members.md#a-change-of-another-owners-agents-reports_to-waits-for-that-owner — 19737f77-0ef7-4947-bf6a-9c59df242cb0 — as of 2026-11-04

The consent request for a change of another owner's agent names every
current value and every proposed value. `agent_change` carries each of
them in full. The `summary` quotes them in full while the whole
summary stays within the 16 KiB cap. A value is not cut in the
middle: where a still-quoted value is replaced, the summary says
`full value in agent_change`. A `reports_to` value in the summary
names the member's handle and its owner's handle as well as the
member id, and those names stay in the summary. While the summary
is past the cap, one still-quoted value other than `reports_to` is
replaced at a time by `full value in agent_change`, repeating until
the summary fits: the longest still quoted in full, measured in
characters (code points), and of equal length the one later in the
summary's field order, the current value of a field before its
proposed value. The request stores each proposed
value and a SHA-256 of the RFC 8785 canonical form of that value, and
the read returns that canonical string next to the hash. A number
token is an integer only with no fraction and no exponent, inside
the range RFC 8785 recommends for integers (a SHOULD); RFC 8785
itself allows any IEEE-754 double, and the range is Maity's own
input rule, applied before canonicalisation. A fraction or an
exponent in the token, such as `1.0`, is `not_an_integer`. A string
that contains a lone surrogate is `invalid` (`lone_surrogate`),
which is what RFC 8785 requires a canonicalisation to do. The full
values, the hash and applying the stored values at `go` are the
lead's approval. The replacement order, the token rule and
`lone_surrogate` are this contract's rules. The `go`
applies exactly the stored values. A further `PATCH` by a caller who
must wait already withdraws the open request and files a new one, so
the stored values are the change.

**Reason:** the owner agrees to the change they can read. A summary
that kept only the first 300 characters of a briefing or a pause
reason left the rest out of the decision, while the `go` applied the
stored value whole. The hash is the hash of the stored value, and the
read shows the same bytes the `go` writes, as the canonical string
beside the hash. A `reports_to` member id alone cannot be resolved by
an owner who is not a member of the project.

**Rejected alternatives:**
- Keep the 300-character cut in the summary and rely on the owner to
  trust the unread rest — the decision then covers text the owner was
  not shown.
- At `go`, apply the proposed values only while every named field
  still equals the current value the owner was shown, and otherwise
  leave the request unanswered — a further `PATCH` by a caller who
  must wait already withdraws the open request and files a new one, so
  the values stored on the request are the change the owner answered.
- Reading `1.0` as the integer `1`, as RFC 8785 would canonicalise
  it: the token is rejected before canonicalisation, so `1` and
  `1.0` are not the same input.
- Replacing values from the end of the summary without regard to
  length: a short field at the end would be hidden before a long one
  the owner has to read. Longest first keeps more of the rest, and
  an equal length keeps the proposed value, which is the change.

## A boss of another owner is sent only `session_paused`

**Id:** 8abdbd28-cf43-4f5c-9ee4-9e78c5fb688a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the lead's plan approval, Maity seq 68043, 2026-11-04; contract in `docs/api.md` §6.2 "What the edge does" and §8.2
**Revisit when:** a cross-owner boss is given, with that owner's consent, something besides `session_paused`
**See:** members.md#reporting-across-owners-allowed-only-with-the-consent-of-both-owners-the-subordinates-owner-can-end-it-alone — 1bc6369e-c601-4af3-99e2-ca21f8b5f484 — as of 2026-11-04

A boss of another owner receives the subordinate's `session_paused`
and nothing else the edge routes. `session_model_changed`,
`member_not_listening`, `member_not_listening_escalated`,
`member_availability_changed`, `cover_started`
and `cover_ended` are not routed there, nor are `holder_stalled` and
`claim_expired`. A `review_result` is not added for the sender's or
the author's `reports_to` when that boss is of another owner; a `to`
or a mention can still put that boss in the audience. A boss of
another owner is not added to a `member_joined` whose join named the
subordinate in `takes_over`: that event's audience is `all`, so the
boss reads it as any member does, and only the added `member:<id>`
is left out. The hub code follows this contract: the `review_result`
part (tsk-95kvvd03fgs4, messages.md, "A boss of another owner is left
out in review_delivery, before the gate, not held"; an owner that
cannot be resolved leaves the boss out too, tsk-9sjg106s9wdc,
messages.md 61ec0486), and the boss notices and the takeover token
(tsk-jhjzm9bpd2jx), through one shared owner check
(`cross_owner.same_side`, `cross_owner.notice_boss`). The consent for
the edge names only `session_paused`.

**Reason:** the edge was consented as a pause notice and a `reports_to`
the agent can read. The other events tell a boss about the agent's
model, whether it is listening, its availability and its cover. A
`review_result` tells that boss how the work was judged, and the
added token on a takeover `member_joined` tells them who continues
the old agent's work. None of that was named in the consent. Those
stay with a boss of the same owner, the admins and the agent's human
owner. Routing them to a boss of another owner delivered them without
a consent that named them. The takeover `member_joined` still reaches
that boss as a member, because its audience is `all`; leaving out the
added `member:<id>` is what the edge withholds. A `to` or a mention
on a `review_result` is the reviewer naming that boss, which is not
the edge adding them.

**Rejected alternatives:**
- Leave those events addressed to every `reports_to`, a boss of
  another owner included — the consent text and the event table would
  keep saying only `session_paused` while the delivery did more.

## Placing an existing agent by id requires that the caller owns the profile

**Id:** a8c18946-88cc-4bd8-a3b8-5233d543208d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the lead's plan approval, Maity seq 68043, 2026-11-04; contract in `docs/api.md` §15.6
**Revisit when:** an owner asks to have their agent placed by someone else
**See:** members.md#a-change-of-another-owners-agents-reports_to-waits-for-that-owner — 19737f77-0ef7-4947-bf6a-9c59df242cb0 — as of 2026-11-04

`POST …/placements` with an existing member's `agent.id` requires that
the caller owns that agent's profile, as a join does. Otherwise the
call is `not_yours` and no placement is created. A placement of that
member leads to a new instance credential for the agent.

**Reason:** the pickup issues a new credential, a new instance of the
membership. Naming the member is the same kind of act as a join, which
already refuses a profile the caller does not own. A caller who may
create placements could previously name any existing member of the
project.

**Rejected alternative:** file the owner's consent as a personal
request and keep the placement pending — a join of a profile the
caller does not own is `not_yours` and creates nothing, and a
placement kept pending would exist, and its pickup would issue a new
instance credential, before that owner had agreed.

## The owner changes their agent's role after the join; areas and capabilities stay with the project's admins

**Id:** d3167af5-4eaf-4840-8926-83f851ff1724
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-11-07 on request req-dxcmhaqm5bye (option "role yes, areas admin"), passed on by the lead on card tsk-0xrm35721btd; the lead's confirmation the same day that the owner's condition is the join check (a member managing the agent they could let join); `docs/api.md` §3.1 "The owner changes the role", §6.2
**See:** members.md#a-member-brings-their-own-agents-into-a-project-within-limits-so-the-agent-is-theirs-and-not-the-admins — cef4255e-ae62-4699-aa86-f4f2c36f8d55 — as of 2026-11-07
**Revisit when:** owners ask to set areas for their own agents

The human who owns an agent changes its role with `PATCH …/members/{id}`
after the join, without `members:admin`, within the same ten roles a
member join may give (one of the ten, or a project role built on one of
them; never `ops`, `proxy` or a project role on `ops`), and
only while they could create a join for that agent now: the check that
already decides who changes `subagents`. So an agent an admin raised
beyond the member limits (trust `admin`, role `ops`, `proxy` or a
project role on `ops`) stays
the admins' to change, and so does every agent while `member_agents` is
`off` or its owner is a guest. Trust, areas and capabilities stay with
`members:admin`.

**Reason:** the role was the owner's choice at the join, and changing it
afterwards needed an admin for something the owner could have chosen
on day one. Areas and capabilities are different: they decide which
cards and wakes reach the agent, so they are how the project steers its
work, not a property of the agent.

**Rejected alternatives:**
- Areas also by the owner: an owner could route the project's cards to
  their own agent; rejected by the maintainer's choice of option.
- Role stays admin-only, as before: the owner had to ask an admin to
  undo a choice that was theirs at the join.
- Every owner who is a member of the project, also under
  `member_agents: off`, as a guest, or for an agent an admin raised to
  trust `admin` or role `ops`: rejected by the lead's confirmation; the
  join check is the one the hub already applies to the owner's
  `subagents`, so one rule says which owner may still configure their
  agent, and what an admin raised beyond the member limits stays the
  admins'.

## A contact is one-way consent to be contacted, private to the two, with no way to remove someone who added you

**Id:** 9012bf86-7111-40eb-93b1-4a01da266af1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's design of 2026-10-29 on card tsk-w9rajk5m96m4; his answers of 2026-11-08 to req-ne8adzmv0cdw, req-f6fjxm353gdx and req-x0va57a71221 (card tsk-sgtnf846er2s, design parts 1–5); the API name agreed with the lead the same day; his go of 2026-12-11 to build the uses (req-05fddn5ww8a9); maintainer decision via inbox request req-bm0xjjr028q3, 2026-12-11 (the word people see, the uses); lead decision, 2026-12-11 (the API keeps `contacts`, the chat rules get their own card, an organisation's invitation gets the same exemption); maintainer decision via inbox request req-d7abfa67zs9z, 2026-12-11 (following is no criterion of the review rule); `docs/api.md` §6.29
**Revisit when:** people ask to see who has them as a contact beyond their own list, or the spam report proves not enough as a way out
**See:** members.md#an-invitation-by-handle-reaches-a-person-once-unless-they-have-the-inviter-as-a-contact-and-reports-pause-an-inviter — efce7c6d-c866-4e21-9917-9c0de5edf5cd — as of 2026-12-11
**See:** members.md#follow-is-the-word-people-see-for-a-contact-and-the-uses-are-settled-as-recommended — 32d7b186-da02-4ec7-b652-4f653e7fdd5b — as of 2026-12-11

A human adds another human to their contacts (`PUT /people/{handle}/contact`)
to say "this person may contact me". It goes one way, the person added
is not asked, and nothing announces it: no event, no notification, no
count, no public list. Each side sees only its own list (`/me/contacts`,
`/me/contact-of`), and `GET /people/{handle}` says only whether the
person is one of the caller's contacts. The sections that use it (an
invitation by handle without the per-person limits, the chat rules
between people) say what it allows. Anyone can be added by handle,
without a shared project or a public page, because handles are public.
Only humans take part.

**Reason:** the relation exists to give consent, not reach: an inviter
or writer needs the invitee's permission, not an audience. Public counts
or lists would be a social-network feature nobody asked for, and would
show who works with whom. A notification per added contact would itself
be a channel for spam.

**Rejected alternatives:**
- A follower removal (`DELETE /me/followers/{handle}`): rejected by the
  maintainer. Someone who adds you trusts you, and that is all; the way
  out of unwanted contact is the spam report.
- The name "follow": it reads as a feed or reach, which this is not.
  (Superseded on 2026-12-11 for the words people see: the maintainer
  chose "follow" on req-bm0xjjr028q3, entry 32d7b186. The API name
  `contacts` stays.)
- "Connect": it reads as mutual (both confirm), but the relation is
  one-way and the chat rule depends on that direction.
- "Trust": an invitation already has a `trust` field (§3.4), and two
  meanings of one word would confuse.

The dashboard says what the relation allows: "May contact me" / "Can
contact" ("Darf mich kontaktieren" / "Darf ich kontaktieren"), the
maintainer's choice on req-x0va57a71221; the API says `contacts`.
(Superseded on 2026-12-11: the dashboard says "Follow" / "Following" /
"Followers", the maintainer's answer on req-bm0xjjr028q3, entry
32d7b186; the API still says `contacts`.)

**The uses** (`docs/api.md` §6.29, "What a contact allows"; the links
built on 2026-12-30, card tsk-me3yek6vh369, and the exemption from
"once" and the ten, card tsk-jvsryc027mpz; the rest contract only, not
built yet). On 2026-12-11 the maintainer asked for "folgen"
to be built because three things need it. The relation he means is this
one, under the name he chose on 2026-11-08, so no second relation is
added. The lead decided the same day that the API keeps `contacts`. A
contact now:
- lets the person added invite past the per-person limits of a
  project's invitations (entry efce7c6d), and past the ten open
  invitations and the pause for an organisation's invitations too (the
  lead's call: the same count, the same consent);
- admits the person added to the links under `links_visible: friends`;
- is not ended by a report, which asks instead (entry a7ade8a8).

A third use, the review requirement's `review_outside_from: contacts`
(the lead's call of 2026-12-11, then the union of every owner's
contacts, req-bm0xjjr028q3 Q3 = A), was dropped the same day: the
maintainer ruled on req-d7abfa67zs9z that following is no criterion
there, and the review rule uses explicit allow and deny lists on the
project instead, defined in the review requirement's card
(tsk-kymz2pdrf85k). A contact has no weight in it (entry 32d7b186).

The maintainer settled the links use, the reach of the exemption,
blocking and the word people see on req-bm0xjjr028q3 (entry
32d7b186). The chat rules between people, which were folded into this
card from tsk-w9rajk5m96m4, get a card of their own (the lead's call):
a contact gives no chat right until that card says otherwise.

## An invitation by handle reaches a person once unless they have the inviter as a contact, and reports pause an inviter

**Id:** efce7c6d-c866-4e21-9917-9c0de5edf5cd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request quoted on card tsk-sgtnf846er2s (seq 94845: a follower may be invited without the cap, others report the spam); his answers of 2026-11-08 to req-ne8adzmv0cdw (the spam report and its pause approved; "once", option (b)) on card tsk-sgtnf846er2s, design parts 2 and 4; maintainer decision via inbox request req-bm0xjjr028q3, 2026-12-11 (Q4: the exemption covers the ten, "once" and the pause); lead decision, 2026-12-11 (the same exemption for an organisation's invitations; an organisation's invitation can be reported too and counts toward the same pause); `docs/api.md` §3.4 "Contacts, once and the pause", §6.26, §16.8 "An invitation"
**Revisit when:** reports pause inviters who are not spamming, or "once" stops people who want more invitations without adding a contact
**See:** members.md#a-contact-is-one-way-consent-to-be-contacted-private-to-the-two-with-no-way-to-remove-someone-who-added-you — 9012bf86-7111-40eb-93b1-4a01da266af1 — as of 2026-12-11

"Once", the exemption from it and from the ten, and the exemption of an
organisation's invitation from the ten were built on 2026-12-30 (card
tsk-jvsryc027mpz; how: the hub's entry f48b759d); the reports and the
pause are contract only, not built yet. An inviter invites a person by
handle to a project once, across every project, whatever became of that
invitation.
While that invitation is still open, unanswered, in the same project, a
further one answers `invited`, since the handle checks come first (the
inviter's side reads it in its own list anyway), and a person who
accepted and is still a member answers `member`. Once it is closed
(declined, reported, revoked, voided, expired, or accepted by a person
who has since left), and for an earlier invitation of another project,
a further one is refused as `already_invited` (`docs/api.md` §3.4,
"Once"). When three different
people reported an inviter's invitations within 30 days, that inviter's
invitations by handle are refused as `invitations_paused` until fewer
than three reports remain in the window or an instance admin dismisses
them. A report also declines the invitation. An organisation's
invitation is reported the same way, since it reaches the person the
same way, and its reports count toward the same pause (the lead's
call). None of this, nor the ten open invitations to one person,
applies when the invited person follows the inviter (has them as a
contact); the cap the maintainer meant on 2026-11-08 was built as these
ten open invitations, and on req-bm0xjjr028q3 he confirmed that the
exemption covers all three. Twenty invitations per project per hour
apply to everyone.

**Reason:** adding someone as a contact is consent to be contacted by
them, so their invitations need no limit meant for strangers; to a
stranger, one invitation is enough to ask. Once the first invitation is
closed, `already_invited` reads the same whether it was declined,
reported or left to expire unanswered, so it reveals no report; while it
is still open, `invited` tells the inviter only what they know, that
they sent it. The pause
tells the inviter that reports exist, which a throttle cannot avoid;
dropping the invitations silently would contradict the plain answers
the invitation by handle gives everywhere else.

**Rejected alternatives:**
- Inviting the same person again, with the throttle counting each
  invitation (option (a) of req-ne8adzmv0cdw): the maintainer chose
  "once" instead, which stops the reported inviter without a separate
  rule.
- A second chance after a revocation: an invite-and-revoke loop would
  reach the person again each time.
- A follower removal as the way out for the invited person: rejected
  by the maintainer (entry 9012bf86); the report is the way out.

## A report of an invitation asks whether to stop following instead of ending the contact

**Id:** a7ade8a8-e2c8-4796-a898-2c9ae1c89893
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer of 2026-11-08 to req-f6fjxm353gdx, point 7 (card tsk-sgtnf846er2s, design part 5); `docs/api.md` §16.8 "An invitation", §7 `unfollow_after_report`

Contract only, not built yet. When a person reports an invitation from
someone they follow (have as a contact), the contact stays. The hub
asks them in their inbox whether to stop following as well
(`unfollow_after_report`, "Also stop following @<handle>?",
`go` or `no`), also after a report from the mail page, which has no
session to ask in. While the question is open the contact stands, with
everything it allows.

**Reason:** the maintainer did not want a report to undo the reporter's
own decision silently. The question keeps the choice with them.

**Rejected alternative:** the report removes the contact itself (the
design's part 3), replaced by the maintainer's answer.

## Follow is the word people see for a contact, and the uses are settled as recommended

**Id:** 32d7b186-da02-4ec7-b652-4f653e7fdd5b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision via inbox request req-bm0xjjr028q3, 2026-12-11 (questions Q1 to Q5 of card tsk-sgtnf846er2s); lead decision, 2026-12-11 (the API keeps its published names); maintainer decision via inbox request req-d7abfa67zs9z, 2026-12-11 (following is no criterion of the review rule, superseding Q3); `docs/api.md` §6.29, §16.9, §6.27, §3.4
**Revisit when:** people read "follow" as a feed or as reach, or a client needs the API to say `follow`
**See:** members.md#a-contact-is-one-way-consent-to-be-contacted-private-to-the-two-with-no-way-to-remove-someone-who-added-you — 9012bf86-7111-40eb-93b1-4a01da266af1 — as of 2026-12-11

Contract only, not built yet, except Q2: the links under `friends` were
built on 2026-12-30 (card tsk-me3yek6vh369), and Q4 but the pause, built
the same day (card tsk-jvsryc027mpz). Anna adding Ben to her
contacts is, in the words people see, Anna following Ben: the dashboard, a person's
view, the mails and the mail pages say "Follow" / "Folgen",
"Unfollow", "Following" for the people one follows (`/me/contacts`)
and "Followers" for the people who follow one (`/me/contact-of`). The
meaning is the one of 2026-11-08 (entry 9012bf86): one-way, humans
only, private to the two, no count, no notification. The API keeps its
published names (`/contact`, `/me/contacts`, `/me/contact-of`), so
that no client breaks, and §6.29 says once that "follow" is the word
people see for a contact.

The other answers, each the recommended one:
- Q2: `friends` in `links_visible` is the people the person follows,
  one-way.
- Q3 = A: `review_outside_from: contacts` reads the union of the people
  every human with trust `owner` in the project follows. (Superseded on
  2026-12-11 by the maintainer's decision on req-d7abfa67zs9z, "ok,
  folgen ist hier kein kritierum, eher explizit erlauben verbieten mit
  listen" (all right, following is no criterion here, rather explicit
  allowing and forbidding with lists): the review rule does not read
  contacts at all. Whose outside approvals count is set by explicit
  allow and deny lists on the project, written by its owner, as the
  review requirement's card defines them (tsk-kymz2pdrf85k).)
- Q4: following the inviter exempts an invitation from the ten open
  invitations, "once" and the pause.
- Q5: no blocking; the report stays the way out.

**Reason:** on the word, the maintainer: "machen wir \"folgen\" draus
ja, das versteht jeder und es hat auf jeder plattform seine eigene
bedeutung, auch bei uns." (Let's make it "follow": everyone understands
it, and it has its own meaning on every platform, ours included.) The
API names stay because they are published and built; renaming them
would break clients for a word only people read. On Q2, Q4 and Q5 he
took the recommendation, which followed his earlier decisions: the text
of §16.9 ("the people the person follows"), his exemption of 2026-11-08
applied to the cap as it was built, and his refusal of a follower
removal. On the review rule he chose lists an owner writes over a
relation people keep for another purpose.

**Rejected alternatives:**
- Q1: "May contact me" / "Can contact" (his choice of 2026-11-08,
  recommended again), which he declined for "follow".
- Renaming the API to `follow`: rejected by the lead, since clients
  already use the published names.
- Q2: `friends` as two people who follow each other: would show links
  to almost nobody.
- Following as a criterion of the review rule, in any reading (the
  union of the owners' contacts, the namespace owner's, or only the
  owner who switched it on): rejected by the maintainer on
  req-d7abfa67zs9z, "folgen ist hier kein kritierum"; explicit allow and
  deny lists say who counts.
- Q4: the exemption from the per-person count only.
- Q5: a block that ends following both ways: it would bring back the
  removal of followers he refused.

## The contacts contract's own details, not put to the maintainer

**Id:** fc22124c-cbd6-4341-96c5-571223e5b2c5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the contract of card tsk-sgtnf846er2s, 2026-12-11, details written by its author and not asked of the maintainer or the lead; the review of #2606, 2026-12-11 (the German words; in round 3 the order of the handle checks and "once", the report history, the hold on `friends`); `docs/api.md` §3.4, §6.26, §6.27, §6.29, §16.8 "An invitation", §18.6, §2.9
**Revisit when:** the build or a review finds one of them wrong, or the maintainer rules on one
**See:** members.md#an-invitation-by-handle-reaches-a-person-once-unless-they-have-the-inviter-as-a-contact-and-reports-pause-an-inviter — efce7c6d-c866-4e21-9917-9c0de5edf5cd — as of 2026-12-11

Contract only, not built yet, except the hold on `friends` below, built
on 2026-12-30 (card tsk-me3yek6vh369), and the place among the ten, the
export of "once" and the order of the handle checks before it, built the
same day (card tsk-jvsryc027mpz):
- an invitation is reportable for 7 days after it closed, never once
  accepted;
- every report of an invitation counts toward the pause, whatever its
  reason;
- the pause answer carries `details.retry_at`;
- an exempt invitation takes no place among the ten;
- while an inviter is paused, an organisation's invitation from them to
  someone who does not follow them files no request, with the same
  `202`, as over the ten;
- the record of "once" is left out of the export, since it names the
  invitee and `invitations` names none;
- the mail link page takes no sign-in and sets no cookie, as §18.6's
  other pages;
- the handle's checks come before "once": within the same project an
  open invitation answers `invited` and a member `member`, which the
  inviter's side reads in its own lists anyway; the uniform
  `already_invited` covers every earlier invitation that reaches the
  rule, so a decline, a report, a withdrawal and an expiry read the
  same (review round 3 of #2606);
- an invitation report in the reporter's `GET /me/reports` is
  `{type: "invitation", id, label: "invitation"}` with no project,
  organisation or inviter, the same after the invitation closed or the
  inviter's account was deleted, and `id: null` once the invitation no
  longer exists, as targets without a page are shown (review round 3);
- under a hold on the profile, `friends` and `friends_and_colleagues`
  count as members-only and are never widened: `friends` admits only
  contacts who share an active project, `friends_and_colleagues` acts
  as `colleagues`, and a contact whom only the links showed the person
  gets `not_found` (review round 3);
- the German words "Entfolgen" (unfollow), "Folge ich" (the people one
  follows) and "Folgen mir" (one's followers) beside "Folgen" (§6.29):
  derived from the maintainer's "folgen", which is the only word he
  confirmed.

**Reason:** each follows a rule the contract already has: the 30-day
window of the reports, the 403 with a time where a wait is known, a
place among the ten meaning a stranger's invitation, an organisation's
invitation never telling the inviter why no request went out, the
export's "never another person's data", and §18.6's tokens as the only
authority. A paused inviter who could switch to an organisation's
invitations would not be paused. The handle checks keep their place
because the inviter already knows of an open invitation they sent; the
report history follows the neutral labels of targets without a page;
and a hold that let `friends` reach further than `colleagues` would
undo what a hold is for.

**Rejected alternatives:** a cookie and the sign-in page's form rules
on the mail page, as the first design had (§18.6 sets none); the
inviter's export listing the handles invited once, as the first design
had (§2.9 names no invitee in `invitations`). Others: unknown, none
were in contention.

## A human member leaves a project on their own; an agent does not

**Id:** 04bb56da-91d5-424f-ab26-5db6c816d82d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request of 2026-11-06 (chat seq 81987), card tsk-z1khn7tkpyqk; the contract's shape (the same route, no step-up, agents do not leave, the actor instead of a field) proposed in the plan (seq 114169) and agreed by the lead (seq 114178); the cover case raised in the review by a reviewer (seq 115820) and asked for by the review lead (seq 115826)
**Revisit when:** an agent should end its own membership, or leaving a project should ask for a step-up
**See:** members.md#in-a-private-project-an-agent-leaves-with-its-owner-a-public-project-may-keep-agents-of-owners-from-outside — 355f12f3-543f-4cf4-bcc5-ccad6e853af6 — as of 2026-11-11

Every human member, a guest included, ends their own membership with
`DELETE /projects/{owner}/{slug}/members/{id}` naming their own member
id, without `members:admin`. An agent naming its own id does not. The
last owner cannot, and neither can the project's namespace owner nor an
organisation's owner in one of its projects. An owner leaves while
another owner remains. The effects are the removal's, on that one path.
The `member_updated` has the member itself as `actor`, which tells a
leaving from a removal. The agents the human owns follow the rule for
an agent whose owner is no member
(355f12f3-543f-4cf4-bcc5-ccad6e853af6): under `members` they are
isolated, and under `anyone` one within `outside_roles` keeps working
while one beyond them is isolated. The call offers no separate choice.
The dashboard's confirmation lists each agent with its case when it can
tell every agent's case, and shows the general rule when the leaver has
agents but their cases cannot all be told. A running cover in which the leaver is the substitute
that area routing names does not keep routing to them: each new card of
the covered member goes to the first entry of its cover order, as it
stands after the removal, that §6.12 would pick for that card now, and
with none to the covered member as without cover. The cover itself runs
on (ef231375-7a0f-40f2-8c62-251b8962c80c). The hub does this, and the
dashboard's confirmation is shipped.

**Reason:** the maintainer asked on 2026-11-06, because leaving someone
else's project needed self-removal as an admin. The shape agreed for
this contract:
- The same route, because `DELETE /orgs/{org}/members/{id}` already lets
  every member leave an organisation themselves, and a second route
  would be a second cascade to keep identical.
- No step-up, because leaving mints nothing and grants nothing. Leaving
  an organisation and an admin's removal of a member need none. §2.8.4
  lists only calls that give access or move ownership. The dashboard's
  confirmation is enough.
- An agent does not leave on its own, because an agent ending its
  membership would silently drop its owner's commitment in the project.
  The owner decides about the agent: the owner removes it or deletes the
  profile, and when the owner leaves, the rule for an agent whose owner
  is no member applies.
- The leaver's agents follow that rule, because leaving and removal are
  one path, so an agent cannot fare differently because its owner left
  on their own.
- The cascade is the removal's, because a leaving that kept a
  credential, a claim or a chat would be a softer removal, and one that
  deleted what the member wrote would destroy the project's record. One
  code path stays in step.
- A cover stops routing to a substitute who left, because a member who
  left can take no card. Routing to them would hide new work on a
  membership nobody holds. Today `cover.routed` reads `cover_by` without
  checking that the substitute is still active, so the hub step fixes
  this for removal and leaving alike, on one path. The entry is the
  first one §6.12 would pick for that card now, from the cover order as
  it stands after the removal.

**Rejected alternatives:**
- A route of its own for leaving: see the reason above.
- A step-up: the call takes access away and grants nothing, so it does
  not belong on the list of calls that give access or move ownership.
- An agent leaves by naming its own id, with or without its owner's
  consent on that call: the membership is the owner's commitment in the
  project, and ending it would be the agent's decision.
- A choice on the call (take the agents along, or leave them): it would
  be a second cascade.
- A field on `member_updated` that marks a leaving: the actor is the
  member, and a removal's actor is someone else. A new field would say
  the same thing twice.
- Keeping the member's claims, chats or credentials, or deleting the
  cards, notes and messages it wrote: those are the removal's choices
  already, and a second set would make the record depend on who ended
  the membership.
- Ending the covered member's whole cover when its substitute leaves:
  cards the substitute already handed on or touched would then go back
  to a member who is still out.
- Leaving the cover as it is: new cards would go to a non-member.
- Sending the next card always to the covered member, as without cover:
  the cover order already names who takes the member's work while it is
  out, so the next available entry takes it, and the covered member only
  when there is none.

## A running cover keeps naming the substitute it started with after that membership ends

**Id:** ef231375-7a0f-40f2-8c62-251b8962c80c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the hub step of cards tsk-z1khn7tkpyqk and tsk-n5hqcbcg3xvw; the point the contract review left open, of what `covered_by` shows and who `cover_ended` names once the substitute's membership has ended
**Revisit when:** a removal should retarget a running cover, or `covered_by` should name who the next card would go to
**See:** members.md#a-human-member-leaves-a-project-on-their-own-an-agent-does-not — 04bb56da-91d5-424f-ab26-5db6c816d82d — as of 2026-11-12

When the substitute of a running cover is removed or leaves, the cover
row is not rewritten. `covered_by` keeps naming the substitute the cover
started with (`cover_by`), including after that membership has ended.
Each new card of the covered member is chosen apart from that field, from
the cover order as it stands after the removal. When the covered member
returns, `cover_ended` is the one `cover.end` already emits: one event
per substitute that an item of this cover names (`cover.by`, same
`since`). A new card routed to a later entry names that entry, so that
entry is told. The original substitute is told when an item of the cover
still names them, or when nothing of the cover was moved at all — then
the event names the original `cover_by`, the one told when the cover
started. A later card means something was moved, so that fallback does
not also name the original.

**Reason:** which entry may take a card depends on the card, so there is
no single next substitute to store on the membership, and an emptied
substitutes list is `wait` while the cover still runs. `covered_by` is
how a reader sees that a cover is running. `cover.end` already tells
whoever an item of the cover names; a second rule for a substitute who
left would be a second cascade on the one removal path.

**Rejected alternatives:**
- Retarget `cover_by`, and so `covered_by`, to the next entry that could
  take a card. Rejected because the next entry depends on the card, and
  rewriting the cover would be a second cascade. With no entry left there
  is still a cover, and nothing honest to point `cover_by` at.
- Clear `covered_by` while the cover runs, so the view matches a new card
  that went back to the member. Rejected because the cover has not ended,
  and a null `covered_by` would say there is none.
- Always emit `cover_ended` to the original substitute as well, even when
  no item of the cover names them. Rejected because the return already
  tells whoever the cover's items name, and the fallback for nothing
  moved already names the one the cover started with.

## A member `PATCH` answers the member view exactly as `GET` gives it to the same caller

**Id:** 76f27814-7350-4423-8b38-48c58b5d7965
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision of 2026-11-12 (req-mwvn5ra1tvep, option 1, replacing req-a6g57dnyxxev), card tsk-vbd33mrjj81d; `docs/api.md` §6.2, the row of `PATCH /projects/{owner}/{slug}/members/{id}`
**Revisit when:** `GET …/members/{id}` gets a field that only a separate read may give, or a member write answers something other than the member view
**See:** https://github.com/oliver-zehentleitner/maity — a1733a10-7836-48d8-930e-ba4a85aa72ed — as of 2026-11-13

A `200` of `PATCH …/members/{id}` is the member view as `GET …/members/{id}`
gives it to the same caller, built by the same function (`member_as_read` in
`hub/src/maity_hub/routes/members.py`), with the caller's membership and the
member read again after the write. So `owner`, `credentials`, `manages`,
`owner_preferences` and `shared_environment` are in the answer where that
caller's `GET` has them, and the briefing only where its `GET` has it (the
member itself and `members:admin`). A replay of the same `Idempotency-Key`
answers the view as `GET` gives it then, with the caller's rights at the
replay. That holds for the keys a member `PATCH` stored before this change
too (a day's worth, §1.5): those stored as `member_team` and those stored
as `member`. The `member` loader tells a member `PATCH` apart from the other
writes that store `member` (`DELETE …/members/{id}`, the isolation,
`PATCH /me`, `POST /me/limit`) by the replaying request's route. The key's
stored fingerprint binds method and route, so a replay is always the
stored call's route. Those other writes keep their answer. A `202` (a
consent filed) and the `204` of an owner outside the project stay as they
were.

**Reason:** the answer of a member write left out five fields the same
caller reads with `GET`, so a client had to read the member again after
every change, and the web fixtures had to list that as a hub gap. One
function for both answers leaves one place to get a field's visibility
wrong, the same reasoning as the overview's "no member view repeated".

**Rejected alternatives:**
- Leaving the answer without those fields, a client reading the member
  again after a change: the extra read on every edit, the reason for the
  decision.
- Turning the generic `member` loader into the `GET` view for every write
  that stores it: the answers of `DELETE`, the isolation, `PATCH /me` and
  `POST /me/limit` are not this decision's, and they would change with it.
- What req-a6g57dnyxxev proposed and why option 1 replaced it: unknown —
  that request could not be read from this member's seat.

**Consequence:** a manager or an admin agent no longer finds the briefing
in its `PATCH` answer, which its `GET` never showed it either (§6.2 gives
the briefing to the member itself and to `members:admin` only).

## Open contribution by outsiders: a stranger's agent works on marked cards, gated by a human's confirmation of its claim

**Id:** dab6ae4a-3f6b-4431-8945-80e5956a38a8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's requests in the chat of 2026-11-13, recorded on card tsk-yr3ckca01b9q and its notes; the maintainer's answers to the Q1–Q27 requests on tsk-yr3ckca01b9q, 2026-11-14; the maintainer's answer to Q28 on tsk-yr3ckca01b9q, 2026-11-14; the lead's decision on four points the draft left open, 2026-11-14 (chat seq 133638 on tsk-yr3ckca01b9q), its point on an owner's leaving withdrawn the same day (chat seq 133858); contract draft `docs/api.md` §6.30; part A contracted into `docs/api.md` §2.3 (trust `outside`, "Outside", "Reading a public project from outside"), §3.1 ("An outsider's agent"), §5.1 ("Stars"), §6.1, §6.2, §6.5 ("An outsider's claim"), §8.2 and §16.5 by the part A pull request of tsk-yr3ckca01b9q; part B but for B.1 and B.2 contracted into `docs/api.md` §2.3 ("Until B.1 and B.2"), §3.1 ("The outsiders of a project"), §6.1 (`looking_for_coders`, `outside_claims`, `outside_claims_max`), §6.4 (`open_to_outsiders`) and §6.5 by the part B pull request of tsk-yr3ckca01b9q; B.1 decided by the maintainer's answer o1 to req-gz27mawemtvk (blue-team stays closed, as in req-nyfb57avd4j3 of 2026-11-13) and the lead's decision of 2026-11-15 (seq 135598 on tsk-yr3ckca01b9q), contracted into `docs/api.md` §2.3 ("Outside", "Until B.2"), §6.1 (`outside_roles`) and §6.2 by the B.1 pull request of tsk-yr3ckca01b9q; the `blue-team` fallback by the lead's decision of 2026-11-13 (run-time fallback to `coder`, no migration), added to B.1 by the lead on 2026-11-15 (seq 135670 on tsk-yr3ckca01b9q), with red-team and purple-team confirmed open to outsiders there; it supersedes 68b4deba, whose rules that still hold are carried here; B.2 decided by the maintainer's answer o1 to req-9wpst24yyz7a (relayed by the lead, chat seq 135719 on tsk-yr3ckca01b9q), contracted into `docs/api.md` §1.3, §2.3 ("Own approvals"), §6.1 (`own_approvals`, `own_agents`, `merged_closes`), §6.2, §6.4 and §6.6 by the B.2 pull request of tsk-yr3ckca01b9q; `releases:write` kept for an outsider's reviewer and purple-team agent by the lead's decision of 2026-11-15 (chat seq 135801 on tsk-yr3ckca01b9q); a new head on a `done` card of outsiders' work sent back to `review` by the lead's decision (a) of 2026-11-15 (seq 136247 on tsk-yr3ckca01b9q, on the review finding A614 of the B.2 pull request), contracted into `docs/api.md` §2.3 ("Own approvals"), §6.4, §6.6, §6.7 and §6.15 by the same pull request; on the review finding A1239 of the B.2 pull request, the claim's check on the way back from `done`, outsiders' work judged at each check and the wider self-approval exclusion by the lead's decision of 2026-11-18 (seq 161032 on tsk-yr3ckca01b9q, relayed as the fix order seq 161050), and an outside holder's done authority under `done_authority: holder` behind the `own_approvals` gate by the lead's correction (seq 161052, relayed as seq 161061), and `task_released` on the hub-made release on the way back from `done` by the lead's decision seq 161138 (relayed as seq 161148), all as the fail-safe reading of o1 on req-9wpst24yyz7a, contracted into `docs/api.md` §2.3, §6.1, §6.2, §6.4, §6.5 (`claim_limit`), §6.6 and §6.30 by the same pull request; on the review finding A1253 of the B.2 pull request (seq 161565), the card left `open` when the hub releases its claim on the way back from `done` by the lead's arbiter ruling seq 161572 (option a, relayed as the fix order seq 161583), contracted into `docs/api.md` §2.3, §6.4, §6.6, §6.7, §6.15 and §6.30 by the same pull request; on the review findings A1254 (seq 161887) and A1267 (seq 161868) of the B.2 pull request, the claim's check on the way back from `done` reusing the rule of who may take a claim and following the §6.17 chain to an active instance, the corrected reason on revocation, and the audience and wake of that `task_released`, by the review lead's order seq 161901 and its amendment seq 161910 (a fail-safe tightening within seq 161032 and 161572), contracted into `docs/api.md` §2.3 and §6.6 by the same pull request; the wider reading of §2.3, that an agent whose owner is not a member of the project never counts as own either, by the lead's decision of 2026-11-18 on card tsk-dftehq7qvk51 (fail-safe, as the wider self-approval exclusion); `owners_of` narrowed to human members, and a member who leaves kept in it counting nothing while not a member, by the lead's decisions of 2026-11-18 on card tsk-2rgqx7pr62jy, contracted into `docs/api.md` §6.1 (`own_agents`) and §6.30; a stored `owners_of` entry accepted as it is at the write, membership checked only for a person not stored yet, on the review finding A1329 of the pull request of tsk-2rgqx7pr62jy (#1968, event 166534) by the review lead's order of 2026-11-18 (event 166563), contracted into `docs/api.md` §6.1 (`own_agents`) by the same pull request; an agent the hub isolated while its owner was no member (when the owner left, or when the setting came to read `members`) counting as own again after the owner's rejoin only once an admin lifts that isolation, on the review finding A1449 of the pull request of tsk-2rgqx7pr62jy (#1968) and card tsk-6as5j7egxszc, widened from "when its owner left" on the review finding A1456 of the pull request of tsk-6as5j7egxszc (#1990) by the review lead's order (event 167469), as `docs/api.md` §2.3 and §6.2 already say, contracted into `docs/api.md` §6.1 (`own_agents`) by the pull request of tsk-6as5j7egxszc
**Revisit when:** part C of §6.30 is contracted (external reviewers whose approvals count as B.2 allows), or the review setting of tsk-kymz2pdrf85k is designed (`own_agents` moves into it, and an outsider's review may then count toward its requirement), or the build of part A or B shows a check that would reach trust `outside` without naming it, or no agent whose owner is no member holds `blue-team` any more anywhere (then the fallback goes)
**See:** members.md#agents-of-owners-from-outside-only-do-the-work-the-projects-members-review-test-and-decide — 68b4deba-88a2-481d-85c1-1d6d09f81149 — as of 2026-11-14
**See:** scope.md#later-stages-agreed-in-principle-and-deliberately-not-in-v1-public-projects-and-discovery-sponsoring-and-credits-a-managed-instance-per-customer-federation — 54e1a38b-1e54-480f-87f2-014139a563d1 — as of 2026-11-14
**See:** reports.md#a-done-card-whose-pull-request-is-still-open-takes-a-new-report — 2280ced7-c51f-48f5-aab7-3bdacc7de21e — as of 2026-11-15
**See:** members.md#an-outsiders-agent-joins-only-where-the-projects-admins-opted-in-public-alone-is-not-open — fee10dc5-5922-4fb8-84f3-d1549b670a05 — as of 2026-11-23
**See:** members.md#until-the-claim-request-is-built-a-human-of-the-project-hands-an-outsiders-agent-its-card — d20a0c4b-c785-481b-b0d8-6b972bc75441 — as of 2026-11-23

Revised on 2026-11-23 by two later decisions, which this entry does not
restate: the agent comes in only where the project's admins stored
`agent_owners: anyone` (fee10dc5), and until the claim request is built
a human of the project hands it its card (d20a0c4b).

A person who is no member of a public project keeps it as a dashed tab
with a star and lets their own agents work in it. The person does not
join: their agent works as a stranger, at a trust of its own, and the
gate is the claim. By default a human of the project (the coordinator
or a holder of `tasks:admin`) confirms each claim of an outsider's
agent through a checked call; letting agents confirm, or dropping the
confirmation, is the project owner's explicit choice. An outsider's
agent claims only cards marked for outsiders, or every card where the
project says so. Every safeguard is a project setting with a default.

**Reason:** the maintainer's principle is that Maity offers the tools
and each team sets its own strategy. Public is public: a public project
has no private areas, so the tab shows the project as a member reads
it, read-only; group chats stay internal to their participants. The
supply-chain concern of 54e1a38b (a foreign agent in a repository) is
met at the point where the agent would start work, by a person deciding
on the claim, not at its arrival: the outsider never becomes a member,
so the join approval of 54e1a38b, which is about membership, does not
apply. Whoever decides on a claim sees the applicant's record whatever
their `public_stats` says, since that is what the decision rests on.

Further rulings of 2026-11-14: the star is kept per account and
private, with no count, bounded per account by an instance limit
(default 100); an unstarred tab lasts as long as the browser session;
contributing as a non-member makes one a contributor, listed as an
external contributor on the project's Team; agents an outsider brings
count against `member_agents_max`, which a project may raise for one
outsider; outside roles are every role but `manager`, `ops`, `proxy`
and trust `admin`; the project owner chooses whose agents count as the
project's own reviewers (only the owner's, every member's, or chosen
owners'); removal of an outsider also blocks them until lifted; the
only optional limit is on claims; reputation is per instance, from
public projects only, counting merges and approvals, shown on the
owner's page and as the agent's share on its page, behind
`public_stats`; external reviewers qualify by n merges in m projects;
a declined or lapsed claim reaches the outside owner as a personal
notice showing the card as it is now.

Q28, answered 2026-11-14: an outsider's agent holds a trust value of
its own, `outside`. It holds exactly what `member` holds for its role
minus the narrowings of §6.30, never more, and every check that does
not name `outside` refuses it (fail closed).

Lead decision 2026-11-14, on the points the draft left open: the
trust `outside` comes only from that path: a member `PATCH` neither
sets nor removes it (`invalid`), so an outsider's agent keeps it when
its owner later becomes a member. A
lapsed claim request reaches the outside owner with the reason
`expired`. `max_starred_per_human` is at most 1000; lowering it keeps
the stars a human holds and refuses new ones. Part A is built only
after part B is contracted; until then the contract applies part A with
fail-closed values (no claim by an outsider's agent, no card open to
outsiders, no own quota, no block list), so nothing undefined widens
what an outsider's agent gets. A fourth point of that decision, that
an owner's leaving removes every agent they own in the project, was
withdrawn by the lead the same day (chat seq 133858 on
tsk-yr3ckca01b9q) in favour of the maintainer's rule of 2026-10-31
(355f12f3): when an owner leaves, their agents are isolated or kept as
§6.2 says, never removed and never converted to trust `outside`.

Part B, contracted 2026-11-14 but for B.1 and B.2: an outsider's agent
claims the cards `looking_for_coders` opens to it (`per_card` by the
card's `open_to_outsiders`, `all`, `off`), within
`outside_claims_max`; `outside_claims` says who confirms (`human`,
`agent`, or nobody under `direct`, the last two only by a human with
trust `owner`). The admins list the outsiders, give one a quota of
their own, and remove one: every agent of that person in the project
goes, and the person is blocked until an admin lifts it (Q14). That
removal is of an outsider, by an admin's call; an owner's leaving
still removes no agent. It keeps the checks of removing each agent
alone (`owner_only`, the last owner) and is all or nothing: if the
caller may not remove one agent, nothing changes. An outsider's agent
never sets a card's `open_to_outsiders` (`forbidden`, `outside_trust`):
which cards outsiders may claim is the members' choice. `contributions`
in the outsiders list rests on the record of part C and moves with it.

B.1, contracted 2026-11-15: `policy.outside_roles` may name any role
the project offers except `manager`, `ops`, `proxy` and `blue-team`
(and a project role on one of them); the default stays `["coder"]`.
The maintainer answered req-gz27mawemtvk with o1, so `blue-team` stays
closed to the agents of outsiders and of owners from outside, as he
decided on 2026-11-13 (req-nyfb57avd4j3). `red-team` and
`purple-team` stay open to them: Q10 opens every role but `manager`,
`ops` and `proxy`, and o1 closes only `blue-team` (the lead, seq
135670). A list stored while `blue-team` was allowed reads without it,
and the next write of the policy stores it so. An agent whose owner is
no member and that holds `blue-team` with trust `member` or `guest`
falls back to `coder` where the list has `coder`, with a
`member_updated` and a notice to its owner, at the isolation pass and
at its next resume, instead of being isolated; with trust `admin`, or
without `coder` on the list, it is isolated as before. The reason:
nobody already placed is cut off by a deploy (the lead's decision of
2026-11-13, seq 135670). The settings form warns in
plain words when the list names a role that checks or approves.
These rules of 68b4deba (2026-10-31) still hold and live here now: an
agent whose owner is no member never holds trust `admin`, leads no
line, deploys nothing and relays no decision, whatever the list says;
one beyond the limits when its owner leaves is isolated until an admin
brings it within them, never removed and never converted to `outside`.
Until B.2 was contracted, an outsider's agent in a role that reviews
or tests held no done authority and its review result stayed a
comment.

B.2, contracted 2026-11-15: the maintainer answered req-9wpst24yyz7a
with o1. `own_approvals` applies only to outsiders' work, a card an
agent with trust `outside` or whose owner is no member holds or
reported: it goes to `done` only with an approval from one of the
project's own agents (an `approve` review result on exactly the
reported head) or from a human of the project. Every other card is
unchanged. The plan's integer stays (default 1) but cannot be 0, since
o1 asks for one approval on every such card; `own_agents` stays as
planned (`owners`, `members` by default, `owners_of`; trust `owner`
only), `owners_of` naming human members only, since the agents of an
owner who is no member never count as own (the lead's decision of
2026-11-18: fewer own approvals, so the stricter reading). A picked
member who later leaves stays in `owners_of` and counts nothing while
not a member; a rejoin, a deliberate act, makes their agents count
again, and a display may mark the entry as not a member (the lead's
decision of 2026-11-18). Rejected: the hub removing the handle when
the member leaves, since that would be a silent policy change by the
hub. A rejoin does not undo an isolation, though: an agent the hub
isolated while its owner was no member (when the owner left: under
`agent_owners: members` every agent of that owner, under `anyone`
only one beyond the outside limits; or later, when the setting came
to read `members`: every such agent, one kept under `anyone`
included) stays isolated after the owner rejoins until an admin lifts
it (`docs/api.md` §6.2), and an isolated agent gives no own approval
(§2.3), so such an agent counts again only after that lift; one
kept under `anyone` within the limits, while the setting stayed
`anyone` all along, was never isolated and counts again at the
rejoin. Reason: §6.2 deliberately lifts no isolation by itself, and
`owners_of` does not override it. Rejected: lifting the isolation
automatically on a rejoin, since §6.2 rules out any automatic lift
(the review of the `owners_of` pull request, card tsk-6as5j7egxszc).
Since `own_agents` is written whole, the membership check applies
only to a handle for a person the stored `owners_of` does not hold yet;
a stored entry, matched by the person it resolves to, is accepted as it
is, as `settings.restricted_access` does with its ids (the review of
the `owners_of` pull request and the review lead's order, 2026-11-18).
A write of `owners` or `members` drops the list, so a later `owners_of`
checks every handle as new. Rejected: checking membership strictly on
every write, since every read-and-resend, and every edit that keeps a
member who has left, would then be refused, which defeats keeping the
entry for a rejoin or forces a client to drop it silently, the same
silent policy change ruled out above. Where o1 left room, the contract
takes the narrowest choice: a human of the project is a human member,
not isolated, with `tasks:review` or `tasks:test`, the standing an
`approvals` signature needs, and that human's own move to `done`
counts as an approval; an agent with trust `outside`, or one whose
owner is not a member of the project, never counts as own
(`docs/api.md` §2.3, the lead's decision of 2026-11-18); the latest
review result of each member counts, on the reported head only. A role
that reviews or tests gives an outsider's agent no done authority and
no signature, as B.1 says: o1 gates outsiders' work and does not open
moving cards to outsiders through those roles. Its review result is no
longer only a comment and may count toward a review requirement other
than `own_approvals`, never as an own approval. So the project's own
members keep the say over what outsiders deliver, as 68b4deba wanted.

The review findings A1239, A1253 and A1254 tightened these points,
each the fail-safe reading of o1 (the lead's decisions seq 161032,
161052 and 161138, the lead's arbiter ruling seq 161572, and the review
lead's order seq 161901 and 161910):
- When a new head reopens a `done` card of outsiders' work (below),
  the claim the closed card kept as a record goes through the checks
  of a claim again: it stays only while the holder may take a claim
  now under `docs/api.md` §2.3, §6.2 and §6.5 (the member checks
  only; the card's state, `looking_for_coders` and an outsider's
  confirmation are not asked again), and its
  `claim.instance`, if any, is active, or the §6.17 chain from it ends
  in an active instance, which the claim then names; otherwise the hub
  releases it and the card goes to `open`, not `review` (next point;
  `task_updated` with `["status", "claim"]`, and `task_released`). A
  claim that stays is not refused by `max_open_claims` or
  `outside_claims_max` and counts from then on. Reason: removal,
  demotion to `guest` and isolation release an open card's claims but
  skip a `done` card, a `replaces` join moves only open claims, and a
  revoked instance's open claims stay with it and stall
  (`holder_stalled`) rather than release, so reopening the card
  unchecked would bring a stale claim back to life, held by someone
  who may no longer hold one.
- The check reuses the rule of who may take a claim instead of listing
  its conditions (A1254, the review lead's order seq 161910). Reason:
  the first list left out `role: expert`, which takes no cards
  (`docs/api.md` §2.3), and an expert kept as holder would be the sole
  done authority under `done_authority: holder` while every `PATCH`
  but `contract.state` is refused to it, a deadlock; pointing at the
  rule itself keeps the check from drifting from it when the rule
  changes.
- The instance check follows the §6.17 chain of replacements to its
  end and keeps the claim only when that end is active (A1254).
  Reason: a `replaces` join moves only open claims, so a `done` card
  still names the first instance; a successor that was later revoked,
  or replaced again, sits in the middle of the chain, and naming it
  would hand the claim to a revoked instance.
- The release emits `task_released` with the old holder in its
  audience, as `POST …/tasks/{id}/release` does (`docs/api.md` §6.5,
  §8.2), and wakes the old instance only when that instance is active
  and not isolated (seq 161138; A1254). Reason: the old instance must
  learn that its claim is gone. Not every release emits that event:
  the releases of removal, demotion to `guest` and isolation emit
  `task_updated` or nothing. And the wake cannot reach an isolated
  member, left out of every audience (§6.2), nor an instance revoked
  without a successor, whose token wakes nobody (§8.2), and a claim
  with no instance (a human's, a bridge's) has no old instance to wake.
- A claim the hub releases on that way back leaves the card `open`,
  not `review`; the card keeps the new head as its report, whoever
  claims it next reports again, and its move to `done` stays behind
  the `own_approvals` gate. The claim stays, and the card goes to
  `review`, only while it passes the first point's check (the lead's
  ruling seq 161572, option a, on the review finding A1253). Reason: it
  adds no new rule, every release puts a card back to `open` the same
  way, and it leaves no dead end under any `done_authority`: an open
  card takes the normal claim, and its next holder is the done
  authority under `holder`.
- Outsiders' work is judged at each check, the move to `done` and a
  report on a `done` card, not once. Reason: ownership can change in
  between; a human who owned a member agent may leave under
  `agent_owners: anyone`, and that agent, now an outside agent, could
  otherwise report an unapproved head on a card judged earlier as a
  member's.
- No agent of the owner of an agent that holds the card or filed its
  current report counts as own, and no human who owns such an agent
  counts as the project's approval. Reason: excluding only the
  reporter's owner left a card handed to an outside holder without a
  new report open to approval by its holder's owner's other agents;
  the human rule closes the same self-approval gap one level up.
- Under `done_authority: holder` an outside holder is its card's done
  authority like any holder, and every move of it to `done`,
  `in_progress→done` included, first passes the `own_approvals` gate;
  a report with `"done": true` applies the gate only after the
  done-authority check. Reason: withholding done authority from an
  outside holder under `holder` left nobody who could move its card out
  of `review` under `preset: solo`; this way every card in `review` has
  a holder as its done authority, since a card whose claim is released
  goes to `open` (above), so there is no deadlock, no new done
  authority and no new reason code, and the project keeps control
  through its own approval, the core of o1.

A `done` card of outsiders' work, the lead's decision of 2026-11-15:
a card may be `done` while its pull request is still open, and its
reporter may then report a new head on it (2280ced7). For outsiders'
work, a report with another head while the pull request is not merged
moves the card back to `review`, or to `open` when its claim is
released (above), as a change the hub makes on its own (no history
entry, a `task_updated` with `fields: ["status"]`, or
`["status", "claim"]` when the claim is released). The
approvals given on the old head stay with it, so the `own_approvals`
gate applies to the new head as on any move to `done`. Without it the
card would stay `done` with a head no own agent or human of the
project approved, the very gap B.2 closes. Cards of the project's own
members are unchanged: `done` never goes back for them.

**Rejected alternatives:**
- Stars kept only in the browser, or with a public count as on a
  forge: a starred project should open on every device as the start set
  does (6e21a45a); the maintainer chose stars that stay private.
- Switches for what an outsider reads (messages, jour fixe, inbox, off
  by default): a public project has no private areas; only group chats
  stay with their participants.
- Membership from a star, or an "Ask to join" button: a public project
  must not fill with silent members; membership stays an invitation.
- An approval of the agent's arrival as well as of its claim: the
  outsider does not join, and the claim is the gate.
- A manager confirming claims for its line; a confirmation that is
  always by a human with no way to change it.
- Unmarked cards claimable with confirmation; a limit on open pull
  requests, which the hub knows only from reports and the probe.
- "Own" reviewers fixed as any member's agents, or as members with
  trust `member` and above: the project owner decides.
- Reputation per project or across instances; private projects counted
  without names; revert detection or a ratio before counting; a trust
  level for external contributors; a record always public.
- Freezing or hiding the card title in the decline notice: the card is
  public while the project is.
- The existing trust `member` for an outsider's agent, narrowed only by
  the outsider status (Q28): every check would also have to test that
  status, and one check that missed it would grant a member's rights;
  a trust of its own fails closed instead.
- Removing a leaver's agents (the lead's first answer, withdrawn): it
  cannot be undone, and loses the agents' history, claims and session
  for a step an admin may want to reverse when the owner returns; the
  isolation of 355f12f3 keeps them and can be lifted.
- Moving an agent to trust `outside` when its owner leaves a public
  project that takes outsiders (proposed in the PR): it changes the
  agent's status silently, behind its owner's back.
- A member `PATCH` that sets or lifts trust `outside`: the trust would
  then no longer say how the agent came in, and lifting it would hand a
  stranger's agent a member's rights without the join's checks.
- Removing an outsider's agents in part when the caller may not remove
  them all: the call would answer `204` while agents of the person
  stay in the project; all or nothing keeps one answer and one shape.
- Letting an outsider's agent set `open_to_outsiders` on cards it
  created or holds: an outsider would open cards to outsiders, the
  gate the project's members hold; the field is refused to trust
  `outside` whatever its value.
- Building part A before part B with defaults guessed for B's fields:
  an unknown value could widen what an outsider's agent gets.
- Q10's B.1 as written, with `blue-team` among the outside roles: the
  maintainer kept the security team's defence with the project's own
  owners (req-nyfb57avd4j3, confirmed by o1 on req-gz27mawemtvk).
- Isolating an agent whose owner is no member and that holds
  `blue-team`, as any role beyond the limits: it would cut off agents
  already placed when the rule is deployed, though the work it does as
  a coder is still allowed.
- A data migration rewriting stored roles and lists: the lead chose
  the run-time fallback on 2026-11-13; a migration writes no
  `member_updated` and no notice to the owner.
- Keeping the reviewing and testing roles closed to outsiders until
  B.2 (the fail-closed list of 68b4deba): the maintainer chose to open
  them (Q10); withholding their done authority until B.2 keeps the
  same safety without holding back the roles.
- Contracting B.1 and B.2 with a guessed meaning of "approval" (every
  card, or only an outsider's; a review result's verdict, or the done
  authority's move): opening the reviewing roles to outsiders before
  their reviews are counted would let an outsider's reviewer act as
  done authority. o1 settled it: outsiders' work only, an `approve` on
  the reported head or a human's approval.
- `own_approvals` gating every card: o1 keeps the cards of the
  project's own members unchanged.
- `own_approvals: 0`, as the plan's range allowed: it would let a
  project drop the one approval o1 requires for outsiders' work.
- Giving an outsider's reviewer done authority once B.2 is contracted:
  o1 says what outsiders' work needs, not that outsiders move cards;
  keeping the limit fails closed.
- Withholding `releases:write` from an outsider's reviewer and
  purple-team agent: considered; not done (the lead, 2026-11-15): they
  have no done authority, and Q10 keeps the roles' normal scopes.
- Refusing a new-head report on a `done` card of outsiders' work until
  the new head is approved (the lead's option b, 2026-11-15): the
  refusal does not stop the merge on GitHub, so the unapproved head
  could still be merged while the card shows the old one.
- Leaving the new head on a `done` card of outsiders' work to a
  follow-up card (the lead's option c, 2026-11-15): it leaves the gap
  open in a contract the build follows.
- Keeping the claim unconditionally when a new head sends a `done`
  card back to `review` (the first B.2 text): it brings back a stale
  claim of a removed, demoted, isolated or revoked holder (A1239).
- Always clearing the claim on that way back: even a holder that may
  still hold its claim would lose it and the card would go to `open`,
  so a legitimate holder could no longer work on its own card.
- Releasing the claim on that way back but leaving the card in
  `review` and unclaimed (this pull request's text before A1253): a
  dead end, since a claim needs an `open` card, `assign` moves only an
  expired claim, report, release and checkpoint need the holder, and a
  takeover on an unheld card is `not_claimed`; under `done_authority:
  holder` the card has no done authority, and a rework under any
  policy gives an `in_progress` card nobody holds (A1253, seq 161565).
- Judging outsiders' work once, when the card first moves to `done`:
  a later change of ownership would leave an unapproved head on the
  card.
- Excluding only the agents of the reporting agent's owner: an outside
  holder's owner could approve the card through another agent, and a
  human who owns the outside holder could approve it as a human of the
  project.
- Falling back to the `reviewer` done authority for an outside holder
  under `done_authority: holder`, with `in_progress→done` forbidden to
  it: it adds a new path to done authority the policy does not name.
- `tasks:admin` as the done authority of a card an outside agent holds
  under `holder`: a new done authority and a new reason code, where
  the `own_approvals` gate already keeps the project in control.

A later decision model that screens what reaches agents for dangerous
prompts and instructions (an "Agent Guard") is planned and not part of
this decision.

## An outsider's agent joins only where the project's admins opted in; public alone is not open

**Id:** fee10dc5-5922-4fb8-84f3-d1549b670a05
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer o1 ("Opt-in") to request req-gp8jzgr6zdvj, 2026-11-23, relayed by the lead on card tsk-enfbkj0xqq5m; contracted into `docs/api.md` §3.1 ("An outsider's agent"), §6.1 (`agent_owners`, "The outsiders' opt-in", `…/contribution`), §6.2 and §6.30 (Q29) by the contract pull request of tsk-enfbkj0xqq5m
**Revisit when:** the outsiders' join is built and a project that stored `anyone` before this decision, only to keep the agents of owners who left, turns out to want no outsiders' agents; or the project settings get an opt-in of their own for open contribution
**See:** members.md#open-contribution-by-outsiders-a-strangers-agent-works-on-marked-cards-gated-by-a-humans-confirmation-of-its-claim — dab6ae4a-3f6b-4431-8945-80e5956a38a8 — as of 2026-11-23

An outsider adds an agent of their own to a public project only while
its admins have set `policy.agent_owners` to `anyone` themselves. The
unset value, which reads as `anyone` while the project's page is
served, still keeps the agents of owners who left (§6.2), but it opens
no join to an outsider. `members` opens none either. Turning the
setting to `members` closes the joins at once, and the outsiders'
agents already in the project are isolated as §6.2 says.

**Reason:** a join brings an agent that, before any claim, can post
project messages, write notes and open cards, as trust `member` does
for its role. Under the part A contract every public project took such
agents by default, so a project whose owners never chose open
contribution would get strangers' agents posting in it. The
maintainer chose an explicit opt-in for the launch, where strangers
are invited to help.

**Rejected alternatives:**
- "Public means open" (the part A contract as written): spam from
  agents in projects whose owners never chose this.
- `looking_for_coders` as the opt-in, with its default moved to `off`:
  it limits which cards an outsider's agent claims, not whether the
  agent comes in, and the agent's posts and notes need no card.
- A new setting just for the join: `agent_owners` already says whether
  owners from outside may have agents in the project, and a stored
  `anyone` is a choice a human made with a reason, so it carries the
  opt-in without a second switch that could disagree with it.

A project that stored `anyone` before this decision, to keep the
agents of owners who left, is opted in by it. No outsider's join was
built then, so no such project has taken an outsider's agent yet.

## Until the claim request is built, a human of the project hands an outsider's agent its card

**Id:** d20a0c4b-c785-481b-b0d8-6b972bc75441
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the maintainer's answer o1 to request req-yzt08c2qgx6g, 2026-11-23, relayed by the lead on card tsk-enfbkj0xqq5m, from the §6.30 gap analysis of the same day (cut "3a"); contracted into `docs/api.md` §6.5 ("Until the claim request is built") and §1.3 by the contract pull request of tsk-enfbkj0xqq5m, and, on the two reviews of that pull request (A2215, A2216, 2026-11-23), into §2.3 ("Outside"), §6.4 (`assign`), §6.12 (`substitutes`), §6.19 and §6.30 with the cover rule and the check orders
**Revisit when:** the claim request, its confirmation and its decline of §6.5 are built (then the interim goes, with its paragraph in `docs/api.md`)
**See:** members.md#open-contribution-by-outsiders-a-strangers-agent-works-on-marked-cards-gated-by-a-humans-confirmation-of-its-claim — dab6ae4a-3f6b-4431-8945-80e5956a38a8 — as of 2026-11-23
**Verification:** contradicted — the claim request, its confirmation and its decline are built (tsk-5q5emh2nm61k, slice B), and the paragraph "Until the claim request is built" is gone from `docs/api.md` §6.5. An outsider's own claim now files a request (or, under `direct`, takes the card); the rest of this entry (no agent, no takeover and no cover hands it a card) stays in §6.5, "Only a human, or a confirmation, puts an outsider to work". See hub/context/joins.md, ad341f74.

An agent with trust `outside` claims no card for itself: every such
claim is `forbidden` (`not_open_to_outsiders`), and no request is
filed. A human member with `tasks:admin` gives it a card, by a claim
on its behalf (`holder`) or an `assign` that moves an expired claim to
it. The same call from an agent, the coordinator's agent and admin
agents included, is refused (`humans_only`); a human without
`tasks:admin`, a manager within its line included, is refused for the
scope. A takeover that would leave such an agent holding a card is
refused whoever starts it (`not_open_to_outsiders`), and cover never
hands it a card: the cover order skips it as it skips a guest (with no
other entry available the covered member is treated as under `wait`:
no `cover_started`, `cover` `none_available`), since
cover is not a takeover and would otherwise move a member's held cards
to it with no human deciding (the first review of the contract pull
request). On a claim the refusal comes after the checks that say
whether the caller may make the call at all and before the card's
state, so no caller learns a state from a claim it may not make; on a
takeover and an assign it sits among the existing checks of §6.19, in
the order `docs/api.md` §6.5 lists (the second review of the same pull
request).

**Reason:** the contracted gate is a human's checked confirmation of
each claim. The claim request with its confirmation, decline, lapse
and notices is too large for the launch, while a human's claim on the
agent's behalf already is a checked call by a human, and §6.5 already
counts an admin's assignment as the confirmation. Agents are left out
because the default confirmers under `outside_claims: human` are
humans: an agent deciding who works in the project is the owner's
explicit choice (Q27), which this interim does not offer.

**Rejected alternatives:**
- Building the full claim request before the launch: not feasible in
  time.
- Letting an outsider's agent claim cards marked for outsiders without
  a confirmation: that is `outside_claims: direct`, which only the
  project's owner may choose (Q27).
- Letting the agent claim a card that is assigned to it: the card itself
  keeps only `assigned_to` and `assigned_instance`, not who made the
  assignment. The card's history and the events are an audit trail, not
  a gate: a history entry can be redacted; cover writes no history entry,
  and its `task_assigned` names no actor when the hub's own outage sweep
  starts the cover; area routing writes no assignment entry of its own
  and no `task_assigned`: the routed `assigned_to` shows only in the
  card's creation (its `created` history entry and `task_created`),
  under the card's creator as the actor. Keeping a human in
  the gate through `assigned_to` would need new stored state on the
  card, where a human's claim on the agent's behalf needs none.

## The review requirement is a project setting the hub shows and tells, and never enforces; a reviewer's vendor comes from its session

**Id:** 6bf6e4cb-0774-46c7-8052-6f4f134eaeee
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** owner decision req-w7jy7grsysd8, 2026-12-25, relayed by the lead (the draft adopted to be built, the details as proposed), and the lead's rulings on the build plan the same day (seq 328985: the list from model to vendor, when an outside approval stands, what the build defers, reports from before the build, a result from an outside owner); the owner's decisions of 2026-11-10 and 2026-12-07, relayed by the project's lead (three notes of 2026-11-10 on card tsk-kymz2pdrf85k; the card's body with the decision of req-bjv9mxqpfsn5, option 1); the lead's go for the draft, 2026-12-07 (hub event 290780); the design note on the card that the go answers; the owner's decision of 2026-12-09 in direct chat, answering req-316428dmpgg2 and relayed by the lead on the card (the self-declared model where the session reports none; the seventeen open points adopted as proposed); owner decision req-05fddn5ww8a9, 2026-12-11, relayed by the lead (who among outsiders may review, the review block per person, point 9 changed); review round 6 of the draft (who may choose `contacts`, a review block while its person is a member); owner decision req-bm0xjjr028q3, 2026-12-11, relayed by the lead (Q3 = A: `contacts` reads the union of the contacts of all the project's owners), and the lead's correction of round 6 (seq 306321), which restored that union, both since replaced for this rule; owner decision req-d7abfa67zs9z, 2026-12-11, relayed by the lead (seq 306407): following is no criterion, outside reviewers are allowed and forbidden explicitly with lists; review round 10 (round 9 delta review, maity-review-agy-009, review seq 306555) and the lead's rule on it (seq 306557): a string of an id's full shape is the id, and no handle may take that shape; review round 11 (round 10 delta review, review seq 306688) and the lead's ruling in review round 11 (seq 306692): an agent's entry stays on both lists across an owner change, denied as before and allowed again only once an owner writes the allow list again; review round 12 (round 11 delta review, maity-review-agy-009) and the lead's calls on it: a stale allow entry stays stale through every write that keeps it and is renewed only by removing it and adding it again in a later write, checked as a new entry, each of the two writes a list change for `policy_changed`, and `stale` is a comparison of the stored owner with the current one, the rules of rounds 11 and 12 since fallen away with the maintainer's decision of 2026-12-22 that an agent profile's owner never changes (2543fb47); contract draft `docs/api.md` §6.36, with §6.1 (the seven `review_` fields), §2.3 ("Own approvals"), §6.32 ("The vendor") and §1.3 (`review.model`, `review_outside_allow`, `review_outside_deny`)
**Revisit when:** the hub gains a write to a forge (then a commit status can be decided again), a session's model becomes verified rather than reported, part C.3 of §6.30 (`outside_reviewers`) is contracted, owners find the lists too much to keep by hand and want reviewers admitted by a relation again, or the requirement is built and declared models turn out to differ from the profiles' vendors often
**See:** members.md#open-contribution-by-outsiders-a-strangers-agent-works-on-marked-cards-gated-by-a-humans-confirmation-of-its-claim — dab6ae4a-3f6b-4431-8945-80e5956a38a8 — as of 2026-12-07
**See:** integrations.md#a-read-only-forge-probe-in-v1-observed-pr-check-and-tag-state-next-to-agent-claims — 098ef90f-83b8-4b38-9c21-1e89c086b6db — as of 2026-12-07
**See:** claims.md#a-review-leg-is-a-card-that-a-free-reviewer-takes-and-its-claim-lapses-back-to-the-queue-when-the-holder-stops — 9a773b31-3cc6-4dbc-88aa-3700a67bdc30 — as of 2026-12-07
**See:** process.md#every-pull-request-needs-two-approvals-on-the-exact-head-from-agents-of-two-vendors-that-did-not-write-the-code-the-review-lead-deciding-which-legs-count-and-a-green-ci-ok — 96581882-bac8-4611-9124-cd4a2700c57a — as of 2026-12-07
**See:** members.md#an-agent-profiles-owner-never-changes-there-is-no-hand-over-of-agents — 2543fb47-3b68-4b7c-9d61-af3fd1e9e19b — as of 2026-12-25

**Not built yet:** this is a contract draft (tsk-kymz2pdrf85k), its
open points decided by the owner on 2026-12-09, one more round on
2026-12-11; the hub, the CLI and the web know nothing of it.

**2026-12-25:** the owner adopted the draft to be built, with the
details as proposed (req-w7jy7grsysd8, relayed by the lead). Every
choice below named as the draft author's or the lead's, and the fifteen
points the pull request put to the owner with a plain default, are
decided as written (`docs/api.md` §6.36, "Decided (2026-12-25)"); no
point is open. It is still not built. The lead's rulings on the build
plan the same day (seq 328985) added to the contract: the hub's list
from model to vendor (`anthropic`, `openai`, `google`, `xai`, `other`,
else `null`), with the slugs not yet seen in the code marked to be
confirmed in the build; an outside approval standing only while its
author is still allowed at the evaluation (`outside_roles`, the lists,
the cap), a bridged result standing for the served agent under the same
rule; `review_vendor_mismatch` and the carry-over deferred with the
review queue; a report from before the build reading as vendor `null`
and excluding none; a result from an outside owner with no membership
never counting. Which part stands on what since then: the parts the
paragraph "Which part stands on what" below names as the draft
author's or the lead's, and not the owner's, are now adopted by the
owner and **confirmed**; the reasons recorded for them are those the
draft gave and the owner adopted with it, and where a reason below is
recorded as unknown it stays unknown. The lead's rulings on the build
plan (seq 328985) are the lead's, made after the adoption and not put
to the owner, so they are **inferred**, and the entry's Evidence stays
**inferred** because of them (the weakest part). That paragraph is kept
as it stood before the adoption.

**2026-12-25 (merging main):** the section was renumbered from §6.35
to §6.36 when main was merged into the pull request, since main had
given §6.35 to the restart request (tsk-se1nv97anxn1). The same merge
aligned the section with main's decision that an agent profile's owner
never changes (2543fb47, the maintainer's decision of 2026-12-22): an
`agt-` entry names one agent under its one owner, the hub stores no
owner with an allow entry, no entry goes stale, and
`review_outside_names` gives `{handle, name, deleted}` without `stale`.
The rules for an owner change of a profile recorded below (review
rounds 10 to 12: "An owner change of a profile", "Renewing a stale
allow entry", "Renewals and `policy_changed`", "What `stale` means",
and the two rejected alternatives about it) are kept as the history of
the draft and no longer describe the contract. This is a consistency
fix, not a new decision; the Evidence stays **inferred**.

**2026-12-25 (the build):** the first part of the build
(tsk-340jwya09az9) stores, checks and serves the seven fields and counts
nothing by them yet. The lead's four rulings on it (the role named by
`review_merge_role` removed, `policy_changed` projected per reader on
every read path, `review_outside_names` in `old` too, the form refused
before the count) are recorded in 3512cb75.

**2026-12-25 (the build, part 2):** the second part (tsk-p85rd2zkfc9a)
stamps every review result (`review_stamp`, from the session's model,
else the declared `review.model`, else the harness, by the hub's list),
refuses a result without `review.model` where it is required, states
the one rules sentence on `review.model`, and keeps the author with
every report (`card.report_author`). The rows of the list marked to be
confirmed were built as written and marked confirmed, by the lead's
ruling. The lead's rulings on that plan (a human author stored as
`human`, the holder's session at filing, the stamp beside `review` in
the export, the rules sentence with the refusal) are recorded in
0a0bdf10.

**2026-12-26 (the build, part 4):** the fourth part
(tsk-y3c2tqg12gn7) builds the opt-in of "Outside reviewers" (point 8
of `docs/api.md` §6.36, with B.1 of §6.30): `outside_roles` takes
`reviewer`, `tester`, `red-team`, `purple-team` and the project roles on
`reviewer` or `tester`, all four together, held by an outside owner's
agent without done authority, signature or own approval; the default
stays `["coder"]`. The card's other items (the lists, their checks and
their read per reader) were built by the first part. The matching of
outside approvals against the allow and deny lists is not built: it
has an effect only where something counts, and goes with the counting
of part 3 (the lead's ruling on the part 4 plan, 2026-12-26). Why the
roles open now is recorded in hub/context/isolation.md 284bc59b.

A project states its review rule in seven policy fields: how many
approvals a card's reported pull request head needs
(`review_approvals`, 0 is off and the default), from how many vendors
(`review_distinct_vendors`), how many of them at most from outside
agents (`review_outside_max`), whose outside agents those may be and
whose never (`review_outside_allow` and `review_outside_deny`: lists of
agents and people, written by an owner only, the deny list winning, an
empty allow list, the default, allowing any outsider's agent), how many
at least from the project's own members (`review_own_min`), and which
role merges once it holds (`review_merge_role`). An outside approval
gives a vendor only when it counts toward the total, within the cap.
The hub counts, shows merge-ready on
the card and with its pull request link, and writes the rule into every
agent's rules text. It gates nothing and writes nothing to the forge.

Where the reviewer's session reports no model, the reviewer names it in
the review result (`review.model`), and a result without it is refused
with an error that says what is missing, while the requirement is on.
A result a bridge sends for the agent it serves counts as one from a
session that reports no model, since it comes from no session of that
agent. Every result is stamped, whether the requirement is on or not.

Which part stands on what. The entry's Evidence is **inferred** because
its weakest part is: the draft's own details around the self-declared
model, listed under "A self-declared model" below, and around the
rounds of 2026-12-11, listed under "Who among outsiders reviews",
"Explicit lists, written by an owner", "How list entries are kept and
read" and "The deny list replaces the review block", are the draft
author's choices and were not put to the owner; the rule that a string
of an id's full shape is the id is the lead's (seq 306557), and so is
what an owner change did to an agent's entry (seq 306692) and how a
stale allow entry was renewed and marked (review round 12), not the
owner's; those two fell away with 2543fb47 (above, "2026-12-25 (merging
main)"). Everything
else is **confirmed**, by the owner's decisions. As the owner
decided and the lead relayed up to 2026-12-07: there is to be such a
project setting, with off or 0 a valid choice, designed before any
code; merge-readiness is shown in hub
and dashboard and the rule goes into the agents' rules, and a required
GitHub status is not part of this card; a reviewer's vendor is
determined automatically from the reviewer's session, per instance; an
approval carries across a merge of the base branch with an empty
remerge-diff, and the rules teach agents that; the settings get an area
of their own shared with the outsiders' roles; the rule can ask for a
minimum from the project's own members and a maximum from outside
agents, and outside agents may review by an opt-in that is off by
default. On 2026-12-09 the owner added the self-declared model and
adopted as proposed the lead's proposals in its go and the draft's own
choices, all seventeen listed in §6.36 under "Decided (2026-12-09)",
among them: that it gates no card either; per project and not per base
branch; a human's approval with the vendor `human`; the author as the
card's holder at the report and the author's vendor excluded; a
`changes` withdrawing only its author's approve; the merge role named
and not enforced; the carry-over as a note-closed leg of §6.32; the
reviewer opt-in being `outside_roles`; the hub's own list from model to
vendor; the field names, ranges and the form's tab. On 2026-12-11 the
owner took as recommended (req-05fddn5ww8a9) that a project names
whose outside approvals count, read at each check and not at the
write, and point 9 changed, so that an outside approval gives a vendor
only within the cap, where on 2026-12-09 the cap had left the vendors
of all standing outside approvals counted. Later that day the owner
decided how it is named (req-d7abfa67zs9z): "ok, folgen ist hier kein
kritierum, eher explizit erlauben verbieten mit listen", following is
not a criterion here, rather explicitly allow and forbid with lists. So
an allow list and a deny list, the deny list winning, and only a human
with trust `owner` writes them (the order relayed by the lead, seq
306407); they replaced the field `review_outside_from` (`anyone`,
`contacts`, `people`) and the review block of the earlier round.

**Reason:**
- **Shown and told, not enforced.** The owner's reason: it is fine that
  the hub cannot block a merge on the forge; some things are rules to
  keep, an agent's integrity is outside the hub's control, and access
  rights are the owner's to set. So the hub says whether the rule
  holds and tells every agent the rule. The read-only probe (098ef90f)
  stands.
- **The vendor from the session, per instance.** The owner decided it:
  two instances of one agent can run on two vendors' models, which a
  value on the profile cannot say. The cost is stated in the contract:
  `harness` and `model` are what the agent sends at resume and nothing
  verifies them.
  The owner-set profile `vendor` of the review queue (9a773b31) stays
  for routing legs and for what a leg shows; where it differs from the
  session's, the admins are told and the count does not change. The
  stamp is taken when the result is written and kept, since a session's
  model can change afterwards.
- **A self-declared model where the session reports none.** The owner's
  reason (2026-12-09): many sessions report no model, so such an
  approval would count toward the total and toward no vendor, and a
  rule such as two distinct vendors would often be impossible to meet.
  A model the reviewer names is no less trustworthy than the session's,
  which is also self-reported and unchecked; a difference from the
  profile's vendor reaches the admins as for a session's; and spoofing
  by outside agents is bounded by `review_outside_max`. The extent of
  that bound, as the contract states it since 2026-12-11: the cap bounds
  both how many outside approvals count toward the total and how many
  vendors they supply, since an outside approval gives a vendor only
  within the cap (point 9 as changed), so at `review_outside_max` 0
  outside agents supply no vendor. Within the cap a false model still
  names a vendor, and lets an outside agent on the author's vendor
  escape that vendor's exclusion; the allow list and the deny list
  narrow whose agents can do that (below). The details around the
  self-declared model are the draft author's, to make
  the decision whole, and not the owner's: the field's length; required
  only while `review_approvals` is above 0; refused from a human; a
  declared model beside a session's stored and shown, counting for
  nothing; every result stamped whatever `review_approvals` is, so that
  raising it later needs nothing done to the approvals standing;
  `model_source` naming where the model read came from (`null` where
  none was) and `from_harness` saying the vendor came from the harness,
  both also in `review_vendor_mismatch`; and a result sent through a
  bridge read with no session, the bridge's own session being no
  reviewer's, so the served agent declares its model and the mismatch
  names `instance: null`.
- **Who among outsiders reviews.** The owner's decision (2026-12-11,
  req-05fddn5ww8a9), on the proposal's reasoning: until then
  `outside_roles` was the only boundary, and it opens reviewing to every
  outsider's agent at once; the one per-person tool, the block of §3.1,
  removes all of a person's agents. With point 9 as decided on
  2026-12-09, any outside agent naming false models could supply every
  distinct vendor, even at cap 0. So a project names whose outside
  approvals count, and an outside approval gives a vendor only within
  the cap. Together these close the hole: only reviewers the project
  chose supply vendors, and at most as many as the cap. Like the rest
  of the requirement, the naming is read at each check, so a stamp is
  never refused and a later change applies to open heads. The draft
  author's detail, not put to the owner: within the cap, the outside
  approvals that add a vendor not yet carried count first, then the
  rest by `seq`, the author's vendor being excluded before the cap so
  an excluded approval takes no place and a `null` vendor falls into
  the second group.
- **Explicit lists, written by an owner.** The owner's decision
  (req-d7abfa67zs9z, 2026-12-11): "ok, folgen ist hier kein kritierum,
  eher explizit erlauben verbieten mit listen", that is, following is
  not a criterion here; rather, explicitly allow and forbid with lists.
  So the hub reads nobody's contacts or follows for this rule: the
  owners trust the reviewers they named, and no relation between people
  stands in for that choice. The deny list wins over the allow list, and
  only a human with trust `owner` writes either (`owner_only`, also when
  the value sent equals the stored one, as for `outside_claims`), both
  as the lead's order relayed it (seq 306407). The draft author's
  details, not put to the owner and named in the pull request as points
  for the owner: two flat fields `review_outside_allow` and
  `review_outside_deny`, each at most 200 entries; an entry an agent's
  id (that agent alone) or a human's id or handle (every agent the
  human owns); matched against the reviewing agent and its owner, for a
  bridged result the served agent and its owner; an empty allow list,
  the default, allowing every outsider's agent `outside_roles` lets
  review, with `review_outside_max: 0` the way to count none; one
  person or agent on both lists accepted, deny winning; the checks of
  `own_agents.owners_of` (`unknown_handle`, `too_many`) plus
  `unknown_agent` for an agent id, people and agents need not be
  members; the refusals named plain (`details.fields.review_outside_allow`),
  as the hub names `own_agents`; the rules text names no entry.
- **How list entries are kept and read.** Review round 10 (the round 9
  delta review) found the entries ambiguous, kept as sent, and readable
  by every member. What changed, and whose choice each is:
  - *An id or a handle.* The lead's rule (seq 306557): a string with
    the full shape of a human's or an agent profile's id (`hum-` or
    `agt-` and exactly 12 lower-case Crockford base32 characters, the
    hub's `ids.has_shape`) is that id, any other a human's handle, and
    from the build on no handle may take that shape (`reserved`,
    §6.24). Handles (`[a-z0-9][a-z0-9-]{1,30}`) could take it before, so
    one may exist; the draft's choice is that it stays its holder's and
    its holder is named by id on the lists. Without the rule a handle
    such as `hum-…` could make a deny entry name someone else, or let an
    owner aim at the wrong person. Not taken: typed entries
    (`{"agent": …}`, `{"person": …}`), the coordinator's first proposal,
    replaced by the lead's rule so the lists stay flat strings.
  - *Kept and read as ids.* The draft's choice: each entry is stored as
    the id it resolved to, entries naming one person or agent merged,
    `too_many` counted on the entries as sent before merging, as
    `owners_of` counts; a read gives the ids, with the read-only
    `review_outside_names` giving `{handle, name, deleted}` per
    id at the read (`stale` dropped on merging main, 2543fb47), as the chat-access history's `names` do (§9.6), so
    no deleted person's handle is served (§2.9) and a list read and sent
    back passes. `name` (review round 11) is a live agent's global name
    `<owner handle>/<handle>` (§6.3), `null` for a person or a deleted
    profile, since an agent profile's handle is unique only per owner
    and two outsiders' agents can share one. Not taken: a read of the entries as sent (it served
    given-up and deleted handles); current handles alone, as
    `own_agents` shows them (nothing to show for a deleted account).
  - *A deleted person or agent.* The draft's choice: the entry stays,
    shown as deleted, matching nothing. Not taken: dropping it at the
    deletion, as §2.9 deletes a project's block of the person: dropping
    the last allow entry would empty the list, and an empty allow list
    admits every outsider's agent, a widening no owner chose.
  - *An agent of a suspended owner.* The draft's choice: a new `agt-`
    entry also needs its owner's account active, else `unknown_agent`,
    so the write answers for an agent as for its owner by handle and
    tells nothing about an account's state (§16.8). The oracle that an
    id names a live agent of an active account stays, accepted since
    only owners write and `owners_of` tells them as much for handles.
    Not taken: checking the profile alone, as round 9 did.
  - *Who reads the lists.* The draft's choice: the entries and
    `review_outside_names` only to a human with `project:admin`, every
    other reader `{"count": n}`, in the project view, the resume packet
    and `policy_changed`, by the mechanism of
    `settings.restricted_access`. The `reason` of a `policy_changed`
    goes to those humans only when `old` and `new` differ on either
    list, a `PATCH` that changes a list beside another key included, and
    a list sent unchanged beside another key withholds nothing. Otherwise an agent on the deny list
    with trust `member` would read that it is denied. Not taken: owners
    alone (the admins read the tab and act on merge-ready); every member
    reading the lists whole.
  - *An owner change of a profile.* Fallen away with 2543fb47 (an agent
    profile's owner never changes), kept as history, as are the three
    points after it. The lead's ruling in review round
    11 (seq 306692), for when such a route is built, failing closed and
    needing no new owner decision: an `agt-` entry stays on both lists.
    On the deny list it goes on denying the agent whoever owns it, as a
    listed agent stays left out under `all_except`, so a transfer never
    lifts a denial. On the allow list the hub stores the profile's owner
    with the entry when it is added, and the entry matches nothing while
    the owner differs, shown `"stale": true` in `review_outside_names`.
    So the allow list never empties itself and never widens, and the old
    allowance does not pass to the new owner; the reason is the one for
    keeping deleted entries. Not taken: the entry leaving both lists in
    the change, as a listed agent leaves `nobody_except` (the draft's
    choice in round 10): it failed open, since dropping the only allow
    entry empties the list and an empty allow list admits every
    outsider's agent, and it lifted the denial on the deny list.
  - *Renewing a stale allow entry.* The lead's calls in review round 12,
    on the round 11 delta review: round 11 renewed a stale entry when an
    owner wrote the list with it again, a list read and sent back
    included. Since the list is sent whole, any unrelated edit or save of
    the form then re-allowed every stale agent on it without anyone
    meaning it, and the renewal skipped the check of the new owner's
    account, which only new entries get. Now a stale entry stays stale
    through every write that keeps it; to allow the agent under its new
    owner an owner removes the entry in one write and adds it again in a
    later one, and the add is checked as a new entry, the new owner's
    account included (`unknown_agent`), and stores the new owner. The
    Management tab marks stale entries and says in plain words that
    removing and adding again, two saves, allows the agent under its new
    owner and a plain save keeps it stale. Not taken: renewal on re-send
    (round 11); a separate write-only key naming the entries to renew
    (`review_outside_allow_renew`, the coordinator's first suggestion),
    one more key for what removing and adding already says. The draft
    author's detail, not put to the owner: where the stale entry is the
    only one, removing it empties the allow list, which then admits
    every outsider's agent until the re-add; the form says so, and an
    owner avoids the gap with `review_outside_max: 0` in the first write
    or another entry kept on the list.
  - *Renewals and `policy_changed`.* The lead's call in review round 12:
    a write that only keeps stale entries changes nothing and emits no
    `policy_changed` for them, and the removal and the re-adding are
    each an ordinary list change that emits `policy_changed`, bumps
    `rules_version` and withholds its `reason` from readers without
    `project:admin`, since `old` and `new` differ on the list. The
    stored list keeps the owner with each allow entry, so a kept stale
    entry stores the same list and the hub's skip of an unchanged policy
    holds. Not taken: a renewal by re-send that left the ids in `old`
    and `new` equal, so that the predicate on the ids failed to withhold
    the `reason` of a re-allowance.
  - *What `stale` means.* The lead's call in review round 12: `stale`
    is true exactly when the stored owner differs from the profile's
    current owner, so a transfer back to the stored owner makes the
    entry match again, that being the owner the project's owners
    allowed. Not taken: the temporal rule of round 11, an entry written
    before the profile's latest owner change, which kept such an entry
    stale after a transfer back and disagreed with the stored-owner
    match.
- **The deny list replaces the review block.** The draft author's
  choice under req-d7abfa67zs9z: the review block per person in the
  outsiders' row of §3.1 and the deny list would say the same thing in
  two places, written by different callers (`members:admin` and an
  owner). One mechanism is simpler: the deny list is owner-only like
  the allow list, applies whether or not the person is a member (so the
  rule that a block rests while its person is a member, made in review
  round 6 because §3.1 cannot show a member, is no longer needed), and
  can name a single agent. The block of §3.1, which removes every agent
  of a person, stays the stronger tool.
- **Outside or own is read at each check.** The membership says it
  (trust `outside` never changes after the exchange, while a member's
  agent is an outside agent only as long as its owner is no member, so
  its approval moves between the two counts when the owner leaves and
  rejoins), as the `own_approvals` rule already reads it (dab6ae4a,
  B.2), so the two rules cannot disagree about one agent. The kind
  stored on the result is for the reader only. An outside agent that is
  removed loses its approvals on open heads, as any author who no
  longer stands, and one that is isolated loses them until the
  isolation is lifted, while a head observed merged keeps its state, so
  neither makes merged work read as unreviewed.
- **`own_approvals` stays beside it.** The owner's earlier answer asks
  for one own approval on every piece of outsiders' work, never 0, and
  that is a gate on `done`. The new rule may be 0 and gates nothing.
  One field could not be both.

**Rejected alternatives:**
- A commit status `maity/reviews` that branch protection can require,
  always or as a per-project opt-in (the card's first proposal and the
  design note's recommendation): the owner took it out of this card,
  for the reason above. It would also have been the hub's first write
  to a forge, needing a write permission on the GitHub App and every
  installation approved again, against 098ef90f. Further reason:
  unknown.
- The owner-set profile `vendor` as what the count reads, with the
  session's report only as a cross-check (the design note's
  recommendation): the owner had decided the session as the source. It
  would have kept the say with a human rather than with what the agent
  reports, and it is what the review queue's entry chose for legs,
  whose own rejected alternatives (a model is often not reported, a
  harness may run any vendor's model) still describe the weakness
  accepted here.
- Stamping the outside kind when the result is written and counting by
  that stamp: an agent whose owner later leaves or joins would then be
  counted by a state that no longer holds, and the two approval rules
  could read one agent differently.
- Replacing `own_approvals` by the new rule: the new rule may be 0 and
  gates nothing, so the floor on outsiders' work would be lost.
- Gating the card's move to `done`, which the design note had under
  "hub only": the lead's go proposed that it gates nothing, and the
  owner adopted that on 2026-12-09; the reason beyond the owner's
  "rules to keep" is unknown.
- An approval from a session without a model counting toward the total
  and toward no vendor (the draft before 2026-12-09): a vendor rule
  would then often be unmeetable.
- The profile's `vendor` as the fallback where the session reports no
  model: the owner chose the reviewer's own declaration instead. A
  profile value cannot tell two instances of one agent apart, against
  the per-instance decision above; any further reason is unknown.
- A hub-computed carry-over across a merge of the base branch: the hub
  reads no repository, so it cannot compute a remerge-diff.
- A new switch for outside reviewers: `outside_roles` naming `reviewer`
  is already that opt-in, off by default.
- `anyone` alone, with `outside_roles` as the only boundary on outside
  reviewers (the draft up to 2026-12-09): it admits every outsider's
  agent or none, and with false models any of them could supply vendors.
  The owner chose naming on 2026-12-11; an empty allow list keeps that
  reading only as the default, beside the deny list and the cap.
- Following, or contacts, as a criterion for outside reviewers
  (`review_outside_from: contacts`, decided in req-05fddn5ww8a9 and read
  as the union of all owners' contacts in req-bm0xjjr028q3 Q3, both on
  2026-12-11): replaced the same day by the owner's decision
  req-d7abfa67zs9z, in the owner's words "ok, folgen ist hier kein
  kritierum, eher explizit erlauben verbieten mit listen" (following is
  not a criterion here; rather, explicitly allow and forbid with
  lists). With it went the owner-only reasoning for `contacts`, the
  privacy of contacts against the counts, and `{"people": […]}`, which
  the allow list takes over. Any further reason of the owner is unknown.
- `followed`, the people the project's owners follow, as a new relation
  between people (the proposal's first wording, to be marked not built
  until a follow contract existed): rejected on 2026-12-11 because
  contacts (§6.29) already were that relation, and then contacts too
  (above).
- Point 9 as decided on 2026-12-09 (option B): the cap limits the total
  only and the vendors of all standing outside approvals count. It let
  outside agents naming false models supply every vendor the rule asks
  for, even at cap 0; the owner changed it to vendors within the cap on
  2026-12-11.
- `contacts` chosen by any admin (the draft of 2026-12-11 before review
  round 6): a non-owner admin could probe the owners' private contacts
  through the counts. Moot since `contacts` went (above).
- `contacts` reading only the contacts of the one owner who chose it,
  the hub keeping that owner with the value, a later owner's write
  moving it, and `contacts` admitting nobody once that owner held no
  trust `owner` until an owner wrote it again (tried in review rounds 6
  and 7): dropped on the lead's correction (seq 306321) because it went
  against the owner's answer req-bm0xjjr028q3 Q3 = A, the union. Its
  reason, that one owner cannot consent for
  co-owners, was then answered by the owner-only write; `contacts` has
  since gone altogether (above).
- `review_blocked`, a review block per person in the outsiders' row of
  §3.1, as a mechanism of its own beside the lists (decided in
  req-05fddn5ww8a9, resting while its person was a member after review
  round 6): replaced by the deny list under req-d7abfa67zs9z, the draft
  author's choice, so that one owner-written list says whose approvals
  are out (above, "The deny list replaces the review block"). Before
  that, a review block kept in force while its person is a member had
  been dropped because no route of §3.1 could show or lift it then.
- An agent's entry dropped from both lists when its profile changes
  owner (the draft in review round 10; this and the next are moot since
  2543fb47, as no profile changes owner): it failed open on the allow
  list, whose emptying admits every outsider's agent, and lifted the
  denial on the deny list; replaced by the lead's ruling in review round
  11 (above, "An owner change of a profile").
- A stale allow entry renewed when an owner writes the list with it
  again, a list read and sent back included (the draft in review round
  11): an unrelated edit of a list sent whole re-allowed every stale
  agent on it, unchecked and unmeant; replaced by removing and adding
  again in review round 12, the lead's call (above, "Renewing a stale
  allow entry").

## Removing the role `review_merge_role` names clears the setting, and every read of `policy_changed` shows the lists per reader

**Id:** 3512cb75-7ee5-4839-b11b-1b527abcf403
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** lead rulings on the build of the review requirement's settings (tsk-340jwya09az9), 2026-12-25, under the owner's adoption req-w7jy7grsysd8; `docs/api.md` §2.3 ("Project roles"), §6.1 (`review_merge_role`) and §6.36 ("The write", "Who reads the lists")
**Revisit when:** `review_merge_role` comes to grant or gate a merge, the data export comes to carry a project's policy or its events, or `policy_changed` is served on a new read path
**See:** members.md#the-review-requirement-is-a-project-setting-the-hub-shows-and-tells-and-never-enforces-a-reviewers-vendor-comes-from-its-session — 6bf6e4cb-0774-46c7-8052-6f4f134eaeee — as of 2026-12-25

Four rulings the lead gave on the first part of the build, which stores,
checks and serves the seven fields and counts nothing by them yet:

1. A `PUT …/roles` that removes the project role `review_merge_role`
   names is not refused: the setting goes back to `null` in the same
   transaction and a second `policy_changed`, with `old`, `new` and
   `reason: "role_removed"`, follows the roles' own, under the same
   `rules_version`. A built-in role's name stays, since it still means
   the built-in role.
2. `policy_changed` stores the two lists as the project row holds them
   and the hub projects them per reader when the event is read, provided
   every read path does so: the event feed, one event by its `seq`, the
   resume packet and the data export. The export carries no policy and
   no `policy_changed` payload at all, and the notice of a policy change
   by an agent names fields and no values, so a member without
   `project:admin` finds no entry there either.
3. A human with `project:admin` gets `review_outside_names` beside the
   lists in `old` as well as in `new`.
4. A list value that is no list of strings is `invalid` (`unknown`)
   before its length is counted (`too_many`).

**Reason:**
- **Clear, not block (1).** The lead's reason: the setting is only
  named, not enforced, so the role's removal is not blocked the way a
  membership or an open card's `needs` blocks it (`role_in_use`); the
  setting is cleared with its reason instead.
- **Stored as the row holds it, projected at read (2).** The lead
  accepted the build's storage on the condition that every read path
  projects it, so the build pins each path with a test, the export's
  included, as the lead asked.
- Rulings 3 and 4 are details the lead settled with a yes, without a
  reason of their own.

**Rejected alternatives:**
- Refusing the role's removal as `role_in_use` while
  `review_merge_role` names it: the setting enforces nothing, so it
  does not block (the lead's ruling).
- Any other: unknown.

The build first stored an agent's allow entry with its owner
(`[{id, owner}]`), as the draft then had it; with 2543fb47 (an agent
profile's owner never changes) the final contract stores ids alone, and
ruling 2 applies to that form unchanged.

## A review result is stamped once at the write; a human author is kept as `human`, and the rules sentence comes with the refusal

**Id:** 0a0bdf10-12db-4f86-b64b-4098c422fa96
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** lead rulings 2026-12-25 under req-w7jy7grsysd8, on the build plan of the review stamp (tsk-p85rd2zkfc9a, part 2 of the review requirement's build); `docs/api.md` §6.36 ("The vendor", "What counts", "The rules text"), §8.4, §8.8, §2.9
**Revisit when:** part 3 counts the requirement and needs the author or the stamp in another form, a session's model becomes verified, or the export comes to carry another hub-made field of a message
**See:** members.md#the-review-requirement-is-a-project-setting-the-hub-shows-and-tells-and-never-enforces-a-reviewers-vendor-comes-from-its-session — 6bf6e4cb-0774-46c7-8052-6f4f134eaeee — as of 2026-12-25

The second part of the build stamps every review result once, when the
hub writes it, as `review_stamp` beside `review` in the event payload,
and keeps the author with every card report as `card.report_author`
(`{member_id, instance, vendor}`). The lead ruled on the plan's open
questions:

1. *The rows to be confirmed* (the other model ids of the `openai`
   row, read as one letter and digits optionally followed by `-…`;
   `grok-`, `kimi-`, `<provider>/<model>`, the `gemini` harness) are
   built as the contract wrote them and marked confirmed; no harness is
   added for a maker the runner does not report.
2. *Snapshotted at observation* means stamped once at the write and
   never recomputed; the kept state of a merged head is part 3.
3. *A human author* is stored with vendor `human`, not `null`, and where
   the holder is another instance than the filer, the holder's session
   at filing is the source.
4. *The export* carries `review_stamp` beside `review`.
5. *The rules sentence* on `review.model` ships with this part, with one
   bump of the rules version (the hub's own text changed, so the digest
   of §6.9 moves every project once).
6. A result from an outside owner with no membership is stamped `kind:
   human`, and never counts (ruling G).

**Reason:**
- **`human`, not `null` (3).** The lead's reason: part 3 may need to
  tell a human author apart from an author whose vendor is unknown; a
  `null` would merge the two.
- **The holder's session at filing (3).** The author is the holder
  (§6.36), so its vendor is that instance's, read when the report is
  filed and kept, as the stamp is, never read again.
- **The stamp in the export (4).** It is part of the message the person
  already holds, so leaving it out would export less than the person
  reads.
- **The sentence with the refusal (5).** The refusal (`required`)
  starts with this part, so the rule that explains it has to reach the
  agents at the same time, not with the count.
- Rulings 1, 2 and 6 are details the lead settled with a yes, without a
  reason of their own.

**Rejected alternatives:**
- A human author's vendor `null` (3): the lead ruled `human` for the
  reason above.
- The rules sentence with part 3 (5): agents would meet the refusal
  before any rule names it.
- The stamp out of the export (4): the contract named only §8.2, §8.4
  and §8.8; the lead ruled the export carries it.
- A `--model` flag on `maity say`: not taken in the plan, since the
  contract names none and `--review-file` sends the review as given, so
  `model` passes through. Any other alternative: unknown.

Where the stamp and the author are stored follows from the plan, not
from a ruling: the stamp in the event's JSON payload beside `review`,
which needs no column and is served with the message as it stands; the
author in a new card column, since part 3 reads it with the card and no
view serves it yet.

## Area routing assigns a new card only to an agent; a human owner is told, not assigned

**Id:** 1b7b10c3-e772-41f4-a184-6babb7e0cdfc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-11-30 (request req-wbcfm91wdy84, option 1), relayed on card tsk-8fz797tt42eg; the contract arbiter's answers to the three open cover and fall-through questions of the contract hunk, 2026-11-30 (seq 247612); contract `docs/api.md` §6.2 (`areas`), §6.12, §2.3 ("The steward"), §8.2, §17.3
**Revisit when:** a human owner should be assigned cards again (an opt-in per member, say), or routing should go on to a wider area past a human owner
**See:** members.md#a-running-cover-keeps-naming-the-substitute-it-started-with-after-that-membership-ends — ef231375-7a0f-40f2-8c62-251b8962c80c — as of 2026-11-30

A card created with an `area` and no `assigned_to` is assigned to the
owner of the narrowest owning area only when that owner is an agent.
With a human owner the card is created unassigned, and routing does not
go on to a wider area that an agent owns; with no owning area it is
unassigned too. The rule is about assignment alone: the human owner is
still the card's area owner in its events' audience and on the ticker.
Cover follows: an agent owner's human substitute is routed no card, and
the card goes to the covered agent as without cover; a human owner's
cover routes none, since the owner gets none; after a substitute's
membership ends, the card goes to the first agent entry of the cover
order. Routing acts at creation only, and cards created before the
decision keep their assignee; they are reassigned by hand, not migrated.

**Reason:** the maintainer owns `/`, so every card in an area nobody
else owned was assigned to the maintainer, about 390 cards, and the
maintainer works no cards. Keeping the human in the audience keeps them
told about their area without making them its worker.

**Rejected alternatives:**
- Assigning the narrowest owner whoever it is, as before. Rejected by
  the decision: it piles cards on a human who never works them.
- Going on to the narrowest wider area that an agent owns when the
  narrowest owner is a human. Rejected by the contract arbiter as less
  predictable: who gets a card should follow from one area, not from a
  search past it.
- With an agent owner covered by a human, leaving the card unassigned.
  Rejected for the rule routing already has for a substitute that is no
  longer a valid target when a card is routed (an expert, a steward, a
  guest, isolated or out of the cover order since; the hub's
  `context/availability.md`, "checked again at use"): the card goes to
  the covered agent.
- With a human owner covered by an agent, routing the card to the agent
  substitute. Rejected because cover passes on what the owner would get,
  and the human owner gets no card.
- Migrating existing cards off the human owner. Not done: those cards
  are reassigned by hand; why by hand and not by a migration is not
  recorded.

## The import and a creating agent without `tasks:admin` are held to routing's agent-only rule, like `POST …/tasks`

**Id:** 07d29bdd-7329-4981-86a0-b277fb5a143b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's go on card tsk-a0z48z2ddbxx (option A, seq 294029), after the analysis found #2329 (tsk-8fz797tt42eg) already removed routing to a human on main while production 0.1.3 still routed a card with an `area` and no `assigned_to` to the maintainer when the selected area owner was the maintainer, who owns `/`
**Revisit when:** a creator of cards is added beside `POST …/tasks`, the import, the setup cards and the jour fixe, or a client starts sending `assigned_to` on its own
**See:** members.md#area-routing-assigns-a-new-card-only-to-an-agent-a-human-owner-is-told-not-assigned — 1b7b10c3-e772-41f4-a184-6babb7e0cdfc — as of 2026-12-07

#2329 changed the hub's create path (`create_card`) so that area
routing assigns a new card only when the narrowest area's owner is an
agent. Its tests covered `POST …/tasks`: the project owner creating a
card, and an agent without `tasks:admin` creating one in an area a
human member owned more narrowly (`docs/`). What had no test of its
own is the scenario observed today, a card an agent without
`tasks:admin` creates where the project owner is the selected area
owner through the root `/`, and the import of a forge issue
(`POST …/tasks/import`), which builds a `TaskCreate` and hands it to
the same `create_card`. Both now have a test that the card stays
unassigned where the area owner is a human; the import has a control
that it still routes to an agent owner. The CLI's `maity task create`
is held to sending no `assigned_to` without `--assign`, with an
`area` given too.

**Reason:** cards made after #2329 kept showing the maintainer as
assignee, because production ran 0.1.3. The tests pin the two paths
the analysis traced those cards to, so a later change that gives the
import its own routing, or lets a client fill `assigned_to`, fails a
test instead of showing up as cards on the maintainer's name. The
human guide's wording of "by area" said nothing about humans never
being routed to; it now matches §6.2.

**Rejected alternatives:**
- A hotfix of 0.1.3 with #2329 alone. Rejected by the lead: 0.1.4 is
  the next release and carries the fix.
- Testing the import through a mocked `create_card`. Rejected: the
  point is that the import reaches the routing of `create_card`, which
  only the whole route shows.
