# Inbox

## The inbox is the first screen; the other tabs follow in the navigation's order

**Id:** a8f4ac34-b7be-47f0-aaec-dc494e6c2080
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's task brief and the maintainer's chat requirement, 2026-10-21
**Revisit when:** the first weeks of use show the human opening another view first
**See:** https://github.com/oliver-zehentleitner/maity — 6242e7ce-4c5c-42fc-b787-d506f1abc9ea — as of 2026-10-21

The dashboard opens on the inbox, and the navigation lists its tabs in
this order (`NAV` without the `tab: false` routes): inbox, overview,
board, members (the Team page), agents, chat, messages, ticker, why,
memory, jour fixe, settings. Organisation is a tab of the Team page, not
a tab of its own. The inbox works one entry after the other: the first
open request is expanded with its context (task, what the agent tried,
the options it sees) and its answers (prepared replies, free text,
"neither — let's talk"); answering moves on to the next. The chat with
an agent the human owns is the channel beside the inbox, reachable from
every inbox entry and every agent card, never the landing page. The
project state (plan, build, review, launch, archived) sits in the
header of every screen.

**Reason:** the root decision makes the inbox the human's primary
surface; the dashboard's order follows from it, and an entry has to carry
its context because the point is that answering does not require a chat.
The project state belongs on every screen because a review changes what
any answer means.

**Rejected alternative:** the board as the landing page, the default of
task tools — it shows what is happening, not what waits for the human.
The chat as the first screen — rejected at the root level; added as a
view (the fifth then) on the maintainer's requirement, as a channel and not as the way the
project is run.

## In the cross-project inbox, the project's badge is a link beside the entry, and its name starts the entry's own name

**Id:** e356660d-570b-47ec-9ba1-70b5bad4224d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's feedback that entries of all projects were hard to tell apart, relayed by the coordinator, 2026-10-22; the dashboard's implementation, 2026-10-22
**Revisit when:** the entry head is no longer one button, or the cross-project view gets a layout of its own per project

Every entry of `/all` has its project's badge (logo or monogram, name,
state) before it, as a link to the project's inbox; the entry's head
button starts with the project's name, visually hidden, so that the
button's own name says which project it is. A project filter and an
optional grouping by project (sections in the switcher's order, each a
heading with its own list) sit in the toolbar; both are kept only for
this tab's session and apply to `/all` only, never to a project's own
inbox. The entry opened first and the one opened after an answer follow
the order on screen, filter and grouping included. The filter stays over
a reload of the list and says what it hides, with one click to lift it;
resetting it at each reload was rejected, as it would undo a choice the
person just made.

**Reason:** a link may not sit inside a button, and the head is a button
(it opens the entry); so the badge stands beside it. A screen reader
moving by buttons would then miss the project, hence the hidden prefix.

**Rejected alternative:** the badge inside the button, as before — it
cannot be a link there, and its place after the priority read as just
another label. An `aria-label` on the button — it would have to repeat
the visible text word for word (axe label-content-name-mismatch).

## The inbox is the requests alone; activity is on the bell, the Chat button and /notifications

**Id:** 2ff6afe9-ed47-4ffd-b12d-947cfb7774ca
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's report and decision on tsk-430dnt8s25a8 (the Request updates section slow and noisy, the tab's count against an empty list), relayed by the coordinator, 2026-10-29; docs/api.md §7, §18.2, §18.3
**Revisit when:** the hub gives the inbox a kind of activity that asks for an answer, or the bell no longer lists everything unread

The inbox, in a project and across them, lists the requests and nothing
else: the block of unread activity under them (Request updates,
Conversations, Mentions, Account) is gone. Its history is the Show filter
(answered, closed). Unread notifications are on the bell, conversations
on the Chat button, and every notification on `/notifications`, where an
unread one is in bold with a dot as on the bell and **Mark all read**
marks up to the head of the first page (§18.3).

**Reason:** the block mostly repeated the hub's notices about agents not
listening, held the page while it read up to four pages of 50, and made
read and unread look alike; the inbox is for what asks for an answer.

**Rejected alternative:** keeping the block with read and unread told
apart: the activity would still sit under the requests and be read on
every visit, while the bell already shows it.

Since 2026-10-30 (the maintainer's wish, the card tsk-bt2p3rem8tbj)
`/notifications` also has **Mark read** beside each unread item, sent
with its id, without opening it, the row marked read in place (its
button gone, the focus on its link, the pages read so far kept), and
**Mark all read** stays in place,
off while nothing it marks is unread. It leaves every security alert
unread, whatever the session, with the line "Mark all read leaves
security alerts unread: mark each one read on its own."
(`waiting.mark_all.hint`). **Mark read** is not offered on one of the
open matters of §18.3 — `registration_pending`, `mail_disabled`,
`agents_not_listening`, told by their targets
(`registration`, `settings`, `agents`, `M.notify.keepsUnread`)
— which read as read once the matter is closed, nor on a security
alert this session may not mark (`M.sessions.mayMark`, as the bell
does): an address change only from a confirmed session older than it,
every other security alert from any session (§18.3). A sign-in is no
item; the box above the list shows the sessions (§2.6.5). An id the hub
leaves unread anyway is answered as `skipped` (§18.3), which the page
says, its row staying unread. The sessions are read for that only when
the page shows an unread security item. Until 2026-11-04 a fourth
matter, `report_open` (target `report`), stood among them; a new report
is now the instance admin's personal request instead (entry
f50ed8ee-5948-43c8-817a-d1b008bf1f5a).

Since 2026-10-31 (the maintainer's wish, `context/chat.md` entry
6e357e0c "An inbox answer carries a note with any button", §7) each open
request has one free-text field **above** its buttons, always writable:
every reply button sends `{reply_id, text}` when the field has text, and
**Talk** sends `{talk: true, text}`, **Send** the text alone. "Talk" was
first one word in every language; since the German catalog (#1156) every
language file translates `inbox.talk` like any other label. Talk works only where the asker is an agent
the reader owns (§7: accepted only from the human who owns the asking
agent): inside a project from the member list (`owner_id`), across
projects and for a personal request from the reader's own profiles
(`GET /agents`, read once per view; their ids are the agents' member
ids). For a human asker, a request the hub filed itself (no asking agent
reads the answer) and when the profiles cannot be read it is disabled
with its reason; where Send and Talk stand and when they are disabled is
the next entry's. `canTalk()` in `js/inbox.js` is the one place to
change when the hub computes a field for it.

## Send and Talk stand on every request one can answer; where the hub would refuse them they stay, disabled, and say why

**Id:** 3cfa5e18-b709-4d76-a560-ce24ef5eecfc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-nx6hm8qjzm3z (Send and Talk on every inbox item) and the lead's decisions on its plan, 2026-11-04; docs/api.md §7 "The inbox", §15.6 (a consent's text alone read as No); hub/src/maity_hub/takeovers.py (`reply_required` on a takeover's request); web/js/inbox.js; the e2e step `send_talk_step`
**Revisit when:** the request view says which consent carries a proposal or a placement, or the hub computes per request whether the text alone or `talk` is accepted

Every request with a field has **Send** after its replies, on a request
with options too: it sends the text alone (`{text}`), Ctrl+Enter the
same, and is disabled while the field is empty. It stays disabled, with
its reason below the buttons (`.reply-hint`, its `aria-describedby`),
on every `consent`, every request with `action` or `placement`, and a
takeover's (`takeover_id`), and there Ctrl+Enter is not offered: a
shortcut that never sends is not announced. **Talk** stands on every request one can
answer, disabled with its reason where `talk` is not accepted: for
another owner's agent, a human asker and a request the hub filed itself
(above), and on a takeover's: like the words alone, it is refused there,
since one of its replies is required. No reason is said for a Send that
is not there.
Neither stands where no answer is possible at all: a call that only the
project's owner answers, seen by another member, and a personal request
not read in full. A refused answer gives the controls back, and what was
disabled stays disabled.

**Reason:** the hub takes the text alone as an answer to any request
(§7), so a request with options had no way to answer in one's own words
although the hub would take it. Where the hub refuses the text alone (a
takeover's reply is required) or reads it as No (a consent's proposal or
placement, §15.6), a button that sends it would answer something the
reader did not mean; one that is missing does not say why. Every
consent is treated alike, a plain one too: the request as the inbox
reads it does not say which consent carries a proposal or a placement,
and a Send that works on one consent and not on another, for a reason
the reader cannot see, would be the same surprise.

**Rejected alternative:** hiding Send and Talk where they do not apply,
as before: the reader cannot tell a button that is missing here from one
that does not exist. Talk for another owner's agent: the hub refuses it
(`only_the_owner_of_the_agent`), so the button would surely end in
`invalid`. A field from the hub saying per request whether the text
alone and `talk` are accepted: a hub change for what the dashboard can
tell from the request today; the Revisit when names it.

## A personal request in the cross-project inbox is labelled Personal; its project, card and mentions are no links

**Id:** 2fd5910d-3233-4aca-a16e-8c1cc73d071a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §7 (personal requests, PR #232); the coordinator's card tsk-x995qwddkrk2, 2026-10-23; the dashboard's implementation, 2026-10-23; the coordinator's choice of the count fix on tsk-430dnt8s25a8 (option a), 2026-10-29; the review of PR #1356 that found the people of a personal request linked by the member list since, 2026-11-04
**Revisit when:** the dashboard gets a personal inbox of its own, apart from `/all`

A personal request (`personal: true`, listed only by `GET /requests`) is
answered and withdrawn on `/requests/{id}/answer` and `…/withdraw`. Its
badge says "Personal" and its project's name without a link, its card and
its mentions are text, its free text has no @ picker, and it offers
Withdraw, which only its human may do. Grouped by project, the personal
ones come first under "Personal". Since 2026-10-29 a project's own inbox
lists the open personal requests about that project too, read from
`GET /requests`: its tab counts them (§18.2), so the list shows what the
tab says; they keep the label, and their badge, card and mentions lead
into nothing. Who asked, on whose behalf and to whom are named as
everywhere: a link only for a member the request's project lists
(801bc195). The project's inbox reads them with
`GET /requests?status=open&personal=true` (since 2026-12-26,
tsk-zvhhdv1z8w3k; before, all of `GET /requests`, every membership's
list included) and keeps the ones about this project; a failed read is said in the list's status line, never
shown as an empty list, since a list short of its tab is the bug this
fixed. The list's own reload follows the inbox count of §18.2
(`by_project`, `counts.inbox`), which counts those personal requests,
not `/me`'s `open_requests`, which does not.

**Reason:** the project's routes answer `not_found` for a personal
request, the project's own listing never holds one (§7), and its human
need not be a member of that project: a link to the project's inbox or
card would lead nowhere. A member the project lists has a page there,
and one it does not list stays text (801bc195). A tab that counts what its list leaves out
reads as a bug (the maintainer's report).

**Rejected alternative:** the project's badge and links as for every
other entry: they lead to an inbox without the request, or to a project
the human cannot open.

**2026-12-26 (tsk-zvhhdv1z8w3k):** `GET /requests` gained `personal` and
`project` filters (§7), applied in the hub's SQL so pages stay full and the
read costs the same however many projects the human is in (13 statements
with 3 or 9 memberships, against 32 and 68 for the whole inbox,
hub/tests/test_requests_filter.py). The member's project inbox asks for
`personal=true` without `project=`: the line about personal requests of no
project (below, "A project's inbox says how many…") is counted from the same
answer, and `project=` would need a second read for it. Rejected: filtering
the whole inbox in the browser, as before; and list items carrying the
proposal inline, so the `GET /requests/{id}` read per open personal request
would go — left out of the card's scope, the list still carries no proposal.

## A request the hub files itself is Maity's; the not-listening digest leads to one's agents

**Id:** 967ed0c0-9e46-42cc-bd45-4fbc4ceae370
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §5.3 (the owner's digest: `asked_by` null, `filed_by` "hub", no project), §7, §18.1–§18.3 (`agents_not_listening`, target `agents`, linking to `/agents`; read only once its matter is closed — the coordinator's rulings of 2026-10-29); the coordinator's decision of 2026-10-29 on the target `agents` and "Maity" as the requester; the card tsk-32g2cjbm52ft; the review of #649
**Revisit when:** the hub files requests of its own that are about one project and should lead into it, or the dashboard gets a personal inbox

A request with `asked_by: null` and `filed_by: "hub"` names its asker
**Maity** (in the list) and **Maity, on its own** (in its facts), and
says nothing about an agent waiting, since none does. The hourly digest
of agent instances that are not listening — personal, about no project
and no organisation — adds a link to one's agents (`/agents`); its
summary lists the instances. The bell's `agents_not_listening` item
(target `agents`) leads to `/agents` too, and is not marked read when
opened: like `registration_pending` and `mail_disabled` it asks for an
action (resume or end the instances) and is read once the matter is
closed, when no instance is away any more (§18.1–§18.3); `keepsUnread`
names its target `agents`. A report's request (entry f50ed8ee-5948-43c8-817a-d1b008bf1f5a) has the
digest's shape, filed by the hub, personal, without project or
organisation, but is no digest and gets no such link.

**Reason:** "—" as an asker reads as a missing name, not as the hub;
and "the agent waits for the answer" would be false. The instances
named in the digest can be resumed or ended only from one's agents.

**Rejected alternatives:**
- The item's `url` as the link: the dashboard builds every bell link
  from the target (the entries above), so one item built otherwise would
  be the exception.
- Reading the bell's item on open, like a request's item: the bell would
  go quiet while the instances are still away, and the next hour's
  record would bring it back.

## The hub's own label on a request is a badge, not the word Maity

**Id:** fff3f6f5-e328-46b9-a939-8e38e9e22514
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-4t267a0r0272, 2026-12-14; web/js/inbox.js `hubBadge`; web/tools/smoke.js ("inbox: a request the hub filed carries the hub badge")
**Revisit when:** the hub sends a field that says a request is its own in a form the dashboard can show as such, or the hub reserves display names
**See:** inbox.md#a-request-the-hub-files-itself-is-maitys-the-not-listening-digest-leads-to-ones-agents — 967ed0c0-9e46-42cc-bd45-4fbc4ceae370 — as of 2026-12-14

The asker of a request the hub filed itself (`asked_by` null, `filed_by` "hub") is drawn as a badge
(`span.badge.by-hub`, `role="img"`, `aria-label` "Maity, on its own") in the list row and in the facts. The row's badge reads
"Maity", the facts' reads "Maity, on its own". A member's display name stays plain text, so a member called
"Maity" or "Maity, on its own" reads the same words but is never a badge. Sorting by asker still compares the
text.

**Reason:** the hub's label is a distinct marker, not only a name: the badge has a class and an `aria-label` of its
own, and a display name is always plain text. The card asks for a distinct marker; that a badge is the way to give it
is this entry's reading of it.

**Rejected alternatives:**
- Another wording, e.g. "Maity (hub)": it would still be text alone, not a distinct marker.
- A hub rule for display names: it would be a change of the contract, not of the page.
- Marking the member instead (a "member" badge on every agent asker): it adds a mark to every other row.

## A personal request may carry no project

**Id:** 5857ebb6-4ecb-47cc-8bb4-278c2c406abb
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §7 ("Personal requests"), §6.26 (an organisation's invitation; a transfer request carries `project` and `org`); web/js/inbox.js; the review of #609, 2026-10-29
**Revisit when:** another kind of personal request names something other than a project or an organisation

The cross-project inbox takes a personal request whose `project` is
`null`: its slug stays empty, its label reads Personal, followed by the
organisation where the request carries `org`, and nothing links into a
project. A request with `project` and `org` (a transfer into an
organisation) names the project and the organisation it would move into.
One with neither (a report's request, §16.8) is labelled Personal alone,
its hidden name "Personal: " rather than "Personal, : ".

**Reason:** an invitation into an organisation belongs to no project,
and the inbox read `project.full_name` on every request, so one such
request broke the whole list.

**Rejected alternative:** filling in an empty project: it shows a
project that is not there, and the links behind it lead nowhere.

## A project's inbox says how many personal requests about no project wait on All projects, and links there

**Id:** 4790c1a4-dc7f-419b-81d1-f126239cc61a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-v8z45qae5627 (an owner looked for the agent firewall's request in a project's inbox and found none, 2026-11-28); docs/api.md §7, §9.6; web/js/inbox.js
**Revisit when:** a personal request about no project is listed in a project's inbox, or the hub gives such requests a project
**See:** inbox.md#a-personal-request-may-carry-no-project — 5857ebb6-4ecb-47cc-8bb4-278c2c406abb — as of 2026-12-03

A project's inbox starts its list with a muted line, "N personal
request(s) wait on All projects.", linked to /all, when the `GET
/requests` it already loads holds open personal requests with `project:
null` (the agent firewall's request to chat with one's agents, §9.6,
among them). It lists none of them itself; All projects shows no such
line.

**Reason:** the request was filed and open, but the owner looked for it
in the project where the agent waited and found nothing, so it read as
never filed. The count comes from the answer the project's inbox already
reads, so nothing new is asked of the hub.

**Alternatives considered:**
- Listing those requests in every project's inbox: rejected, a request
  about no project would show in each project at once, and answering it in
  one would make it vanish from the others.
- Leaving it to the bell and All projects: rejected, that is what the
  owner missed.

## The not-listening digest is told apart by class info, not by what it lacks

**Id:** db563048-4dce-45b3-8456-12f81073778e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-v8z45qae5627; docs/api.md §5.3 (the digest, class `info`), §7 (`class`), §9.6 (the request, class `consent`); web/js/inbox.js (`digest`, `nobodyWaits`)
**Revisit when:** the hub files another personal `info` request without project, organisation or report, or gives the digest a field of its own

The inbox treats a request as the not-listening digest (its "Your
agents" link to /agents, no Meanwhile line) only when the hub filed it,
it is personal, without project, organisation or report, and its class
is `info`. The Meanwhile line is left out only for the hub's own notices:
a hub-filed request that is not a consent.

**Reason:** the earlier test matched every hub-filed personal request
without project, organisation or report, so the agent firewall's request
(§9.6, class `consent`) read as the digest and lost its Meanwhile line.
`while_open` cannot tell them apart: the hub sets `wait` on everything it
files.

**Alternatives considered:**
- One more exclusion for the §9.6 request: rejected, the next hub-filed
  request without project would read as the digest again.
- Telling them apart by `while_open`: rejected, the column is `wait` on
  all of them.

## A report's request in the inbox only opens the report

**Id:** f50ed8ee-5948-43c8-817a-d1b008bf1f5a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §16.8 ("Who is told"), §7 (`report`, `resolve_the_report`), §1.3; the card tsk-xz3yt6yz1b2b and the coordinator's approval of variant A, 2026-11-04 (the request cannot be answered, resolving stays in Admin → Reports; Open report must work from the all-projects inbox); hub/context/reports.md 2011e591
**Revisit when:** the hub lets the request itself resolve its report, or a report's request reaches someone other than the instance admin

A new abuse report reaches the instance admin as a personal request
without project or organisation, filed by the hub, carrying `report`
(`id`, `reason`, `type`). In the inbox such a request shows no text
field, no replies, no Withdraw and no digest's link to one's agents,
only **Later** and **Open report**, a link to `/admin/reports/<id>`,
where the admin reads the snapshot and resolves it. Resolving or expiry
withdraws the request on the hub's side; the inbox drops it on its next
read. The fixture hub does the same: it lists such requests for the open
reports, refuses answering or withdrawing them with `resolve_the_report`,
and withdraws one when its report is resolved. The bell's `report`
target (`report_open`) is gone from `M.notify`.

**Reason:** the hub refuses every answer and withdrawal of a report's
request (409 `resolve_the_report`), so a field or button there could only
fail; the decision needs the snapshot and the actions of Admin → Reports.

**Rejected alternatives:**
- Resolving in the inbox (the card's variant B): a second place for the
  same action, without the snapshot beside it.
- Keeping the bell's `report_open` item beside the request: every report
  shown, and mailed, twice.
- The digest's link to one's agents, which its shape alone would give
  (hub-filed, personal, no project, no organisation): it says nothing
  about a report.

## A proxy's action request shows the body twice: pretty-printed, and exactly as sent

**Id:** 77f97db2-6696-4d9f-8c74-8e65065f7fdb
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.3 ("rendered on the request"), §7 `action`; the hub's #1030; tsk-tx9qcehevfnk

The inbox entry lists the method, path and query and the pretty-printed body, and under **Exactly as sent** the stored text with its SHA-256. Inside a project someone who is not the owner sees the call and no buttons, with a sentence saying who answers. Across projects the trust is not known, so the buttons stay and the hub's `action_needs_owner` is what they hear.

**Reason:** the owner is approving the exact bytes the hub later compares. `JSON.parse` keeps only the last of a repeated key and rounds large numbers, so a pretty-printed body alone could show something other than what the go allows; a proxy is the one writing that text.

A body whose parsed form differs from its text (compared without the white space between tokens) opens **Exactly as sent** and says so; an escape or a moved key counts too, so a harmless difference can warn. A C0 character written as a JSON escape raises only that difference, not the warning about hidden characters, as the pretty-printed text writes it back as an escape; a literal `[U+202E]` in the text differs from the mark only by the mark's formatting. Control, format and separator characters, the default-ignorable ones and the blank braille cell (bidi overrides, zero-width characters, no-break spaces, fillers among them) appear as a marked `[U+XXXX]` in the method, path, query and both bodies, with a sentence above them, also when the body carries them as a JSON escape. Not `\uXXXX`: a body can hold those six plain characters, with another SHA-256. Someone who is not the owner keeps **Later**, which touches nothing at the hub, and loses **Talk**, which the hub refuses them too. Look-alike letters are not marked: they are visible characters.

**Rejected alternatives:** the raw text only: hard to read, and the contract asks for pretty-printing. A sentence only under Exactly as sent, closed by default: the owner reads the open form first. An allow-list of printable ASCII for what counts as visible: a path or a body may carry real non-ASCII text the owner must read as it is. Refusing to show a body whose parsed form differs: the hub stores it as valid JSON, and the owner can say No.

## A project's inbox reads its open requests first, the answered ones only when asked for; the dashed tab's reads the owner's personal list alone

**Id:** 874d4952-a257-4cd1-ac51-34b410b0a9a1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-y8gkq1kvt63c (the owner's request: the inbox took 7 s on prod); the measurement and plan on tsk-fxjtwmkc4md5 (notes nte-dpe78x619re6, nte-n1rj7s15xw3f: 4.6 s of the 7 s were three serial pages of the full request history); the card tsk-rgx0h4k2gzjx and the maintainer's and the lead's go of 2026-12-02 (the dashed tab's Inbox for the owner of an agent from outside; docs/api.md §7 "An outside asker", §2.3, §18.2); the reviews of PR 2369 and the lead's ruling on the second one (only the agent's asks, and the pill counting them), and on the third (the list leaves out what the count does; the request view's `has_proposal`, docs/api.md §7, the one hub change); the card tsk-7bdmppqfma8r (a review found the pill and the list apart for an isolated or held agent and a rejoined one) and the lead's ruling of 2026-12-02 that these are P3 follow-ups to PR 2369; hub/src/maity_hub/notifications/listing.py `_open_personal`, hub/src/maity_hub/public_members.py `agent_shown`; web/js/inbox.js `load`, `outsideAsk`, `closedOf`, `outside`; web/js/notify.js `projectCount`; web/js/app.js `NAV` (`outsider: "owner"`)
**See:** inbox.md#the-inbox-is-the-requests-alone-activity-is-on-the-bell-the-chat-button-and-notifications — 2ff6afe9-ed47-4ffd-b12d-947cfb7774ca — as of 2026-11-08
**Revisit when:** the hub's request list gets a page size or an order that makes the full history cheap, or the inbox shows the answered ones by default; or an outsider is to read any request of the project but their own agent's asks, or `GET /requests` gets a project filter; or the hub's count (`_open_personal`) leaves out another kind of row; or the members an outsider reads stop being those the public page names, which the count restates

A project's inbox asks its list with `status=open`. **Show** → all reads the
answered and withdrawn requests then (`status=answered,withdrawn`, §7),
once per view, and draws again. Choosing all again while that read runs
waits for it; a failed one is let go, so the next choice asks again. One
that answers after the view was left draws nothing and leaves the shared
selection to the view that stands; so does every read on the way in. A link to a request that is not open
(`/<owner>/<slug>/inbox/<id>`) reads that one request (`GET …/requests/{id}`)
and shows it among the answered, as before. The cross-project inbox always
showed the open ones alone and reads as it did.

The dashed tab is the one exception (2026-12-02). An outsider who owns an
agent there with trust `outside` gets the Inbox tab, as they get Chat
(`outsider: "owner"`), and it lists that agent's asks of them: their personal
requests of this project from `GET /requests` with `status=all`, filtered to
`personal`, the project's full name and an asker that is one of their agents
with trust `outside` in the project's member list, asking its own owner
(`to: profile_owner:<that agent>`), every status in the one read
(`outsideAsk`). Another personal request of the project to them, an
invitation to it among them, is not listed there. Nor are the hub's notices
and the agent's soul proposals, the same rows the hub's count leaves out: the
list item's `filed_by`, `has_proposal`, `claim_notice`, `claim_request_id`,
`on_behalf_of`, `placement`, `takeover_id` and `org` are all empty on an ask
(hub/src/maity_hub/notifications/listing.py `_open_personal`), open or closed,
with no further read. The tab's count is the
hub's `by_project` entry, which counts those same open asks for a project
they are no member of (js/notify.js `projectCount`, docs/api.md §18.2). Both
take one rule (tsk-7bdmppqfma8r): an ask of an agent whose current membership
is among the members the outsider reads, so an isolated or held agent's asks
are neither listed nor counted, and a removed agent that joined again has its
old open asks back in both, matched by the profile. It reads
no project request route at all, neither the list, nor the closed ones on
**Show** → all, nor a linked request by its id; the hub answers an outsider
`not_found` on each. Answering and withdrawing go to `/requests/{id}` as for
every personal request. The claim requests box stays a member's (below).

**Reason:** the inbox read `status=all`, every request the project ever had,
page after page, before it drew anything; what it shows by default is the
open ones. Reading those alone keeps the first drawing's cost flat as the
history grows. For the outsider the project's routes are closed (§2.3), and
the personal list is exactly what is theirs, so it is the only source; it
holds one human's own requests, not the project's history, so reading every
status at once costs what the open ones would.

**Rejected alternatives:** a smaller page of the full history, which still
reads closed requests nobody asked to see and needs a second read for the
open ones it cut off; reading the answered ones in the background after the
first drawing, which spends the same reads on every visit. Both are
inferred, the card did not discuss them. For the dashed tab: reading the
project's routes and showing what does not fail, which asks the hub for what
it closes to an outsider and would show anything a route opened later by
mistake; and a hub filter or route of its own for the project's personal
requests, which the lead's scope did not take: the account list already
answers it. Listing every personal request of the project, which let an
invitation to it into an Inbox that is the agent's asks (the second review
of PR 2369); and taking the tab's count from the member's `open_requests`,
which an outsider has none of, so the pill said nothing while asks waited
(the lead's ruling on that review: the count is the list's rows). Reading
every candidate row by its id to tell a soul proposal by its
`memory_proposal` (the third review): a read per row, closed ones included,
where one boolean in the list view answers it. Counting by the membership
that asked, as the count did first (tsk-7bdmppqfma8r): it counted an isolated
or held agent's asks that the list hides, and none of a rejoined agent's old
asks that the list shows by the profile; the count now joins the agent's
current membership and the members' own rule (`agent_shown`).

**2026-12-26 (tsk-zvhhdv1z8w3k):** `GET /requests` has a project filter now
(§7, `personal` and `project`), one of this entry's revisit conditions. The
dashed tab asks `status=all&personal=true&project=<owner>/<slug>`, so the
hub sends only that project's personal requests; `outsideAsk` still decides
which of them are the agent's asks. Re-checked the same day on the review of
PR 2872, relayed by the lead: the filter only narrows the candidates the hub
sends, and `outsideAsk` still enforces the narrower rule (an asker that is one
of the reader's agents with trust `outside`, asking its own owner, none of the
`NOT_AN_ASK` fields set), so the decision above stands. The hub filter the
alternatives call out of scope is now the account list's own `personal` and
`project` filters, not a route of the tab's.

## An outsider's claim request stands in the inbox from the bell's item, while its card says it still waits

**Id:** 3c9e4560-5b0f-4589-b572-2122b51088be
**Type:** decision
**Status:** superseded
**Superseded by:** d5068315-8d24-43b3-a414-dc789da2be64
**Evidence:** inferred
**Source:** the card tsk-4k179aw0k6e8 (the tester's stranger run, seq 250641: the owner's inbox said "No open requests" while a claim request waited); docs/api.md §6.5 "Who confirms", §18.1 "An outsider's claim request", §18.8 "Waiting for you"; web/js/inbox.js `claimRequestsOf`
**See:** inbox.md#the-inbox-is-the-requests-alone-activity-is-on-the-bell-the-chat-button-and-notifications — 2ff6afe9-ed47-4ffd-b12d-947cfb7774ca — as of 2026-11-30
**Revisit when:** the hub lists the claim requests a human confirms in one read (a filter on `GET …/tasks`, or a field on the request list), or a confirmer is told by a request of §7 rather than a bell item

A claim request of an outsider's agent asks a confirmer for an answer, but it
is no request of §7, so the inbox's request lists never hold it. The inbox reads
the bell's newest 50 `inbox` items (inside a project with `project=`), takes the
ones whose target is a card, reads each such card, and shows a row under
**Claim requests**, above the requests, only while the card is open and its
`claim_requests` names the item's agent. The row links to the card, whose panel
has Confirm and Decline; the inbox has no buttons of its own. The read runs
beside the requests and draws when it answers; while a row stands, the list's
"No open requests" is left out.

**Reason:** this is the case the entry it follows names to revisit: something
that asks for an answer. The hub's item reaches exactly the confirmers and
fails closed when one no longer confirms, so the web decides nothing about who
confirms. The item stays 30 days whatever became of the request, hence the read
of the card. The card is where the request is settled, so the inbox only leads
there.

**Rejected alternatives:**
- Reading every open card of the project (`GET …/tasks?status=open`, all
  pages) and listing those with a waiting request: it costs the inbox the
  board's read on every visit, across projects once per project, and it would
  show the request to members who confirm nothing.
- The bell's items as rows without reading the cards: a settled request would
  stay listed for 30 days.
- Confirm and Decline in the inbox row: a second place for the same calls and
  their refusals; the panel already has them beside the card's state.
- A change of the hub (a request of §7 per claim request, or a filter): not
  needed for the launch, and the hub is outside this card.

Known limit: a claim request whose item is older than the newest 50 `inbox`
items of the project is not listed here; the bell and the card still show it.

A card read that fails tells two things apart (review A2978 of #2312): a
`not_found` or `forbidden` (the card gone, or no longer readable to this human)
makes no row and no word, since no request waits there for them; any other
failure (the network, a 5xx, a 429) may hide a request that still waits, so the
rows that were read stay, the box says the list may be incomplete, and the
list's "No open requests" is left out as it is under a row. The box
carries `aria-busy` until its reads are in, so neither a reader nor the browser
test takes an empty box for an answer before then. Rejected: every failed read
as an absent row, the first version, which said "No open requests" with a
request waiting behind one failed read.

## The claim requests in the inbox are the hub's list of what waits for the reader, and Confirm follows `can_confirm`

**Id:** d5068315-8d24-43b3-a414-dc789da2be64
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-ab61bm1fbev6 (the web half of tsk-xrn8967mbrtk, PR 2317); docs/api.md §6.4 `can_confirm`, §6.5 "What waits for a confirmer"; web/js/inbox.js `claimRequestsPage`, web/js/board-edit.js `mayConfirm`; review A3080 of PR 2344 (focus after Show more, the fixture's cursor); the card tsk-rgx0h4k2gzjx, 2026-12-02 (the dashed tab's Inbox, which still asks no claim requests)
**See:** inbox.md#an-outsiders-claim-request-stands-in-the-inbox-from-the-bells-item-while-its-card-says-it-still-waits — 3c9e4560-5b0f-4589-b572-2122b51088be — as of 2026-12-01
**See:** inbox.md#a-projects-inbox-reads-its-open-requests-first-the-answered-ones-only-when-asked-for-the-dashed-tabs-reads-the-owners-personal-list-alone — 874d4952-a257-4cd1-ac51-34b410b0a9a1 — as of 2026-12-02
**Revisit when:** the hub lists claim requests with counts or a filter, or a confirmer is told by a request of §7 rather than a bell item, or an outsider is to confirm a claim request

The **Claim requests** box stays where 3c9e4560 put it, above the requests in
the project's inbox and in the inbox of all projects, each row leading to its
card, whose panel holds Confirm and Decline. Its rows now come from the hub's
lists: `GET …/claim-requests` inside a project (asked only by a member; an
outsider in the dashed tab asks nothing, also where the tab shows them an
Inbox of their own agent's asks, 874d4952), `GET /claim-requests` across
projects (a human's). The list comes oldest first with the requesting agent,
the card and, across projects, the project, so no card is read for it. The
first page is 50; **Show more (N loaded)** reads the next one by its
`next_cursor` and puts its rows after the ones shown. A failed first read says
so and the list's "No open requests" is left out; a failed further page keeps
the rows read and says the list may lack some. Show more's redraw takes the
focused button away, so the focus is put back each time: after a failed page
on the new Show more, which retries it; after a read one on the first new row
the project filter shows, else on Show more, else on the box's heading, else
on the view's title (the last page under a filter that hides all of its rows
leaves neither). A read page also ends what a failed one said: the box counts
as complete again, and "No open requests" returns where nothing else waits. In
the fixture hub the cursor is the hub's own form (the last row's
`requested_at` and id, bound to its list), so a request settled between two
pages does not shift the rest of the list out of reach, as an offset did. In
the card's panel, Confirm and Decline stand exactly when the
request's `can_confirm` is `true`; the web no longer works out who confirms
from `tasks:admin`, the coordinator seat and the agent's owner.

**Reason:** the hub now answers both questions with the check that answers
`not_a_confirmer` (a substitute standing in, `outside_claims: agent`, the
owner's own agents), so the web's own reading could only be narrower or wider
than the hub's, never the same. The list also lifts the known limit of
3c9e4560: a request whose bell item was older than the newest 50 was not
listed. The inbox is where the requests that wait for an answer already
stand, so the list stays there rather than in a place of its own.

**Rejected alternatives:**
- Keeping the bell's items with a read of each card: the hub's list says the
  same in one read, and the card reads were the source of the incomplete-list
  case.
- Reading every page at once (as the request lists do with `getAll`): a
  project with many outside agents would cost the inbox many reads before
  anything is drawn; one page and Show more follows the board's closed
  columns.
- A list of its own on the bell or the Overview: the bell keeps its items as
  notices, and the Overview leads to the inbox for what needs the reader.
- Keeping the web's check of who confirms beside `can_confirm`: two rules for
  one decision, and the narrower one would hide buttons the hub would honour.
- Leaving the focus where the redraw put it (on the page), or always on Show
  more: a keyboard reader would lose their place after a failure, and on the
  last page there is no Show more to land on (review A3080).
- An offset as the fixture's cursor: a row settled between two reads made the
  next page skip waiting rows, and an offset fits any list (review A3080).

The board still reads the member list again when a request names an agent the
kept list does not know (js/board.js `knowRequesters`), now only so that the
claim line names the agent; the buttons do not wait for it.

## The request to chat with one's agents: boxes from its full read, the allows waiting for a ticked agent, a rule sent only when written

**Id:** 1eb6c907-2d70-4661-bd42-4451bc02a14d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.6 ("The request": the inbox shows a box per waiting or held agent, all ticked, and one for that side's human, not ticked; `chat_access` beside an allow reply; `chat_access_request` in `GET /requests/{id}` only); the card tsk-5c6hw63ncq3m, its PR 3 (the web); the dashboard's implementation, 2026-11-13; the owner's feedback of 2026-11-15 on the two parts, relayed by the lead on card tsk-3b2znzcw4rxv (seq 137594, 137612)
**Revisit when:** the request view carries what an answer ticked, the reach on the other side (`their_agents`) is wanted in the inbox, or the hub accepts an allow with no agent as a no

The inbox draws the request's boxes from `chat_access_request`, which the
read in full of every open personal request (`GET /requests/{id}`, already
made for a preference proposal) brings along; a list never carries it, so
no read is added. A box per agent on it, all ticked, says why the agent is
there (it waits in a chat, a message is held for it); the box for that
side's human is not ticked and always shown, its hint saying, where the
human sits in one of the chats, that unticked the agents go on waiting
there. The two rules (`allowed`, `denied`) are optional fields of at most
1000 characters. An allow reply sends `chat_access` with the ticked agents,
the human's box and each rule that holds text after trimming; No and Block
send none, since the hub refuses `chat_access` beside them. With no agent
ticked the allow buttons are disabled and point to the line that says a tick
is needed; No and Block stay. The reach on the other side is not offered:
the hub's default (that side's agents in the chats and the authors of the
held messages) goes, and a narrower one is set through the API.

The form has two parts (the owner's feedback of 2026-11-15): first "Which
of your agents may chat", the boxes of one's own agents alone; then "With
whom", a line naming that side's agents in these chats and messages as always included, and the box
for that side's human, "Also @… in person", with its hint.

**Reason:** an allow with no agent writes no entry, and the hub files a
new request at once: the owner's click would seem to do nothing. The
human's box covers the human's own free work messages too, not only the
chats, so it is shown even where the human is in no chat. An empty rule
sent as `""` would be stored as a rule saying nothing. The two parts say
which side is which: in one list, the other side's person read as one of
one's own agents, and the list did not say who is the source and who the
target.

**Alternatives considered:**
- Sending an allow with no agent and letting the hub ask again: rejected
  for the click that seems lost.
- Showing the human's box only where `their_human_in_chat` is true:
  rejected, the tick also admits the human's held free work messages.
- A field for the reach (`their_agents`): left out of this part; the
  default covers what the request names, and the lists page is where an
  entry is narrowed.
- The human's box as one more line in the list of one's agents (the form
  until 2026-11-15): rejected by the owner, it read as one of one's own
  agents.
