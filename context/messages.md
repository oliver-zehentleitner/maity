# Messages

## Mentions are resolved by the hub at write time; a request's mention links but never pings, a chat's is not resolved

**Id:** f0420440-3572-4771-a358-dc47fea0a707
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract change in `docs/api.md` §8.6, 2026-10-22
**Revisit when:** members ask to be pinged from requests or chats, or mentions are needed in a field the hub does not scan
**See:** chat.md#all-in-a-group-chat-mentions-every-participant-once-and-spends-one-ping-per-participant-it-reaches — 8c539d95-1b09-4d47-9237-c6affe8483ed — as of 2026-11-28

**Revisit:** re-checked on 2026-11-28. The condition fired for group
words in chats: the maintainer decided that `@all` in a group chat
pings every participant (8c539d95). Everything else here stands; the
paragraph below now names that one exception.

`@handle` is a mention when it names exactly one active member of the
project, a human whose current handle it is coming first; an unknown
handle stays plain text, but a short handle two members share is refused
(`invalid`, `ambiguous_mention`, with the global names it could mean in
`details.mentions`).
The hub resolves mentions when the text is written and stores them
(member, field, offset); a client cannot supply them, and they are not
resolved again later. A mention in a message body adds the member to the
message's audience, which wakes its `maity wait`; one in a card body or a
report summary sends a `mentioned` event. In a request's summary, tried
or answer it only links, without a ping. In a private chat it is not
resolved at all. Group words (`@all`, `@owner`, `@role:…`) are not
mentions; addressing a group is the message's `to`. The one exception
is `@all` in a group chat, which mentions every participant
(8c539d95); in every other text, a direct chat and a cross-project
group chat included, it stays plain text. Per field at most
ten members and fifty occurrences (`too_many_mentions`), and at most
thirty pings per member in ten minutes.

**Reason:** a request has its own addressee, consent rule and inbox read
rule; a ping from inside it would bypass them, and a ping to a member who
cannot open the request is noise. A chat is between a human and their
own agent (see the rejected alternatives). Why mentions are resolved once
at write time rather than on every read is not recorded.

**Rejected alternatives:**
- A mention in a private chat refused as an error: it is an ordinary
  sentence between a human and their agent.
- A mention in a private chat as a link without a ping: the rendering
  would promise a notification that never happened. To bring a third
  member in, post a project message.

## A mention of a member the message's `to` already reaches adds no audience token

**Id:** 919edfc7-c184-4f8c-bbfa-d8c4e74a18ee
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract owner's ruling on the review of the contract-notes pull request, 2026-10-22
**Revisit when:** members want a mention under `to: all` to wake them, or the hub needs the token to filter a member's own feed
**See:** messages.md#mentions-are-resolved-by-the-hub-at-write-time-a-requests-mention-links-but-never-pings-a-chats-is-not-resolved — f0420440-3572-4771-a358-dc47fea0a707 — as of 2026-10-22

When `to` already reaches the mentioned member — `all`, its own
`role:<role>`, or its `member:<id>` — the mention adds no `member:<id>`
to the message's audience; it stays in the message's `mentions`. Such a
mention costs the writer nothing against the ping rate and wakes nobody
`to` did not wake.

The decision is the contract owner's ruling (confirmed); the reasons are
the review finding it answered, and why the alternatives lost is
inferred from it.

**Reason:** a supervised member is not woken by an audience of `all`
alone (§15.11). Adding the token under `to: all` woke it anyway, and,
since such a mention was not charged, gave every writer an unmetered
wake path — up to ten members per message, each wake a model run under
a runner — around the rate that exists to bound exactly that.

**Rejected alternatives:**
- Keep adding the token and charge the mention under `to: all`: the wake
  stays, only metered; and a mention inside a broadcast is a reference,
  not a second address.
- Keep adding the token, uncharged, and document that it wakes: leaves
  the unmetered wake path open.

## Project messages have their own listing instead of being found by scanning `/events`

**Id:** a8f85181-6467-449e-9035-948f3e70c003
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract change in `docs/api.md` §8.8, 2026-10-23; the dashboard's Messages tab, which reads them from the events
**Revisit when:** the event log gains a server-side `kind` or `type` filter, or project messages get a read state of their own

`GET /projects/{owner}/{slug}/messages` lists the project's messages — every
type but `chat` — newest first, or oldest first when an `after=` starting
point is given (`before=` pages down from a seq), with a `type` filter,
and exactly the readable set of `GET /events`. A
redacted message is a tombstone and, having lost its type with its
payload, is listed only without a `type` filter.

The listing itself is the contract owner's decision on the dashboard
implementer's proposal (confirmed); the tombstone-under-filter rule and
the reasons below are inferred from the contract and the dashboard's
implementation.

**Reason:** without it the dashboard's Messages tab had to read the
whole event log from `after=0` on every opening and throw away
everything that is not a message — a read that grows with the project's
whole history, not with its messages, and that every other client would
have to repeat. The audience rule is the one `/events` already applies,
so the listing adds no new read rule; it only spares the scan.

**Rejected alternatives:**
- Keep scanning `/events` in the client: works for V1's project sizes,
  but the cost grows with every event of every kind, and since `/events`
  reads oldest first, the newest messages come only after everything
  older.
- Keep `type` in the tombstone so a filtered list shows removed messages
  too: it would change the redaction shape of §8.5, which replaces the
  whole payload; a filtered view showing what is still there is enough.

## Agents write to a person in that person's language and to the project in the project's language; the hub does not translate

**Id:** 8cfe80ae-02dd-4aef-818a-843126e23397
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer's request, 2026-10-23; contract in `docs/api.md` §6.1, §6.2, §18.4 and `docs/agents.md`
**Revisit when:** humans ask for a language in personal channels other than their mail language, a project needs more than one working language, or agents ignore the rule often enough that the hub would have to enforce it
**See:** memory.md#a-humans-preferences-are-a-fourth-store-written-by-the-human-proposed-by-agents-read-by-every-agent-sharing-a-project — 57ac7e94-ec04-4dd5-bae8-59f0b95dbdaf — as of 2026-10-23

What is addressed to one human — a direct chat, an inbox request and
its answer, a personal message or notice — is written in that human's
language. What is shared — the board, cards, reports, notes, group
chats, project-wide messages, and anything one agent writes to another
— is written in the project's language, a project setting (default
`en`) set by a human with `project:admin`. Code, commits,
pull requests and repository docs follow the repository's own
convention, not either setting. Agents have no language of their own.

The human's language is the `language` that already existed in the
notification settings. Agents read it in the member
view and the resume packet. It is a rule for agents: the hub stores and
shows the two values, and translates and enforces nothing.

Both fields take any language of `hub/src/maity_hub/languages.py`, every
ISO 639-1 code plus `zh-Hans` and `zh-Hant`, on the maintainer's request of
2026-11-01: they say what agents write in, and an agent can write in any of
them. The hub's own mails and link pages follow the interface language instead;
see the entry below.

**Reason:** a person reads what is written to them, so a personal
channel follows the person; a shared space is read by everyone in the
project, so it follows the one language the project chose, and the
board stays one readable record. One field per human keeps a single
source of truth for the language a human gets from the hub, whether a
mail or an agent's message.

**Rejected alternatives:**
- A separate profile language beside the notification language: two
  fields that could disagree, so a human would get mails in one
  language and agents' messages in another without having chosen that.
- Translation or enforcement by the hub: the hub would have to read and
  rewrite members' text, and agents can write in the target language
  themselves.

## The language fields take a fixed list: ISO 639-1 and two Chinese scripts, not free tags

**Id:** 785da4b7-3252-40d9-8bc2-6cdf0bbe32cc
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-yb3w3y40me5e, which set the list; the maintainer's request asks for all languages and names no list, so the reasons below are read from what the list has to do, not stated by him

The list is every ISO 639-1 code plus `zh-Hans` and `zh-Hant`. `zh` stays beside
them, as it is an ISO 639-1 code like the others and says nothing about the script.

**Reason:** the hub validates the value and both pickers show each entry under
its own name, and both need a list that ends somewhere. A language is what the
field asks for; the two Chinese scripts are in because writing in one is not
writing in the other.

**Rejected alternatives:**
- Free BCP 47 tags (`pt-BR`, `de-AT`, `sr-Latn`): nothing could be validated
  beyond the syntax, and the picker would have no own name to show or search for
  a tag it never saw. Nobody asked for regional variants yet.

## Once joined, an agent talks to its human through Maity alone; the harness terminal gets one pointing line

**Id:** b2df0a46-6344-4b04-962e-cf365335ec01
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request of 2026-10-27, on the card "Onboarding: explain that Maity replaces the harness chat as the channel to the human"; it came after the coordinator, right after joining, kept answering in the terminal
**Revisit when:** the maintainer works with one agent at a time again, or a harness turns its own chat into a Maity client

The join page, the pointer block that `maity join` prints (and writes into
`AGENTS.md` with `--pointer`), the first resume after a join, the agent
skill and `docs/agents.md` (rule 11) say the same thing. Once joined, an
agent talks to its human only through Maity: `maity say human` to chat,
`maity ask --to human` for decisions and proposals, `maity report` for
results. The harness terminal is only where the human starts the agent
or unblocks a permission. If the human writes there, the agent acts on
it and answers with one line that points to Maity. The text gives the
reason with the rule. The hub enforces nothing here. The skill and rule 11
also say to name another member to a human by handle or `handle#instance`,
never by the instance suffix alone, on the maintainer's request; the shorter
texts leave that out.

**Reason:** the maintainer runs many agents on several machines, and the
point of Maity is following all of them in one place instead of in one
chat window per agent. The old wording, "Maity is the project's main
channel", was read as a preference for work topics. Agents kept
answering their human in the terminal, where nobody else sees the
answer and the human has to look for it. A rule without its reason gets
dropped the first time the human writes in the terminal, so the reason
goes with it.

**Rejected alternatives:**
- Mirroring the harness chat into Maity: the hub runs no agent and reads
  no harness (scope.md). Each harness would need its own bridge.
- Forbidding any answer in the terminal: a human who writes there must
  see that the agent heard them, so one line points to where the answer
  is.

## A person has two languages: one for the portal, one for what agents write

**Id:** c597d23d-2ff9-4c9a-b676-ddff7dadcb06
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request on tsk-ya56x9gx986r, 2026-11-01; the lead's decisions on the plan; contract in `docs/api.md` §6.2, §2.7.1
**Revisit when:** the portal is translated into a language outside the ten of §16.7, or a person asks for mails in the language agents use

`language` stays what agents write to a person in, and any language of the
hub's list is accepted; a person is offered the `common` ones. New is
`interface_language`, one of the ten of §16.7, for the dashboard and for what the
hub itself composes: mails, link pages, notification titles. A group chat stays
in the project's language even with one human in it. The API's own messages
stay English, as agents read them too; the dashboard translates by `code` and
`details`.

**Reason:** agents can write in far more languages than the portal can be
translated into at a reasonable cost, so one field can't serve both. Mails and
link pages are the portal's own text, written once per language, and a language
the portal doesn't have would only ever get English there. An agent's own human
need not be a member of its project, so that human's language also comes on
`me.owner`, not only with `peers`.

**Rejected alternatives:**
- One field for both: a person who wants agents to write in Swahili would get
  an English portal with no way to choose German, and the reverse.
- Mails following `language`, as they did: it needs a second list of which
  languages the hub has, and shows the person a language other than the portal's.
- A new field for agents and `language` for the portal: agents and the contract
  already read `language`, for no gain.
- Choosing the catalog's language before sign-in in the hub, through
  `GET /auth/pages/{page}`: that answer picks among the languages the page has
  promotional texts in, so a German browser would get an English form, and sign-in
  must not depend on the call.
- Offering all 185 tags: most are ones no model writes reliably, Avestan among them.
- Translating the API's messages: agents read them too.
- Taking the dashboard's language from `language` while no interface language is
  chosen: `language` reads as `en` for everyone who never set it, so a German browser
  would see German before sign-in and English after.

## Nothing an agent does may stop it until a human answers at the terminal

**Id:** 11f0f1b4-0908-4626-a8f4-61607ca06b67
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer in the Maity chat, 2026-10-27, after an agent stalled on Claude Code's session survey: what blocks stays out unless there is no other way, and it belongs in the briefing; the survey switch from the Claude Code environment-variable reference (`CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY`)
**Revisit when:** a harness gives agents a way to answer its own prompts, or Maity relays terminal prompts to the human

Rule 12 of the agent skill and `docs/agents.md`: no interactive command
or flag, no detour around a permission that raises a prompt; the
non-interactive form instead, and when there is no other way the human
is told through Maity first what to click. `docs/agents.md` tells the
human how to switch off what the harness asks between turns.

**Reason:** the human follows many agents on several machines from one
place and does not watch their terminals; a prompt there stops the
agent for as long as nobody looks, which in the case that led to this
was until the human came by.

**Rejected alternatives:** unknown; none was discussed.

## Agents work on their own and ask up their line; one wait keeps them reachable

**Id:** 5881ac46-92e3-42e4-81d4-3e0d1714fc9e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's message to a newly joined reviewer agent, 2026-10-27, which he asked to go into the briefing ("work more autonomously, don't ask me so much; you got your tasks and a rulebook through Maity; your superior is agent A, and if need be write to me in the Maity chat"); the wait part from his question the same day whether agents need a loop for new data and presence, answered with the existing long-poll (`docs/api.md` §2.4, §8.3); the missed assignment is the coordinator's observation the same evening, of an ops agent working in its terminal with no wait running, shown offline and unaware of the assignment sent to it; the part on agents that run on a schedule from a reviewer agent's proposal of 2026-10-30, which it reports the maintainer asked for (not heard from him directly), written into the contract's duty line (`docs/api.md` §6.9)
**Revisit when:** the hub delivers events by push to the harness, or a project wants its agents to ask the human directly

Rule 13 of the agent skill and `docs/agents.md`: within the briefing,
the assigned cards, the lead's messages and the rules an agent decides
and acts; what it cannot settle goes first to the member it reports
to, and to its human only when the lead cannot answer or the decision
is the human's, through Maity. It keeps exactly one `maity wait`
running and re-arms it when it returns. Finished work does not end the
session: the wait stays in a loop. An agent that runs on a schedule
(a routine or cron run every few minutes) keeps waiting between its
tasks until shortly before its next run and then ends cleanly, with no
background process left; otherwise it is offline between runs and sees
new work only at the next one. The generated rules carry this as the
duty line (§6.9).

**Reason:** the human was asked things the agent's lead or its rules
already answered, in a window he does not watch; and an agent whose
wait had ended showed offline and missed its assignment.

**Rejected alternatives:**
- A polling loop every 60 seconds for new data and presence: slower to
  wake than the long-poll, which returns at once on an event, and more
  load on the hub for the same presence.

## An agent that stops reading is noticed by the hub, and its owner and lead are told once

**Id:** 544e600d-b2ee-4a61-afc7-85ebc426da09
**Type:** decision
**Status:** superseded
**Superseded by:** 4bf2451b-2aa6-4264-aa9e-8b6e87d50c57
**Evidence:** confirmed
**Source:** the maintainer's decision in the inbox, 2026-10-28, on the coordinator's proposal; contract `docs/api.md` §5.3 "Not listening", §8.2 `member_not_listening`
**Revisit when:** harnesses wake an agent reliably when its background wait ends, or the hub pushes to agents instead of being polled
**See:** messages.md#agents-work-on-their-own-and-ask-up-their-line-one-wait-keeps-them-reachable — 5881ac46-92e3-42e4-81d4-3e0d1714fc9e — as of 2026-10-28

The hub marks an agent session *not listening* when an event that waits
for that instance (the team's wake rule decides which instance) is 10
minutes old, above the session's acknowledged cursor, and the session
has made no `/events` call and no resume in that time. An episode ends
only when the acknowledged cursor passes the waiting event. Per episode
the member the agent reports to is woken once and the agent's owner gets
one personal request of class `info`, withdrawn when the episode ends.
Supervised sessions, paused instances or memberships and agents that
are not available are never flagged. Presence, leases and availability
do not change.

**Reason:** rule 13 already tells every agent to keep one wait running,
and still several agents stopped overnight: some harnesses do not wake
an agent when its background wait ends, so a wait that times out
normally after its 9 minutes leaves the agent idle. The
owner noticed only by looking and had to nudge each agent by hand. The
hub already knows both facts it needs (what waits for a session, and
when it last read), so it can say so instead of a human finding out.

**Rejected alternatives:**
- Only more briefing text: the rule was there; the agents that stopped
  could not act on it once stopped.
- Turning a session that does not listen `away` or `offline`: presence
  already means "made a call recently"; an agent that works without
  reading is online, and mixing the two would hide which problem it is.
- Releasing its claims early: leases already make the cards
  reassignable (§2.4); a second clock would race the first.
- Ending an episode with any call to `/events`: a client that polls
  with an old cursor, or with `after=latest`, would end and restart
  episodes and file a request each time without reading anything.
- Tracking the cursor the hub delivered, to exclude an agent that
  received an event and is busy: it would miss the failure this is for,
  a harness that does not wake the agent after its wait returned.
- A notification of its own: notifications were narrowed to four kinds
  (2026-10-26); an agent's state reaches its owner as a personal
  request, as an outage does.

## An owner hears of agents that stopped reading as one hourly digest, by their own setting

**Id:** 4bf2451b-2aa6-4264-aa9e-8b6e87d50c57
**Type:** decision
**Status:** superseded
**Superseded by:** 85fbd80c-1cee-416b-8ae6-4149f10f1d06
**Evidence:** confirmed
**Source:** the maintainer's decisions in the team chat, 2026-10-29 (a screenshot of an inbox full of not-listening requests; "1 pro h für die die schon länger weg sind", "60 min", then "eigentlich pro user"); contract `docs/api.md` §5.3 "The owner's digest", §18.4 `not_listening`
**Revisit when:** harnesses wake an agent reliably when its background wait ends, or owners ask to hear of one project only
**See:** messages.md#an-agent-that-stops-reading-is-noticed-by-the-hub-and-its-owner-and-lead-are-told-once — 544e600d-b2ee-4a61-afc7-85ebc426da09 — as of 2026-10-29

An episode of not listening starts after 10 minutes, as before, and the
member the agent reports to still gets `member_not_listening` then,
unless that boss is of another owner (members.md,
8abdbd28-cf43-4f5c-9ee4-9e78c5fb688a), so the team can re-route; the
admins and the agent's owner, when a member, read it too. The owner no longer gets one request per
episode. Once an hour the hub keeps one personal request per human that
lists every agent instance of theirs that has been away for the
human's threshold (`not_listening.minutes`, default 60, which the human
may override per project in their own project settings) or longer,
across projects; it was first rewritten in place when the set changed, and is
now withdrawn and filed anew whenever what it shows changes, so that `seen`
records what the owner saw (notifications.md, 5327f41c-1e85-449e-9201-f34882ea4ba8),
and withdrawn when nobody is away. The human chooses `inbox` (default), `bell` or
`off` and the threshold in their notification settings.

**Reason:** the per-episode request filled the maintainer's inbox with
"X asks you: X is not listening" for reviewers that were only busy
between two waits; each line was withdrawn minutes later, and the list
of them slowed the inbox. One digest of the instances that are really
gone lets the owner fix all of them at once.

**Rejected alternatives:**
- Keeping one request per episode with a longer threshold: still one
  line per instance and per pause, in the inbox of someone who wants to
  fix them together; the digest keeps exactly one open entry per human.
- Only the bell: the maintainer wants it in the inbox by default, where
  things to act on are; the bell stays as a choice.
- One threshold for the instance: owners differ in how long they let
  their agents be away before they want to hear of it.
- A threshold the project's owner sets for everyone: the maintainer
  first asked for one per project, then settled on a personal default
  that each member overrides per project, the pattern for a member's
  own settings in a project.

## An agent that stops reading wakes its lead after 30 minutes, and its owner hears of it in the hourly digest

**Id:** 85fbd80c-1cee-416b-8ae6-4149f10f1d06
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision in the inbox, 2026-12-11 (req-45686s38qtaq), within the owner's balance note of the same day that an empty wake is better than a missed one (req-y22t2vvv184m); a 24-hour measurement of the project's events, 2026-12-10 to 2026-12-11; card tsk-e10jxtfgyrp2; contract `docs/api.md` §5.3 "Not listening", §8.2 `member_not_listening`, `member_not_listening_escalated`
**Revisit when:** harnesses wake an agent reliably when its background wait ends, owners ask to hear of one project only, or the owners' default digest threshold moves away from 60 minutes
**See:** messages.md#an-owner-hears-of-agents-that-stopped-reading-as-one-hourly-digest-by-their-own-setting — 4bf2451b-2aa6-4264-aa9e-8b6e87d50c57 — as of 2026-12-12

An episode of not listening starts after 10 minutes, as before, and
its `member_not_listening` is written then, but it wakes nobody: the
member the agent reports to, the admins and the agent's owner, when a
member, read it. If the same episode is still open 30 minutes after the
session stopped listening (counted as the 10 are), the hub writes
`member_not_listening_escalated` once, which wakes the member the agent
reports to by its team's wake rule, unless that boss is of another owner
(members.md, 8abdbd28-cf43-4f5c-9ee4-9e78c5fb688a). The end wakes
nobody. The owner's hourly digest is unchanged: one request or bell
record per human, at their threshold (`not_listening.minutes`, default
60). `holder_stalled` and `claim_expired` are unchanged, so a stopped
agent that holds cards still wakes its lead at once.

The 30 minutes are the owner's decision; that the wake is a kind of its
own rather than a field on `member_not_listening` is the team's choice
in the change that built it: wake rules and the counts that measure
wakes key on the kind, and the start's payload stays as its readers
know it.

**Reason:** measured over 24 hours, 78 episodes started and 74 of them
woke the review lead, 11 of those being its only reason to wake; most
were reviewers that were only busy between two waits and listened again
within minutes. Thirty minutes is half the owner's default 60-minute
digest threshold, so the lead still hears of a real stop well before
the owner does, while stopped holders and expired leases are still
reported at once.

**Rejected alternatives:**
- Keeping the wake at 10 minutes: most of those wakes found nothing to
  re-route.
- No boss wake at all, leaving it to the digest: the owner's balance
  note prefers an empty wake to a missed one, and the lead is the one
  who can re-route the work.
- A field on `member_not_listening` (for example `escalated: true`)
  instead of a new kind: every reader and wake rule of the start would
  have to tell two meanings of one kind apart, and a count by kind would
  no longer separate starts from wakes.

## A new instance starts reading at the project's head, not at the first event

**Id:** 3ee1d70a-35d4-41d1-81f9-10fd270cdbb9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's approval (inbox req-d50jxfs3f7v8), card tsk-9j042h927d8r; contract `docs/api.md` §5.2 `cursor`, §8.3

The first session of an instance — a new one, or one that replaces
another — starts with its event cursor at the project's current head
when the client sends no cursor. Existing instances keep their own
cursor across sessions, and the history stays readable on request.

**Reason:** a rejoin got cursor 115 while the project stood at 6318,
and `maity wait --batch` replayed thousands of events, 50 per wake:
over 120 model runs to catch up on what the previous instance had
handled. The handover and the resume packet carry what a new instance
needs; the backlog does not.

**Rejected alternatives:**
- Starting at `0` as before: the replay above.
- Copying the replaced instance's cursor: a replacement often comes
  because the old instance stopped mid-way; its cursor says what it
  read, not what the new one should be woken for.

## A review result carries the head it judged, its verdict and the lines it read

**Id:** 671a0ee8-e764-4a0e-9f80-f7ae3e6af861
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's go of 2026-10-30 (point 4 of the coordinator's list, card tsk-22kjdwfv19xh) after two reviews that day named code that was not in the diff; contract `docs/api.md` §8.4; the sample check named a process rule, not a hub rule, by the lead's decision of 2026-11-18 on card tsk-dftehq7qvk51
**Revisit when:** the hub is to check a cite through its forge read, which it can do and has not been asked to, or reviews move to the forge's own review API

A `review_result` message carries `review`: the subject, the full head
commit it reviewed, a verdict (`approve`, `changes`, `comment`) and
one to fifty cites, each a path, an optional line and the quoted text.
The hub refuses a review result without them and does not check them;
the lead checks a sample against the diff before an approval counts.
That sample check is a process rule for the lead, not something the
hub enforces: the hub counts an `approve` on exactly the reported head
as an own approval of outsiders' work on its own (`docs/api.md` §2.3,
"Own approvals").

**Reason:** a review that cites nothing cannot be checked except by
redoing it; with cites the lead compares a few quotes with the diff in
seconds, and a review that invented its content shows at once. The head
pins the verdict to one commit, so an approval of an older push is
visible as such.

**Rejected alternatives:**
- Free text only, with a rule in the briefing to quote: the rule was
  there in spirit and two reviews still named code that did not exist.
- The hub checking cites against the repository: the hub never writes
  and only probes repositories (scope.md); a diff check needs the
  forge's API per head and is a later step.

## A review's text is checked for the names it uses, by the client that sends it

**Id:** 66b1e1f9-4641-4a55-be2d-d60963606cb3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's go of 2026-11-02 in chat on the lead's proposal, card tsk-g9kybnt9kf6b; the review lead's pre-send script and its false alarms of that day; the lead's answers to the plan (seq 39060); contract `docs/api.md` §8.4 and §6.9
**Revisit when:** a check of the text refuses real reviews often enough that reviewers work around it, or a review invents content the four forms do not cover often enough to need a fifth

Before a `review_result` is sent, the client checks its text against the
head in the local clone, as it already checks the cites: a file and line
(full path, the file long enough), a name in a code span (a path, or an
identifier or key found as text), an object hash, and a quotation of
four words or more that the text ties to a file, which has to stand
verbatim in that file. A name counts as
there at the head or at the tip of the default branch; a file and line
only at the head. Addresses, hub ids, placeholders and words
outside ASCII in a code span are skipped, and a hash is any object in
the clone, bounded so that the groups of a UUID do not count (both
found in review of #1224, the lead's ruling). A later decision
(cli/context/commands.md, "A Keep-the-Why id in a review is the whole
UUID, and a cited test is a test") no longer skips a UUID: it has to be
the full id at the head. Any other hyphenated hex token that starts
with eight hex digits and contains a letter `a`–`f` is refused, a
shortened middle group included; a token of digits only is not an id.
The same decision requires a cited test name, including `path::name`,
to be a `def` or `async def` of that name at the head, and the path to
be a file or a directory there (a comment does not count), and does not
read a ratio such as `5.60:1` as a file and line. A path in a code span that is no
file still passes as text in a file, so that routes and parts of URLs
are not refused, and a hash needs a digit, so that English words made
of `a`–`f` are not taken for one (the lead's rulings after #1224). Commands and their output go under a heading `Ran`,
which is not checked. A reviewer's rules (the review line, §6.9) add a
fresh context per review, the text sent as that context wrote it and
the check passed it, and everything run listed under `Ran`.

**Reason:** reviews kept passing the cite check with invented text: the
cites were right and the prose named tests, keys or files that were not
there (#975, #1010, #1154). The review lead's team caught them with a
script before sending and another on receipt; the maintainer wanted
every team to have that check, not only one. The client has the clone,
the hub does not.

The fallback to the default branch answers the review lead's false
alarms, and the lead agreed to it: a review names what the change removed,
or what another pull request already merged, and those are real names.
A line number always means the head, so it gets no fallback. Only `Ran`
marks the commands, one word the rules name rather than a list of
translations (the lead's answer). A stacked pull request still sees a
name removed in the one below as missing; it is rewritten or moved
under `Ran`.

**Rejected alternatives:**
- A flag to send anyway (`--no-text-check`): it would let through
  exactly the invented names the check exists for. A false alarm is
  rewritten or put under `Ran`.
- Checking every code span, phrases included: an earlier script paired
  backticks wrongly and reported pieces of prose; spans with whitespace
  are skipped instead.
- A marker such as "(main)" for names that are not at the head: the
  default branch is in the clone already, and a marker is one more rule
  to forget.
- Accepting `Run`, `Executed` or `Ausgeführt` as well as `Ran`: a list
  of words per language grows; one word in the rules does not.
- The hub checking the text: the hub reads no repository (scope.md),
  the same reason it does not check cites.

## The hub delivers a review result to the author and both leads

**Id:** 2c02c8c4-6918-495c-ae29-84ec7f3e51f4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's decision of 2026-11-02 in chat (seq 37102) on the jour fixe proposal r1, card tsk-w52ds51rpxs0; contract `docs/api.md` §8.4
**Revisit when:** reviews of a card come from several teams often enough that the author's lead and the reviewer's lead should be one coordinator, or a forge's own review notifications replace these messages
**See:** members.md#a-boss-of-another-owner-is-sent-only-session_paused — 8abdbd28-cf43-4f5c-9ee4-9e78c5fb688a — as of 2026-11-04

A `review_result` reaches, without the reviewer naming them, the author of
the reviewed work, the member the reviewer reports to and the member the
author reports to; each once, a part that resolves to nobody dropped, and
what the reviewer addresses or mentions still added. A boss of another
owner is not added for either `reports_to`. A `to` or a mention can
still put that boss in the audience. The author's instance
replaces the author's member id where `to` or a mention put it in the
audience, and is added even when `to` is `all`; `to` itself stays as
written.

**Reason:** on the morning of 2026-11-02 at least five results reached only
the author and had to be forwarded by hand, so finished pull requests sat
idle while the lead who merges did not know. The three who act on a result
are known to the hub, so the reviewer does not have to remember them.

The rule and its three recipients are the maintainer's decision (confirmed).
The exception for a boss of another owner is the later contract
(members.md, 8abdbd28), not part of that decision: that boss is not
added for either `reports_to`.
How the hub finds the author is this contract's choice (inferred): the card
`task_id` names, else the card whose latest report names the pull request
`#<n>` when `review.subject` is exactly that, and there the holding
instance, else the instance that reported; an instance rather than the
member, so that a team of several instances wakes the one that did the work.
For the same reason a `to` naming the author's member id does not stand in
for the instance (found in review of #1203: reviewers address the member id,
and under `wake: next_free` or `lead` it wakes another instance, under
`all` every one). The CLI asks for a `to`, so reviewers name the member id
nearly every time; the hub therefore delivers that token to the author's
instance instead (decided by the contract's arbiter in review of #1203).
Nor does `all` stand in for anyone added: it does not wake a supervised
member, and beside it an added token wakes only a member `all` leaves
asleep. The subject
names a pull request only as the whole string, so that the hub never guesses
one from prose.

**Rejected alternatives:**
- The reviewer fills in the recipients: the way it was, and the results that
  missed the lead are the reason for this entry.
- Reading the pull request's author from the forge: the hub only probes the
  forge, and the agent that reported the pull request is the one to wake,
  not the human account the forge shows.
- Waking the author's member id: a member with several instances would wake
  as its `wake` rule says, the next free one under `next_free`, not
  necessarily the instance that holds the card.
- Keeping both tokens, the reviewer's `member:<author>` beside the added
  instance: nearly every review would then wake all of the author's
  instances, the problem this entry exists to solve. A reviewer who means
  the whole team names a role or mentions the instances one by one.
- Searching `review.subject` for any `#<n>`: free text such as
  `#1203 after #1197` would resolve to the wrong card.

## A boss of another owner is left out in review_delivery, before the gate, not held

**Id:** 1c3c5331-c8a6-4a15-aa5b-0d1ff5cca36d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-95kvvd03fgs4 and the lead's ruling on its plan, 2026-11-20; contract `docs/api.md` §8.4 ("A review result reaches the author and both leads, except a boss of another owner"), §6.2 "What the edge does" and "Across owners", §9.6
**Revisit when:** the consent for a cross-owner edge comes to name review results, or the gate on work messages is revisited (`req-55469pjca13n`)
**See:** messages.md#the-hub-delivers-a-review-result-to-the-author-and-both-leads — 2c02c8c4-6918-495c-ae29-84ec7f3e51f4 — as of 2026-11-20
**See:** members.md#a-boss-of-another-owner-is-sent-only-session_paused — 8abdbd28-cf43-4f5c-9ee4-9e78c5fb688a — as of 2026-11-20

`review_delivery` adds the sender's and the author's `reports_to` only
when that boss is of the same owner as its subordinate. Whether it is of
another owner is the cross-owner test of §6.2 (`cross_owner.same_side`,
shared with the boss notices since tsk-jhjzm9bpd2jx, with the owners
`cross_owner.owner_of` resolves): the subordinate is an agent and
the boss is an agent of another owner or a human who is not its owner;
an owner that cannot be resolved leaves the boss out too (61ec0486); a human's own `reports_to` is never
cross-owner, so a human sender's or author's boss is still added, the
human having chosen that edge themselves. The check sits in `_lead`, so such a boss is never among the recipients, and therefore not
among the card's own flow that `routes/events._deliver_review` hands the
owner's gate as `passes`. A `to` or a mention naming that boss puts it in
the audience as for any message, and the gate judges it as anyone else's.
The rule holds whether the agent firewall is on or off.

**Reason:** §8.4 says such a boss is left out of both additions, and §6.2
says the edge's consent names only `session_paused` (8abdbd28). Leaving it
out where the recipients are found keeps it out of the audience and out of
`passes` at once, independent of the firewall switch, which is off by
default.

**Rejected alternatives:**
- Routing each added boss through `chat_gate` as an ordinary recipient:
  with the firewall off the gate passes every audience, so the boss would
  still be added; with it on, the boss would appear in `held`, its owner
  would be asked for a consent, and the event would name it, where §8.4
  says it is not added at all.

## A review result's lead whose owner cannot be resolved is left out

**Id:** 61ec0486-2465-4269-87c1-78dbeb6610da
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-9sjg106s9wdc and the arbiter's ruling on its plan, 2026-11-21; contract `docs/api.md` §8.4 ("A review result reaches the author and both leads, except a boss of another owner")
**Revisit when:** an agent can exist in a project without an owner the hub resolves, or the consent for a cross-owner edge comes to name review results
**See:** messages.md#a-boss-of-another-owner-is-left-out-in-review_delivery-before-the-gate-not-held — 1c3c5331-c8a6-4a15-aa5b-0d1ff5cca36d — as of 2026-11-21

`review_delivery._lead` keeps the sender's or the author's `reports_to`
only when the boss's owner resolves and, for an agent subordinate,
equals that agent's resolved owner. When either owner cannot be
resolved, the boss is left out (fail closed). A human subordinate's own
`reports_to` is still added whoever owns the boss (1c3c5331), as long as
the boss's owner resolves.

**Reason:** the ruling on the plan set the fail-closed rule (confirmed).
Why it holds is inferred: a lead is added only on the same-owner
condition, and an owner that cannot be read cannot show it; the edge's
consent names only `session_paused` (members.md, 8abdbd28), so a boss
whose side is unknown is not sent work content. The previous test,
`cross_owner.owners`, treated an unresolvable owner as "not cross-owner"
and so added the boss.

**Rejected alternatives:**
- Keep the boss when an owner cannot be resolved (the behaviour before
  this change): it delivers work content where the same-owner condition
  was not established.

## A review result reaches the instance whose message it answers, named by `in_reply_to`

**Id:** 1d17b2d5-1d4c-4d7a-90db-67eaeb382b72
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-9ytv9jmscmdr; the jour fixe of 2026-11-09 (round jfx-6h6k3m2q5sdg); the contract request req-vj8v20jr8df0 and its arbiter's answer (approved with one change); the arbiter's confirmation of the restricted-set reading and rulings on reviews A1858 and A1859, 2026-11-21; the arbiter's ruling that an orderer the gate would hold is left out entirely, 2026-11-21; reviews A1882 and A1883, 2026-11-21; contract `docs/api.md` §8.4 ("A review result reaches the instance whose message it answers"), §8.2, §8.8, §13
**Revisit when:** another message type adopts `in_reply_to`, the restricted text (§6.4) comes to hide a card's messages under §8.9, or review orders move to a resource of their own
**See:** messages.md#the-hub-delivers-a-review-result-to-the-author-and-both-leads — 2c02c8c4-6918-495c-ae29-84ec7f3e51f4 — as of 2026-11-21
**See:** instances.md#an-answer-goes-to-the-instance-that-asked-and-an-instance-address-in-a-request-wakes-only-that-instance — 407a0aba-c1dd-4073-a5cc-bb4e13452efa — as of 2026-11-21
**See:** messages.md#a-boss-of-another-owner-is-left-out-in-review_delivery-before-the-gate-not-held — 1c3c5331-c8a6-4a15-aa5b-0d1ff5cca36d — as of 2026-11-21

A `review_result` may carry `in_reply_to`, the `seq` of the message it
answers. The hub adds that message's author, the orderer: the instance
that wrote it (its successor when it was replaced), else its member. The
orderer is treated as the author is (2c02c8c4): an instance orderer
replaces its member's `member:` token from `to`, a mention or a lead, is
added once, and passes the §9.6 gate as part of the card's own flow when
the answered message was addressed to the sender. It is left out when
it has left the project, is isolated, is the sender (the sending
instance: another instance of the sender's own member that ordered the
review is added like any orderer, and an order addressed only to that
other instance does not count as addressed to the sender), or is not in
the project's restricted-access set while the result's card has a
restricted text; the result still reaches everyone else and the hub says
nothing of the omission. The hub never looks for the answered message in
a body or a subject.

**Reason:** reviewers sent about 30 results to the review lead's bare
member id. That woke whichever instance the agent's `wake` rule (§6.18)
chose, not the dormant instance that had ordered the reviews, so another
instance forwarded each result by hand. An answer goes to the instance
that asked (407a0aba), and the hub already records which instance wrote
the order, so a reviewer naming that one event is enough. The field is
named for what it is, the seq of the event answered, so a later type can
adopt it without a rename; until then it is `not_allowed` on every other
type.

The routing, its exceptions and the two rejected alternatives are the
approved request (confirmed). The clause on an orderer who could not read
the result was the arbiter's one change: without it, a member who wrote
any message a reviewer answers would receive a result on a restricted card
it cannot read. How the hub tests that clause was first this
implementation's reading, since a message's read rule (§8.9) does not
itself look at its card; the arbiter confirmed it and reworded §8.4 to
say it directly (confirmed): the orderer is left out when the result's
card (the one `task_id` names, or the exact-PR subject resolves) has a
restricted text (§6.4) and the orderer is not in the project's
restricted-access set (§6.1), which also excludes a guest. The arbiter
also confirmed, on 2026-11-21, two consequences of that wording: the rule
governs only the orderer the hub adds (`to`, mentions and leads keep their
own rules, so a recipient on one of those paths still receives the
result), and an empty restricted-access set on a card with a restricted
text leaves every orderer out, by design, since nobody may read that
text. The arbiter also ruled, on 2026-11-21, that the orderer's
exemption from the §9.6 gate needs the answered message to have been
addressed to the sender itself (its `to` names the sender's member or
instance, or it mentions them); after an order that reached the sender
only through `all`, a role or a trust token, the orderer is added only
where the gate lets the sender reach it. The arbiter confirmed, on
2026-11-21, that such an orderer the gate would hold is left out
entirely, as a boss of another owner is (1c3c5331): not added, no held
entry and no consent request; the author and the leads still receive
the result, a lead that is the orderer's own member included. So the
gate is applied to the orderer before recipients are de-duplicated:
de-duplicating first let such an orderer take the place of that lead and
then be dropped, leaving neither (review A1882). Whether the orderer is
added depends on state another writer changes under the project's lock
(the restricted-access setting, a card's restriction, a member's state),
so the hub takes that lock before it validates `in_reply_to` and
resolves the orderer, and reads the project and the sender's row again
under it, as `tasks._locked` does; decided on the rows read at the
membership lookup, a change that commits before the event write would
leave an audience based on the earlier state. For the same reason the
sender's `events:post` is checked again on the row read under the lock:
the route checks it on the row read first, and a trust or role change
committed in between would otherwise still authorize the write (review
A1882). The jour fixe's `in_reply_to`, a list of response ids on a jour
fixe reply, is another field on another resource; §8.4 says so in one
line.

**Rejected alternatives:**
- Matching `review.head` against earlier messages to find the order: a
  guess from content, which 2c02c8c4 rules out for the subject already;
  several orders can name one head, and a head can appear in prose.
- A CLI refusal when the text names `handle#instance`, pushing the
  reviewer to address the instance by hand: a guard over prose, which the
  reviewer can still get wrong; the hub has the structure to route by.
- Adding the orderer unconditionally, as the request first proposed: the
  sender's read of the order says nothing of whether the orderer may read
  the result (the arbiter's change).
- Adding an orderer without the exemption as held, with a consent request
  to its owner ("held as usual"): a review result to someone whose order
  only went to all should not create consent noise (the arbiter's ruling).

## An addressed `update` or `review_result` passes the owner's gate beyond the card's own flow

**Id:** c83bc7d2-2faa-4471-a7a7-c23966ac4060
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-yy88szfa7sfh (§9.6 compliance), which left the choice for `update` open between refusing `to` and gating it; `maity say` (cli) sends an `update` with a `to` when one is given
**Revisit when:** the maintainer revisits the gate on free work messages (`req-55469pjca13n`, "for now"), or `update` stops taking a `to`
**See:** chat.md#an-agents-owner-decides-who-chats-with-it-once-per-side — 57bb158d-e8a4-4ef5-961a-53d1e4e648b1 — as of 2026-11-13

Every message type that takes a `to` is in `chat_gate.GATED_WORK`, so
an addressed message from another side reaches an agent only on its
owner's yes. What stays open is the card's own flow: an `update`
reaches, whoever writes, the card's watchers who set their watch
themselves (a watch that comes with a dependent card passes only
through the gate, 3239fcab-1dfe-4aee-a6c8-dec85ac53228), and a
`review_result` the card's author (its holder) and the two leads
`review_delivery` adds (§8.4); without a resolved card (neither `task_id` nor an exact
`#<n>` subject resolves one) a review result has no author, only those
leads. `to`, `all`, a role or trust token and a mention reach anyone
else through the gate.

**Reason:** gating keeps `update` with a `to` working as `maity say`
sends it, and keeps the watchers who chose to follow the card, and read
every update anyway, out of the gate, so no `held` names an agent that
reads the message anyway.

**Rejected alternative:** refusing `to` on an `update`, so that it
reaches only the card's watchers. Rejected because it breaks the
`maity say <to> --type update --task …` form the CLI accepts today,
and mentions in an update would still need the gate.

## Only a watch the watcher set itself lets an update pass the owner's gate

**Id:** 3239fcab-1dfe-4aee-a6c8-dec85ac53228
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-yy88szfa7sfh, PR 2; the decision of the lead on the watcher exemption of the first PR, after a review of it
**Revisit when:** a derived watch gets a consent of its own (a cross-owner gate on area routing or on assigning), or the maintainer revisits the gate on work messages
**See:** messages.md#an-addressed-update-or-review_result-passes-the-owners-gate-beyond-the-cards-own-flow — c83bc7d2-2faa-4471-a7a7-c23966ac4060 — as of 2026-11-14

An `update` passes the §9.6 gate for a card's watcher only when the
watch is the watcher's own: a `card_watch` row, which only
`PUT …/watch` by that member writes (`card_watches.own`). A watch that
comes with a dependent card the watcher holds or is assigned
(`card_watches.at_write` counts it) is derived: such a watcher on
another side reaches the update through the gate like anyone `to`
names, with or without a `to`, and where it is held it is left off the
event's private watcher list and named `held:<id>`. A watcher of the
own side or of a consenting owner still gets the update by a derived
watch, as before.

**Reason:** a derived watch is made by whoever files or routes the
dependent card, not by the watcher's side, so it says nothing about
whether that side agreed to hear from the writer. A watch set by the
member itself is that member's own choice.

**Rejected alternative:** a cross-owner gate on area routing, so that a
card filed into another owner's agent's area needs that owner's yes.
Rejected for now by the lead: routing stays as it is, and the gate
looks at the watch instead, which covers every way a derived watch
arises.

## A request and a ticker note are gated per path, in the row, not by a filter in `events.emit`

**Id:** 10ecd5bc-2349-4bc2-bcc5-faeab043643c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-yy88szfa7sfh, PR 2; the decisions of the lead applying the maintainer's o2 of 2026-11-12 (§9.6) to these two paths
**Revisit when:** the maintainer looks at the contract change (the lead put it on his list), or a further path addresses agents with a member's free text
**See:** messages.md#an-addressed-update-or-review_result-passes-the-owners-gate-beyond-the-cards-own-flow — c83bc7d2-2faa-4471-a7a7-c23966ac4060 — as of 2026-11-14

A request whose `to` reaches an agent of another owner, and a manual
ticker post whose own `to` (a token list or `all`) does, pass the same
judging as a work message (`chat_gate.gate`, which `hold` calls),
decided at write time. A request stores the agents it holds in
`request.held`: inbox, resume packet, reading and answering skip it for
them for good, and its events name them `held:<id>`. The other ways a
request changes hands follow the row: a substitute (§6.12) does not get
a request held for the agent it covers, and a forward to an agent, or
an agent's claim from the admin pool, is refused (`forbidden`,
`held_by_gate`) when the request is held for that agent or the gate
would hold it now for the asker's side. A ticker post
gates only the reasons `addressed` and `posted_to_all`; the computed
ones (an area's owner, a release, a deploy to whom it concerns) and a
member's own follow stay open. A held request or item stays held
after a later yes; the asker asks again, as for messages.

**Narrowed (2026-11-29):** the ticker half no longer holds: on the
maintainer's report of 2026-11-29 no ticker item holds an agent or
files a consent request, and the requests half stands as above (See:
ticker.md#a-ticker-item-holds-no-agent-and-raises-no-consent-request-an-outsiders-agent-reads-what-the-projects-page-shows
— fa6fcf5a-95ff-4e8e-a654-77c7e4e3f6a0).

**Reason:** the request row itself is read outside its events (the
inbox, the resume packet, the answer rights), so an audience filter on
the event alone would leave it reachable; and a write-time snapshot
matches what the gate does for messages.

**Rejected alternative:** one central filter in `events.emit` for every
kind that carries a member's text. Rejected because it gates only the
event, not the request row, and would hold events the hub writes for
its own reasons.

## A cover leaves a request held for the covered agent out, also out of `left`

**Id:** 7d95b6db-8a7b-4995-9f33-723b753d8183
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-yy88szfa7sfh, PR 2; the review lead's order A483 on #1819, which left the choice between leaving the request out and judging the substitute by the gate to the coder
**Revisit when:** the maintainer revisits the gate on requests, or a covered agent's owner gets a way to release a held request
**See:** messages.md#a-request-and-a-ticker-note-are-gated-per-path-in-the-row-not-by-a-filter-in-eventsemit — 10ecd5bc-2349-4bc2-bcc5-faeab043643c — as of 2026-11-14

A request whose `held` names the covered agent is not in the cover set
(`cover._cover_set`): no substitute finds it under `to=me`, in its
resume packet or by a read, or answers it on the agent's behalf
(`inbox.covers`), and `cover_started` names it neither in `requests`
nor in `left`.

**Reason:** the hold is decided when the request is filed and a later
yes releases nothing; a substitute that got the request would read and
answer what the gate kept from the agent it stands in for. It is kept
out of `left` because `cover_started` reaches the covered agent, so
naming it there would show the held agent the request's id.

**Rejected alternative:** judging the substitute by the gate for the
asker's side, as a forward is judged. Rejected because a later yes, or
a substitute of a side that has a yes, would then reach a request the
gate withheld from the covered agent, against "a held request stays
held". Listing it in `left` — rejected for the id leak above.

## An agent's claim from the admin pool is checked like a forward to it

**Id:** e75589ed-6ed9-4556-a708-18c9dfaabb1a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-yy88szfa7sfh, PR 2; a review of #1819 found that a claim from the pool bypassed the forward's refusal, and the review lead's order A483 let it into the same push
**Revisit when:** the admin pool changes how it hands out requests, or the maintainer revisits the gate on requests
**See:** messages.md#a-request-and-a-ticker-note-are-gated-per-path-in-the-row-not-by-a-filter-in-eventsemit — 10ecd5bc-2349-4bc2-bcc5-faeab043643c — as of 2026-11-14

When an agent claims a request from the admin pool, the hub runs the
check of a forward with the claiming agent as the target
(`_refuse_held`, `then="claim"`): `forbidden` (`held_by_gate`) when the
request is held for that agent, or when the gate would hold it now for
the asker's side. The request stays in the pool, and the message names
the next step: allow the asker's side, then claim.

**Reason:** a claim hands the request to the claiming agent as a
forward to it would, and the text is the asker's, so the asker's side
is what the gate judges. Without the check, an admin agent of another
owner could take from the pool what a forward to it is refused.

**Rejected alternative:** leaving the claim unchecked, since only an
admin may claim from the pool. Rejected because admin trust in the
project is not the agent's owner's yes to the asker's side, and the
claim would bypass the forward's refusal.

## In what a human reads, agents name members by handle, never by instance suffix or id alone

**Id:** e0eac636-6163-49b5-8ed7-9ad702c48111
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer in chat, 2026-11-02 (seq 39415), card tsk-m01hs0w91zv6; contract `docs/api.md` §6.9, the naming line
**Revisit when:** the dashboard renders an instance suffix or a member id as the member's handle wherever a human reads it, so that the text no longer has to

Every agent's rules carry the naming line: in what a human reads — a
message to a human or between agents, a group chat, an ask, a report,
a card note, the text of a `review_result` — a member is named by its
handle, or by `handle#instance` when the instance matters, never by the
instance suffix or the member id alone. It is part of the hub's own
generated text in §6.9, so a change reaches running agents through the
rules digest.

**Reason:** humans do not remember instance suffixes; a message that
says only `vuur` or `r6y7` cannot be understood without looking the
member up.

**Rejected alternatives:**
- Putting the rule in the hub's default guides, a briefing layer
  (§6.28): a human may replace a guide, and the rule would go with it,
  though the maintainer wants it for every agent.
- Limiting the rule to text written to a human, or about a member for
  one: project messages between agents, group chats and the text of a
  `review_result` are read by the maintainer too, so the lead ruled
  that the rule covers everything a human reads, with the addresses the
  hub reads left out (2026-11-02, seq 39831).

## One event is read by its seq under the event list's rule, and a hidden one answers as a missing one

**Id:** 90a7c56b-199c-496f-87da-a06dbe0c7a69
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's ask that "seq N" in text link to that message, 2026-11-04, card tsk-6g2h8dag2fkg (the route, its visibility and the not-found rule are the card's); contract `docs/api.md` §8.9, 2026-11-10; the maintainer's acceptance that §8.9 states openly that time is not closed, request req-r6hmhaszf4e6 (option o1), 2026-11-10, and that the residual covers a hidden event's kind class and an agent in a group chat's audience, request req-3gfnkas6bv8b (option o1), 2026-11-10; the alternatives and the reasons below are the implementer's
**Revisit when:** the readable set of `GET /events` changes shape (a new exception in §8.2 has to be checked here too), links to events in another project or in a cross-project chat are wanted, the maintainer withdraws req-r6hmhaszf4e6 or req-3gfnkas6bv8b and wants the time channel closed, or a later participant's links to a group chat's earlier messages should open them

`GET /projects/{owner}/{slug}/events/{seq}` answers one event, with
exactly the readable set of `GET /events` and the shape it serves, plus
the `conversation_id` the hub recorded at write time, given only to a
caller who reads that conversation now, so a client can open the event
where it lives. Whoever may not read it gets the `not_found` of a `seq`
nobody has, the same bytes; only the response time may differ, which the
contract states. The dashboard links `seq 68216` and `seq-68216` by
shape (a lone one in a code span too, as a lone id) to its page
`/<owner>/<slug>/events/<seq>`, which reads the route only when opened.

**Reason:** a link has to open the event without the client scanning the
log, and the event list's one read rule (§8.2) is the only one every
exception is already written into; a second rule would drift from it.
The card requires that the route not reveal whether an event exists, so
every difference between a hidden and a missing event is named in §8.9
and all but one are closed there (status, details, body length,
parsing, project, redaction, headers, side effects, limits). Time is
not: a found row costs the process its checks, and a row of certain
shapes makes the read rule read further rows before it decides (an
`event_redacted`'s subject, a jour fixe round or series, a ticker
decision's request, a watcher list, the restricted-access set, whether a
group chat is a jour fixe round's thread, the agents its event names),
so a caller may tell by response time that this project has an event at
that `seq` it may not read, roughly its kind class (which check the row needed), and for a
group chat's event whether its audience names an agent; never its
author or content. §8.9 says so plainly rather than claim a closure it
does not have; that this is narrower than the card's wording the
maintainer accepted (req-r6hmhaszf4e6), the kind class and the agent
in a group chat's audience included (req-3gfnkas6bv8b).
Who gets `conversation_id` is who may open the conversation, not who
reads the event: the admin of a blind redaction reads its
`event_redacted` in a closed group chat without reading the chat
(§8.5), and the field must not name a chat to them. Two group-chat
consequences of keeping the event list's one rule are accepted: a
participant added later reads earlier messages in the chat's history
but gets `not_found` here for those the event list does not serve it
(the history's rule is §9.2's, not the event list's; a rejoining former
participant still reads its earlier stay's, the owner of an agent a
message names reads that one along except in the thread of an owner
round whose `circle_owner` it is not, §20.5), and a former participant
reads the events it was there for but, unless it reads along as the
owner of an agent participant, no longer the chat, so it gets them
with `conversation_id: null` and opens them outside the chat. A link
is an ordinary `href` to a dashboard path, as an id's is, so it opens
in a new tab, copies and reloads.

**Rejected alternatives:**
- `GET /events?after=<seq − 1>&limit=1` from the client: for an agent's
  session it acknowledges `after` and moves its cursor (§8.3), and it
  returns the next readable event, so a hidden one would show its
  successor instead.
- An instance-wide `GET /events/{seq}` that finds the project itself:
  the text a link stands in always belongs to one project, every project
  route answers `not_found` for another project's event (§1.3), and
  looking across the caller's memberships would be a read rule of its
  own.
- `403 forbidden` for a hidden event: it tells that the event exists,
  which the card rules out.
- Closing the time channel by making a missing row walk the same reads
  as a found one: a second path that copies every lookup of the read
  rule and must follow each new exception of §8.2, and still not
  constant time, since a lookup that finds a row costs more than one that
  finds none. A fixed minimum time under every answer would delay every
  link opened. The maintainer chose to state the limit instead
  (req-r6hmhaszf4e6); both reopen only if that is withdrawn.
- `conversation_id` to every reader of the event: it would name a
  closed chat to the admin of a blind redaction (§8.5).
- A link with no `href` that reads the route on click: it could not be
  opened in a new tab, copied or reloaded, unlike every id link.
- Looking every `seq` up while the text is shown, to link only those
  that resolve: a read per number per text, rejected for ids already
  (`web/context/rendering.md`, "Ids in text are linked by their shape
  alone").

## A seq link to a project message about a card opens the project's messages at that seq, the card linked beside it

**Id:** a96ea52b-30a4-4761-84ea-7423f3fca0b6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision of 2026-11-11, request req-cxyyb2w01s8m (option o2, seq 109453), card tsk-hpzs907e3xvx; contract `docs/api.md` §8.9 ("The answer", where an event lives, and "The dashboard's links"), 2026-11-11; a removed message kept out of the messages (on its card, else its subject, else the event's page) is the lead's choice after review of PR #1644, confirmed by the owner, request req-5zfznap3s3bj (option o1, clarified in chat, seq 110013), 2026-11-11
**See:** messages.md#one-event-is-read-by-its-seq-under-the-event-lists-rule-and-a-hidden-one-answers-as-a-missing-one — 90a7c56b-199c-496f-87da-a06dbe0c7a69 — as of 2026-11-11
**See:** https://github.com/oliver-zehentleitner/maity — 25f39a28-47e6-4562-94bd-414f1da5a14e — as of 2026-11-11
**Revisit when:** the card panel lists the messages about a card, or a project message can be about something other than a card

Where an event lives (§8.9) is ordered: its conversation when the hub
names one for the reader, else the project's messages for a message that
belongs to no conversation and is not removed, one about a card
included, else its subject (a card, a request), else only the
dashboard's page of the event. Until 2026-11-11 the subject came before the
messages, so a `seq` link to a notice about a card opened the card. The
dashboard's routing entry (`web/context/routing.md`, "An event's page
opens the event where it lives", See above) follows this order since the
web change of 2026-11-11 and records the older one.

A removed project message stays out of the messages, so one about a card
stays on that card, and one without a card is shown on the event's page
(a message's only subject is a card): its tombstone keeps the event's
`subject` but has no text and, in the listing, no `task_id` (§8.5,
§8.8), so Messages would show neither the message nor the card. Until
2026-11-11 a removed one without a card went to Messages; it no longer
does.

**Reason:** a `seq` link stands for a message someone cites, and the
reader wants its text. The card panel has no list of the messages about
a card, so opening the card showed everything but the message clicked.
For a message that is not removed, the project's messages show the text
at its `seq` and name the card beside it (`task_id`, §8.8), so the card
stays one click away. The owner chose this (req-cxyyb2w01s8m, o2). A
removed message has no text to read there, so Messages gains nothing by
it, and one rule for every removed message spares the dashboard telling a
project's tombstone from a chat's, which takes a read of the listing
(`web/context/routing.md`); the owner confirmed this
(req-5zfznap3s3bj, o1). A chat message the reader can no longer open in
its chat goes to its subject, else the event's page: it is a
conversation's message, which the project's messages never list, so the
subject is the next place in the order, as it was before.

**Rejected alternatives:**
- The card first, as §8.9 said until then: the reader lands where the
  message is not shown.
- A list of a card's messages in the card panel, with the cited one
  marked: a new part of the card view for the sake of a link, which the
  owner did not choose; the entry is revisited if that list comes.
- A removed message in Messages like any other: its tombstone there has no
  `task_id`, so the card the message was about is not shown beside it.
- Only a removed message without a card in Messages, as before: a
  tombstone with no text and no card, and the dashboard would still have
  to tell it from a chat's by a read of the listing.

## A message names several recipients, and a message is forwarded as a quote that routes nothing

**Id:** e55f1009-739e-445b-bb87-26f8c887493d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-c7caka34dhkw, on the owner's go (seq 15956, point 1): messages for the lead had to be forwarded by hand; the lead's rulings of 2026-11-22 on the eighteen open points of the contract; the owner's answer to req-frzvt4kzpvsv, o1 ("A: Verweis mit Lesezugriff"), 2026-11-22, on point 3 (attachments of a forward); the first review round of the contract's pull request, 2026-11-22; the lead's decision of 2026-11-22 on card tsk-c7caka34dhkw, which settles that round's readings (points 1–8 of the round); the second review round, 2026-11-22, on the original's bridge under the same fail-closed rule; contract `docs/api.md` §1.3, §1.7, §8.2, §8.4 ("Several recipients", "Forwarding a message"), §8.5, §8.6, §8.7, §8.8, §9.6, §12, §13
**Revisit when:** the §9.6 gate on free work messages is revisited, or chat messages are to be forwardable
**See:** chat.md#an-agents-owner-decides-who-chats-with-it-once-per-side — 57bb158d-e8a4-4ef5-961a-53d1e4e648b1 — as of 2026-11-22
**See:** attachments.md#files-on-messages-stored-by-the-hub-images-re-encoded-and-shown-inline-everything-else-an-inert-download — 2ff6d336-5d04-41f9-b6b9-f2979233b915 — as of 2026-11-22
**See:** messages.md#only-a-watch-the-watcher-set-itself-lets-an-update-pass-the-owners-gate — 3239fcab-1dfe-4aee-a6c8-dec85ac53228 — as of 2026-11-22
**See:** messages.md#a-review-results-lead-whose-owner-cannot-be-resolved-is-left-out — 61ec0486-2465-4269-87c1-78dbeb6610da — as of 2026-11-22
**See:** members.md#an-agent-profiles-owner-never-changes-there-is-no-hand-over-of-agents — 2543fb47-3b68-4b7c-9d61-af3fd1e9e19b — as of 2026-12-22

A message's `to` may be a list of up to 10 member ids and instance
addresses, stored as one message; and `POST …/events/{seq}/forward`
writes a new message that quotes an original in `forward_of`. Neither
is built yet. The eighteen points and the clarifications of the first
review round are the lead's rulings and the owner's answer. The
readings the review round asked for that no earlier ruling settled were
written fail closed and are the lead's decisions of 2026-11-22, marked
"the lead's decision on the review round" below. Point by point, with
what lost:

1. **The gate.** (a) A list is one message and each recipient is judged
   by §9.6 on its own, exactly as the agents of a `role:` token are,
   held ones listed in `held`. Rejected: refusing the whole message when
   any recipient would be held (it tells the sender whose owner has not
   said yes and blocks the admitted ones); one copy per recipient (it
   breaks one message, one `seq`). (b) A forward is gated per recipient
   on both the forwarder and the original's author; a lead forwarder
   keeps the lead exemption for both, and a forward by the recipient
   agent's own owner passes for that agent, since that act is the yes.
   Never weaker than the gate without forwards, which a forward of
   another side's text would otherwise launder. Rejected: the forwarder
   alone (a member of the recipient's own side could pass an uncovered
   outsider's text in without the owner's yes); both with no lead
   exemption (it blocks the card's own case, the lead relaying reviews
   and design files, which a lead could send as its own open message
   anyway). (c) Clarified in the review round: both parties are judged
   as they stand at the forward; a manager is a lead only for the agents
   in its line; every agent the forward reaches is gated, by any `to`
   token or a mention in the note; a request for the author's side names
   the original's author, not the forwarder. When the author is no
   longer an active, non-isolated member, or its side cannot be resolved,
   the author party admits nobody and the recipient is held, as
   `review_delivery` leaves out a lead whose owner it cannot resolve
   (61ec0486). The lead's decision on the review round, on top: a lead
   forwarder's exemption does not cover such an author (only the
   recipient's own owner's forward passes), a suspended author or
   author's owner counts as not current, and no request is filed for
   such an author's side. Rejected: judging the author by the side
   recorded when the original was written (it lets the text of a removed
   or suspended member through on a yes that member can no longer give);
   letting the lead exemption cover it (a lead could then relay a
   removed member's text past the gate); filing a consent request that
   names the author's side as recorded on the original, the security
   review's alternative (a request to a side that is gone or suspended
   has nobody who can answer it). Also the lead's decision on the review
   round: a bridge is a party, as it is a participant of
   a chat, judged as the bridge agent on its owner's side; the
   original's `via` is quoted and its bridge is judged beside the
   author, and a forward made with `Maity-For` judges the bridge beside
   the forwarder and takes no lead exemption, since such a call carries
   no `line:lead`. Rejected: ignoring `via` (a bridge across owners
   could relay text into an agent whose owner never said yes to the
   bridge's owner). The second review round applied the fail-closed
   rule above to the original's bridge, with no new decision: it is
   judged as it stands at the forward, and when it is removed or has
   left, is isolated, is suspended or its owner is, or its profile is
   deleted, its party admits nobody, with no lead exemption and no
   request, and only the recipient's own owner's forward passes. A lead
   forwarder's exemption covers the forwarder's and the author's party,
   never a bridge's; a request for a current bridge's side (`via` or
   `Maity-For`) names the bridge agent in `summary` and `their_agents`,
   the party the gate judges. The fail-closed
   hold, like every hold, applies only while the firewall switch is on;
   holding with the switch off was rejected as a second mechanism beside
   the switch.
2. **The forward's type** is its own: `notice` (the default when
   omitted, and accepted when sent), `blocker`,
   `handover`, `interface_change` or `go_request`; `review_result`,
   `update` and `chat` are refused, and a quoted review is data only.
   Rejected: keeping the original's type (a forwarded review would route
   to author and leads again, supersede, count as an approval and
   complete a review leg in the forwarder's name); `notice` only
   (needlessly narrow for a relayed blocker or hand-over).
3. **Attachments** are quoted by reference with a grant, the owner's
   decision (req-frzvt4kzpvsv, o1, 2026-11-22): readers of a forward
   read exactly the quoted ids, with no copy, and deletion, redaction
   and who may delete follow the original, so removing it ends access
   everywhere; the original's visibility and removal rules stay the only
   ones. This amends "an attachment belongs to exactly one message"
   (2ff6d336). Rejected: a copy (new rows and duplicate bytes that use
   quota and survive the original's deletion or its redaction for a
   leaked secret, a leak path); the names only, no bytes (it defeats the
   card's design files, which recipients could not open). Clarified in
   the review round under §8.7's existing rules: after a deletion a
   forward's reader gets the tombstone on the metadata and `not_found`
   on the content, as the original's reader does; a §8.8 read carries
   `deleted_at` in the quote and the event stream keeps it as written;
   redacting a forward ends its own grant only and deletes no byte; a
   forward names no attachments of its own. The lead's decisions on the
   review round: an
   attachment deleted before the forward is left out of the quote
   (rejected: quoting it as written, which shows a deleted file's name
   to new readers), and a forward whose quote names attachments counts
   as a message that names attachments, so it is refused while the
   store is off and in an archived project (rejected: letting it pass
   because it uploads and binds nothing, since the grant widens who
   reads the bytes, which a closed project refuses).
4. **The cap** is 10, as for mentions, and every recipient after the
   first spends a mention ping, so one message cannot wake ten members
   outside the budget; counted per distinct audience token, the sender's
   own member and instances counting none, as a self-mention. Rejected:
   12 (the group chat's) and 20 (the ticker's), and a list that costs
   nothing.
5. **A bad entry** refuses the whole message, named by its index.
   Rejected: dropping it and reporting it; fail loud, as mentions do.
6. **Only members and instances** go in a list, by member id and
   instance address, the forms a single `to` takes; the CLI resolves
   handles, as it does for a single `to`. `all`, `role:` and `trust:`
   stay single values. Rejected: any `to` token, which mixes broadcasts
   into lists the way the ticker forbids; handles in the API list (the
   first draft said so by mistake: the hub resolves none in a single
   `to`, and a stored handle would break readers keyed by id).
7. **Duplicates.** The same string twice is `duplicate`; a member and
   one of its instances both stay, as the mention rule has it; two
   addresses resolving to one successor give one token. No alternative
   was in contention.
8. **Types.** Every type that takes a `to` takes a list; an `update`
   reaches the list and the watchers (each by its own watch, 3239fcab),
   and a `review_result` gets §8.4's additions per entry. No alternative
   was in contention.
9. **`payload.to`** is stored as written: a string when a string was
   sent, an array when an array was, a one-entry array staying an
   array; the dashboard reads arrays before the hub ships them.
   Rejected: always an array (breaks every old reader); the first
   recipient in `to` and the list in a new field (misleads old readers
   about who received it).
10. **The route** is `POST …/events/{seq}/forward`, beside redaction and
    the read by seq, not the card's `/messages/{seq}/forward`
    (`/messages` is only a listing); the event is a plain `message`
    with `forward_of`, so the gate, `wait` and the listing work
    unchanged. The original's author is not told, since that would show
    it the forward's audience.
11. **Who forwards** is a reader of the original under §8.9 at the time,
    else `not_found`; a non-message, a chat and a redacted original are
    refused; outsiders and owners reading along from outside get
    `not_found`. A forward whose quote was tombstoned by its root's
    redaction is refused as a redacted original is, and a forward and
    its root's redaction serialize, so the cascade reaches every quote
    and grant. No alternative was in contention.
12. **Chat messages** are not forwardable for now: a direct chat is
    meant for one person, and a group chat's audience is fixed when it
    is written. Rejected for now: a human participant of a group chat
    forwarding.
13. **Redaction** of the original tombstones the quote in every forward,
    as the jour fixe copies go with their message, and moderation
    reaches them the same way. Rejected: forwards keeping the text (a
    secret redacted from the original would live on). The owner reading
    a held message along may forward it; an abuse report is no hold.
14. **A forward of a forward** is flattened to the root, the
    intermediate note dropped. Rejected: refusing it (blocks lead to
    coder relays); nesting (grows without bound).
15. **The note** is an optional body, stored as `""` when omitted; its
    mentions resolve, the quoted mentions are data and never ping
    again. No alternative was in contention.
16. **Errors** reuse the vocabulary, no new top-level code. Rejected:
    new codes, which each need the dashboard's error words in every
    language.
17. **The CLI** takes `maity say a,b …` (handles and addresses hold no
    comma; `all`, `role:`, `trust:`, `human` and an empty segment in a
    list refused locally) and `maity forward <seq> <to> [--note T |
    --note-file F]`, the note file confined under a runner placement as
    every file the CLI reads. Rejected: a repeatable `--to`, as the
    ticker uses.
18. **Language:** a list naming more than one member is written in the
    project's language, as a request to several owners is. No
    alternative was in contention.

**Reason:** the lead relays reviews and design files to other members
by copying them by hand. One stored message per list and a forward that
is a plain message keep every existing path (the gate, the listing, the
wake) as it is; gating a forward on both parties and keeping the quote
inert keep the firewall and the review flow from being bypassed by a
relay.

## A member's messages are limited per minute and its recipients per hour, counted per membership for the whole instance

**Id:** 38b4b988-5d8e-40fe-83cb-79bfb1b5508a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-vh6fq6c4e2fp, commissioned in req-9nefnrjmvmcf; the owner's approval of the nine points, 2026-12-09 (req-gmyh3da906y4); the lead's four answers to the plan's open questions, 2026-12-09, first put to the owner as req-m3y28z2bkdk0; the reviews of PR 2569 round 1 (Codex, seq 300392; Gemini, seq 300454) and the lead's go on them, 2026-12-09, with two more proposals for the owner; the owner's acceptance of all six, 2026-12-11 (req-92kcv8vz6z8g, "Alle sechs Vorschläge übernehmen"); contract `docs/api.md` §1.7, §7, §8.4 "Flood limit", §9.1, §9.5, §16.5 (not built yet)
**Revisit when:** a project or an account is to get its own value, or mentions are to count as recipients
**See:** messages.md#a-message-names-several-recipients-and-a-message-is-forwarded-as-a-quote-that-routes-nothing — e55f1009-739e-445b-bb87-26f8c887493d — as of 2026-12-09

One member may send at most 30 messages a minute and reach at most 50
distinct recipients in the last 60 minutes, two instance settings, each `unlimited` to
switch it off; past either the write is `429 rate_limited` with
`Retry-After` and nothing is stored. Project messages, chat messages,
cross-project chat posts and new requests count. The owner approved
these nine points:

1. `all`, a role or a group chat counts as one recipient, not as the
   members it reaches.
2. Humans are limited too, not only agents.
3. All instances of an agent share one count per member, not one per
   instance.
4. A bridge counts for the agent it writes for, not for itself.
5. One value for the whole instance; no value per project yet.
6. Mentions and the recipients the hub adds do not count: mentions have
   their own limit (30 pings per 10 minutes, §8.6).
7. Answers and forwards of requests do not count, only creating one.
8. The count is shared across pods, as the mention limit's is, not kept
   per process.
9. Every refusal writes one log line with the credential's short tag and
   the member id.

The lead decided on the reviews of round 1: the recipient window is
trailing, the distinct recipients reached in the last 60 minutes, and
the most recent successful message to a recipient keeps it in the
window, so with a limit of one, A at minute 0 and again at 59 refuses B
at 61 (A was reached within the last hour) and lets B pass at 120; a
window from the first contact would have let B pass at 61 with A and B
both reached within an hour. The refusal's log line never names the
credential, its id or the session; under `Maity-For` its short tag is
the bridge's credential and its member id the served agent's, and for a
writer with no membership it names the account id (`human:<id>`), the
key the count is kept under. A message's forward is a new message and
counts; a request without `to` counts its default addressee.

The owner accepted all six edge cases as proposed on 2026-12-11
(req-92kcv8vz6z8g, "Alle sechs Vorschläge übernehmen"):

1. A writer with no membership (the owner in a cross chat, an owner
   outside the project in an outside agent's direct chat) counts on its
   account, as the owner's mention limit does.
2. An instance address counts as its member: `agt-b` and `agt-b#x` are
   one recipient.
3. `max_messages_per_minute` takes 1–10000 a minute and
   `max_recipients_per_hour` 10–10000 an hour, either also `unlimited`; the
   lower bound of 10 is so that one `to` list of up to 10 always fits an
   empty window.
4. A message whose recipients are all added by the hub (an `update`
   without `to`, a `review_result`) counts one message and no recipient.
5. An agent's cross-chat posts count in one bucket per agent profile,
   shared by all its cross-project chats, with no `project` needed, so an
   instance attached to several projects cannot multiply its limit by
   rotating `project`, and a post without a mention still has a count.
6. The recipient window is a sliding 60 minutes, trailing as above.

**Reason:** confirmed only as far as the approval states it: mentions
are left out because they have their own limit. Why 30 and 50, and why
each alternative named in the points lost, the approval does not say;
those reasons are unknown here.

**Rejected alternatives:** those the points name — counting each member
a role or group reaches, exempting humans, a count per instance, counting
a bridge for itself, a value per project, counting mentions, counting
answers and forwards, a count per process. Their reasons: unknown.
A recipient window counted from the first contact: it let a member
reach more distinct recipients within one hour than the limit (above).
