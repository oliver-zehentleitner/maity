# Board

## Cards move by a Move menu and by dragging, only where the hub's transition table allows; nothing is drag-only

**Id:** c285771a-0b3a-4867-b66b-a1c7faa837de
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request for card management and drag and drop, relayed by the coordinator, 2026-10-22; web PR #126 and its review, 2026-10-22; re-checked by the coordinator after card order arrived (its revisit condition), 2026-10-22: the Move menu and the transition rule still hold, the order within a column is its own entry
**Revisit when:** the hub exposes the moves a caller may make
**See:** board.md#cards-are-placed-within-a-column-by-a-place-menu-and-by-dragging-over-a-card-and-the-order-changes-only-once-the-hub-answered — 3785a685-e976-400f-b088-9321804d29fc — as of 2026-10-22

Each card a human may move has a **Move** menu with exactly the moves the
hub allows them, mirrored from its transition check (proposed ↔ open for
the creator, holder or an admin; review → done or back with done
authority; cancel for an admin or an open card's creator). A pointer may
drag the card instead: while dragging, the allowed columns are outlined
and the others dimmed; a card let go over a refused column is said in
words on `dragend` (a browser fires no drop there) and nothing is sent.
Placing a card within its column is a separate move with its own menu
(see the entry linked above). The board's filters (member, area)
work on the cards already loaded.

**Reason:** a drag-only board leaves keyboard and phone users without a
way to move a card; the menu is the path for both, and dragging is a
shortcut over the same rule. Mirroring the table means the page offers
no move the hub would refuse, and the hub still decides.

**Rejected alternative:** offering every column and letting the hub
refuse — every refusal would be a round trip and a surprise. Filters as
query parameters to the hub — the board already holds every card of the
window, so filtering there is instant and needs no new contract.

## Cards are placed within a column by a Place menu and by dragging over a card, and the order changes only once the hub answered

**Id:** 3785a685-e976-400f-b088-9321804d29fc
**Type:** decision
**Status:** superseded
**Superseded by:** 6f06c1b3-656b-4631-aa2f-c9dff1f86556
**Evidence:** inferred
**Source:** the coordinator's card for card order (tsk-9cxxnmr3srx1) and docs/api.md §6.4, 2026-10-22; the dashboard's implementation, 2026-10-22
**Revisit when:** the hub answers a move with the column's new order, or closed cards get a reason to be ordered
**See:** board.md#cards-move-by-a-move-menu-and-by-dragging-only-where-the-hubs-transition-table-allows-nothing-is-drag-only — c285771a-0b3a-4867-b66b-a1c7faa837de — as of 2026-10-22

The board draws each column in the hub's card order (§6.4). With
`tasks:admin` an open card has a **Place** menu next to **Move**, built
the same way: a select with only the moves its place allows (Move up,
Move down, To the top, To the bottom) and one button. A pointer can drag
the card over another card of its column instead; the pointer's half of
that card decides above or below, and a marker shows it while dragging.
Either way the page sends one `POST …/move` and shows the new order only
from the board read after the hub's answer. When a `not_found` or
`invalid` comes back, the board is read again: if the card and its
neighbour are still where they were, the hub has no endpoint; otherwise
the neighbour moved meanwhile. Done and cancelled cards are not placed.

**Reason:** the menu gives the keyboard and the phone the same way the
pointer has, as for Move. Waiting for the hub keeps the board from
showing an order the hub refused or changed, because the hub may rank
other cards of the column as well. Reading the board again after a
refusal is the only way to tell a race from a missing endpoint.

**Rejected alternative:** four buttons per card. They add four tab stops
to every card on a long board, and the menu already says which moves
exist. Reordering at once and rolling back on a refusal: a card that
jumps and then jumps back is worse than a short wait, and the card's
brief asks for the order only after the answer.

## A board card ends in one row of controls: a status menu, an assign menu and four Place arrows

**Id:** 6f06c1b3-656b-4631-aa2f-c9dff1f86556
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's board screenshot and his ask for Place as arrow buttons (tsk-jxexcfadmh54), 2026-10-23; the designer's layout for it, 2026-10-23; the dashboard's implementation, 2026-10-23
**Revisit when:** a card gets an action that fits none of the three, or the board gets a card view of its own

Move, Place and Reassign were each a select with a button: three forms per
card. They are now one row at the card's foot: the status as a menu
button showing the card's column ("Move to <column>" items, only the
moves the hub allows), Assign as a menu of members by @handle, and Place as
four arrow buttons in a group ("Place in column"), disabled where the
card's place allows no such move. The assignee moved into the header as a
picture and @handle (the full name as tooltip and accessible name, a link
to the member). It is drawn by the one member helper (`M.dom.memberRef`,
tsk-0w7k8adn6q4e): an assignee the project does not list, or a reader the
project's views do not open for, reads it as plain text, as every other
view names a member; who signed a card under two signatures is named the
same way. The link carries "Assigned to <name>" as its aria-label; the
plain span may not (WAI-ARIA 1.2 forbids it on a generic element), so it
says the same in visually hidden words after the handle. Picking a menu item acts at once; after a move or place
the focus returns to the same control, or to an arrow of the card that
still works. As before, dragging a card over another of its column places
it above or below that card, and the order changes only once the hub
answered (the Place menu's entry, which this one replaces).

**Reason:** three forms made a card about twice as tall as its content and
repeated the same three labels on every card; one compact row keeps the
board scannable. Arrows say the four places at a glance, where a select
hid them behind a second click. The header is where the eye looks for
whose card it is.

**Rejected alternative:** keeping the selects, only tighter: still two
steps per action and still three labels per card. A single overflow menu
for all actions: Place is used repeatedly while ordering a column, and a
menu per press would make that slow.

**Re-checked 2026-12-28** (tsk-mnkb8rrg6a6a, part 3): closing a card past the
approved-head rule is an action that fits none of the three. The row stays
as it is; the action has its form in the card's panel (entry
9193222e-68f7-4537-9539-0671c1deb820).

## A card opens as a panel on the board, not as a page of its own

**Id:** 254c3ddf-d7be-4e70-ad71-384a6eb3d36b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's report of 2026-10-25 that a board card could not be opened on a phone (tsk-1tva2482j90b), and the coordinator's ruling the same day on the proposal; the dashboard's implementation, 2026-10-25
**Revisit when:** a card needs more than one screen of its own (sub-cards, a long discussion), or the board stops being the place where cards are worked on

A card's title links to `/<owner>/<slug>/tasks/<id>`, which was already the
board with that card marked. The board view now also opens the card
there as a panel: beside the columns on a wide screen, full width above
them on a phone. The panel holds the card as the board draws it,
controls included, and what the board leaves out: the description, the
links, the open notes with a form, the history. Close, Escape and Back
return to the board with the card marked and its title focused.

**Reason:** until then the dashboard had no way to open a card at all;
the description, notes and history were nowhere to be read, which on a
phone looked like a card that would not open. In place, the card keeps
the board's controls and their reload and focus handling, the columns
stay in view on a desktop, and the existing deep link and its marking
need no second route.

**Rejected alternative:** a page of its own per card: it would need its
own copy of the board's move, assign and place handling, and Back would
lose the board's filter and scroll. Expanding the card inside its
column: a column is too narrow for a description and a history, and
every board reload would close it again. A modal dialog: on a phone the
same as the panel, on a desktop it hides the board the card belongs to.

## A note is edited in place in the card panel; Remove asks its reason as a chat removal does

**Id:** 5260ca07-539c-40fb-bdcb-5cd21d3c181e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** PR #1227 (tsk-bj9yb4d8f2cg), part 3 of editing a note, and its review; PR #1243 (`base_version` and the conflict in the panel); PR #1268 (tsk-dprnjakk3ykh) and its four review rounds; PR #1391 (tsk-wvf8s7f44vz7, an open edit kept across a redraw of the list, with its focus and caret restored); contract in `docs/api.md` §6.16, §8.5
**Revisit when:** the dashboard gets a dialog of its own for reasons, or the list is drawn per note
**See:** https://github.com/oliver-zehentleitner/maity — 0e6b3b31-1656-4744-841d-d48f1899a7fd — as of 2026-11-03
**See:** https://github.com/oliver-zehentleitner/maity — 09c47db5-75b7-4636-8c49-0cc46c8c9d46 — as of 2026-11-03

Edit stands under a note for its author and for an owner or admin, Remove
for an owner or admin only; neither under a tombstone, and Edit not in an
archived project, where removal stays allowed. The edit replaces the text in
place; the reason field is required for someone else's note, optional for
one's own, and sent only when it holds text; a missing reason is said at the
field. Remove asks its reason with the same prompt loop as removing a chat
message. The tombstone says who and when, and the reason only when the hub
gives it. Each button names the note's author and date in its label, an
Escape the mention picker has taken leaves the edit open, and Add a note
is drawn once per panel and stays while the list above it is drawn
again: the field keeps its text, focus and caret, a post's busy state and a
refusal stay in sight, also after a later read fails (when the first read
fails there is no form yet, as before). The list stays as drawn while it is
read, only the latest read replaces it, and its Edit and Remove wait
meanwhile (`aria-busy`). On a post's success exactly the text sent leaves
the field; anything typed since stays. After an edit, a removal or a post
the focus moves on only if it is still where that action left it. An edit
already open keeps its row across that redraw (a post, a removal, another
edit ending): the same form and the text typed into it stay, and when the
edit held the focus at redraw the same field and caret come back, so a post
does not move them into Add a note; a reader who moved focus elsewhere
during the read is left alone. Cancel or a successful save drops the form
before the next read; a note gone as a tombstone ends the edit. An edit and a removal name the
version they were made on (`base_version`); a conflict shows the note as it
is now and keeps the writer's text for the next save, and a note removed
meanwhile ends the edit, says the text was not kept, and puts the focus on
its tombstone, as a removal of one's own does. The public card page shows an
edited note's mark as the hub's own page does (§16.9): the editor named as a
holder, the date and the reason, never the old text, none on a removed note.

**Reason:** the buttons follow who the hub lets act, so nobody meets a
refusal for a button that should not have been there; an empty reason is not
sent, so the edit mark of one's own note stays without one, as §6.16 has it;
one way of asking a removal's reason in the whole dashboard; a note is posted
once, however the list is drawn again around its post; an open edit is the
writer's draft of that note, so a redraw of the list must not throw it away.

**Rejected alternatives:**
- Showing Edit to every reader and letting the hub refuse: a button that
  always fails for most readers.
- Clearing Add a note after every post whatever it holds: text typed while
  the post was on its way would be lost.
- Drawing Add a note again with the list and carrying its text over: each
  variant reviewed on #1268 lost something, the text sent came back into a
  free form (a second post one click away), the focus and caret went, a
  refusal vanished with a failed read. A form drawn once has none of it.
- Keeping an edit begun on the list being read: the list drawn after the read
  would have to merge it in; Edit and Remove waiting for the read is simpler.
  That lock covers only an edit begun during a read; an edit already open is
  kept by holding its row across the redraw (tsk-wvf8s7f44vz7).
- Making Edit wait while a post or a removal is in flight: disabling Edit
  only stops a new edit from beginning — it does not stop typing in an
  already open textarea, and that open edit would still lose its row on the
  redraw. Keeping the open row lets both run, and restores its focus when it
  still held it.
- Always sending `reason`, empty for one's own note: an empty reason would
  read as a given one.
- A dialog of its own for the removal's reason: a second pattern beside the
  chat's prompt for the same act.

## A card's history entry is removed from the card panel, as a note is; the hub redacts the entry's events

**Id:** bf775bc9-9fb1-4814-9d3f-e319b0e7ad4f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** Oliver's decision of 2026-12-05 (request req-th8n7knrgk87, card tsk-jcbgpje9fzc5); contract in `docs/api.md` §6.15 and §8.5; the note removal above (5260ca07-539c-40fb-bdcb-5cd21d3c181e)
**Revisit when:** the hub's history listing takes a card filter or pages beyond its first page in the panel, or an agent may redact

The hub had `POST …/tasks/{id}/history/{history_id}/redact` (§6.15, scope
`events:admin`, humans only) with no button: a secret pasted into a body
stays in the history after the body is edited, and a human admin could
remove a note or a chat message but not that. Under every history entry not
removed yet the panel now shows Remove, only to a human with `events:admin`
(`ctx.canAdmin` and a human member): an agent, a member without the scope
and an outsider see none. It asks the reason with the same prompt loop as a
note's removal, and posts `{reason}` alone (a history entry has no
`version`, so no `base_version`). A closed project's admin still sees it: the
hub allows removal whatever the project's state. When the hub answers, the
list is read again, not patched: the tombstone then carries the reason the
hub gives this reader, and a secret that sits in two entries (the one that
added it, the one that removed it) shows the other still removable. The
tombstone line, under the entry's own line, names who and when for every
reader and the reason only where the hub sends it (§8.5); the entry keeps
its field and its place, its diff and values gone. The focus moves to the
tombstone only if it was still where the click left it. Remove is disabled
while a read runs (`aria-busy`), as the note buttons are.

The card asked whether the `task_created` and `task_updated` events that
carry the same values are redacted with the entry. The contract says they
are, and the hub does it: `history.redact` tombstones the field's value in
the event of the write that made the entry (every field value for a
`created` entry), and the redaction emits `event_redacted` with `history_id`
and `task_id`. So the web needed nothing there, and the hub is unchanged. The
card's title in the `mentioned` and `note_added` events stays, as §6.15 says;
the owner removes it there event by event.

**Reason:** the buttons follow who the hub lets act, so nobody meets a
`forbidden` for a button that should not have been there, and an agent,
which the hub refuses with `humans_only`, is never offered one; one way of
asking a removal's reason in the dashboard; the list is read again because
only the hub knows what this reader may see of the tombstone and which other
entries hold the same value. The button says Remove, as the note's and the
chat message's do and as the tombstone says "removed" (§8.5), not "Redact":
the dashboard's word for this act is the same in all ten languages' catalogs.

**Rejected alternatives:**
- Patching the entry in place from the hub's answer: the answer already
  carries the reason for this reader, but one reread shows the tombstone
  exactly as the hub stores it and keeps the other rows as they are, each
  removable on its own.
- A `base_version` as for notes: the contract has none for a history entry,
  which is never edited.
- Showing Remove to every reader and letting the hub refuse: a button that
  always fails for most readers.

## A report's why links its entry's file at the reported head; the dashboard builds the link

**Id:** bae95d1f-f84a-4261-ae51-6a0f7f51296a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §6.23 and the maintainer's card for the web side of the Keep the Why commitment (tsk-bq6q65910g13), 2026-10-25; the dashboard's implementation, 2026-10-26
**Revisit when:** the hub sends a URL for the why, a forge other than GitHub is supported (§11), or the probe reads the entry at the head

A code report's `why.ref` (`<path>#<id>`) shows under the report as a
link to `<repository url>/blob/<head>/<path>`, with the entry's `#<id>`
beside it as text; `why.none` shows as "No why: <reason>". The link is
made only for an https repository, a 40-hex head and a relative `.md`
path without `..`; anything else stays as code text.

**Reason:** the contract carries the reference, not a URL, and the hub
reads no repository for it. At the report's head the file is the one
the review saw, not whatever the default branch holds later. The
entry's Id is no heading anchor on the forge, so a fragment would point
nowhere; it is shown for the reader to find.

**Rejected alternative:** linking the default branch: the entry may move
or change after the merge. A fragment with the Id: no forge renders it as
an anchor. Waiting for a hub-made URL: none is in the contract.

## A subtask stands folded under its parent, whatever its column

**Id:** 23a3cfe8-e3ca-461b-b1a5-58ec070f4366
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §6.4 ("the board shows children collapsed under their parent with the open/total count and a child whose parent is outside its window as a card with a parent id") and the card for the web side of subtasks (tsk-cgsrvvk0qx9p), 2026-10-25; the dashboard's implementation, 2026-10-26
**Revisit when:** the tree gets deeper than two levels, or columns need to count children (the designer's pass on the folded row)

A child whose parent is on the board in the current view is drawn only
under its parent, behind a toggle with the hub's `children` counts,
and not in the column of its own status; it is not counted in that
column's number nor placed in its order. A child whose parent is not
shown (outside the board's window, or filtered away by column, member,
area or search) stands in its column with "Subtask of <id>". A link to a
folded child unfolds its parent and marks the child's row.

**Reason:** the contract asks for children collapsed under their parent;
a child also shown in its own column would be on the board twice, and
the column order (Place, dragging) is about cards that stand there. The
counts are the hub's, so a child closed outside the window still counts.

**Rejected alternative:** children in their own columns with a parent
badge: no folding, and a parent's open work spread over four columns.
Folding only children of the same column as the parent: a parent in
review with an open child would hide nothing, the common case.

## Reading again only what changed: a card opened on the board, a stream answer without a chat

**Id:** c5a75e7f-8c0e-443a-a7b3-874044713f60
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the performance measurement on tsk-a5pxwgkgr73e (step 1, item 7, 2026-11-08: the members read about every 0.6 s beside an opened card, `/me/conversations` every 0.4–3 s); the plan on tsk-d61rvjm6gteh, approved by the coordinator the same day; reproduced in the fixture hub
**Revisit when:** the board reads its cards per column or keeps them across renders, or the hub offers a per-user chat stream
**See:** https://github.com/oliver-zehentleitner/maity — 254c3ddf-d7be-4e70-ad71-384a6eb3d36b — as of 2026-11-08
**See:** https://github.com/oliver-zehentleitner/maity — dc0a02f8-c657-406a-8f63-f260b588e7e8 — as of 2026-11-08

Opening a card on the board changes the address, and every change of the
address was a full drawing: the whole card list again (six pages of 200 in
a project of 1,135 cards), the roles, the event head, the counts, and
behind it the session, `/me`, the project and its members. Clicking
through cards read the members once a card. Now the board follows a card
opened or closed on itself (`ctx.followRoute`, as `/chats` does): it swaps
the panel, and only the panel reads (the roles, the card's notes and
history, and where they apply its watched updates and restricted text);
closing it reads nothing. A hub answer to an edit made there is written
into every copy of the card the board holds, matched by its id, so the
next card opened or closed draws it as it is now, and an answer that comes
after another card was opened changes its own card only. A card the filters hide, or one outside the board's window, is still
drawn afresh: that drawing shows it whatever the filters say, as a link
from elsewhere always did.

The global chat read every project's chats and the open conversation again
on every answer of the notifications stream. That stream answers for every
item in every project (a request, a sign-in, a long-poll that only timed
out), and the counts were read every 15 seconds too, which also nudged
it. Now it reads only for an answer with a chat or mention item in it, or
one that moved the chat counts. Everything else waits for the 30-second
round, which was there already, with one exception: a group chat read
along as an agent's owner brings no chat item and moves no count (§9.3),
so while one is open, the 15-second counts read refreshes it as before
(web roll-up 3, a post-merge review of #1527). One's own message sent from
another tab comes with the round.

**Reason:** each of these reads costs a round trip and hub statements for
data that did not change. On the measured hub they added up to the
repeated reads beside every opened card and in the chat.

**Rejected alternatives:**
- Keeping the board's list in `kept`, as the project and its members are
  for a switch: a list of a thousand cards held across views, and stale
  after any move made elsewhere; the event feed already offers a reload.
- Slowing the chat's nudge (a longer settle time): fewer reads per burst,
  but still a full round for an answer that is about no chat at all.
- Dropping the stream nudge and keeping only the 30-second round: a new
  chat message would wait up to 30 seconds in the open conversation.

## The board reads its column groups side by side

**Id:** 145f0bf3-3024-414a-8026-19dad1960ff7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the performance measurement on tsk-a5pxwgkgr73e (step 1, 2026-11-08: six serial pages of 200 for 1,135 cards, 1.37 s, 2.8 s with gaps); the plan on tsk-d61rvjm6gteh (PR B), approved by the coordinator the same day; the fallback: the plan on tsk-t104rfvhnsft, approved by the lead in place of the card's own proposal
**Revisit when:** the contract gains a card status, the hub serves a larger page or the whole board in one answer, or the board reads only the open columns at first

The board asked for every card of its window in one list (`status=all`
with `closed_after`), page after page, each page waiting for the one
before. It now asks six groups at once: `proposed`, `open`,
`in_progress`, `blocked,review`, and `done` and `cancelled` each with the
closed window. The four open groups each follow their own pages; `done`
and `cancelled` each read one first page. The board orders every column
itself, so the groups may answer in any order. Six reads are not one
snapshot: a card moved from a group not yet answered into one already
answered would be in neither, and one moved the other way in both. So once
all six have answered, the board reads the cards changed since a minute
before the reads began (the start taken on the hub's clock, the minute a
margin for its skew): `status=all` with the window and `order=updated`,
newest first, pages of 50, until the first card older than that. Each card
it returns replaces or adds its card. That read pages by an `updated_at`
keyset, and a card changed again between two of its pages moves ahead of
the cursor. So a pass that followed a cursor is followed by another from
the first page, taking every card at least as new as the newest the pass
before saw. The comparison includes that time itself: a card changed in
the same second as the newest one is recovered too. A pass of one page has
no gap and ends the reading.
Since tsk-d4anfsk1e94j the closed columns are two reads, `done` and
`cancelled`, one page of 50 each (b7b0a38f).
After three passes that each followed a cursor, the board falls back
(since tsk-t104rfvhnsft). It keeps the cards it has read and reads, one
after the other: every open card in one list of the open statuses
(`status=proposed,open,in_progress,blocked,review`, all its pages), then
each closed column's first page again, with the limit the load used (a
reload after Show more: the cards the column held, at most 200), whose
cursor Show more follows. Each card these reads return replaces its copy
when its `updated_at` is at least as late: the later change wins, and of
two copies of the same time the one read later. The order matters: a card
closed while they read is in the open list as it was, or not in it, and in
its closed column's first page as it is now, so its newer copy wins. Before
tsk-t104rfvhnsft the fallback was one list of every status in the window
(`status=all` with the window, all its pages) that replaced the cards: it
read every closed card of the window and dropped Show more, which #1980
kept knowingly (b7b0a38f).
What is guaranteed: every card that did not change during the reads is
shown as its read had it, and every card that did is shown once, the
newest copy read winning: the last pass's, or the fallback's. A card
reopened while the fallback reads can be missing, or shown as an earlier
read had it, until the next reload: the open list read it before the
change, and its closed page after it. That is the same class as the gaps
the one list had between its own pages. A card closed during the fallback
is in its column's first page as long as fewer than a page of cards closed
after it. A change after the last read is the board's usual news, offered
as a reload. The reload after a write reads the same way; the hub search
still asks one list over every status (`status=all&q=`).
When the board falls back: when all three passes followed a cursor, that
is, when cards keep changing while the passes read, or when the cards at or
after a pass's start fill its first page and more cards follow in the window
(for example many cards changed in the same second).
The cost: the four open groups each following their own pages and one
first page each for `done` and `cancelled`, then the changed-cards read,
whose passes each read pages until a card older than
their start or the end of the window, and where all three passes followed
a cursor, the open list with all its pages and then the two closed first
pages side by side. At most six card requests are in flight at once (four
open groups, two closed first pages); the reconcile fallback reads only
after them, at most two at once. The wait is
the longest group plus the changed-cards read's pages, one after the other,
not the sum of every page.

**Reason:** the pages were the board's longest wait, and nothing in one
page depends on another. Side by side, the wait is the longest group,
not the sum.

**Rejected alternatives:**
- A larger `limit`: fewer pages, but a contract change, which this card's
  boundary excludes.
- The open columns first and the closed window after them: the board
  would draw twice, and its closed columns and counts would change under
  the reader. Taken up on 2026-11-10, after prod measured the closed
  window as the board's longest wait: [the board draws once the open
  groups have answered](#the-board-draws-once-the-open-groups-have-answered-the-closed-columns-follow).
- One request per status: seven instead of six, for a group (`blocked`,
  `review`) that is small next to the rest.
- Reconciling from the project's event feed (the cards a task event names
  during the reads): a reader who is neither owner nor admin is in few
  events' audiences (§6.11), so a move could stay unseen. The changed-cards
  read depends on no audience.
- One list again whenever the board fits a page: the first page decides,
  so every larger board waits for it before its groups start.
- Falling back to the one list whenever the changed-cards read pages: more
  than 50 cards changed during the reads is rare, and when it happens the
  first page read again finds what moved ahead of the cursor for one more
  request instead of a whole list.
- As the fallback, the open groups read again whole, side by side, with the
  closed first pages, and the cards replaced by them (the card's own
  proposal on tsk-t104rfvhnsft): those are the six group reads again, six
  snapshots, so a card moved between two of them is in neither (the race of
  #1536), and the reconcile they would need again can hit the three passes
  again; with a page of cards tied at the newest time it always does.
- Keeping the one list of the window as the fallback (until
  tsk-t104rfvhnsft): it reads every closed card of the window, the read
  b7b0a38f took away, and drops Show more on the boards that change most.

The group lists name the contract's seven statuses (§6.4). A status the
contract adds would not be read until the board names it; the board's
column for an unknown status stays for a hub that sends one anyway.

## On a phone an opened card is a page of its own; the panel is the card

**Id:** 54f93a4f-7e91-4d69-9b51-ca562daaa9a3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the designer's pass part 2 (#6473, tsk-qk24j4ebxdwg), 2026-10-27: on a phone the panel opened above the whole board, making the page about 6,700 px long; the panel showed a frame and the card's id twice
**Revisit when:** a card gets a route that is no board at all, or the board is drawn differently on a phone

At 600 px and below, while a card is open, the board's columns are
hidden and the panel stands alone; **Close**, Escape and Back return to
the board at the card. On every width the panel is the card: one id, in
the bar beside Close; the title is the panel's heading, where the focus
goes; the card inside has no frame of its own; its controls stand right
under the claim line.

**Reason:** a panel above a long board turned an opened card into an
insert in a page nobody could find the end of; as a page of its own it
reads like one.

**Rejected alternative:** a separate card route without the board: the
board's filters and scroll, kept for the way back, would be lost. The
panel above the columns, as before: the length of the page.

## A watch in the opened card: the toggle, and the updates read from one page

**Id:** 7a86a9ca-fd3b-472f-b54d-486f5a82a70f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.4 and §8.8 (contract #458); the card tsk-hvgggzkf08rj; how the dashboard shows it is this entry's reading
**Revisit when:** `GET …/messages` gets a card filter, or a watcher misses an update older than the newest page

The opened card has a Watch button for every member. The answer to `PUT`
or `DELETE …/watch` is the card, which the board draws with a Watching
mark. `invalid` with `reason: implied` keeps the watch and says why. While
the reader watches, the panel lists the card's `update` messages from the
newest 100 of `GET …/messages?type=update`, filtered by `task_id`, and an
empty list says "among the latest messages" while the page has a
`next_cursor`. The status changes a watch brings are in the history already.

**Reason:** only the hub knows a card's dependents for this reader, and
the view has one `watching`, so the implied case shows when it is refused.
§8.8 has no card filter, and one page bounds the read. The page has a
second limit: the hub examines at most `SCAN_BUDGET` events (2000) for it,
so a sparse filter can end a page early with a cursor. An older update of
a busy project can be missing from the list; the event reached the watcher
when it was written.

**Rejected alternatives:**
- Paging through every update for each opened card: the hub scans a
  project's messages for it, for each card opened.
- A card filter on `GET …/messages`: a contract change, not part of this
  card.
- Merging updates and status changes into one list: the history has its
  own shape and pages, and already holds the status changes.

## A card's needs is a tag, a field in the two card forms and a filter over what the board has loaded

**Id:** 053b2259-181f-4545-a58c-fe2cb27ed5a9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.4 ("shown on the card and filtered on"); the hub's #1025; tsk-10ptyz8kf63p

The card shows `Needs: <role>` beside its label. It is set in the new-card form and, for whoever may edit the card, in the opened card's form with parent and related cards. The board's filter offers the roles its cards name now and works on the loaded cards, as Area does; it does not call `needs=`.

**Reason:** the filter sits with Member and Area, which read the same loaded list, so one rule says what the filters see. A list of every role would offer choices that match nothing.

**Rejected alternatives:** a server filter with `needs=`: a board redraw would have to merge a second list for one of its filters. A form of its own for needs in the opened card: the card has one edit form, and two would each need a Save.

## Under two signatures the board's Done is a signature, and only the menu can say which one

**Id:** 2668871f-769c-445b-94e1-f8802fa8e57e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.1, §6.4 (`approvals`, `approve`); the hub's #1028; tsk-tx9qcehevfnk

A card in review under `done_authority: reviewer_and_tester` lists both places, signed or not. The Move menu offers the signatures the caller may still give, named as signatures rather than "Move to Done". A caller with one signature left may also drop the card on Done, which sends that signature. A caller holding both, such as an owner, cannot drop it there. Someone who has signed one place is offered neither, and rework still is.

**Reason:** the hub refuses a call holding both scopes without `approve`, and a drop cannot ask. "Move to Done" would also be untrue, because the first signature leaves the card in review, so the status line says the signature was saved and the card waits for the other one.

A place another member filled is not offered, though the hub would answer `200` with the signatures unchanged: a menu item that does nothing would mislead.

The project's Settings offer every `done_authority` of §6.1 to a human admin, with a reason as for every policy field, so the rule can be set where it is read.

**Rejected alternatives:** a dialog on drop that asks which signature: a second way to do what the menu does. A separate Sign button on every card: the card already has one menu for what can be done with it. Settings only through a preset: the rule would not be settable where it is read.

## Done stays offered under `head_approvals`; a refused move is said from the refusal's details, in the board's own sentences

**Id:** 8b87d887-b12f-4726-aeca-74753512448c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** owner decision on the card, 2026-12-27 (tsk-mnkb8rrg6a6a, part 3: Done stays offered, the refusal said in words from its details, three sentences); docs/api.md §6.4 (`policy.head_approvals`, the refusal's `details`), §2.3 "Approved head"; `web/js/board-edit.js` `said`
**Revisit when:** the hub exposes the moves a caller may make, or a card's read carries its approved head
**See:** board.md#cards-move-by-a-move-menu-and-by-dragging-only-where-the-hubs-transition-table-allows-nothing-is-drag-only — c285771a-0b3a-4867-b66b-a1c7faa837de — as of 2026-12-27
**See:** rendering.md#a-refusal-is-translated-by-code-in-apierror-in-english-the-hubs-message-stays — 8b52e0d4-1f7a-4c69-b3d8-60a7c9e1f24d — as of 2026-12-27

Where a project asks for approved heads, the board offers **Move to Done** as before and does not work out whether the hub will take the move. When the hub refuses it (`forbidden`, `details.reason: head_approvals`), the status line says so from the details: the merged head and the approved one, each shortened to 7 characters, and the approvals counted of those needed. Without an approved head (`approved_head: null`) the second sentence says the card has none. The reduced refusal, which carries `needed` alone and leaves the other keys out, has a sentence with that number only. Without a whole `needed` the hub's own words stand.

Confirmed by the owner's decision: that Done stays offered and that the refusal is said from its details in these three forms. Read by the page's author, hence `inferred`: that the sentences are the board's own catalog texts in every language, English included, rather than the general words for the reason. The general words (`error.reason.head_approvals`) exist too, for every other place the refusal can surface.

**Reason:** the page does not hold what the hub counts (review results by head, who reported, the head the forge saw merged at that moment), so a prediction would be wrong in both directions; and the hub's English message names no head, while the details do, which is what the reader needs in order to act.

**Rejected alternatives:**
- Hiding or disabling Done when the page thinks the head is not approved: a copy of the hub's rule from data the page does not have.
- The hub's message as it is: it says that the head is not approved, not which head or how many approvals are missing.
- Showing the full 40 characters: the forge and the card's report show heads short, and the line is read, not copied.

## A move refused for the approved head is closed from the card's panel: a form there, after the refusal alone, for a human who governs the project

**Id:** 9193222e-68f7-4537-9539-0671c1deb820
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** owner decision on the card, 2026-12-27 (tsk-mnkb8rrg6a6a, part 3: the override in the card's panel, above the description, offered after the hub's refusal and not before); docs/api.md §6.4 "The override"; `web/js/board-edit.js` `overridable` and `overrideForm`, `web/js/board.js` `offerOverride`, 2026-12-28
**Revisit when:** a card's read carries its approved head, the hub exposes the moves a caller may make, or a second gate can be overridden
**See:** board.md#done-stays-offered-under-head_approvals-a-refused-move-is-said-from-the-refusals-details-in-the-boards-own-sentences — 8b87d887-b12f-4726-aeca-74753512448c — as of 2026-12-28
**See:** board.md#a-board-card-ends-in-one-row-of-controls-a-status-menu-an-assign-menu-and-four-place-arrows — 6f06c1b3-656b-4631-aa2f-c9dff1f86556 — as of 2026-12-28
**See:** board.md#a-note-is-edited-in-place-in-the-card-panel-remove-asks-its-reason-as-a-chat-removal-does — 5260ca07-539c-40fb-bdcb-5cd21d3c181e — as of 2026-12-28

When the hub refuses a move to Done for the approved head (`forbidden`, `details.reason: head_approvals`) and the reader is a human who governs the project (`ctx.canAdmin`), the board says the refusal as before and opens the card's panel with a form above the description: the refusal in words, a reason (Markdown) with its label, hint and error, **Close anyway** and **Cancel**. It sends the move again with `head_override`, as typed, and with `approve` when the refused move was a signature. Blank and more than 16384 characters (counted as the hub counts them) are said at the field before anything is sent; what the hub refuses of the reason (`required`, `too_long`, `control_character`, `not_needed`) is said at the field too, any other refusal in the form's own line. After the move the form goes, the history is read again and the board says the card is done. An agent, a member without the scope and a reader from outside get the refusal's sentence and nothing more.

Confirmed by the owner's decision: the form in the panel above the description, offered after the refusal alone, to a human with `project:admin` only, with the page's two checks. Chosen by the page's author, hence `inferred`: the panel opens by going to the card's address, a new entry in the browser's history; the refusal is held by the board that got it and dropped when that board is drawn afresh; the focus goes to the reason; a second refusal of the same move keeps what was typed; the field has no `maxlength`; `control_character` is said at the field; `humans_only` reads in the hub's words, since the board's sentence for that reason is about handing a card to an outside agent.

**Reason:** the page cannot know the approved heads (the entry above), so a field shown before the refusal would mostly be answered with `not_needed`. The override is an action that fits none of the three controls of a card's row and needs room for a text that the project's members will read, which the panel has. The address change is how every panel opens, so back closes it and the board keeps one way in. `maxlength` counts UTF-16 units, the hub characters: a limit in the control would cut a reason the hub takes.

**Rejected alternatives:**
- A field always shown on a card with a merged pull request while the policy is above 0: needs the approved heads to be right, and says `not_needed` otherwise.
- `window.prompt`, as a removal asks its reason: one line, no Markdown, no place for the refusal or an error, and the override is no removal.
- A fourth control in the card's row: no room for the reason, and the row is the same on every card while this is offered after one refusal.
- Opening the panel without changing the address: a panel the back button does not close, and a second way to open one.

## An override is said under its history entry, with the merged head and the reason; a redaction leaves the line and says the reason was removed

**Id:** aa5eb26b-52d1-4a83-84a8-7fda0c2cb14c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** owner decision on the card, 2026-12-27 (tsk-mnkb8rrg6a6a, part 3: the history line and what stands after a redaction); docs/api.md §6.4 "The override", §6.15 (`override` on the `status` entry, its redaction, the reader from outside); `web/js/card-panel.js` `historyOverride`, 2026-12-28
**Revisit when:** `override` gets a second gate, or the hub gives a reader from outside more than the gate
**See:** board.md#a-cards-history-entry-is-removed-from-the-card-panel-as-a-note-is-the-hub-redacts-the-entrys-events — bf775bc9-9fb1-4814-9d3f-e319b0e7ad4f — as of 2026-12-28

Under the `status` entry of a move made with an override the card's history has one more line: that the card was closed past the approved-head rule, with the merged head shortened to 7 characters, and below it the reason through the one Markdown renderer. A reader who gets the gate alone (from outside, while the repository is not known to be public) reads the first words without a head and without a reason. After a redaction the entry's tombstone stands as for any entry; the override line keeps its words and its head, and where the reason was it says "The reason given for it was removed."; for the reader from outside nothing changes. An `override` whose gate the page has no words for gets no line.

Confirmed by the owner's decision: the line, the short head, the reason as Markdown, the gate alone for a reader from outside, and that after a redaction the tombstone stands while gate and head stay without the reason. Chosen by the page's author, hence `inferred`: that the missing reason is said in words of its own rather than left out, and that an unknown gate shows nothing.

**Reason:** the override is the one place where a card was closed against a rule, so it is said where the move is recorded, not in a view of its own. After a redaction a line that only stopped showing the reason would read as if none had been given; the hub asks for one on every override, so the page says it was removed.

**Rejected alternatives:**
- Showing the tombstone's own reason a second time on the override line: the entry's tombstone line already says who removed it and why.
- Words for any gate, built from its key: a key is not a sentence, and the hub has one gate today.

## Before a way into the restricted-access set, the page says who will read, and no more than it knows

**Id:** c6ad8006-f67b-4cfe-a383-7141ca7dfb8b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-g8ts5vxhj1md, Web 2 (2026-11-07): the plan with three questions to the lead and the lead's answers on the card; docs/api.md §6.1 "Every way into the set" and "Reading the setting"; the review of #1450 (2026-11-07) for the returning accepter and the agents a transfer seats; `hub/src/maity_hub/restricted.py` `resolve`, which reads the list by member id
**Revisit when:** the hub serves a reader without `members` more of the set, or an organisation's invitation carries what its go would bring into a set
**See:** refresh.md#the-restricted-access-sets-notice-is-a-projects-setting-read-by-a-read-mark-though-its-target-says-settings — aefe70f5-509b-47ea-9768-02623c68016a — as of 2026-11-07
**See:** https://github.com/oliver-zehentleitner/maity — 2543fb47-3b68-4b7c-9d61-af3fd1e9e19b — as of 2026-12-22

Where the dashboard creates a join or a project invitation, raises a guest, ends an isolation,
transfers a project into an organisation, promotes a human to an organisation's owner, or shows
an organisation's invitation or transfer for its go, it says beforehand who will read the
project's restricted texts (`M.restricted.ahead`, `aheadOrgOwners`, `aheadOrg` in
`js/restricted.js`). The set before and after the action comes from the same resolution as the
setting's own widening preview. The join and invitation forms show it as a line that follows the
form. A raise, a lift, a transfer and a promotion ask with `window.confirm`. Nothing is said
while the set names nobody.

The wording follows what the reader is served:
- A human with `project:admin` gets the list, so the page names who enters, with the count of
  cards with a text.
- A reader served `{mode, included}` alone sees no list (§6.1 "Reading the setting"). Under
  `all_except` the page says "unless the restricted-access list leaves them out". Under
  `nobody_except` it says "may read, if the list names them". The reader's own place on the list
  comes from `included`.
- An organisation's invitation and a promotion to owner reach projects whose settings the page
  does not read. There the page says one general sentence: an owner may enter a project's set.
- Whoever accepts a project invitation is not known beforehand and may be a former member: the
  same id comes back, and the list, never pruned, may still hold it. While the list names
  someone who is no member now, or the reader sees no list, the line says "if the list names
  them" or "unless the list leaves them out" for the accepter; otherwise the accepter is new
  and treated as on no list. The accepter may also be the owner of an agent that stayed a
  member after its owner left (not isolated, §6.1 "Every way into the set"), which comes back
  into the set with its owner. The page names such agents the setting would let in, "if their
  owner is the one who accepts", rather than marking the accepter as listed, which would name
  the wrong reader.
- A transfer into an organisation seats its owners, and with them their agents: an agent of the
  project that is out of the set only because its owner is a guest or no member may enter. The
  page knows those agents and names them, "if their owner is one of the owners".

**Reason:** the contract asks for the sentence at each of these places, and a sentence the page
cannot know to be true would be a false one. A reader without the list cannot tell whether an id
is listed, so the wording says exactly that.

**Rejected alternatives:**
- Treating whoever accepts an invitation as a new id that no list names: wrong for a former
  member whose id the list keeps, who would enter under `nobody_except` with no word said.
- Leaving agents out of the transfer's sentence: a listed agent whose guest owner becomes an
  owner enters the set unannounced.
- "Will read" under every mode for a reader without the list: under `nobody_except` it is false
  for anyone the list does not name.
- Saying nothing where the list is unknown: the contract asks for the sentence, and under
  `all_except` the member does enter unless listed.
- A hub field on an organisation's invitation counting the sets its go would enter: a hub change
  for a sentence the general wording already gives honestly. It can follow as a card of its own
  if wanted.
- Reading every project of an organisation before a promotion: one request per project for one
  confirmation, and its owners are not always admins in each of them.

## The board draws once the open groups have answered; the closed columns follow

**Id:** e58ffe3b-1855-4e2b-ab65-b9cc9c693fe7
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** card tsk-a5pxwgkgr73e: the owner's feedback on deploy 6 (2026-11-10, the board one of two pages still over 1 s); the operators' per-call measurement of the board on rev 30 (2026-11-10: the five group reads start together and take 83–203 ms each; the closed group then pages serially, 4 pages of 200, about 0.9 s and 550 kB); the coordinator's go for this change the same day
**See:** board.md#the-board-reads-its-column-groups-side-by-side — 145f0bf3-3024-414a-8026-19dad1960ff7 — as of 2026-12-21
**Revisit when:** the hub serves the closed window in one page or a smaller shape, the closed window changes, or the board's first draw is measured over 1 s again

The board still asks its six groups at once and reconciles as before
(the entry above). What changed is when it first draws: once the four open
groups (`proposed`, `open`, `in_progress`, `blocked,review`) have
answered, with their cards, while the closed first pages (`done` and
`cancelled`, one page each with the 14-day window) may still be read.
Until the whole read is in, the Done and Cancelled columns hold no count and say that the closed cards are
being read; if that read fails, those columns say so and the open ones
stay as drawn. A failure of the read again of the cards changed meanwhile,
after the groups have answered, is named as that, not as a failed read of
the closed cards. A live region outside the columns says the same once for a
screen reader, and the two columns are marked busy while read. A filter
that shows the closed columns gives no "no card matches" while they are
unknown. A hub search keeps its own results, closed cards and counts
included: all of this is the board's own state without one. A closed card
it finds is marked outside the window by its `closed_at` (at or before the
cutoff, as the strict `closed_after` reads it), not by whether the board has
loaded it, since while the closed group is read the loaded cards are the
open groups' alone; the late draw clears the mark from a card it loaded.
Then the board draws again with every card (with the search's results
where one is active). The element in the columns that had the focus, a
card's title link included, keeps it, after a failed read too, where it
still stands in a column; a card now folded under a parent that came with
the closed cards, or gone from the columns, hands the focus to the status
line. The opened card's panel draws its card part anew in that draw, so
its subtask list, dependency lines and related and parent lists read the
closed cards that came with it: what the reader chose or typed in its
controls and has not saved is carried over, a new subtask's form opened in
it moves into the new part with its draft where the new part offers one
(otherwise, on a card now closed, a subtask or a release, it closes), and
the focus stays on the same
control where it is drawn again, on the panel otherwise. A reload after a write
draws the panel anew as before. A board left from a
closed card finds that card now. A reload after a write
supersedes the first read: an answer is drawn only if no later read's
answer has been.

The `Revisit when` above has come about with tsk-d4anfsk1e94j: the closed
columns are now one page of 50 each, done and cancelled read apart, not a
group that pages (b7b0a38f). The draw before them is kept as it is; whether it
still earns its cost with a page of 50 has not been measured.

Since tsk-qw08c8ds214g (2026-11-20) the first draw waits for each open
group's first page only, not for all its pages. On the maintainer's project
the open column's second page (59 kB) came about 95 ms after its first, on
the way to that draw. `M.api.getAll` hands over the first page as soon as it
is in, and the pages asked stay the same: `limit=200`, the same cursors, no
contract change. The later pages come with the whole read, which draws again,
as it does for the closed columns. Until then an open column shows the cards
of its first page. A later open page that fails after the first draw fails the
whole read, as a closed read does. It is said as what it is ("More cards of
the open columns could not be read"), in the same place as a failed closed
read, and the board stays as drawn. A group that fails before its first page
still fails the view, as before. A group read that answers without handing
over a first page draws once the group is complete.

Since tsk-ywf14h6qd6kq (2026-11-20, the review of #2043) an open column is
treated as the closed ones are until it is complete. `M.api.getAll` also says
whether more pages follow the first. A column whose later pages are still
read holds no count and is marked busy, because a first page's count is not
the column's. A later open page that fails no longer fails the whole read:
that group keeps its first page, and its column holds no count and says
"More cards of the open columns could not be read". Every other column keeps
what it read, Done and Cancelled included. Before this change they lost their
cards and showed the open column's failure, while the incomplete open column
had no mark. Each failed group's column says that group's own reason. A line
of its own above the columns says the same (the first reason that came), so
a filter that hides that column still shows it. It is not the status line:
that line says what the reader's own actions did, and a refused move said
there would be replaced by this background read's failure (review A1711).
Any read that clears the failure, a reload after a write included, empties
that line. A read that fails otherwise after the
first draw (a closed column, the read again of the cards changed meanwhile)
still hands over the open groups' cards. Without them an open column would be
left at its first page with a count. The closed columns say the failure, as
before. A reload after a write reads every page before it draws, as before.

Since tsk-3b2t7hwc352s (2026-11-20) the late draw replaces only the columns
that changed. Ops traced the board and the card panel on the maintainer's machine
(prod fccd88f, the card's note of 2026-11-20). The board was drawn twice. The
late draw emptied every column (`clear`, one `removeChild` per child: 46 ms
of script and 10–15k layout invalidations) and built them again, and each
draw was followed by a style recalculation of 175–200 ms over about 16k
elements. The late draw (the closed reads in or failed, a Show more page)
still builds every column in script. It then compares each with the column on
the page (`M.dom.sameTree`: elements, attributes and text, a menu's id aside,
since `M.menuButton` makes one anew for every draw). Where the two are the
same and drawn from the same card objects in the same order, the column on
the page stays and is not moved. The opened card's panel keeps its card part
the same way. A column or part that differs is drawn anew as before, and so is
one whose subtask list or dependency lines a closed card changes. The stale
lists of the rejected alternative below cannot come back. In a kept column or
part the focus, an open form and what was typed simply stay; where it is
drawn anew they are carried over as before. `byId` is now filled in place, so
that a card edited in a kept column is drawn from the cards the late draw
brought. A draw the reader starts (a filter, a search, a move) draws every
column anew, as before. An open column whose later pages came in or failed
differs (its count, its busy mark, its line) and is drawn anew; the open
failure's own line above the columns stands outside them and is only said
again (`sayOpen()`), never compared or moved. Since review A1760
(2026-11-20) whatever a kept column or part acts on is read when the reader
acts, not taken when it was drawn: the cards New subtask offers (from `byId`)
and the neighbours a Place arrow names (from the board's columns). A kept
part draws the same, but the board around it may have changed: a card that
came with the late read is in neither its tree nor a list taken at its first
draw.

**Reason:** on the maintainer's project the closed window was 783 cards,
the largest group by far, and its pages follow each other through a
keyset cursor, so it held the first draw by about a second while the open
columns, the ones a reader works in, had long answered.

**Rejected alternatives:**
- Waiting for every group, as before: the reason above. The objection
  recorded then, that the closed columns and counts change under the
  reader, is met by showing no count and a loading line in those columns
  until they are complete (on the board without a hub search, whose
  results come complete).
- A leaner card shape for the board, or a shorter closed window by default:
  each a contract or product change, held until this change and a faster
  200-card page on the hub have been measured.
- Holding a hub search until the closed group has answered, so that the
  loaded cards mean the window again: it brings the wait back for a
  search. The loaded cards as the test, as before: wrong while the closed
  group is read (review of #1622).
- Keeping the panel's card part as it is when its card is unchanged
  (round 4 of #1622), so that an editor opened in it keeps its draft: the
  part's subtask list and dependency lines read the cards loaded at the
  first draw, the open groups' alone, and went on saying that a closed
  subtask the columns now showed was not loaded. Redrawing the part and
  moving the open form into it keeps the draft without stale lists, on a
  changed card as well. Redrawing without moving the form (round 3) lost
  the draft: the form has no control in the redrawn part to carry it to.
- Drawing the board once, after the whole read (tsk-3b2t7hwc352s): it
  brings back the wait the first draw removed.
- Choosing the columns to redraw by their cards alone (tsk-3b2t7hwc352s): an
  open card's subtask list, dependency lines and folding read the closed
  cards too, so a column changes with more than its own cards. Comparing
  what the column would draw covers all of it.


## A card's open menu outlives the board's redraws that no action of the reader starts

**Id:** ddf3ddef-e153-4643-bea7-e79a85d7652a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-wp8hsgvha3n6 (web-e2e failed in `two_signatures_step` on #1635 and #1641: the item `Sign the review` resolved, became "not stable", then "detached from the DOM", and the click timed out after 25 s); a Chromium repro on the fixture dashboard with the closed group answering 1.5 s late (main: 0 of 20 clicks after the late draw, the menu closed; this change: 20 of 20)
**See:** board.md#the-board-draws-once-the-open-groups-have-answered-the-closed-columns-follow — e58ffe3b-1855-4e2b-ab65-b9cc9c693fe7 — as of 2026-11-11
**Revisit when:** the board stops drawing every card anew on a redraw, a card gets a menu without a `data-focus` key on its button, or another redraw that no action of the reader starts is added

Since the board draws once the open groups have answered, the closed group's answer redraws the
columns a moment later, every card anew, each with its menus closed (`M.menuButton` keeps its open
state in the element it built). A card's status or assign menu opened in between closed under the
reader's click. That happened to e2e, and it would happen to a person who opens a menu as soon as
the board appears. Before such a redraw (the late draw, the closed read in or failed, and the
presence refresh that redraws under the Silent filter), the board notes the open card menu by its
button's `data-focus` key (`move:<id>`, `assign:<id>`) and the focused item by its key (`data-key`:
`member:<id>`, `move:<status>`, `sign:<slot>`, set from the item's `key` in `M.menuButton`), and
closes the old menu without moving the focus, so that its listener for clicks elsewhere goes with it.
After the draw it opens the same menu of the redrawn card again, through the menu's own open
(`M.menuOf`), and focuses the item with the same key. An item gone meanwhile (a member who left the
assign menu) leaves the menu closed and the focus on its button, so that Enter lands on no other
item; a menu whose items had no focus is not opened again. A redraw the reader starts (a move, a filter, a search)
closes the menu as before: the reader's own action has replaced it.

The `Revisit when` above has partly come about with tsk-3b2t7hwc352s (2026-11-20): the late draw
keeps a column on the page where it would be drawn the same (e58ffe3b). A card menu opened before it
is still closed before the draw and opened again after it, as above. Opening it filled its list, so
its column is not the same any more and is drawn anew. The column of the marked card (a card opened
by its link, or the one the board was left from) is drawn anew on every late draw too: the draw sets
the card's `wanted` class and `tabindex` after the column is built, so the column on the page never
compares the same as the new one (review A1761, 2026-11-20). This is accepted, as it is one column. The steps here stay needed for that, for every
other column that changes, and for the presence refresh, which draws every column.

**Reason:** the race is in the page, not only in the test. The fix belongs where a person meets it,
and the e2e step then needs no wait of its own.

**Rejected alternatives:**
- A wait in the e2e step for the closed columns to fill before opening the menu: the test would
  pass, and a person would still lose the menu.
- Skipping or deferring the late draw while a menu is open: the closed columns would stay stale
  under an open menu, and a deferred draw must still keep the menu when it comes.
- Reopening by a synthetic click on the new button: it goes through the click path (the outside
  click listener, focus on the first item), not the menu's own open, and it loses the focused item.
- The focused item by its place (the first version): the presence refresh sets the members before it
  draws, so a member who left above the focused one shifted the places, and Enter would have assigned
  the next member (review of #1654).
- The focused item by its words (the second version): a member's words are not the member. An
  agent's handle gets its owner (`@owner/sam`) once a human `sam` joins, who then reads `@sam`, so a
  refresh that brought that human focused, and Enter assigned, the human (review of #1654).
- Leaving the old menu open while its DOM is replaced (the first version): each reopening added a
  listener for clicks elsewhere and none was removed until such a click, so repeated refreshes stacked
  them on detached menus (review of #1654).

## A closed column reads and draws the 50 cards closed last; Show more reads the next 50

**Id:** b7b0a38f-66a0-4224-82de-57e1300cc63a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-a5pxwgkgr73e: the owner's decision of 2026-11-11 on a decision request with three options (option 1); a render measurement in headless Chromium on the fixture hub with 783 closed cards, median of 5 runs, 2026-11-10; card tsk-d4anfsk1e94j: the board run measured by ops on 2026-11-12 (done column about 790 cards, its 3 follow-up pages one after another after the first, 546 kB in all), and the owner's choice of a first page of 50 with "Show more" on demand that says how many are loaded, req-aa0jka1xsfsy; the review of #1980 (a superseded page left the button disabled, reproduced in Chromium; the focus taken back from the board search; a refused cursor sent again)
**See:** board.md#the-board-draws-once-the-open-groups-have-answered-the-closed-columns-follow — e58ffe3b-1855-4e2b-ab65-b9cc9c693fe7 — as of 2026-11-11
**See:** https://github.com/oliver-zehentleitner/maity — 7bad4e04-7132-4825-94c5-825301c20800 — as of 2026-11-18
**Revisit when:** the closed window or the hub's board shape changes, the hub gives a closed column's total, or a full redraw of the board is measured over about 200 ms again

Since tsk-d4anfsk1e94j the board no longer reads every card of the closed
window. Done and Cancelled are each read as one page, `limit=50`, which the
hub orders by `closed_at`, newest first (7bad4e04), and are drawn in the
column's own order. Below each, **Show more (N loaded)** reads that column's
next page of 50 with the cursor the hub handed out and adds it. It is there
while the hub names a next page, disabled while that page is read, keeps the
focus (after the last page, which takes it away, the first card that page
added has it), and a live region says how many are loaded. The focus stays
on Show more only where the click left it: a reader who moved it while the
page was read (into the board search, a card's menu) keeps it there. A write
whose reload is drawn while a page is read supersedes that page, which is
dropped, and the button is enabled again with the reload's cursor (review of
#1980). A Show more page the hub refuses as `invalid` (a cursor from before
a hub release) reads the board again, each closed column from its first
page, and then the page asked for with the fresh cursor, instead of offering
the same cursor again: a closed cursor is bound to the list's filter
fingerprint (hub/src/maity_hub/paging.py, `unclosed`), so the stored one can
only fail again. A second refusal is said as a failure. The column's
count is the cards loaded: the hub gives no total. A write that reads the
board again reads each closed column with as many cards as it held (at most
200, the hub's page), so it does not fold back what Show more loaded. A
closed card the board is opened on that is not loaded opens in its panel,
read by itself, as a card outside the window does. A hub search, whose
results come whole, still draws the 50 closed last of each closed column
and a button the rest ("Show 11 more closed cards").

One path kept the full read knowingly in #1980: the fallback after three
changed-cards passes that all followed a cursor (145f0bf3) read one list of
every status in the window, every closed card of it, and replaced the
cards, so Show more was gone after it. Since tsk-t104rfvhnsft that fallback
reads every open card in one list and then each closed column's first page
again, with the limit the load used, and keeps its cursor: Show more stays,
and a reload after Show more keeps what it loaded there too.

The `Revisit when` above about a full redraw over 200 ms has come about. Ops'
trace of 2026-11-20 on the maintainer's machine (prod fccd88f, before tsk-qw08c8ds214g)
followed each of the board's two draws with a style recalculation of 175–200
ms over about 16k elements. The late draw's script took 138 ms: 46 ms emptied
the columns one `removeChild` at a time, about 29 ms formatted dates. The
page of 50 stays. Since tsk-3b2t7hwc352s the late draw keeps every column that
would be drawn the same (e58ffe3b). `M.dom.clear` empties an element with one
`replaceChildren` where the browser has it. js/i18n.js keeps one date
formatter per language, zone and options instead of making one for every
date. Since review A1760 it also reads the browser's zone once, so this holds
without an account zone too: before, every date read it anew, which makes a
formatter. The gain is not measured yet: ops' rerun of perf/trace.py on the same
host after the deploy decides the card. A draw the reader starts still draws
every column.

**Reason:** every redraw of the board (a filter change, each keystroke of
the board search, a card's update) drew every closed card: with 783 a full
redraw took about 640 ms (2.7 s on a CPU four times slower), with 100 about
100 ms (0.44 s). Reading them all cost more still: the done column's pages
followed one another through a keyset cursor, about 0.8 s and 546 kB after
the first page. The closed cards are the ones a reader works in least; the
newest are the ones looked for. The owner chose the first page of 50 with
"Show more" on demand (req-aa0jka1xsfsy). Done and Cancelled are read apart
because the hub orders a closed list by column first: one page of both would
hold no cancelled card until every done card had been read.

**Rejected alternatives:**
- A leaner card shape for the board's list, without the largest fields: a
  contract change that saves bytes but not the drawing.
- A shorter closed window by default: it hides closed cards from the read,
  not only from the drawing, and changes what the board offers.
- The first 50 in the column's order: that order is by rank and creation,
  so it would show old closed cards and hide the ones just closed.
- Reading the whole closed window and drawing 50 of it (this entry before
  tsk-d4anfsk1e94j): the drawing was fast, the read stayed serial.
- Reading the follow-up pages in parallel once the cursor was short: a keyset
  page needs the one before it, so they cannot start together; the owner's
  choice removes the chain instead.
- One page of `done,cancelled` together: the Cancelled column would stay empty
  behind the done cards (above).
- Offering the stored cursor again after an `invalid` refusal, as after any
  failed page: it is bound to a fingerprint the hub no longer gives, so every
  retry fails the same way (review of #1980).
- Dropping Show more after an `invalid` refusal and asking the reader to
  reload the page: the board can read the column again itself, keeping the
  cards loaded.
- Moving the focus to Show more on every page, wherever it stood (the first
  version): it took the focus out of the board search or a card's menu the
  reader had gone to while the page was read (review of #1980).

## A card id from the address is looked up only among the board's cards

**Id:** 1500d662-840b-45a9-b159-701947c1b6ae
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-4t267a0r0272, 2026-12-14; web/js/board.js; web/tools/smoke.js ("board: the address names …")
**Revisit when:** the board's cards are held in a `Map`, or another view looks up an id from the address in a plain object

`byId`, the board's cards by id, is made with `Object.create(null)`. The address (`/<owner>/<slug>/tasks/<id>`) names a card
that the board either holds or reads by itself; an id that names no card, whatever its text, finds nothing, and the board
reads it as an id the hub does not know and says the card could not be opened.

**Reason:** one line at the place `byId` is made covers every lookup in it (several helpers get `byId` as an argument).

**Rejected alternatives:**
- `Object.hasOwn` at the lookup that takes the address's id: it fixes that call and leaves each helper that does `byId[id]`
  with an id from a card's own fields one forgotten check away.
- A `Map`: right in principle, but `byId` is filled and read as an object in place across the board and its panel
  (`Object.values(byId)`, `byId[x.id] = x`), so it is a rewrite of the board's state for the same effect.
