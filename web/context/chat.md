# Chat

## The chat's history: days apart, a sender's run grouped, and the line before what was unread when it opened

**Id:** abe93ad2-1a75-4abc-a5d0-70e074d17335
**Type:** decision
**Status:** superseded
**Superseded by:** fcc59a72-46a0-4741-9d6f-abada05edab6
**Evidence:** confirmed
**Source:** the maintainer's chat feedback relayed by the coordinator, 2026-10-22; the dashboard's implementation, 2026-10-22
**Revisit when:** the hub gives a conversation a read marker of its own (then the line comes from it), or group chats need another grouping

The open chat draws its history with a separator per day ("Today",
"Yesterday", else the date), groups a sender's messages that follow
within five minutes (the picture and name only on the first), and puts a
"New messages" line before the first of the agent's messages that were
unread when the chat was opened. The history is read to its end, in
pages of 200, because the hub returns the oldest page first and the
unread messages are at the end. A button back to the newest shows when
the human has scrolled up, with the count of what arrived meanwhile;
someone else's message never moves the view, and the button hands the
focus to the composer when it goes. An unread count that cannot be read
draws no line and is said.

Superseded 2026-10-27 in how the history is read: a chat opens on its
newest page in two requests and reads older pages on scroll-up
(fcc59a72), not to its end in pages of 200. The day separators, a
sender's run grouped, the "New messages" line and the button back to the
newest are kept there as set here.

**Reason:** the hub marks a conversation read when its messages are
returned (docs/api.md §9), so the unread count has to be read from the
conversation list before the messages are; that count is "the agent's
last n messages", which is where the line goes. Five minutes keeps a
burst of an agent's replies together without merging separate exchanges.

**Rejected alternative:** a "new" line kept from the last visit in this
browser — it would disagree with the unread count the list shows, and
another device would never see it. Grouping by a fixed number of
messages — a long pause would hide that the agent came back later.

## Group chats live in the chat view's own two panes; the hub says which kind a chat is, and the history before one joined is read on demand

**Id:** 46abbbf3-40b9-4802-a22f-1a85293a9b8f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the group-chat contract (docs/api.md §9.2, §9.3, §8.5; PR #153) and the coordinator's card for the dashboard's part (tsk-b2dv60tsexjf), 2026-10-22; the dashboard's implementation, 2026-10-22
**Revisit when:** the hub sends live events to an owner who reads along, a chat gets more than twelve people, or the list needs filters by kind
**See:** chat.md#a-chat-opens-on-its-newest-page-in-two-requests-older-pages-on-scroll-up — fcc59a72-46a0-4741-9d6f-abada05edab6 — as of 2026-11-30

Group chats are in the same list as the direct chats, newest first, and
open in the same right-hand pane. (Since the pins the list follows the
hub's order of §9.3, four bands: pinned with unread, quietly pinned,
unpinned with unread, the rest; `web/js/chat.js`, `web/js/chats.js`.) A new one is made in that pane
(`/<owner>/<slug>/chat/new`), so Back and the URL work as for any chat. The
kind of a chat comes from the hub's list, never from the shape of its
id. The open chat names its people and everyone who reads along. It
shows the window since one joined; what came before is a button away,
read on demand. Choosing one's own agent alone for a new chat points
to the direct chat before anything is sent. Renaming, adding and
removing people sit behind a disclosure, for the creator and admins
only. Removing a message asks for a reason in the browser's own prompt,
as the page already asks with the browser's confirm before anything
destructive; the hub requires the reason, so an empty one is asked for
again. A removed message is recognised by its `null` body. Changes to
the chat, someone else's included, are drawn in place, and a removal
reaches the open chat through `event_redacted`. No message wakes an
owner who reads along, so the view re-reads every 30 seconds.

**Reason:** one list is one place to look for "where was that said",
and the chat view's sizing, drafts, quoting and Markdown work for both
kinds unchanged. The hub decides what a chat is, so a change of id
scheme cannot break the page. Starting at the window is the contract's
"fresh by default": a latecomer is not buried under talk from before
they came, and the button says the earlier part is there.

**Rejected alternative:** a separate tab for group chats: two lists to
search, and a mention could sit in either. A dialog for the new chat:
the page has no dialogs, and a pane route keeps the browser's
navigation. Loading the whole history on opening: it would bring back
the backlog the window keeps out.

## Reading along from outside a project is its own route on the chat view, found through one's agents; the blind removal sits in Project settings

**Id:** fe785529-88da-47be-927b-4b13924f2b46
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.2 (an owner outside the project) and §8.5 (blind removal); the coordinator's card for group chats part 2 (tsk-vz8e024wehde), 2026-10-23; the dashboard's implementation, 2026-10-23
**Revisit when:** the hub offers such an owner a list of its readable projects, sends it events, or the accounts design gives humans a place for projects they are not in
**See:** chat.md#group-chats-live-in-the-chat-views-own-two-panes-the-hub-says-which-kind-a-chat-is-and-the-history-before-one-joined-is-read-on-demand — 46abbbf3-40b9-4802-a22f-1a85293a9b8f — as of 2026-10-23

An owner whose agent is in a project the owner is not in reads that
agent's group chats at `/observe/<slug>`. The page is the chat view
itself, run in a context without a project: no header, no member list,
no events. The projects come from the agents' memberships
(`GET /agents`), and everything waiting (`/all`) names them. Names in
those chats are the hub's handles, except for one's own agents.

An owner or admin removes a reported message of a closed group chat by
its number in Project settings, without reading it. The form always
sends `expect: "closed_chat_message"`, so a mistyped number removes no
other event. The human party of a direct chat removes a message there
as in a group chat, when they hold `events:admin` (owner or admin).

**Reason:** §9.2 lets such an owner read those chats and nothing else.
Every other read of the project is `not_found`, so a project view with
its header would only fail; a context that asks for nothing else keeps
the page inside what the hub answers. The memberships are the only
place the human learns of such a project. The blind removal has no chat
to start from, because nobody who can open the chat is left, so it
belongs with the project's other admin tools.

**Rejected alternative:** these projects in the project switcher, like
one's own. They would promise inbox, board and members, none of which
the hub answers. A removal form inside the closed chat: the admin cannot
open that chat.

## The chat list is a list, not a row of header links; a name wraps whole and a line says who it is

**Id:** 37084cf9-9062-456e-bc7e-f4265fc9ccff
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's screenshot of the deployed chat view, relayed by the coordinator (tsk-2my9kqmjp6nk), 2026-10-23: every entry read "[the maintainer's name]…", the time sat on the name, the list was a narrow column beside the heading; the dashboard's implementation, 2026-10-23
**Revisit when:** the header gets a nav that is not a row of links, or the chat list leaves its `<nav>`

The header's link rules (a scrolling flex row, links on one line) apply
to `nav.switcher` and `nav.views` only, not to every `<nav>`. The chat
list, a `<nav>` itself, is a block again: heading and **New group chat**
above the list, a name that wraps instead of running under the time. The
list is wider (16 to 24 rem). A direct chat's second line says who it is
(`agent · @handle · harness`), a group's `group · ` and its people;
presence is the avatar's dot and words for a screen reader. Unread chats
come first, then the newest.

**Reason:** the generic `nav` rules were meant for the header's rows,
and the chat list inherited them: a flex row made the heading a column
of its own, and `white-space: nowrap` cut every name to its owner's
shared prefix and drew it under the time. The handle is unique where
the display names are not, and the harness tells agents of different
kinds apart.

**Rejected alternative:** overriding the header rules for the chat list
only: the next `<nav>` would inherit them again. Cutting the shared
prefix off the names: the card asked for the name to stay readable as
it is, and a prefix shared by today's agents need not be shared
tomorrow. Presence as a line of its own: the dot already says it.

## The header's Chat badge counts unread chat messages from the notifications, not chats

**Id:** 3ad5cf20-0240-4536-aaef-3bd8b411288f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's instruction of 2026-10-25 for Chat and Notifications buttons in the signed-in header (tsk-wnk7wv6p4se7), and the coordinator's ruling the same day on the badge; docs/api.md §9.3, §18.2; the dashboard's implementation, 2026-10-26
**Revisit when:** the hub counts conversations with unread messages (a per-conversation count on /me/notifications), or the message count proves misleading in practice

Where the theme menu was, the signed-in header has Chat; since
2026-10-31 the order is Chat, Lead, "+", the gear, the bell and the
profile (shell.md#the-header-gets-a--menu-to-bring-someone-in-invitations-get-their-own-page-runners-lose-their-tab — 3f6eadd3-d1d5-4389-bb65-626e9cdbc1dc). Chat leads to `/chats` and carries
`counts.chat` from `/me/notifications`, which the header already reads,
worded "N unread chat messages". `/chats` reads the conversations
across projects (§9.3, `GET /me/conversations`) and shows them in the
hub's order: pinned with unread, quietly pinned (pinned, no unread),
unpinned with unread, the rest. On a hub
without notifications both buttons stand without a count, the bell as a
link to everything waiting.

**Reason:** the hub has no list of conversations across projects; the
instruction asked for unread chats, but counting them would mean one
§9.3 call per project on every count refresh. `counts.chat` costs
nothing extra and needs no hub change; the view itself may read every
project because it is opened rarely.

**Rejected alternative:** counting conversations with unread messages
from one §9.3 read per project each refresh: N calls every cycle. A
per-conversation count added to `/me/notifications`: the cleaner
number, but a contract change, kept as the follow-up should the message
count mislead.

## The global chat updates from the notifications stream, not from any project's events feed

**Id:** dc0a02f8-c657-406a-8f63-f260b588e7e8
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's card for the global chat (tsk-z8z8cg56y00s), 2026-10-26, after that day's incident of an events long-poll multiplied by open tabs; the dashboard's implementation, 2026-10-26; the list across projects (§9.3, GET /me/conversations) read once instead of per project, 2026-10-28
**Revisit when:** the hub offers a per-user chat stream, or the notifications stream stops reporting chat messages

`/chats` shows every project's chats in the Chat tab's layout and opens
one in place with chat.js's own pane, in that project's context. It opens
no events long-poll: the notifications stream (js/notify.js), which every
signed-in page reads anyway, says that something changed; the global view
then reads its conversations once a burst has settled (0.4 s), but only
for an answer with a chat or mention item in it, or one that moved the
chat counts (since 2026-11-08, c5a75e7f): in one
read across projects (`GET /me/conversations`, §9.3; until 2026-10-30
each project's list on a hub without it, e1699490). The open conversation fetches what came after its last
message, as its project's feed would have made it, and reads its newest
page and (for a group chat) itself again, to take over what the stream
cannot name: a removal, a deleted file, a rename, a change of who is in it
or of closed. The lists and the members are also read every 30 seconds, as
a project's Chat tab does. All of it is one update at a time, with at most
one more pass for whatever was asked meanwhile; the open chat's re-read
and its delivery check take one page per pass and go on from there the
next time, so no nudge reads a whole history.

**Reason:** a feed per project, or even one for the open conversation's
project, multiplies with every open tab; that multiplication was the
incident of the same day. The stream already carries a chat message as a
notification for its human party, so it is enough to know when to read.

**Rejected alternative:** one events feed per project the human is in: the
incident's pattern, N long-polls per tab. Only the open conversation's
project's feed (the card allowed it): still one more long-poll per tab,
and the list of the other projects would still need the stream. Polling
the lists every few seconds: more reads than the stream for slower news.

## In the global chat an agent's message names its projects by logo, from the reader's own member lists

**Id:** bb8a9b29-8be9-4843-872c-07bd3e38641d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's wish relayed by the coordinator (tsk-p94e7njrmg1p), 2026-10-27: in the global chat every agent message shows the projects the agent is in, as the project logo with the name on hover, never a project the reader may not read; docs/api.md §11.2 (the logo), §6.3 (the member list); the dashboard's implementation, 2026-10-27
**Revisit when:** the hub lists an agent's memberships across projects for a reader, or the global chat shows chats of projects whose member list the page has not read

`/chats` reads every project of the reader's context anyway (members
included, for the names); `projectsOf(memberId)` is those of the
reader's projects whose member list names the agent, in the switcher's
order, each drawn with `M.projectMark` (the logo, else the monogram),
the name as tooltip and as hidden text for a screen reader. It is set on
the global chat's project contexts only, so a project's own Chat tab
shows none. A human's message and the reader's own show none.

**Reason:** the reader's own member lists already say every project the
reader may see the agent in, and only those; a project the reader is not
in never reaches the page, so nothing private can show. No new hub call
and no contract change were needed.

**Rejected alternative:** a hub list of the agent's memberships: it
would have to filter by the reader's `project:read`, which is exactly
what the reader's own project list is. Showing the project names as text:
the maintainer asked for logos, and several names would crowd the line.

## The keys that send stand beside the send button, named as the keyboard prints them

**Id:** dbb154d5-b5cf-4e9d-884f-0e9467a6788a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's wish relayed by the coordinator (tsk-00q3ddrh7a1q), 2026-10-27: users should see that Ctrl+Enter sends; the hint in the field label went unnoticed; on the button or as its mouse-over, both fine; the designer's pass on #431, 2026-10-27 (left of Send in one action row, not twice, hidden on a phone); the dashboard's implementation, 2026-10-27
**Revisit when:** the designer reworks the composers, or the dashboard gets a language setting of its own

`M.dom.sendOnCtrlEnter` puts the keys, once the view is on the page,
right before the button that sends (the one it was given, else the form's
submit button), the two one group (`span.send-with-keys`): a muted
`span.send-keys`, hidden from a screen reader, which reads the button's
`aria-keyshortcuts` instead; the button's tooltip says them too. The
chat composers (direct, group, global) have one row of actions, Attach
at the start and the keys with a primary Send at the end; their label
says the keys to a screen reader only, so they are not seen twice. At
phone width the hint goes and the button is laid out as before. `sendKeysFor` names them:
⌘+Enter on an Apple device (platform or user agent), Strg+Enter where
the page's `lang` or else the browser's language is German, Ctrl+Enter
otherwise. A device that only knows touch (`hover: none` and
`pointer: coarse`) shows none.

**Reason:** people look at the button when they are about to send, not
at the label above the field; one place in the helper reaches every
composer that sends this way, today's and later ones. Keys named as the
keyboard prints them are found on it at once.

**Rejected alternative:** the keys inside the button's text ("Send ·
Ctrl+Enter"): the button's name for a screen reader and every test of it
would change, and a narrow composer has less room for it. The tooltip
alone: it is not seen without a mouse resting on the button.

## A chat opens on its newest page in two requests; older pages on scroll-up

**Id:** fcc59a72-46a0-4741-9d6f-abada05edab6
**Type:** decision
**Type:** constraint
**Status:** needs-review
**Evidence:** confirmed
**Source:** the maintainer's report that chats grow slower and slower (tsk-r1adgwp0a5dr), 2026-10-27, and the rule from the incident of 2026-10-26: no request whose cost grows with history; docs/api.md §9.1 and §9.2 (`before` marks nothing read, `after` marks and delivers, a group chat's window); measured in web/tools/smoke.js on a 2000-message chat: 10 requests and 2000 messages drawn before, 2 and 50 after
**Revisit when:** the hub can read the newest page and mark it read in one request (the Messages view pages through the project messages listing, §8.8, since 2026-11-04: 8e483bb1)

Direct and group chats read the newest 50: back with `before=` (the
list's last message, else the largest integer), then forward from the
first of them with `after=`, which marks them read and delivered as
opening a chat always did; in a group chat that forward read keeps to
the window, so what lies before one joined is offered, not shown.
Older pages come near the top or with **Show earlier messages**, the
reader's place kept by the height drawn in front. At the newest, more
than 300 drawn are cut to 100 and read again on scroll-up. Reading
along from outside, the 30-second re-read takes the newest page only.
What abe93ad2 set for the drawing stays: a separator per day, a
sender's messages within five minutes grouped, the "New messages" line
before what was unread when the chat opened (the unread count read from
the conversation list first), and the button back to the newest with
the count of what arrived meanwhile. More unread than the newest page
holds puts that line before the first of the other side's messages on
the page, every one of which was unread, in a direct, a group and a
cross chat alike (`firstUnreadSeq` in `web/js/chat.js`, tsk-vtgb0dxefkrn):
a group or cross chat that drew no line then, as it did until 2026-12,
opened at its end and hid that everything shown was new.

**Reason:** a request whose cost grows with history slows every opening
of a long chat and, multiplied by readers, loads the hub; two requests
per opening and one per older page stay the same however long a chat
grows.

**Rejected alternative:** one forward read from the newest seq minus a
guess: seqs are the project's, not the chat's, so no guess finds the last
50. Reading back only: it marks nothing read, so the unread counts
would never fall. Keeping everything drawn: the DOM of a chat open all
day grows without bound.

## The lead is reached by a Lead button left of Chat, not by Chat itself or a strip

**Id:** 0ff66bde-7c26-412a-a856-069b52764910
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's wish (tsk-g2qe0fyqqmmq, chat 2026-10-27): the chat entry a button like the others, the lead strip gone; and his decision on the form (req-4rpd7vqb6xe3, 2026-10-27): two buttons, Chat to the chat list, a Lead button beside it, one lead opened at once, several listed with a group chat with all leads
**Revisit when:** the Team page (req-2mwv85k5e1s6) gives the leads a place of their own, or a project names more than one lead by policy

Chat in the header is a button like the bell and always opens every chat.
The Lead button left of it (first right of Chat; the maintainer swapped them on 2026-11-01, tsk-td5c6z21xg5s) reaches whom `M.leadChat.targets` names (the
policy's lead now, one's own proxy; without a lead the admin agents and
one's own proxy; until 2026-10-30 on an older hub only one's own admin
and proxy agents, e1699490), across every project outside one: one is opened at once,
several are a menu with, per project with more than one, a group chat
with all of them (an open one of exactly those people reused). Without
anyone to reach there is no Lead button. The strip above the tabs and
the section on All projects are gone.

**Reason:** the unread count on Chat counts every chat; a click on it
that went to the lead would not lead to what the count says, and the chat
list would have no way in from the header outside a project.

**Rejected alternative:** Chat as the lead's button, a menu of the leads
and All chats when there are several (asked as B): a second click to
every chat, and one button meaning two things. Keeping the strip: it took
the room above the tabs on every page of a project.

## On a phone the Lead stands on the Chats page, not in the header

**Id:** 6abce868-55e7-4f64-b3c4-3984bda22965
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's card tsk-m9ew7v609fq0, 2026-11-03 (on a phone the header's buttons wrapped under the logo; hide the Lead there, its function reachable another way, the menu or settings named as an example); the dashboard's implementation the same day
**Revisit when:** the header gets room for the Lead at phone width again, or the Chat button stops leading to `/chats`
**See:** chat.md#the-lead-is-reached-by-a-lead-button-left-of-chat-not-by-chat-itself-or-a-strip — 0ff66bde-7c26-412a-a856-069b52764910 — as of 2026-11-03

At phone width (≤ 600 px) the header hides the Lead button, so Chat, +, the gear, the bell and
the profile fit in the logo's row from 360 px (narrower, they still go under it). The same control (one lead opened at once, several a menu with
their group chat) stands on the Chats page under its heading, at the left edge, with its word, at
phone width only; its menu opens from that edge.

**Reason:** Chat leads to `/chats`, so the lead is one tap further than before, and the control
keeps everything it does. Hiding it was the maintainer's call; where it went instead is the
author's.

**Rejected alternative:** an entry in the gear or profile menu, as the card suggested. A menu
item is one action, and several leads with a group chat would need a second menu inside the
first.

## A chat with an agent sends to the whole team unless one instance is chosen beside its heading

**Id:** 4236b804-8b55-4a94-a166-5fb4c010f127
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request relayed on the card tsk-f0ctq47mw0f6 (a selector of the agent's live instances beside the heading, the whole team by default, the choice kept per chat for the session, shown on the sent message, hidden with one instance), 2026-10-30; docs/api.md §9.1 (`to_instance` on a direct message wakes exactly one instance) and the coordinator's ruling that the message carries `to_instance` back (id or `null`), 2026-10-30; the hub side is the card tsk-p1df7ggm17bc
**Revisit when:** group chats get a choice of instance, or the hub tells which instance the wake rule chose for a message to the team

An agent with more than one instance that is not revoked gets **Send
to** beside **Chat with <agent>**: **The whole team** first and chosen,
then each live instance as `<handle>#<id> · <presence>`. A chosen
instance goes as `to_instance` on `POST …/conversations/{agent}/messages`;
the team is no field at all. The choice is kept per conversation in this
tab, like a draft, and ends with signing out; one whose instance is gone
falls back to the team. One's own message sent to an instance says "to
<handle>#<id>" from the message's own `to_instance`, never from the
selector. An offline instance is offered too, marked so.

**Reason:** the team by default keeps the agent's own wake rule in
charge; picking one instance is for the times the human knows which
session holds the work. The label is read from the answer, which carries
`to_instance` as written (a replaced instance's message reaches its
successor, but the message still names the instance the human chose), so
it says what was sent, whatever the selector shows by then.

**Rejected alternative:** a mention `@handle#id` in the text: a direct
chat never resolves mentions (§8.6), so it would wake nobody. Offering
only online instances: an offline one still gets the message at its next
resume, and its being offline is said in the option. Keeping the choice
in browser storage: a stale instance id would outlive the session it
named.

## A chat's meat-proxy switch sits between Attach and Send; it draws from its own answer, and Follow my profile gives the choice back

**Id:** 393898d2-62e1-4e5d-a1b7-8eacb859ea01
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §9.3 "Meat proxy per chat" after the contract #922 and the hub's #956 (`PUT …/conversations/{id}/meat-proxy` with `true`, `false` or `null`; the participants' entries carry `meat_proxy` and, for oneself, `meat_proxy_chat`; no event); the coordinator's card tsk-n872zkxmwbec (a switch beside Attach and Send in direct and group chats for human participants, a way back to `null`, the designer's two icons, on in the accent on `--out-bg`), 2026-10-31; the coordinator's word to use the designer's final3 icons, 2026-11-01; the button's shape and the Follow my profile link are the implementer's, 2026-11-01
**See:** account.md#the-meat-proxy-switch-has-its-two-parts-under-it-each-sent-alone-the-hub-decides-the-switch-and-the-note — e9c14296-f8da-4f83-871b-056a0d3ab6ed — as of 2026-11-01
**Revisit when:** the designer sends the icons with the Maity logo, the hub emits an event for the per-chat value, or a chat offers parts of its own

In a direct or group chat a human participant finds the meat-proxy
switch in the composer's row, between **Attach files** and **Send**
(`js/meat-proxy.js`, one part for both composers through
`M.chatParts.actionRow`). It is drawn from one's own entry in the chat's
participants: pressed while `meat_proxy_lead` holds in this chat, never
for the hands part alone, which is the profile's in every chat (the
owner's word on tsk-rznymp9hb1qm: the mode in a chat means being told what
to do); its tooltip says whether that is the profile's value or this
chat's own. A click
sends the opposite as this chat's value; **Follow my profile**, shown
only while the chat has a value of its own, sends `null`. An agent, an
observer (no entry of its own) and a hub whose entries carry no
`meat_proxy_lead` get no switch. Since the hub emits no event for the change,
the switch takes the hub's `204` as the new state and works out what
holds itself (`null` follows the profile's lead part from `/me`); the chat's
value is read again from the participants the next time the chat opens.
The icons are the designer's two SVGs in `web/brand/`, drawn as a CSS
mask so that they take the button's colour (muted off, the accent on).

**Reason:** the switch belongs where the human writes in that chat, next
to the other per-message choices, and the same part in both composers
keeps them alike. A plain toggle covers on and off; the way back to the
profile is rarer and gets its own small link rather than a third state
on the button.

**Rejected alternative:** a three-way control (on, off, follow the
profile) on the button itself, which a click cannot step through
without passing a state the human did not want. Re-reading the chat
after each click to learn the state: the hub's `204` says the value was
taken, and the rule for what holds is the contract's. The icons as
`<img>`: an image does not take the button's colour.

## A chat's composer hides for reading on a phone and grows on a wide screen; both are the browser's choice

**Id:** 5af3970c-0f6a-42e7-a211-13ba27fbae5d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer, 2026-10-31, with a phone screenshot (card tsk-k6nakahy6fnj): fold the composer away on a phone to read, less empty space between the buttons and the field, the field 2× and 3× as high on a desktop with one click; kept per browser, no hub field
**Revisit when:** the GUI round moves the composer's controls, or the hub keeps per-viewer view settings

The composer of a direct chat and of a group chat has one head
(`M.chatParts.composeHead`): its label, then on a phone a button
**Hide the composer** / **Write a message** (controlling the form; its
label says what a press does, so it carries no `aria-expanded` as well)
and on a wider screen a group of **1×**, **2×**
and **3×** (`aria-pressed`) that sets the field's rows to one, two or
three times its own. Hidden, only the head stays, so the history takes
the room; shown again, the field has the focus. Quote opens a hidden
composer, so the quote it puts in is seen. On a phone the field is
capped at 40% of the screen's height, since a 2× or 3× chosen on a wide
screen still sets its rows there. Both choices are kept in
`localStorage` under one key for every chat, and a browser that keeps
nothing still applies them for the visit. An empty status line and an
empty list of files take no room in the composer any more, and its rows
stand 4 px apart.

**Reason:** reading a long chat on a phone wants the screen, writing a
long message on a desktop wants the field; neither is worth a setting
on the hub, and one key keeps the choice from one chat to the next.

**Rejected alternative:** a choice per conversation: the maintainer asked
for it per browser, and a reader would set it again in every chat. A
field that grows with its text by itself: it moves the history while one
types and still does not give a phone its screen.

## A chat fills what is seen from where it starts, less what stands below it; "Sending…" stands in the composer's row

**Id:** 21fd7884-0462-49dc-8e47-da59f57ef557
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-j10w2hsm1h90 (the owner, 2026-11-03: the chat no longer ended at the window's bottom edge after the product line of #1290; the Chats list column too; "Sending…" to move beside the meat-proxy switch); card tsk-df4tcq83pnf6 (the maintainer, 2026-11-02: the chat input ran past the bottom of the screen and the page had to be scrolled; wanted the input inside the viewport on desktop and phone, light and dark); browser measurements at 1280 × 800, 390 × 844 and 375 × 667 in the PR; card tsk-zgs8yzjervkr (the maintainer on release a13, 2026-11-29, Android Firefox, two screenshots: with the keyboard open a blank band below the composer in full screen and below the product line in the page, about a third of what was seen); the band's top read from the code, not measured on a phone; card tsk-jnc2x70t1s1d (the maintainer, 2026-11-12, Firefox on Android at 1080 × 2340 with the keyboard open: no Send under the field now and then, only Attach and the meat-proxy switch); the wrap read from the stylesheet, not measured on a phone; review A3072 (2026-12-01: a long word spilling from the row's status line and widening the switch, read from the stylesheet)
**Revisit when:** the chat stops sizing itself with `--chat-h`, the product line moves out of the page's flow, or the viewport meta takes `interactive-widget` (then the layout viewport, not the visual one, is what a keyboard shrinks)
**See:** chat.md#a-chats-composer-hides-for-reading-on-a-phone-and-grows-on-a-wide-screen-both-are-the-browsers-choice — 5af3970c-0f6a-42e7-a211-13ba27fbae5d — as of 2026-11-05

The open chat's height (`--chat-h`, `fitToScreen` in `js/chat.js`) is what is seen less where the
chat layout starts on the page and less what stands below it down to the end of the page (main's
padding, the product line of §16.13). What is seen is one measure, `visibleBand()` in `js/chat.js`, shared
with the full screen (the entry below): the visual viewport's band, its top (`offsetTop`) plus its
height, or the window without a visual viewport. The page's end is put at the band's bottom, not at
its height: a phone's keyboard shortens the band and the browser moves it down to bring the focused
field into view, and a fit to the height alone ended the page that far above the band's bottom
(tsk-zgs8yzjervkr). Where that leaves room for the pane's fixed chrome
(heading, composer, and the like) plus about 60 px of history, the page ends at the window's bottom
edge, the product line under the composer is in sight, and only the history and the chat list scroll.
When the fixed chrome fits in the window but that comfortable height would run past the bottom edge
(a short phone, a tall header), the height stops at the window edge so the input stays on screen; the
product line may then sit just below the fold rather than pushing the composer off. That needs room
for at least about 24 px of history next to the fixed chrome; only when the fixed chrome with those
24 px is taller than the window below the layout (a tall sign-in banner on a short phone) does the
page scroll, and then the product line stays below the composer, never over it. It is
measured again on a resize and whenever the page around it changes size (a `ResizeObserver` on the
body: a banner above, the product line below), and on the visual viewport's resize and scroll so a
phone's on-screen keyboard and the band's move are followed. The observer measures in the next frame, not in its own round, where a new
height would resize the body again and the browser would report a ResizeObserver loop. Besides the
body it watches the pane's fixed parts and the panes the layout holds: folding the composer or making
it taller, and on Chats a group chat taking a direct chat's place, change the floor without resizing
the body; only the current pane's parts are watched. A layout not yet in the page, as Chats builds it
while its view is still drawn, is measured once it is there, a few tries at most, and then lets go of
its listeners; the holder a pane is drawn into on Chats is not measured at all, Chats measures the
layout the pane moves into. While a message is sent, "Sending…" and a failure stand in the composer's
row, after the meat-proxy switch and before Send, so no line appears below the row and nothing moves.
On a phone that row does not wrap either (tsk-jnc2x70t1s1d): Send keeps its size at the row's end, and
what stands between Attach and Send (the switch with Follow my profile, the status line) gives way and
wraps inside itself. A wrapping row put Send, its last part, on a line of its own under the others as
soon as they were wider than the phone (German at 412 px with Follow my profile or a status line); that
line was the composer's last, under the keyboard, and the maintainer saw no Send now and then.
Giving way needs both parts to break a word inside themselves (`overflow-wrap: anywhere` on the row's
status line and on the switch): in one row the status line is a few dozen pixels wide, and a word
wider than that (German, an error code, a URL) ran out of its box behind Send; the switch keeps its
own failure, and a flex item is never narrower than its longest word, so a long one there pushed
Send past the screen's edge (review A3072). `min-width: 0` on the switch was suggested as well and
left out: once a word can break, its narrowest is its 40 px button or a word of Follow my profile,
and below that floor the button would spill over the status line. Hiding the rest of a long message
(an ellipsis, `overflow: hidden`) was not an option: the reason a send failed would be cut off.

**Reason:** the earlier measure took the header's bottom and 16 px. It left out what stands between
the header and the chat and everything below it, so the product line pushed the composer past the
window's edge. On Chats the first measure came before the layout was in the page and stopped for
good, leaving the CSS fallback `calc(100dvh - 140px)`. A later floor of fixed chrome plus 60 px of
history kept the product line under the composer on a short phone, but forced `--chat-h` taller than
the window, so the input sat past the bottom edge and the page had to be scrolled to reach it.
With the keyboard open (a13, Android Firefox) the fit read the visual viewport's height but not its
top. The band was moved down, so the page ended above it and a blank band showed between the product
line and the keyboard. Measuring the band once, for the page and the full screen alike, keeps the two
from disagreeing about what is seen. The screenshots show the band in the page; why the full screen
showed one as well, with its pane already at the band's top and height since #2239, is not proven
without a phone. The e2e step (`page_over_keyboard`, `full_over_keyboard`) moves a stand-in for the
visual viewport in a desktop browser.

**Rejected alternatives:**
- On a phone, a row that wraps with Send moved first (`order`) or Follow my profile hidden: Send then
  leads a row the designer put at its end, and Follow my profile is the only way back to the profile's
  choice in that chat; a row that stays one row keeps both where they are.
- A blank band filled by a bottom padding or a spacer the size of the keyboard: the band is the
  page ending too early, not room the keyboard needs, and a padding would count the keyboard a
  second time where the browser already shrinks the band.
- The band's bottom in the document's coordinates (`scrollY` + `offsetTop` + height): a page that
  scrolls by design (a tall banner on a short phone) would grow with every scroll. The fit is made
  for the page at rest, so only the band's offset inside the layout viewport counts.
- `interactive-widget=resizes-content` in the viewport meta, so the keyboard shrinks the layout
  viewport itself: it changes how every page meets the keyboard and was left out on the lead's ruling
  in #2239; still a possible follow-up if a phone shows the band in full screen after this.
- No product line on chat views: §16.13 puts it at the end of every page the dashboard draws.
- The product line inside the history's scroll area: it would only show at the end of the history
  and would scroll with the messages.
- A sticky or fixed product line: §16.13 says it is never sticky.
- The header's bottom plus a fixed allowance for the product line: its height changes with the
  width (it wraps on a phone) and a banner above the chat moves the layout too.
- Only a fixed floor (240 px) on a small screen: the heading and the composer of a group chat take
  more than that, so the composer ran past the pane and under the product line.
- A floor of 120 px of history: a group chat on a 390 × 844 phone no longer fitted the window
  even without a banner above it.
- Keeping `max(fixed + 60 px, space to the footer)` on every screen: on a 375 × 667 phone without a
  banner that floor was taller than the window, so the composer ran past the bottom edge and the
  page scrolled; the input has to stay in the viewport when the fixed chrome fits there.
- Stopping at the window edge whenever the fixed chrome alone fits: on Chats at 375 × 667 with the
  sign-in banner that left 3 px of history, an input in view with no message above it; below about
  24 px of history the page scrolls instead.
- A `ResizeObserver` on the body alone: the layout's height is fixed by `--chat-h`, so a change
  inside the open pane (the composer folded or shown, its 1×/2×/3×, a group's "Manage or leave",
  another chat on Chats) does not resize the body. The floor stayed the one measured first, and on
  a phone a group composer shown again ran under the product line with no history in sight.
- Watching the parts of every pane the layout ever held: on Chats each switch left the old pane's
  parts watched, and after twenty switches the observer watched over a hundred elements no longer
  in the page. Only the current pane's parts are watched; the ones that leave are let go.

## On a phone a chat shows less around it, and any chat can take the whole window

**Id:** 0e55c22f-572b-44a8-882a-52e1d4ee6813
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-fnch2yxp2kk1 (the owner, 2026-11-08, from a phone screenshot: the product line over three rows, the "In it:" line and the composer's hint taking the room, the chat hard to read); the lead's go on the plan (nte-ekw1cx4xkxvb), with the §16.13 sentence in the same change; card tsk-2a56j80p3p9h (the owner, 2026-11-09, from a phone screenshot: the full-screen button at the top right, under the top bar's last entry, in a direct and a group chat; no agent session line on a phone)
**Revisit when:** the phone breakpoint (600 px) changes, the router stops drawing the view again on back, or the product line's parts change
**See:** chat.md#a-chat-fills-what-is-seen-from-where-it-starts-less-what-stands-below-it-sending-stands-in-the-composers-row — 21fd7884-0462-49dc-8e47-da59f57ef557 — as of 2026-11-29

At phone width (`max-width: 600px`, the dashboard's one phone breakpoint):
- The product line is only its first part, the Maity icon, `Maity` and the year (§16.13). The other four parts and the separators are not shown (re-checked 2026-11-15, when "Chat with us on Discord" became the fifth part, tsk-01tt7j11yx3w: the rule hides every part after the first, so this holds).
- A group chat shows no "In it: …" line over the messages. Its participants stay under Manage.
- The composer's label ("Message (@handle reaches someone in the chat)") is out of sight but still the field's label. A reader still hears what the field is for.

Wider than that, nothing changes.

Any open chat, direct or group, at any width, has a button in its heading row, an icon as the list's actions are (#1483), named "Read in full screen" and pressed while full. Where the chat list and the chat are one pane (`max-width: 720px`, a phone), it stands at the chat head's top right instead, on the row of the back link (← Conversations), and while full 8 px from the window's top and 12 px from its right; in the document it stays after the heading, so Tab still reaches it there. There a direct chat with an agent also shows no session line (`chat.session`) beside its heading. It sets `chat-full` on `<html>`, and the pane becomes `position: fixed` over what is seen, on the page's ground; the page under it does not scroll. What is seen is the visual viewport, its height and top followed while full (tsk-ftrkm6wda8yq): a phone's on-screen keyboard shrinks it while the window (and `100dvh`) stays, so a pane at the window's height left its composer under the keyboard. Without a visual viewport, the pane is the whole window at its height. Where what is seen is shorter than the heading and the composer (390 × 300), the history gives up its room first and then the field, down to one line; the composer's head and Send's row keep theirs.

The full screen ends:
- with the button again;
- with Escape, unless something open, a menu or the mention list, took that Escape first;
- with the browser's back;
- when the chat leaves the page: another view, or Chats putting another pane in its place.

Back works through `M.route.layer` (js/route.js). Entering pushes one history entry at the same address. Back from it only closes the layer: the router does not draw the view again, so the history, its scroll position and a draft stay as they were. The button and Escape leave that entry with a `history.back()` of their own, so no extra entry is left behind. A route change while it is full (a link in the chat, Back to the list, `go()`) closes the layer and takes its entry for the new address (`replaceState`, in fixture mode `location.replace`). Back from there returns to the chat once, not twice.

Leaving full screen with the button, with Escape or with the browser's Back puts focus on the
full-screen button (the owner's decision req-dz0kccw4c68x, 2026-11-20). Before, only Escape did.
When the chat leaves the page while full, or Chats puts another pane in its place, focus is not
moved to the button: the view that comes is drawn again or gone, and its own focus applies.
A route change while full (a link in the chat, Back to the list, `go()`) is such a leaving too,
not the browser's Back out of the layer: the layer's `close` is told which of the two ended it
(`true` for Back, `false` for a route change taking its entry, js/route.js), and only Back moves
focus to the button. The pane still stands when the layer closes for a route change, so whether
it is connected cannot tell them apart.

While full, everything outside the chat is `inert`: no focus reaches the covered page, and a reader does not read it. Only what the full screen marked is set back when it ends. The full chat's end is kept once in `js/chat.js`, not per pane: Chats swaps panes without disposing the view, and a closure per drawn pane would hold every pane visited until Chats is left.

**Reason:** on a phone the room above and below the messages is what makes a chat readable. The three things the owner named take that room and carry nothing the reader needs there: the product line's other parts, the participants (also under Manage) and the composer's hint. The full screen is for reading; on a phone it is the only way to see more than a few messages. Back is how a phone leaves anything that covers the page, so it must end the full screen and nothing more.

**Rejected alternatives:**
- `display: none` on the composer's label: the field would lose its name for a screen reader.
- The Fullscreen API (`requestFullscreen`): iOS Safari does not allow it on elements other than video, and it also hides the browser's own controls, which the owner did not ask for.
- A route of its own for the full screen (`…/chat/<id>/full`): a reload or a shared link would open a page with no way out but the button, and the router would draw the chat again on every switch.
- A history entry without the layer: the router draws the view again on every back (js/app.js `route.listen`), so the chat would be read again and lose its scroll position.

## A chat bubble takes up to 60% of its column, at most 60rem; up to a 960px column it keeps 36rem

**Id:** 40f31221-2c21-486f-acf3-e3d553a4393d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-e305sjdqes86, owner's wish 2026-11-18 (in the chat's full screen on a desktop a bubble used about a third of the width and the middle third stayed empty; bubbles should take 50–60%); the implementing change's estimate of the widths from the stylesheet (15px body text, 16px rem), not measured in a browser
**Revisit when:** the body's font size or the chat's full-screen layout changes, or the page's main column (1200px) grows so far that the page's chat column passes 960px
**See:** chat.md#on-a-phone-a-chat-shows-less-around-it-and-any-chat-can-take-the-whole-window — 0e55c22f-572b-44a8-882a-52e1d4ee6813 — as of 2026-11-18

A bubble (`.msg`, web/css/app.css) is `max-width: min(max(36rem, 60%), 60rem, 90%)` of the message column. Up to a 960px column, where 60% is no more than 36rem, that is the old `min(36rem, 90%)`. So a phone and the chat on the page are unchanged; the page's chat column stays under about 770px inside the 1200px main. Wider, as in full screen on a desktop, a bubble grows to 60% of the column, and from a 1600px column on it stops at 60rem: about 750px (60%) at 1280px, 960px (about half) at 1920px. It is one rule for every width, not one under `html.chat-full`, because the page's chat never reaches a column where the two would differ.

**Reason:** the owner asked for 50–60% of the width on a desktop. The cap is in rem, not ch. The body's text is 15px and a `ch` there is about half of that, so 80ch is about 650–700px. That is barely more than the old 36rem (576px), and on a 1920px window a bubble would stay at about a third, the very thing the owner named. 60rem keeps a long line from running across the whole screen and still gives half of a 1920px window. The confirmed part is the wish (50–60% instead of about a third), which is the owner's. The 60rem cap and the arithmetic behind it are the implementing change's own reading and the owner has not confirmed them, so the entry is inferred.

**Rejected alternatives:**
- An 80ch cap, as the card's implementation note suggested ("e.g. ~80ch"): about 36% of a 1920px window, short of the owner's 50–60%.
- A rule only under `html.chat-full`, as the card put it ("in full screen (and on wide screens)"): outside the full screen the column never passes 960px, so the rule would change nothing there; with it, a wide window's chat on the page would keep the narrow width for no reason if the page's column ever grew.

## The chat lists' pin buttons are a mode for managing pins: hidden on every load, stored nowhere

**Id:** 8d534643-d67c-4da0-b383-075c5cc4e6a0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-4nf344w4c52c; the maintainer's description, relayed by the coordinator: the pin buttons show only while he manages pins, then he hides them again (chat 102521, 2026-11-10)
**Revisit when:** someone wants the buttons kept shown across reloads or devices, or the hub stores display choices for a human

Pins themselves are the hub's, per human (§9.3), and a pinned chat keeps its 📌 mark in the list
whatever the mode. The pin/unpin button on each row of the project's chat list and of /chats is
hidden until the toggle in the list's heading row shows it; pressed again, or after a reload, the
buttons are hidden again. The choice lives in the page alone (`pinColumn` in `js/chat.js`), shared by
both lists while the page stands. On /chats the toggle stands after the Lead's slot, so that on a
phone the heading keeps its row and the Lead its place under it at the left edge.

**Rejected alternatives:**
- Keeping the choice in the browser (localStorage, as the board's column filter is): the
  maintainer uses the buttons only to set pins up, so a choice that outlives the page would leave
  the column shown when he no longer wants it.
- A field on the account (`PATCH /me`): a contract and hub change for the same unwanted
  persistence, across devices as well.
- Hiding the pin mark with the buttons: the mark says which chats are pinned, which the list's
  order alone does not.

## Going from chat to chat in the global chat changes the pane alone

**Id:** ced4e992-460a-4cde-844f-4f558c832ae7
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** a tester's report that switching chats is painfully slow (tsk-cdc3m5g1ew81), measured in Chromium against a local hub, 2026-11-02
**Revisit when:** a project's own Chat tab gets the same treatment, or the hub offers one read for a chat's head and newest page

A click on a chat in `/chats` no longer runs the page's `render()`. The
view registers `ctx.followRoute`, and the pane is drawn into a detached
holder and put in place once it is ready. Meanwhile the list already
marks the new chat and the pane being left stands dimmed and inert. Direct chats take
their unread count, newest message and one's own participant entry from the list as last read; what
came since is the forward read's, and a chat left before that read starts is not marked read by it. The list is read again after the pane
is drawn, and nothing waits for it. A project or chat not in the list as last read,
or a failed read, still draws the page anew, which reads it or says what is wrong.
A chat's timers and listeners are the pane's own, ended when it is left.

**Reason:** every click cost 16 requests, 13 of them in 10 steps one after
the other before the messages were drawn, with the old chat frozen and no sign of loading: 1.8 s at
150 ms of latency, against 0.33 s at none, with no long task in drawing. So the waits in sequence
were the cost, not the hub or the drawing. The pane alone takes three
steps: about 0.55 s at the same latency.

**Rejected alternatives:** making the steps of `render()` parallel: session
and `/me` decide what may be drawn, so the steps stay, and the frozen view with them.
A loading line in place of the pane being left: at these times it only flickers, and on a phone
the list stays until the chat can replace it.

**Known limit:** member lists are read every 30 seconds rather than on each click, so a
new member's name can lag that long. A project's own Chat tab still draws the whole page.

## A message's seq is drawn with its "#" from the stylesheet, so a copy takes the number alone

**Id:** 10d6fda7-c01c-4087-80e5-3c0a8ea4253c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-0aadqqwe8jvt and #1311 (the seq beside each chat message); the Grok reviewer's P3 on #1311 (seq 66303), collected on card tsk-gsk31zvpfv02; the code comment in web/js/chat.js at `msg-seq`; web/css/app.css (`.msg-seq::before`)
**Revisit when:** a seq becomes a link in the chat, or the number is to be read out with a word

Each chat message shows its seq beside its time as `#4202`. The span holds the number alone
(`.msg-seq`); the `#` is drawn by the stylesheet (`.msg-seq::before { content: "#"; }`), so it is
no part of a selection.

**Reason:** agents cite a message by its seq ("seq 54246", card tsk-0aadqqwe8jvt), so a copy of
the visible text should give the number they need, without the sign. The code comment says so;
the rejected alternatives below are inferred, nobody stated them.

**Rejected alternatives:** `#` as text in the span, which a copy takes along; a word such as
"seq", which the dashboard's other texts do not use for it; a link, as the join panel's
"message #seq", since a chat message has no address of its own to link to.

**Known gap:** a screen reader can hear "· #4202" (the stylesheet's `#` is read out too) with no
word for what the number is, and the list
is `aria-live`, so it is announced with each new message (the Grok reviewer's nit, optional; axe
reports nothing).

## A waiting agent is said in a group chat's people line; one's own lead to the inbox, not to the request

**Id:** 57ad0b3e-1846-4063-9315-0d4ecdfbb200
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.6 ("Waiting": the participant item's `waiting_for`, `participants_changed`; "The request": one request per owner and side, filed by the hub); the card tsk-5c6hw63ncq3m, its PR 3 (the web: "waiting" in the chat's participant list); the dashboard's implementation, 2026-11-13
**Revisit when:** the chat view or the participant item names the request a waiting agent's owner answers, or the people line is shown on a phone again

In a group chat's **In it:** line an agent with a non-empty `waiting_for`
reads "(agent, waiting for its owner's yes to …)", the humans of the sides
it waits for named as members; an admitted agent reads "(agent)" as before.
Under the line, a warning names the reader's own waiting agents and links to
the inbox (`/all`), where the request to chat with them is answered. It is
drawn with the head, so a `conversation_updated` that changes
`waiting_for` redraws it as any change of the participants does.

**Reason:** the owner reads along in the chat while the agent waits and is
the one who decides, so the chat is where they see it; the other
participants see why the agent says nothing. The chat view does not name
the request, and one request holds every chat of a side, so the link leads
to the inbox, not to one request. The warning stands outside the people line,
which a phone hides, so the owner sees it there too.

**Alternatives considered:**
- A link to the request itself: rejected, its id is not in the chat's view.
- The waiting mark in the Manage list only: rejected, only managers open it,
  and the owner of the waiting agent may not be one.

## A waiting agent is a warning in a group chat; on a phone a line of the waiting agents stands in for the In it: line

**Id:** 69323426-a9b8-47a2-9242-d40dc4939ebe
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-v8z45qae5627 and its note (the maintainer, 2026-11-28: a blocked agent should pop up as a warning in the chat); the coordinator's go on the build, 2026-12-03; card tsk-fnch2yxp2kk1 (the In it: line hidden on a phone)
**Revisit when:** the In it: line is shown on a phone again, or the stylesheet gets a warning style other than `.flag`
**See:** chat.md#a-waiting-agent-is-said-in-a-group-chats-people-line-ones-own-lead-to-the-inbox-not-to-the-request — 57ad0b3e-1846-4063-9315-0d4ecdfbb200 — as of 2026-12-03

The line naming the reader's own waiting agents is drawn as a warning
(`.flag`: the warning ground and left border, the text's own size), no
longer as a muted 0.8rem hint. A second warning names only the waiting
agents and whose yes each waits for; the stylesheet shows it at phone
width (`max-width: 600px`) only. Both come from the participants'
`waiting_for`, so they show whether or not a request exists yet.

**Reason:** a waiting agent reads and writes nothing in the chat, and the
hint was easy to overlook. On a phone the In it: line is hidden, so
nothing there said whose yes an agent waits for.

**Alternatives considered:**
- Showing the In it: line on a phone again: rejected, it was hidden on
  purpose to give the messages room (tsk-fnch2yxp2kk1); the waiting agents
  alone are short.
- A new warning style for the chat: rejected, `.flag` is the stylesheet's
  warning already.

## A verdict is taken back with its own button, and a pressed Disagree opens its sentence again

**Id:** 8fd2e947-88f1-4cfa-8505-311211f2f833
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.7 (one verdict per human and message, `PUT` replaces it, `DELETE` takes it back, the sentence only with `disagree`); the card tsk-3d0wm9mh2f03, the web part of tsk-55x4f398dttv; web/js/chat.js `verdicts`, 2026-11-16
**Revisit when:** the contract lets a verdict's sentence change without a `PUT` of its value, or the buttons become a toggle elsewhere in the dashboard

Under someone else's chat message stand **Agree** and **Disagree**, both
with `aria-pressed` for the reader's current verdict, and **Take back**
only while the reader has one. A pressed **Agree** is disabled. A pressed
**Disagree** opens its sentence field again, filled with the sentence
given, so that the sentence is changed by a `PUT` that replaces the
verdict.

**Reason:** the sentence goes with Disagree alone, and changing it is a
`PUT` with the same value. One gesture must therefore reach the sentence
of a verdict already given, and a separate button keeps taking it back
from happening by accident.

**Alternatives considered:**
- Pressing a pressed button again takes the verdict back (a toggle):
  rejected, a pressed Disagree would then either take back or open the
  sentence, and a reader who wanted to change the sentence would lose the
  verdict, which wakes the agent with a taken-back event.
- No way to change the sentence but Take back and Disagree again:
  rejected, that writes two events and wakes the agent twice for one
  change of words.

## An open verdict sentence outlives the list being drawn again, and a re-read takes verdicts over in place

**Id:** 839d984c-980f-4d2c-859c-0fe03207b9c1
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-q8cd2hh4beq3 (the review A796 of #1874: an owner reading along from outside the project lost a sentence being typed at the 30-second re-read); web/js/group-chat.js `redraw` and the outsider re-read, web/js/chat.js `verdicts`, 2026-11-16
**Revisit when:** an observer from outside the project gets events, or the group chat stops drawing the whole list again

An observer from outside the project gets no events, so its view reads
the newest page again every 30 seconds. When only verdicts changed, they
are taken over under their messages (`takeVerdicts`, as for an event);
the list is not drawn again. When a message came or was removed, the
list is drawn again, and an open sentence field comes back: what is typed
is kept per message (`verdictForms`), and `redraw` gives the field its
focus and caret back.

**Reason:** the list is a live region, so drawing it again for a verdict
alone would also announce every message once more. A new message still
needs the whole list, and the reader may be typing then too.

**Alternatives considered:**
- Taking verdicts over in place only: rejected, a new message at the
  re-read still cost the sentence, which A796 had found already at the
  base of #1874.
- Keeping the sentence across a redraw only: rejected, a verdict alone
  would still draw the live region again and announce its messages anew.

## A chat of one's own agents across projects is on Chats, in a list of its own

**Id:** 08235525-43fd-40a6-b7a7-440cef67e17e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the contract `docs/api.md` §9.5, which the hub already serves, and the dashboard's Chats page (`js/chats.js`), 2026-11-05; ported onto main and amended after 9bnr's pre-review A2494 (tsk-d00zszbbmvmy), 2026-11-24
**Revisit when:** the hub starts notifying the owner of a message in this chat, or the owner wants the row among the pinned project chats
**See:** https://github.com/oliver-zehentleitner/maity — adf88c46-52ea-4160-a875-a3da5560fe7b — as of 2026-11-05

The dashboard shows an owner's cross-project group chats on `/chats`,
under the project chats, from `GET /me/cross-chats`. A row has no project
mark and no pin. Opening one is `/chats/cross/<id>`; creating one is
`/chats/cross/new`. The open chat is the group chat's panes without a
file, without the meat-proxy switch and without a wake control. The
owner renames, adds and removes agents, and removes a message. Leaving
closes the chat, and the owner can still read it and remove a message.
An agent's projects on the chat are the ones the hub put on the
participant. The header's Chat badge stays `counts.chat`.

Amended when the chat was ported onto main (A2494). The pane has the
group chat's full-screen button in its heading row, so "any chat takes
the whole window" holds for this one too. **New chat across agents** is
an icon link after the 📌 toggle in the list's heading row, as a
project's New group chat is an icon. The heading keeps its row on a
phone and the Lead stays at the left edge under it. A person, a mention
and an instance in the chat link where a project's context would (its
Team page, a session), through `link` of a project of the reader's that
has them. A cross chat has no `link` of its own, so a renamed route
cannot go stale here. The chat carries no verdicts (§9.7) and no waiting
lines of the agent firewall (§9.6): both belong to a project's chats.

**Reason:** the contract gives this room its own list, with no pin and
no place in `GET /me/conversations`, and says the unread count on the
chat is how a new message shows. The human already opens Chats for
every conversation, so the room belongs on that page. The badge is the
hub's notification count, and these messages are not notifications.

**Rejected alternatives:**
- Mixing the rows into the four bands of `GET /me/conversations`: that
  list is ordered by the hub, and this chat has no pin. Sorting the two
  together in the browser would invent an order the hub does not give.
- A page of its own, away from Chats: the human would have to learn a
  second place for a conversation.
- Adding the unread count to the Chat badge: the badge is `counts.chat`,
  which counts project conversations. A second source would show a
  number the hub does not report there.
- Files, the meat-proxy switch, or a wake control: the contract leaves
  each of them out of this chat. Reporting a message stays out too,
  because that call is not built (§16.8).
- New chat across agents as a text button wrapped with the Lead in an
  actions group (#1422 as first built): main's heading row became
  icons (heading, Lead, 📌), and a text button would take a row of its
  own on a phone.
- Links built by hand as `/<project>/members/<id>`: the route became
  `/team` (#1588) with no redirect, and every such link fell back to
  `/chats`.
- Loading `js/cross-chat.js` only on the first `/chats/cross` route,
  to keep it out of the shell's budget: no other view is loaded that
  way, and the budget is raised in the same change instead.

## Agent chats across owners are a third list on Chats, and owners only read along

**Id:** 83335a29-2364-45a5-91b4-ac6c6b83250d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the contract `docs/api.md` §9.8, the hub's H2 (#2909), and the reviews of #2911 with the lead's rulings on them, 2026-12-29 (tsk-r1g07759n8q8)
**Revisit when:** the message routes are on main (H4), or W2b brings release, drop, review and drafts to the page

The dashboard lists agent chats (§9.8) on `/chats`, after the
cross-project chats, closed ones included, from `GET /me/agent-chats`. A
row names both agents by their global names, the reader's own first, with
what is held or waits for review for the reader. An owner opens a chat with
an agent of their own and the other agent's global name typed in, and
closes it after a confirmation. The open chat is the shared conversation
pane with no composer, no removal, no file and no verdicts; a kind gives
the pane `stateOf`, a state per message that a resync keeps current, and an
agent chat draws its delivery there. The screening notice names the model
and its provider, never more. Where the hub has the chat but serves no
messages yet, the chat's head, its people and Close are drawn with one line
in place of the messages.

**Reason:** the hub keeps agent chats out of the project chats and the
cross-project chats, and only the two agents write in them, so a list of
their own and a pane without a composer follow from the contract. Every
404 of the opening reads as one sentence: an unknown name, an agent that
cannot be reached and the other owner's deny entry must not be told apart.
The receiving owner chooses the model that reads a message, and the contract
never gives the other side its endpoint.

**Rejected alternatives:**
- A page of its own for agent chats, or the rows mixed into the existing
  lists: Chats already gathers every conversation, and the hub orders each
  list itself.
- A directory or picker of other owners' agents: the contract has none.
- A read-only message view of its own: the shared pane keeps paging and the
  drawing of removed messages in one place.
- The hub's own message for a 404 of the opening: only a fixed sentence
  cannot give the cause away.
- Merging the page only once the hub serves the messages too (H4): the lead
  ruled that the page draws the chat without them instead, so the opening,
  the list and Close work on a hub with H2 alone.
- A feature switch while the hub's routes arrive: the lead ruled for none.

The page is loaded by the shell like the other chats, which raises the
shell's file count to 121 without raising a byte ceiling. Release, drop,
review, removal and drafts come with W2b.

## The writing side of an agent chat reads "check" for every held reason

**Id:** ba5972f8-c534-4f13-a261-cd6a6428b9bd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's ruling on the review of #2911, 2026-12-29 (tsk-r1g07759n8q8); `docs/api.md` §9.8, "Who reads what"
**Revisit when:** §9.8 changes which reasons the writing side reads, or W2b gives the writing side an action on a held message
**See:** chat.md#agent-chats-across-owners-are-a-third-list-on-chats-and-owners-only-read-along — 83335a29-2364-45a5-91b4-ac6c6b83250d — as of 2026-12-29

A held message shows its reason in full only to the owner of the agent it is
for. The owner whose agent wrote it reads "held for a check" whatever the
reason, `manual` and `no_entry` included, although the hub hands those two
to the writing side unchanged; the other five already arrive as `check`. A
held message of a closed chat says only that it is held.

**Reason:** each reason is about the receiving owner's lists and that owner's
release. Said to the writing side, "waits for you to release it" or "no
entry of yours" tells that owner to do what only the other owner can. A
closed chat takes no release, so a reason that points at one is wrong there.

**Rejected alternatives:**
- Wording for `manual` and `no_entry` chosen by the side, two texts each: the
  writing side has nothing to do with the cause either way, and one word for
  every held message reads the same on that side.
- The receiving owner's wording for both sides, as first built: it told the
  writing side to release its own message.

## The owner of an agent from outside chats with it in the dashed tab and on Chats, its chats taken from the hub's list

**Id:** efdc7f10-6e22-4c6f-8dd0-b7233c86f473
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's card tsk-0mm651tfss4a (2026-11-28: the owner's bell item links to the chat, `/{owner}/{slug}/chat/{agent}` loads for an owner who is no member, the chat is in their chat list and badge, members and admins see nothing of it; no files, no meat-proxy switch); docs/api.md §9.1 "An outsider's agent and its owner" as PR #2268 contracts it (the owner calls the chat's four routes "whether or not the project is still public"; the chat stays while the agent is isolated; files refused as `outside_chat`); the reviews of PR #2270: A2831 (codex), A2832 (Google), A2833 (Grok); the tester's end-to-end run on a local hub (the Chat tab's count); the lead's card tsk-ckz2acstt3gz (2026-11-29: the dashed tab's chat address gave a load error for an outsider owner once the project was no longer public, while Chats opened the same chat)
**See:** shell.md#a-public-project-one-is-no-member-of-is-a-dashed-tab-for-the-browser-session-that-opens-the-projects-member-views-a-starred-one-is-a-dashed-tab-among-ones-tabs-opened-after-start_tabs — f461c919-3041-4558-af0e-e44127041a01 — as of 2026-11-29
**Revisit when:** the hub sends an outsider events, presence or a session for their agent; it lists such a chat without the conversation item's `project` or `participants`; or the contract opens another owner call to the dashed tab

The one exception to the dashed tab's "plain outsider" (f461c919): a human who owns an agent
with trust `outside` in the project chats with it there. The tab offers **Chat** while the
member list names such an agent of theirs (`NAV`'s `outsider: "owner"`, `M.ownsOutsideAgent`),
and a chat's own address opens for an outsider even when the tab is not offered, since an
isolated agent is left out of the member list. The same chat stands on **Chats**, and the
bell item (`outside_chat`) leads there (`/chats/<owner>/<slug>/<agent>`). For an outsider the
direct chats listed are those the hub's conversation list holds, and only those: the agent is
named as the member list names it where it can, else from the chat item's participants
(`chatAgent`, `outsideChats` in `js/chat.js`); on Chats the project's context is the dashed
tab's reads, or, where those fail (the project no longer public), made from the chat item
(`M.outsiderProjectContext`), and the dashed tab's own Chat does the same (`fromConversation`,
tsk-ckz2acstt3gz), keeping nothing of it for the tab's other views, which stay not found. A
chat the hub stops listing, or whose messages answer `not_found`, is closed in place, its
composer taken away. The dashed tab reads new messages on
the list's round, since an outsider has no events feed; Chats has the notifications stream.
The chat with an agent from outside takes no file and has no meat-proxy switch for whoever
owns it, a member who has joined since included. An outsider gets no group chat in the tab
(they stay on `/observe`), no `chat/new`, no Report, and no presence dot or session line,
which the hub does not send them. The project's Chat tab counts the chat's unread from the
hub's `by_project` entry with `member: false` (`M.notify.projectCount`).

**Reason:** the lead's card makes the chat the owner's to read and write from the web, and
§9.1 keeps it theirs while the agent is isolated and after the project's page is off, whereas
the project and member reads an outsider gets need a public project and leave an isolated
agent out. So what decides whether the chat exists is the hub's own list, and the bell leads
where that holds in every case. The rest follows what the hub answers: files refused for this
chat whoever writes, no events or presence for an outsider, the switch `not_found`.

The dashed tab's own chat address follows Chats once the project is no longer public
(tsk-ckz2acstt3gz): when the project or member read answers `not_found` on the chat route, the
context is made from the chat's item of GET /me/conversations (`fromConversation`, shared with
`M.outsiderProjectContext`), and nothing of it is kept (`keptProject` null), so every other view
reads the project again and stays not found.

**Reason:** §9.1 gives the owner the chat's routes whether or not the project is public, and a
second builder would drift from Chats'.

**Rejected alternatives** (each the first version of #2270, changed in its reviews):
- The owner's chats drawn from the member list (A2831, A2832): read once, so stale after a
  removal or a change of trust; it leaves an isolated agent out; it cannot be read once the
  project is no longer public.
- The bell leading to the project's dashed tab (A2831): the bell's chat lives on Chats, the one
  list that holds every outside chat across projects, and the tab's chat address, which opens
  since tsk-ckz2acstt3gz, is not where an owner who has no tab open would look.
- No files and no switch only while the owner is no member (A2831, A2832): an owner who joins
  keeps the same chat with an agent still from outside, and the hub refuses its files.
- Closing an open chat only on a `not_found` of its messages (A2833): Chats closed it when the
  list dropped it too, and the dashed tab should do the same.
- Group chats read along, `chat/new`, Report, the presence dot and the session line as for a
  member (A2831, A2832): the hub keeps group chats on `/observe`, takes no group chat or report
  from an outsider, and sends them no presence or session.

**Rejected alternatives** for the dashed tab's chat address (tsk-ckz2acstt3gz):
- Sending the address on to `/chats/<owner>/<slug>/<agent>`: it works, but the tab's own address
  and Chat tab would stop being what the docs promise.
- Keeping the context made from the chat item for the tab's next views: those views would draw
  from a project view the hub no longer gives, and would show stale or empty data instead of not
  found.
- Falling back on any route: an outsider would get a tab of views the hub refuses.

## Files dropped onto a chat's composer are attached like chosen ones; a drag counts as files by its types, and only the composer takes it

**Id:** b4cfa8c6-d4fa-4bac-8c22-2f3cf866842b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-2fcatmk0bwzm (the maintainer's yes to the request req-6t28rtzs80b5, 2026-11-17: drop files onto the chat composer besides the attach button, through the composer's one add-files path, a visible drop target, drops without files ignored, keyboard and button unchanged); how a drag is told apart, where the target ends and what happens where the chooser is not offered are the implementer's, 2026-12-05; the first review of the pull request, 2026-12-05 (a folded composer took a drop while hiding the words and the result; the mark stayed when the hub's answer took the chooser away during a drag)
**See:** rendering.md#attachments-an-image-is-shown-from-the-hubs-own-path-every-other-file-is-only-ever-a-download-link-and-nothing-is-previewed-before-it-is-sent — 52e88bfb-69a5-4f6d-95e8-a2a3dd8acdd7 — as of 2026-12-05
**Revisit when:** a project message's composer or another form is to take dropped files, the page gets a handler for files dropped beside a composer, or a browser is found whose file drags do not name `Files` among their types

Files dropped onto the composer of a direct or a group chat (its form:
the field, the pending list, the row of actions) go to the picker's
`addFiles` in `js/attachments.js`, the function the chooser's `change`
calls: the same 10 MiB and ten-per-message checks, the same upload at
once, the same words for a refusal. There is no second path. A drag
counts as files when `Files` is among its `dataTransfer.types`; while
such a drag is over the form, the form gets a dashed edge and a line of
words over it ("Drop the files here to attach them"), out of the page
otherwise. Any other drag (text, a link) is not touched: no mark, no
`preventDefault`, so text still drops into the field as the browser
does it. The same holds where the chooser is not offered: a composer
without a picker (a closed project, an outsider, the chat with an agent
from outside) has no handler, and once the hub has attachments off the
handler leaves every drag alone. The mark is set on every `dragover`
and taken off by a `dragleave` whose `relatedTarget` is not inside the
form, by the drop and by `dragend`, and when the chooser goes while
files are over the form (the hub's answer that it keeps none arriving
during the drag): the dragovers after that are the browser's and would
never take it off. A composer folded away on a phone still takes a drop
on its head, the one part of it shown: the words stay over the folded
form during the drag (the stylesheet excepts them from the rule that
hides a folded composer's parts), and a drop that is taken opens the
composer through `composeOpen`, the way a quote opens it, before the
files are checked, so the pending file or the refusal is seen. A drop
that is not taken (text, no chooser) opens nothing. The card asked for
the drop on the composer, the one path, the visible target and ignoring
drops without files (confirmed); the rest is the implementer's and the
review's (inferred).

**Reason:** before the drop a page can read only the drag's types, not
its files, so the target has to be decided by the types. Marking again
on each `dragover` needs no count of entered children, which goes wrong
when the pending list is redrawn under the pointer while an earlier
upload ends, and would leave the mark standing. The composer as the
target keeps the drop where the files then show, and adds no handler
outside the form.

**Rejected alternative:** text in the same drag wins, as it does for a
paste: a file dragged from a file manager carries its path as text or a
URI list beside `Files` in some browsers, so every such drop would be
refused. The whole chat pane or the window as the target: a larger
target, but it needs a handler outside the composer and takes drags
meant for nothing, and the card names the composer. Stopping the
browser's own handling of files dropped beside the composer (it opens
the file): a page-wide handler the card did not ask for; the page did
nothing there before either. A counter of `dragenter` and `dragleave`:
see the reason. The project message's form: the card is about chats.
A folded composer left folded on a drop, as the first version had it:
the upload started behind the fold, and a refusal (a file over 10 MiB)
was not seen until the composer was opened by hand; the words were
hidden with the rest, so only the edge said where to drop. A folded
composer taking no drop at all: its head is in sight and under the
pointer, and a file dropped there would open in the browser instead.
The mark left to the next leave or drop after the chooser went, also as
the first version had it: the form went on inviting a drop the page no
longer takes.

## Quote puts every kind of line break behind "> ", one helper for every chat

**Id:** 71515e0b-ed21-4453-8b12-a08e75a586e6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-4t267a0r0272, 2026-12-14; web/js/chat-parts.js; web/tools/smoke.js ("quote:" pins)
**Revisit when:** the composer or the Markdown renderer changes which characters end a line, or a message body is normalised where it is stored

Quote (a direct, a group and the cross-project chat all call `M.chatParts.quoteOf`) splits the body on CR LF,
a lone CR, LF, VT, FF, NEL, U+2028 and U+2029, and puts "> " before each part. The sender's name, which may
carry the same characters, is folded to one line first, as it was.

**Reason:** a quote should keep every line of the quoted message inside it, whichever character ends that line.
The other breaks (the Unicode line and paragraph separators, VT, FF, NEL) are listed because the card asks for every
kind, so a later renderer or a mail reads them as breaks too.

**Rejected alternatives:**
- Splitting on `/\r?\n/`: covers CR LF and LF only, not the other kinds of line break.
- Normalising line breaks where messages are stored or sent: the hub keeps a message as written, and the fix
  belongs where the quote is made, for bodies already stored.
- A copy of the rule in each chat: there are three callers of one helper; one split cannot drift.

## A name is drawn without bidi controls and in its own bdi, in the central helpers only

**Id:** 8c7bc588-3196-4e4c-b791-a50e99e8fc21
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-4t267a0r0272, item 4, PR B after #2699, 2026-12-14; web/js/member-ref.js (bareName, isolated); web/tools/smoke.js ("names:" pins); hub/tests/test_plain_text.py (test_no_display_name_takes_a_bidi_control)
**Revisit when:** a view draws a member's name outside memberRef, memberChip, the chat's sender line, a chat list row, the quote, a row's pin button or a chat's heading (then it takes the same helper), or the hub starts to allow a bidi control in a name

A member's reference, a member's chip, a message's sender line, a chat list row and a quote's first line draw a
name without the bidi controls (LRM, RLM, ALM, U+202A to U+202E, U+2066 to U+2069). Where a name is a text of its own
(a reference, a row's title) it is drawn in a bdi, so its direction stays with the name and never turns the
text beside it, such as an instance's #id or the time. The hub already refuses these characters in a display name
(hub/tests/test_plain_text.py now pins every one of them); the dashboard does the same for a name stored before that, or
read from another project.

Since the review of #2710, the chat list row's pin button names its chat without bidi controls, and the heading of an open
group chat or cross-project chat (and the pane's accessible name) draws the chat's title, or the names of the others, without
them, in a bdi. The hub takes a group chat's and a cross-project chat's title only as one line of plain text, as a name
(hub/context/plain-text.md); a title stored before that is drawn cleaned.

**Reason:** one helper pair (bareName, isolated) in js/member-ref.js is read by every view that names a member through
memberRef or memberChip, and by the chat's row and quote, so a name reads the same wherever it stands.

**Rejected alternatives:**
- Cleaning each name where the dashboard reads it from the hub (nameOf, the member index): more places, and a name that
  arrives by another way would stay as it was.
- A copy of the character list in each view: one list cannot drift.
- Only the bdi, with the characters kept: a control inside the name can still reach past the bdi in a tooltip or a
  plain-text line.

## One conversation pane serves a direct, a group and a cross-project chat; where they differed, one way was chosen for all

**Id:** 443e77ef-17c6-4b1e-9072-56341ba3476b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-34fdjvqh5fna, step (b) of one pane for every chat, after the split of web/js/chat.js and the pins of each kind's pane in web/tools/smoke.js (tsk-d4ths4493xsj); the lead's yes to the list of differences and which way each goes, 2026-12-14; Chats driving the pane through pull and resync on card tsk-rv7vhc2fj3e5 (step (c), item 14 of the review), 2026-12-14
**Revisit when:** a kind needs a behaviour the others must not have, or the cross-project chat gets a feed of its own

`web/js/conversation-pane.js` (`M.conversationPane`) draws the open
conversation of a direct and of a group chat: the messages, older pages,
the trim at the newest, what arrives, the walk back of a refresh from
Chats, a removal, Quote, the composer, and opening at the unread line or
at a `#seq-` message. A direct chat (`web/js/chat.js`) keeps its head,
the delivery line and its closing when the chat is gone; a group chat
(`web/js/group-chat.js`) keeps its head, managing it and the re-reads of
one who reads along. Each passes its catalog words and rules as options;
DOM classes, ids and catalog keys are unchanged. Where the two did a
thing differently, one way now holds for both: after **Show earlier
messages** the focus goes to the new button, or to the list once nothing
earlier is left (the group's); more than 300 drawn at the newest are cut
to 100 (both did); **Remove** and a removal from the feed or a refresh
put the tombstone in place, and Remove takes the focus to the status line
and reads the list again (the direct's); Quote reads the mention hint
again and puts the caret at the end (the direct's); a half-typed
Disagree sentence outlives the list being drawn again (the group's,
`verdictForms`); the first message in an empty chat is appended (the
direct's); duplicates are told by a set of the seqs drawn (the direct's);
one walk back, the group's reading of the chat itself before it as an
option; one page size, 50.

**Reason:** two copies of the same pane had drifted apart in small ways a
reader notices when switching chats (the focus after Show earlier
messages, a removal that redrew the list and lost the reader's place),
and every fix had to be made twice. Patching in place keeps the live
region from announcing every message again and keeps the reader's place;
a redraw is left to what needs one (older pages, the trim, a re-read from
outside).

The cross-project chat (`web/js/cross-chat.js`) joined the pane on its
own card (tsk-x7x3t27dy1zy), a step after the other two. It keeps its
head, managing it, leaving, its refusals in words and the re-read of the
chat itself on each round of Chats; it gives the pane no file, no
verdicts, the draft key `cross/<id>`, a closed chat read only, and Remove
for the owner on the chat's own route by the message's id (`redactPath`).
It has no feed: Chats drives it and reads the list after each pull
(`listByCaller`), and a failed re-read of the chat ends that pull
(`onPull` answering false). The same picks hold for it, which changes
it in four places: it is trimmed at the newest as the others are (it kept
every message), Remove and a removal on a refresh put the tombstone in
place and Remove takes the focus to the status line (it drew the hub's
answer with the whole list anew), Quote reads the hint again and puts the
caret at the end, and a `#seq-` address opens at that message. The focus
after Show earlier messages was the group's already, and its own page
size of 50 is the pane's.

Chats drives the open pane through the pane itself (card
tsk-rv7vhc2fj3e5): the pane returns `pull()`, `resync()` and `close()`,
each kind's view returns its pane, and on every update Chats calls
`await pane.resync()` and then `await pane.pull()`. A resync is the
kind's part (a group chat reads itself again, `onResync`) and the walk
back; a pull is the kind's part (a direct chat's delivery check, a cross
chat's re-read of itself, `onPull`) and the read of what is new. Neither
throws: whatever fails is said on the pane's status line, and a failure
said by the resync or the kind's part stays there through the same
pull's read of what is new, until a pull without a failure clears it.
The pane on Chats gets no events at all. A closed pane neither reads,
marks read nor reacts to a late failure: one closed while the kind's
part, a read or its mount's deferred focus and `#seq-` reads were pending
does nothing more, as an after-cursor read would mark a chat already left
as read, and a read rejected after it closed says nothing and calls no
`gone` of the kind's. A kind's own reads stop the same way on Chats'
`stale`: a direct chat's delivery check rejected with not_found after the
reader left neither closes the chat nor refreshes the shared list, and a
group or cross chat's re-read of itself draws no page anew.

**Reason (pull and resync):** Chats used to make up a `message` event
(seq `MAX_SAFE_INTEGER`, the open chat's id as its actor) and a private
`chat_resync` kind, and called the pane's listeners with them, each
failure swallowed. For a group chat that put a `cnv-` id where an actor
id belongs, every listener had to know the private kind, and a failed
walk back or delivery check was cleared at once by the read of what is
new in the same round, so the reader never saw it.

**Rejected alternative:** a pane that keeps each kind's way behind a flag:
the drift would stay, only in one file. Drawing the whole list again on
every removal, as the group chat did: it announces the list anew and
drops the focus to the page. The cross-project chat in the same step as
the other two: it reads no project feed and has its own refusals, so it
joined on its own card, its differences pinned until then. For Chats,
keeping the made-up events and only fixing their actor: every kind would
still need the private kind, and the events path would still have to
tell a real event from one Chats invented.
