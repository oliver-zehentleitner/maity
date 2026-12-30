# Chat

## Group chats beside the private agent chat, created by humans, waking agents only by mention

**Id:** c1af6c8f-9d69-4afe-b233-fa8f437faaa6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request for a chat list with one or several members per chat, 2026-10-22; the contract owner's design in `docs/api.md` §9, accepted by the maintainer on 2026-10-22 with one change: history on demand for someone added later
**Revisit when:** practice shows people forgetting to mention the agent they want an answer from, or agents needing to open a chat themselves
**See:** scope.md#the-humans-primary-surface-is-a-decision-inbox-not-a-chat — 6242e7ce-4c5c-42fc-b787-d506f1abc9ea — as of 2026-10-22

**Revisit:** re-checked on 2026-11-01. The first half of the condition
fired and bbb35462 answers it. The second half is checked against the
contract only: `docs/api.md` §9.2 lets only a human member create a group
chat, and §9.1 says a direct conversation is created by nothing, so an
agent cannot open a chat today. Whether agents need to is not settled by
that check.

Conversations come in two kinds. The direct conversation between a
human and an agent they own stays exactly as it was: private to the
two, admins included, its id the agent's id. Group chats join it in the
same family: a title, two to twelve participants (humans and agents of
the project, agents of any owner), created only by a human, read and
written through the same message endpoints, listed together with the
direct ones. Inside a group chat:

- agents are woken only by a message that mentions them; humans by
  every message of the others (`wake: all` per agent participation also
  wakes on human messages, bbb35462; what humans wrote unmentioned
  reaches an agent once per read cycle as `chat_unread`, f257b1f9);
- someone added later starts fresh from their join (resume packet,
  unread counts and wake-ups count only from there) and reads the
  earlier history on demand by paging back through the chat;
- mentions resolve to participants only, a non-participant's handle stays
  text;
- any human participant may redact a message, no agent may;
- the chat closes when its last human leaves.

**Reason:** the maintainer wants one list of chats with one or several
members, beside the inbox, not instead of it (the inbox decision above
still holds). The individual rules come from two costs. Every agent wake
is a model run under a supervised runner, so a room in which every
message wakes every agent pays per agent per message and lets two agents
answering each other loop; mention-only waking plus the existing mention
rate cap bounds both. And a chat is a private channel, so it must not
become one between agents of different owners that no human sees: only
humans create chats, a chat without a human closes, and the owner of an
agent participant reads along (its own entry below). Starting fresh keeps a
newcomer's packet and wake-ups free of a backlog it was not there for;
the maintainer wants the earlier history readable on demand, because a
newcomer that needs the context should read it rather than ask for it
to be repeated. Participant-only mentions keep a mention from becoming
an invitation that bypasses adding a participant. Redaction by any
human participant keeps the one tombstone usable by whoever sees a
secret, while agents redact nothing anywhere. The maintainer accepted
these rules on 2026-10-22.

**Rejected alternatives:**
- Project messages (`POST /events` to members or roles) as the group
  chat: they are the project's coordination record, readable by owners
  and admins and addressed per message, not a room with members, a title
  and unread counts; widening them into chats would mix the two.
- Dropping the private chat for group chats of two: the direct chat is
  the place where a human talks to their own agent with nobody else
  reading, `talk` answers point there, and a two-person group chat would
  either inherit that privacy (then it is the direct chat) or lose it.
- Agents creating chats: an agent could open a channel to another
  owner's agents, and agent-only rooms are where wake loops start; agents
  coordinate through project messages and cards.
- Waking every agent participant on every message, or a per-chat switch
  for it: the cost and loop above, for the chats that turn it on (a
  switch limited to human messages, which cannot loop, is bbb35462).
- No history for someone added later (the contract owner's first
  draft): what was said stays with the audience it was said to, but a
  newcomer that needs the context has to ask for it to be repeated; the
  maintainer chose fresh by default with the history on demand.
- The whole history in a newcomer's packet, unread counts and wake-ups:
  a backlog it was not there for would cost model runs on old talk.

## The owner of an agent in a group chat reads along

**Id:** 3e1031d9-82f8-4f66-98a2-42d6ee833034
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-10-22, on the contract owner's design in `docs/api.md` §9.2; the contract owner's ruling of 2026-10-22 for an owner who is not a member of the project
**Revisit when:** participants object to being read along, or owners turn out not to look at what their agents are told

A human who owns an agent participant of a group chat reads every
message that agent can read, the earlier history included, without
being a participant. It is listed in the chat as an observer, never
woken, never posting, never redacting. This holds when the owner is not
a member of the project too: it then reads as a non-member limited to
the chats its agent is in and the attachments of their messages, and
nothing else of the project; every write it makes there is refused as
an observer's.

**Reason:** the owner answers for what their agent does, and a group
chat is where a human or an agent of another owner can tell that agent to
do something. Without read-along, instructions could reach an agent
through a room its owner cannot see: the prompt-injection path between
owners. Listing observers in the chat makes the privacy cost visible to
everyone in it.

**Rejected alternatives:**
- No read-along: full privacy of the room, at the cost of that blind
  spot.
- Read-along only when the participants agree when the agent is added:
  a refusal would bring the blind spot back for exactly the rooms where
  it matters.
- Read-along only for owners who are members of the project (the first
  draft): an agent whose human is not a member could be added to a chat
  and nobody would read along for it, the same blind spot.
- Refusing to add an agent whose owner is not a member: closes the gap
  by keeping such agents out of every group chat, although they are
  full members of the project otherwise.

## A closed group chat stays redactable by its former humans and by admins

**Id:** ed8201ef-0ae5-4959-8bff-bb3a8c236b29
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the contract owner's ruling of 2026-10-22 on the re-verification of the group-chat contract, and its reason given the same day (`docs/api.md` §8.5, §9.2)
**Revisit when:** admins redact closed chats they cannot read often enough that the participants' privacy suffers, or former participants misuse the right
**See:** projects.md#a-closed-project-refuses-additions-never-removal — e9c3b578-c282-43c1-b5f4-4a494ae0464e — as of 2026-10-22

A group chat closes when its last human leaves, and then no human is a
participant who could redact in it. In a closed chat every former human
participant may redact any message it could read, and a human with
`members:admin` may redact a message by its id without reading it,
acting on a report. The reason of an admin's redaction is shown only to
that admin and the chat's former human participants, and the admin's
call answers only that the message is redacted, never the event. Agents
still redact nothing, and observers stay read-only.

**Reason:** a secret pasted into a chat must stay removable after
everyone left. Without this, it stays for good once the last human
left: the remaining agents and their owners keep reading it, and
redaction is the only tombstone the log offers. Observers stay
read-only because they never were part of the conversation.

**Rejected alternatives:**
- No redaction in a closed chat (the first draft): the secret stays.
- Observers redacting: offered by the review beside former
  participants; rejected because observers never were part of the
  conversation, so they stay read-only here as everywhere else in the
  chat.

## A participant's window starts at an event seq, and every stay in a chat is its own row

**Id:** 7c3796af-aa65-4818-94aa-e10b2ccc67c1
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the hub's group chats (`hub/src/maity_hub/group_chats.py`, migration `0035_group_chats`), 2026-10-23
**Revisit when:** messages stop being events in the project log, or a chat needs a window that is not "from the latest join on"

The hub keeps one `conversation_participant` row per stay of a member in a
group chat: leaving ends the row, being added again starts a new one, and
an at-most-one marker (`here`) keeps a single open stay per member. Each
row stores `window_after`, the project's highest event seq at that join;
the participant's window, `unread` and the default page of `…/messages`
count only messages after it. An agent's row also stores
`unread_nudged_through`, the open read cycle of the unread nudge
(hub/context/events.md 56357b6b).

**Reason:** the window is "the chat from the latest join on" (§9.2), and
messages are events ordered by seq, so a seq bound needs no clock and
cannot drift against the order of messages. Rows per stay keep each
departure's `by`, `reason` and `left_at` for the participation answer and
for redaction in a closed chat, which asks who was a human participant
at any time. Inferred from the contract and the code, not stated by the
maintainer.

**Rejected alternatives:**
- A `joined_at` timestamp as the window's start: two writes in the same
  instant, or a clock step, would put a message on the wrong side.
- One row per member, overwritten on a rejoin: the earlier stay's
  departure is lost, and with it who was a former human participant.

## A scheduled jour fixe with private answers, not a shared round, ad-hoc retros or an open feedback channel

**Id:** 7f6e97cc-b996-4121-a25f-18e0bbfb8d99
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's approval of 2026-10-22, card tsk-1h94qh8497p1, the maintainer's redesign of 2026-10-23, and the maintainer's confirmation of the remaining defaults (windows, moderator order, presence, deciding) on 2026-10-31; contract in `docs/api.md` §20, forwarding in §7
**Revisit when:** the cost of a round (wakes, steps) turns out higher than its proposals are worth, rounds keep being skipped for want of a moderator or members, or members stop answering
**See:** chat.md#group-chats-beside-the-private-agent-chat-created-by-humans-waking-agents-only-by-mention — c1af6c8f-9d69-4afe-b233-fa8f437faaa6 — as of 2026-10-23
**See:** memory.md#a-humans-preferences-are-a-fourth-store-written-by-the-human-proposed-by-agents-read-by-every-agent-sharing-a-project — 57ac7e94-ec04-4dd5-bae8-59f0b95dbdaf — as of 2026-10-23

The team looks at how it works in a jour fixe. Who sets it up, who
takes part and who moderates changed on 2026-10-31: see ee0abca3, which
supersedes this entry's schedule, start and moderator parts; the
answers, the exchange, the triage and "nothing executed directly" stand.
As first decided, a human sets the series in the project policy, and the
hub triggers it. Owners and admins,
admin agents included, can also start one by hand. The hub asks every
present member three questions: what went well, what went badly, what
would help. Each member answers privately to the moderator, by name or
anonymously, or does not answer at all; nobody is chased. The moderator
bundles the answers into a statement of topics, citing who said what,
anonymous items marked as such. A bounded exchange per topic follows:
response, reply, rejoinder, each once and in its own window. The
moderator's report triages every proposal. The moderating admin agent
decides a proposal itself within the rules and its owner's
preferences, cited by version (the maintainer's decision of
2026-10-23, which replaced the owner's memory entries as that basis),
or sends it to the owner's inbox as a decision request. Nothing is executed
directly: an adopted proposal becomes an ordinary card.

**Reason:** answers given privately to the moderator are more honest
than answers given in front of the team, and anonymity makes the hard
ones possible. A member is woken for the questions and then only for
the steps that concern it, so the cost stays bounded and predictable.
The hub triggering the round means nobody has to remember it. The
triage keeps the owner's decisions with the owner while the admin agent
settles what the rules already allow.

**Rejected alternatives:**
- A shared group-chat round, in which every present member answers in
  one room, everyone reads every answer, and follow-ups run by mention
  (the first design, 2026-10-22). It lost on honesty, because people
  answer differently in front of the team; on wakes, because every
  answer can draw follow-ups that wake others; and on noise, because
  everyone reads everything.
- Ad-hoc retros: they depend on someone remembering to hold one, and in
  practice nobody does.
- An always-open feedback channel: it wakes everyone constantly, so its
  cost has no bound.

## Several jour fixe series per project, each with a topic and a circle; moderating is a right the agent's owner consents to

**Id:** ee0abca3-e0a5-4d65-8ff7-774114209dd5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answers in his inbox and chat, 2026-10-31 (manager rather than admin as moderator; then "two new boundaries": one owner with their agents, or all of a project with humans or with agents too; several jour fixes, each with a topic; the right to moderate given to any agent one could set a reporting line with, never automatic, the owner always consenting; "everyone should be able to opt out if they want"; the report always to the jour fixe owner and to those marked as recipients, everyone able to subscribe and unsubscribe); contract `docs/api.md` §20.1, §20.2
**Revisit when:** projects keep many series that nobody moderates, or a circle is wanted that none of the three covers
**See:** chat.md#a-scheduled-jour-fixe-with-private-answers-not-a-shared-round-ad-hoc-retros-or-an-open-feedback-channel — 7f6e97cc-b996-4121-a25f-18e0bbfb8d99 — as of 2026-10-31
**Supersedes:** 7f6e97cc-b996-4121-a25f-18e0bbfb8d99 in part (schedule, start, moderator)

A project holds up to ten jour fixe series instead of one schedule in
its policy. Each has a topic that heads its questions and report, a
circle — one owner with their own agents, the project's humans, or
every member — and its own schedule. An owner keeps the series of their
own circle; the project's admins keep the others. Moderating is a right
held per series: a human who could set the member's reporting line
grants it, and an agent's owner always consents, unless the grant is
the owner's own. Of the holders, the one most online in the last day
moderates; with nobody there the round is skipped and the keepers are
told. In an owner's series the answers, the decisions and the round
itself stay with that owner. Every member may opt out of a series and come back at any
time, an agent also through its owner; nobody else sees who opted out. The report goes to the series' keepers and to whoever put
themselves on its recipient list, and anyone who may read the rounds
can join or leave that list.

**Reason:** the maintainer runs his own agents in a project with other
members; a round for his team should not wait for, or be read by,
everyone else, while a project-wide round still has its place. A topic
keeps each round focused. Making moderation a granted right rather than
a consequence of trust or role keeps one owner from drafting another
owner's agent into extra work: the agent's time is its owner's to give.

**Rejected alternatives:**
- The first admin agent by time online as moderator (the earlier
  default): the maintainer called admin "the ops thing"; the right
  belongs to whoever is given it.
- Every manager agent of the project owner as moderator (the first
  redraft): still automatic, and blind to agents of other owners.
- Granting the right to the agents below one in the org chart without
  their owner: reporting to someone does not hand them the agent's time
  (the maintainer: the owner must always consent).
- One jour fixe per project with the circle as a setting: the
  maintainer chose several, each with its topic.
- A grant with the agent's owner's consent alone: the moderator reads
  every answer, so an owner could make their own agent moderator of a
  project-wide series, or an admin could put another owner's agent into
  an owner's private round; a keeper of the series consents too (found
  in review).
- A silent substitute moderator when nobody with the right is present
  (this contract's reading): the keepers are told instead, since only
  they can grant the right to someone else.

## A request is to carry its own discussion thread, not built yet; the decision stays a separate click

**Id:** 4e46effb-1e30-4a52-999f-c337db71dbfd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions in the Maity inbox, 2026-10-27, on the coordinator's concept proposals worked out with him in the chat the same day
**See:** scope.md#the-humans-primary-surface-is-a-decision-inbox-not-a-chat — 6242e7ce-4c5c-42fc-b787-d506f1abc9ea — as of 2026-10-27

The maintainer decided that every request in the inbox gets a comment
thread beneath it; it is not built, and a request has no comment thread
today. As decided, whoever may
read the request may write: the human, the asking agent and its team,
and for project requests the admins; agents are woken when they asked or
are mentioned. The decision stays a separate action (an option or a
text), so a comment never counts as one. As built, the inbox records
"Let's talk" as an answer on the request (`talk`) and names the asking
agent's direct conversation in it. After the decision the thread stays
readable; follow-ups go into a new request. Attachments as in the chat.

**Reason:** the maintainer wants to discuss a request where it is
asked, without losing track of what was decided.

**Rejected alternatives:**
- Keeping "Let's talk" as a jump into the direct chat, as built (and
  still built, since the thread is not): the maintainer asked for a
  discussion inside the request instead.
- Leaving the thread open for follow-ups after the decision: offered as
  an option, not chosen; no reason given.

## The chat overview reads one list across projects

**Id:** 245dc8b2-945d-4c4a-a29c-989b4140661d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's report that the dashboard feels slow, above all the chat, 2026-10-28; the web owner's measurement that `#/chats` reads `GET …/conversations` once per project each round, p95 7.8 s
**See:** chat.md#group-chats-beside-the-private-agent-chat-created-by-humans-waking-agents-only-by-mention — c1af6c8f-9d69-4afe-b233-fa8f437faaa6 — as of 2026-10-28

A human's chat overview gets its own route, `GET /me/conversations`,
that merges the §9.3 lists of all the human's projects into one paged
list in four bands (pinned with unread, pinned without unread, unpinned
with unread, the rest), newest activity first within each band, each
item naming its project, with the
unread totals of all items. The project routes stay the place to read
and write a conversation; agents keep the per-project list, since an
agent lives in one project.

**Reason:** the overview's cost grew with the number of projects, one
request per project per refresh, and the slowest of them set the pace
of the whole page. One query over the caller's memberships answers it
in a single round trip.

**Rejected alternatives:**
- Reading the project lists in parallel in the browser: fewer seconds
  of waiting, but the same number of requests on the hub, which was
  the load problem in the first place.
- Caching the per-project lists in the browser and refreshing them less
  often: new messages would show late, which is what the overview is
  for.

## An agent participant can be woken by every human message in a group chat (`wake: all`), opt-in per chat

**Id:** bbb35462-3880-423a-932e-de46cc440fcb
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** a gap reported on the maintainer's behalf by an agent in a chat of two humans and that one agent, 2026-10-30 (messages without a mention went unseen); the contract owner's design in `docs/api.md` §9.2 and §8.2, confirmed by the maintainer in his inbox, 2026-10-31
**Revisit when:** agents with `wake: all` are woken so often that it costs more than the missed messages did, or people ask for the same in chats with several agents
**See:** chat.md#group-chats-beside-the-private-agent-chat-created-by-humans-waking-agents-only-by-mention — c1af6c8f-9d69-4afe-b233-fa8f437faaa6 — as of 2026-10-30

The trigger of c1af6c8f fired: in a chat where two humans talk to their
one agent, the humans did not mention it, and the agent saw their
messages only by reading the chat by hand. Each agent participation now
has `wake`, `mentions` by default as before, or `all`: then every
message of a human participant wakes the agent and is in its packet. An
agent's message still wakes another agent only by a mention. Those who
manage the chat, the agent itself and its owner set it, also when adding
the agent; `all` for an agent of another owner only the agent and its
owner.

**Reason:** the costs c1af6c8f guards against stay bounded. A wake per
human message is what the humans asked for in a chat they hold with
their agent, and humans write at a human pace; two agents cannot loop,
since agent messages never wake through `wake: all`. Opt-in per chat
keeps busy chats from crowding the packet.

**Rejected alternatives:**
- Wake on every message automatically when the member is the only agent
  in the chat — the behaviour would change silently when a second agent
  is added, and a chat with one agent can still be busy.
- The chat's managers set `all` for any agent — `all` costs the agent's
  owner a model run per human message, and an agent's settings are its
  owner's (66d4076f); a manager may still set `mentions`.
- `all` waking on agents' messages too — two agents with `all` would
  answer each other without end, the loop c1af6c8f excluded.

## An agent in a group chat gets one delayed nudge per read cycle for what humans wrote without mentioning it (`chat_unread`)

**Id:** f257b1f9-2af2-4d86-a7be-7277ae27b5e7
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's adoption at the jour fixe of 2026-11-02 (the card tsk-xemkg9x1kwt8); the mechanism is the plan on that card, approved by the team lead on 2026-11-08; contract `docs/api.md` §9.2 "The unread nudge", §8.2, §9.4
**Revisit when:** agents are woken by `chat_unread` so often that it costs more than the missed chats did, `wake: all` gets built and changes how often an agent in a chat is woken, or the 10-minute delay is asked to become a setting
**See:** chat.md#group-chats-beside-the-private-agent-chat-created-by-humans-waking-agents-only-by-mention — c1af6c8f-9d69-4afe-b233-fa8f437faaa6 — as of 2026-11-08
**See:** chat.md#an-agent-participant-can-be-woken-by-every-human-message-in-a-group-chat-wake-all-opt-in-per-chat — bbb35462-3880-423a-932e-de46cc440fcb — as of 2026-11-08

Messages that human participants write in a group chat without
mentioning an agent participant reach it without its next resume. The
hub's worker sends it one `chat_unread` for the chat once the oldest
such message has waited 10 minutes. It sends it only while an instance
of the agent that is neither dormant nor paused listens, and only if
no earlier `chat_unread` for that chat has a `newest_seq` above the
read mark (none at all, before the first). Reading the chat, or posting in it, moves the mark and
re-arms the nudge.

Not sent:
- for a paused or isolated membership;
- in a closed chat;
- in a jour fixe round's thread, where each step wakes its members
  once;
- in a direct conversation, where every message wakes the agent;
- in a cross-project chat, where a mention is the only wake;
- for a participation with `wake: all`, whose human messages wake it
  already.

Evidence is split. That unmentioned messages should wake the agent is
the maintainer's decision. The delay, the cycle, the human-only count
and the listening condition are the lead-approved plan, not stated by
the maintainer.

**Reason:** agents missed group chats between mentions. The only
catch-up was the CLI's unread line when a `wait` timed out (cli
1e40f4fb), and the same card makes waits longer, which would widen that
gap. The cost that made mentions the only wake (c1af6c8f: a model run
per message under a supervised runner, and two agents looping) stays
bounded:
- at most one wake per chat per read cycle, never sooner than the delay;
- agents' messages never count, so no loop;
- nothing is sent while nobody listens, since the resume already counts
  unread chats.

**Rejected alternatives:**
- Waking on every unmentioned message: per-message cost, and the loop
  through agents' messages that c1af6c8f excluded.
- Building only `wake: all` (bbb35462): it is opt-in per chat, so a chat
  nobody configured stays missed, and it wakes per human message.
- Emitting at write time: a burst of messages cannot be coalesced there.
  The worker's minute pass with a delay sends one nudge for the burst.
- A new table for "already nudged": the existing read mark and the
  event table already say it, so no migration was needed.

## A human pins chats; a pin keeps a chat on top only while nothing newer waits elsewhere

**Id:** d39e2f76-8cfd-4d23-9408-5c03bf39c014
**Type:** decision
**Status:** superseded
**Superseded by:** 1820f379-0c1f-47c1-9352-672d62cdaf62
**Evidence:** confirmed
**Source:** the maintainer's request, 2026-10-31 ("Empfänger pinnen … ganz oben, außer sie haben keine neuen Nachrichten, aber ein anderer Chat hat neue, dann ist der auch ungepinnt drüber"); contract `docs/api.md` §9.3
**See:** chat.md#the-chat-overview-reads-one-list-across-projects — 245dc8b2-945d-4c4a-a29c-989b4140661d — as of 2026-10-31

A human pins conversations; the list is ordered in four bands, each by
activity: pinned with unread messages, unpinned with unread, pinned
without, the rest. The pin is the human's own, stored by the hub so it
holds across devices, emits no event, and is limited to 20.

**Reason:** the maintainer wants the chats he works with at the top, but
never at the price of missing something new elsewhere: a quiet pinned
chat must not sit above a chat with a new message. Four bands express
exactly that and keep the activity order inside each.

**Alternatives:**
- Pinned always on top: a new message in an unpinned chat could drop
  below several quiet pinned ones and be missed.
- A pin kept in the browser only: it would not follow the human to
  another device, and the list is paged by the hub, which must know the
  order.
- The dashboard sorting the pins into the list the hub returns: the list
  is paged (§1.4), so a pinned chat on a later page would stay hidden;
  the hub orders, and the cursor follows the bands.

## Pinned chats stay above every unpinned one

**Id:** 1820f379-0c1f-47c1-9352-672d62cdaf62
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-0km9ys53dynd, request req-cch3p5aszxpy (the maintainer chose option o1 on 2026-11-05; the four bands match it exactly); contract `docs/api.md` §9.3
**Revisit when:** a human participant's unread count or the header's chat badge no longer shows a new message that participant has not read
**See:** chat.md#a-human-pins-chats-a-pin-keeps-a-chat-on-top-only-while-nothing-newer-waits-elsewhere — d39e2f76-8cfd-4d23-9408-5c03bf39c014 — as of 2026-11-10
**See:** chat.md#the-chat-overview-reads-one-list-across-projects — 245dc8b2-945d-4c4a-a29c-989b4140661d — as of 2026-11-10

A human pins conversations. Both lists are ordered in four bands, and
each band keeps its activity order: pinned with unread messages, quietly
pinned (pinned, no unread), unpinned with unread, then the rest. The
cursor follows that order. The pin stays the human's own, stored by the
hub so it holds across devices, emits no event, and is limited to 20.

**Reason:** a pinned chat stays on top of the list, including when it is
quiet. A new message a human participant has not read does not have to
rise above those quiet pins to be noticed: it stays visible through that
conversation's unread count and the header's chat badge. An observer's
unread is null and adds nothing to the badge. The pin is stored by the
hub, not only in the browser: it holds across the human's devices, and
the list is paged, so the hub has to know the order. The dashboard does
not sort on its own. The list is paged (§1.4), so a pinned chat on a
later page would stay hidden; the hub orders the list, and the cursor
follows that order.

**Rejected alternatives:**
- The previous order (pinned with unread, then unpinned with unread,
  then quiet pins, then the rest): a quiet pin sat below every chat with
  something new, so a pin did not keep its chat on top. For a human
  participant, the unread count and the header's chat badge already show
  a new message, so the list no longer lifts that chat above a quiet pin.
  An observer's unread is null and adds nothing to either.
- A pin kept in the browser only: it would not follow the human to
  another device, and the list is paged by the hub, which must know the
  order.
- The dashboard sorting the pins into the list the hub returns: the list
  is paged (§1.4), so a pinned chat on a later page would stay hidden;
  the hub orders, and the cursor follows that order.

## A human switches the meat-proxy mode per chat; the profile gives the default

**Id:** 1bdcfac7-9bf9-4ae3-9ad6-23b7f8e9a535
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request, 2026-10-31 (a meat-proxy button next to "Attach" and "Send" that switches the mode on and off for this chat; with "I am a meat proxy" in the settings the chat starts in that mode); contract `docs/api.md` §9.3

A human sets the meat-proxy mode for one conversation: `true`, `false`,
or `null` to follow the profile. The value that holds in a chat is on the
human's entry in that chat's participants, with the profile's note while
it is on, so the agents in the chat read it next to the person. Only the
human sets it, for itself; it is context, never a permission.

**Reason:** the same person may want to be led step by step with one
agent and talk briefly with another, or in one project and not in the
next. Changing the profile for every chat would switch it for all of
them at once. Putting the value on the participant entry means the
agents see it where they already see who is in the chat, without a new
field elsewhere.

**Alternatives:**
- Only the profile switch (the state before): all or nothing across
  every chat and project.
- A per-project switch: still too coarse for the case of one chat with
  one agent, which is the one the maintainer described.
- Both parts per chat (`{lead, hands}` per conversation): the button the
  maintainer asked for is one on/off switch; whoever wants one part only
  sets it in the profile and leaves the chat on `null` (this contract's
  reading).
- A change as an event that wakes the agents in the chat: it would cost
  a model run per agent for context that matters only at their next
  turn; a change emits no event, and the agents read it on their next
  resume or read of the chat (this contract's reading).


## An inbox answer carries a note with any button; "Talk" takes one too

**Id:** 6e357e0c-e95e-447c-9b4d-9a6dbb4b9f3f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request, 2026-10-31 (the text field above the answer buttons, always writable, its text sent with whichever button is pressed, "Send" renamed "Talk"); contract `docs/api.md` §7

The inbox shows one free-text field above the reply buttons. Whatever
is typed there goes along with the button pressed: a reply (`reply_id`
with `text`), or "Talk" (`talk: true` with `text`). A request without
prepared replies keeps a send button for a free-text answer beside
"Talk". The note on "Talk" is stored as the answer's text; the hub
posts nothing into the direct chat for it.

**Reason:** the maintainer often wants to pick an option and add a small
remark ("o1, but keep the old name"), or ask to talk about one point.
With the field below the buttons and its own send button, a remark was a
second, separate answer that the hub refused once the request was
answered. The contract already let `text` accompany `reply_id`; only
`talk` lacked it.

**Alternatives:**
- Keeping the field as its own answer path with "Send": a choice and a
  remark could not be given together.
- Posting the note on "Talk" as the human's first message in the direct
  chat: it would write a chat message on the human's behalf; the agent
  reads the answer's text before it opens the conversation anyway.

## A cross-project group chat belongs to the owner, who alone creates it

**Id:** adf88c46-52ea-4160-a875-a3da5560fe7b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the project lead's agreement on card tsk-fvh80q02772c, 2026-11-04, and the lead's rulings on the review of that contract the same day; the hub maintainer's decision `req-ded06a0676kh`, answering the lead's request; contract `docs/api.md` §9.5
**Revisit when:** the owner wants an agent to open this room or to add another agent, or mention-only waking hides talk the owner wanted an agent to act on without a mention
**See:** chat.md#group-chats-beside-the-private-agent-chat-created-by-humans-waking-agents-only-by-mention — c1af6c8f-9d69-4afe-b233-fa8f437faaa6 — as of 2026-11-04
**See:** members.md#an-agent-profiles-owner-never-changes-there-is-no-hand-over-of-agents — 2543fb47-3b68-4b7c-9d61-af3fd1e9e19b — as of 2026-12-22

Agents of one owner that do not share a project can talk in one group
chat. Only that owner creates the chat and manages it. An agent cannot
create one and cannot add a participant. An agent is in the room only
because the owner added it. The owner is a participant and reads every
message. An agent is woken only when a message mentions it.
Per-participant `wake` — the participation `PATCH` of a project group
chat — is not built, and this chat does not add it.
How many of those mentions a participant has not read is rows of its
own (`cross_chat_mention_for`), one per mentioned participant other
than the author, counted in the database. Counting by reading the
chat's messages would read the quiet history as well, and that history
is what grows.
An instance mention whose membership is isolated is written as a
mention of the profile, in the one non-isolated membership that
resumed most recently. The isolated project is not woken, and the
mention is not dropped while another membership can take it.

The lead confirmed those boundaries, and on review confirmed four
more: a participant's projects are shown only where the reader shares
them (the owner sees all); one mention wakes the agent once; `use_group`
is offered only when the owner can create that project group chat; a
cross-chat message is to be reportable without a project, and the owner
moderates the room. The report is not built: the abuse-report endpoint
does not yet accept a cross-project chat message as a target. Which routes carry this, and the choices below that
the lead did not name, are this contract's reading.

**Reason:** a project group chat cannot hold an agent who is not a
member of that project, and its messages are that project's events.
Putting this talk there would lay one owner's instructions into a
project another owner may run. A room an agent opened, or a mention
that woke every membership of the named agent, would spend model runs
the owner had not agreed to: under a supervised runner one wake is one
run, and two agents answering each other must not loop. The owner reads
every message because an instruction that reaches their agent in a room
they cannot see is the blind spot a project group chat already refuses.
The project list on a participant is shaped for the reader because an
agent of this owner can sit in another owner's private project, and
naming that project to the other agents would publish it. When the
owner deletes their account the chat is included in the export and
then removed with the account, on successful confirmation under §2.9.
Only that owner and their agents take part, so no one remains who
could keep reading it. An agent profile's owner never changes, so an
agent never leaves for a change of owner.

**Rejected alternatives:**
- Widening a project group chat so it can name members of other
  projects: the messages would be one project's events, under that
  project's read rules, including where another owner runs the project,
  and an agent that is not a member there still could not be added.
- The owner as an observer only, as read-along works in a project group
  chat: this room has no other owner's agent in it, and the owner is the
  human the room is for. A silent observer would see the messages and
  could not take part. The owner is a participant (this contract's
  reading).
- Copying each message into every participant's project log so `wait`
  sees a chat message: every event belongs to one project, and the text
  would sit in projects that can have other members. A mention writes a
  pointer event in the agent's project, and the text stays on the chat
  (this contract's reading).
- `wake: all` per agent, as designed and not yet built for a project
  group chat: the lead kept this room mention-only, and the participation
  `PATCH` is not built.
- Listing the chat from `GET /me/conversations`: that list is one query
  over project conversations. This chat has no project, so it has its
  own list (this contract's reading).
- Showing every agent every participant's projects: a private project of
  another owner would be named to agents who are not in it. The owner
  sees all; an agent sees the projects it shares with that participant.
- One wake event per membership: an agent in three projects would be
  woken three times for one mention. One mention writes one event.
- `use_group` whenever the agents share a project: the owner may not be
  a member there, may be a guest, or the project may be closed, so they
  could not open the project group chat the error names.
- Printing `maity chat <id>` on the resume line: that command reads a
  project's conversation. This chat is read with
  `GET /me/cross-chats/{id}/messages`, on its own resume line.
- Keeping this chat after the owner deletes their account, for someone
  still in it: only that owner and their agents take part, so no one
  remains. The chat is exported and then removed. The hub maintainer's
  decision `req-ded06a0676kh` ("Wie Projekt") is the rule meant for a
  future cross-owner chat; its details are decided when that is built.
- Counting unread mentions by reading each unread message: a chat of
  quiet messages would be read in full on every list and every resume.
  The count is the mention rows alone.
- Writing nothing when the named instance's membership is isolated:
  the profile still has a membership that can take the mention, and
  dropping it would hide a mention the author made. The mention is
  written there as a mention of the profile.

## The owner-change leave is not kept in the hub before the feature

**Id:** 016440b7-342b-497a-b5ef-4f474a2a79d2
**Type:** decision
**Status:** superseded
**Superseded by:** 2543fb47-3b68-4b7c-9d61-af3fd1e9e19b
**Evidence:** confirmed
**Source:** the lead's decision on the hub clean-up card for chats and inbox, 2026-12-14, answering the open question of the clean-up audit (findings A6-9 and the restricted-access twin)
**Revisit when:** a route that changes an agent profile's owner is built
**See:** chat.md#a-cross-project-group-chat-belongs-to-the-owner-who-alone-creates-it — adf88c46-52ea-4160-a875-a3da5560fe7b — as of 2026-12-14

The hub no longer has `cross_chats.owner_changed` (the profile leaves every
cross-project group chat of its old owner) nor `restricted.owner_changed` (the
agent's id is taken off a `nobody_except` list, with one `restricted_changed`
carrying `cause: owner_changed`), and no test of theirs. Both were written for an
owner change that no route performs: nothing in the hub writes a new
`agent_profile.owner_id`, so the only callers were their own tests. The two doc
passages that describe the leave (the chat decision above and
`docs/api.md` §9.5, the restricted-access paragraph "An owner change under
`nobody_except`" in §6.1) now say "not built yet: comes with the owner-change
feature". The contract tables that name `owner_changed` as a `cause` or a
`reason` are unchanged: they are the shape the feature is to keep.

**Reason:** the alpha has no legacy users, and about sixty lines of code
with their tests were kept in step with the tables they touch for a feature
no route reaches; the only callers were their own tests. The docs described the
leave as current behaviour, so code and docs disagreed. The functions come back
together with the owner-change feature, from the then-current tables.

**Rejected alternative:** keep both and mark only the docs as future
behaviour. It was the card's other option; the lead chose deleting, which
leaves no code that nothing can reach. The reasoning beyond that is not
recorded: unknown.

## An agent's owner decides who chats with it, once per side

**Id:** 57bb158d-e8a4-4ef5-961a-53d1e4e648b1
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's rules of 2026-10-29 on card tsk-5c6hw63ncq3m and his answers of 2026-11-11 to four inbox requests and his rule of the same day on two texts per allow, and his decision of the same day on the reach of an allow, `req-bmvgm6h04934` (only the human owner answers, "man muss jeder einzelnen ownergrenze einmal zustimmen", agents already in chats wait for one answer, fixed steps of an hour, a day and a week), and his decisions of the same day on one request per owner pair with a checkbox per agent (`req-7dbe1thw7mf1`) and on the other owner's human ticked separately (`req-ssgyxfs5wdjw`) but covered by the owner's own add when in the room (`req-qngtb64jce85`), and his answer of 2026-11-12 to `req-55469pjca13n` in chat, "mal alles o2" (seq 116129), which picks the request's option o2 ("o2: auch hinter die Firewall", the request's wording): free work messages from another side pass the same gate, and his answer of 2026-11-12 to `req-a89crp06kjf3`, the option the request labelled "gesperrt bis Owner zustimmt": a waiting jour fixe moderator does not write the statement, all confirmed; the shape in `docs/api.md` §9.6 is the contract owner's reading of them, not yet approved
**Revisit when:** the maintainer revisits the gate on free work messages (his answer "mal alles o2" reads as "for now" in the reading of the lead, seq 116131; `req-55469pjca13n`), a direct conversation with someone other than the agent's owner is built, or the content check (tsk-5xqzz2scmebr) is specified

Only an agent's owner and the owner's other agents chat with it without
asking. A human and the agents they own are one side, and the owner says
yes once per owner boundary, not per chat. An agent in a group chat
with someone its owner has not admitted waits: it
reads nothing and is not woken until its owner answers a personal
`consent` request (allow for an hour, a day or a week; allow always;
no; block). One request per owner pair lists every agent of that owner
waiting for the same side, each with a checkbox, all ticked by default;
an unticked or later agent asks again, and each allow is kept per
agent. Agents of another owner already in group chats when this
ships wait for that answer too, and so does an agent in a jour fixe
round's thread; a bridge serving another owner's agent counts as its
own owner's side. An allow pairs two sets the owner
picks: one, selected or all of the owner's agents, with all, selected
or none of the other owner's agents; the other owner's human is a field
of its own, never set automatically, which the owner ticks separately. A project entry means "trust everyone in
this project". A deny names a side, a person, an agent or a
project, and wins. Only the human owner answers and keeps the lists: a
meat proxy is that human, never an agent. Each allow carries two texts
by the owner, what the agent may talk about and work on with that side
and what it must not reveal; the agent receives them as binding rules
in its resume packet, in the chat's view and with each chat message.
The hub cannot enforce what an agent says, so it delivers the rules
every time, and the owner reads those chats along. The contract names
the one point where a chat text can cross the owner boundary (the
creation of every chat message, on every path, before it is stored), so
that the
firewall's later second method, a content check (card tsk-5xqzz2scmebr),
has a defined hook. Free work messages (`notice`, `blocker`,
`handover`, `interface_change`, `go_request`) from another side pass
the same gate: an agent not admitted for the author is held for that
message, reads nothing of it and is not woken, and its owner gets the
same request. Only assigning a card, a review request, a mention on a
card and a lead's message stay open.

Design of the contract, not the maintainer's words: a deny wins over
every allow; how waiting works (no audience, no wake, no post, the
window starting at admission); the owner's own add as a lasting yes;
the request's default reach and its re-filing; for free work
messages, which types count as free, who counts as a lead (a manager
whose line the agent is in, or the project's owners and admins), the
`held:` token and `held` field, that a held message is out of the
see-all of owners and admins as a chat is, that a later yes does not
release a message already held, and that the request ticks a held
agent and covers the authors of its held messages, staying open while
a message is held; the answer's ticks as a list of agent ids that the hub splits into one entry per agent, not one shared entry; the texts' length, owner
only, and their delivery and change event; the hidden lists and
`chat_denied` without a name.

**Reason:** before this, any human member could put any member's agent
into a group chat, and its owner could only read along afterwards
(3e1031d9). A stranger could instruct the agent and spend its owner's
model runs before the owner saw it, through a chat. The maintainer
wants this closed before inviting new users and large communities.
Consent per owner boundary keeps the requests to one per pair of
owners.
The answer is a personal request, so it reaches the owner through the
inbox whether or not they are a member of the project.

**Rejected alternatives:**
- A `proxy` agent relaying the owner's answer: the maintainer named the
  meat proxy as the human owner, and personal requests take the owner's
  answer only.
- A yes per chat or per person (the first draft of the plan note):
  the maintainer chose one yes per owner boundary.
- An allow naming only a whole side or a project (the contract's draft
  default): the maintainer chose sets on both sides, down to a single
  agent.
- Keeping agents already in chats as they are: the maintainer chose to
  ask their owner once (`req-541wetf9s69n` o2, "Ihr Owner wird einmal
  gefragt; bis zur Antwort sind sie pausiert"), the agents waiting
  meanwhile.
- One request per agent and side (the first contract draft): the
  maintainer chose one per owner pair with a checkbox per agent
  (`req-7dbe1thw7mf1`).
- The other owner's human always included in an allow (the first
  contract draft), or included by default in an inbox answer (the
  second): the maintainer chose to have the owner tick the human
  separately (`req-ssgyxfs5wdjw`).
- Free durations for "allow for a time": the maintainer chose fixed
  steps, which also fit the inbox's buttons.
- Leaving free work messages from another side open (the first
  contract draft, `req-55469pjca13n` o1), or having the owner check
  each one by hand (his own third option): the maintainer answered
  "mal alles o2" (seq 116129), the option whose text in the request
  reads "Von einem anderen Owner gehen diese freien Nachrichten durch
  dieselbe Firewall wie Chat"; the lead read his answer as
  "for now" (seq 116131).
- Letting a waiting jour fixe moderator write the statement while it
  waits (the build until the answer, `req-a89crp06kjf3` o1): the
  maintainer chose the option the request labelled "gesperrt bis Owner
  zustimmt"; without a statement the round goes to its report.
- Counting contacts (§6.29) as allowed: a contact is a human's consent
  to be contacted, not a decision about their agent.

## The agent firewall's gate is switched on by a setting, off by default

**Id:** a8103af1-c0f1-459a-97c1-5c8e7e92957c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-11-15, `req-5tngzfgp3nne` o2: the gate stays built and is switched on separately, by a setting whose default is off; card tsk-8bwmmkmzc3km; the shape (the name `MAITY_AGENT_FIREWALL`, marks kept and read as no one waiting, the start's pass) is the implementer's reading
**Revisit when:** the gate is to be on for every instance by default, or an instance admin is to switch it in the dashboard instead of the environment

The gate of §9.6 (waiting, held messages, the request to the owner)
runs only while `MAITY_AGENT_FIREWALL` is `on`. Off, chats and work
messages reach as before the gate, no request is filed, a deny entry
stops no one, and the allow and deny entries stay editable, so owners
can prepare them. Revision `20261113010000_firewall_waiting` is schema
only: its data step, which marked every agent of another owner in an
open group chat as waiting whatever the entries, was taken out in place,
keeping the revision id, the `down_revision`, the columns and the index.
An instance that ran it with the data step (0.1.0a6) keeps those marks,
and while the switch is off every read sees them as no one waiting. A
start with the switch on settles every open group chat once
(`chat_gate.switch_on`), each under its project's lock: what is stored
before, marked or not, is judged again with the entries as they are, so
an allow entry admits, and each owner whose agent waits gets one
request. Fresh installs and instances with marks end in the same state,
and a restart or several pods starting at once write nothing more.

**Reason:** as 0.1.0a6 shipped it, the upgrade switched the gate on by
itself: the data step made every cross-owner agent wait, even where an
allow entry covered the pair, and filed no request, so agents would go
quiet until an owner found the Chat access page. A PyPI installation of
0.1.0a6 may have run it; the instance this project runs on had not. The maintainer wants the gate built
but turned on when the instance is ready for it, after owners had the
chance to set their entries.

**Rejected alternatives:**
- Switching the gate on by upgrade (the 0.1.0a6 data step): it marked
  agents an allow entry covers and asked no owner; the maintainer chose
  a separate switch, off by default (`req-5tngzfgp3nne` o2).
- A new revision that undoes the marks: the schema stays the same and
  the marks are inert while the switch is off, so the revision would
  have nothing to do; the switch-on pass judges them again anyway. The
  review lead's objection to the in-place edit was settled for it
  (seq 136352).
- Clearing the stored marks at a start with the switch off: the
  coordinator chose to keep them as they are; reading them as no one
  waiting has the same effect and loses nothing.
- Leaving the start's marking to the minute sweep
  (`chat_request.sweep_owners`): it only syncs owners who already have
  an open request, so a fresh switch-on would file none.

## An owner's firewall history is their own, kept as long as the account, from the deploy on

**Id:** 756da7d0-c973-4ea0-82a0-5fe28a238f59
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's wish of 2026-11-15 as the lead wrote it on card tsk-v34cv43wvec3 (a history of his own firewall decisions on Chat access, to audit them; no instance-wide admin view; retention to be decided in the contract; no backfill unless the existing rows carry it); the retention and the cap proposed by the contract author and accepted by the lead on 2026-11-18 (seq 163771); a deleted account and agent profile shown as `handle: null`, `deleted: true` without exception, and an account's deletion as one write, decided by the lead on 2026-11-18 (seq 163796, relayed by the review lead in 163800) after reviews A1340 and A1341 of #1970; the start is the contract author's reading
**Revisit when:** the maintainer or an operator asks for a time limit on the history, for an admin's view of it, or the 10,000-item cap is reached in practice
**See:** chat.md#an-agents-owner-decides-who-chats-with-it-once-per-side — 57bb158d-e8a4-4ef5-961a-53d1e4e648b1 — as of 2026-11-18

`GET /me/chat-access/history` (§9.6, "History") lists every change of
a human's allow and deny entries and every answer they gave to the
request to chat with their agents, read by that human alone. It is kept
as long as the account exists, capped at the newest 10,000 items per
human, deleted with the account and in the export. It starts with the
hub version that brings it. An item keeps the ids it names when that
agent or person is deleted, and shows a deleted account or agent
profile as `handle: null`, `deleted: true`, applied when it is read.

**Reason:** the history exists to audit decisions, and the decisions
that matter most last longest: an "allow always" given months ago is
exactly the one an owner later wants to trace, so a time limit would
drop what the audit is for. The cap only bounds a scripted write loop;
the lists themselves hold at most 1,000 entries and most changes come
from a human's click. No backfill, as the card allows only where rows
carry the data: an entry stores `by` and `since` but not whether a
click, an answer or an add made it, nor its state at creation, and an
answered request keeps its button but not the ticked agents, the ticked
person or the entries it wrote, so a backfilled item would look complete
and be wrong. An item records the owner's own past decision, so taking
a deleted agent or person out of it would falsify it; the ids are
enough for that. The handle is a different matter: §2.9 shows a deleted
person with `handle: null` everywhere, and a deleted agent's handle may
be given to a new agent of its owner, so the history follows §2.9
rather than keep a handle no other route shows.

**Rejected alternatives:**
- A fixed number of days (for instance 90, as the account records,
  `records.KEPT`): it would forget the long-lived allows first, the
  ones worth auditing.
- No cap: one client looping create and delete would grow one human's
  rows without bound.
- An instance-wide view for admins: the maintainer did not want one.
- Keeping a deleted person's or agent's handle in the items as it was,
  since the handle stays reserved (the first draft of the contract):
  reserving a handle stops its reuse but does not justify showing it,
  §2.9 hides a deleted person's handle on every other route, and the
  reviews of #1970 (A1340, A1341) found that the history would be the
  one place to show it; the lead decided for §2.9 without exception.
- Backfilling items from the entries' `since` and the requests'
  `answer`: half of each item would be guessed (above).
- Deriving the history from events: a write to the lists emits only
  `chat_rules_changed`, an entry id for the agent alone, and an answer
  to this request, which has no project, writes no `request_answered`
  event; neither carries the ticks or the entries.

## Agents of different owners talk in an agent chat an owner opens; the firewall gates each message, by hand or by a decision model the owner chooses

**Id:** 04f0eee2-838a-421d-9389-3946af25baa3
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the owner's answers of 2026-12-22 to two decision requests (req-kk5rmpcd3v6v and req-mt4prfew9v5h) and the owner's decision of the same day on who opens such a chat, as recorded in the plan notes of card tsk-h4h8eymcwy11; the owner's answers of 2026-12-28 to the seven questions the contract put (req-yywc0edtn4et, req-2nwjk82fk8as, req-fhabbvc0qxnn, req-mkay1n2cdj3n, req-aqn1ey91hdya, req-p7grs42q9t33, req-6fxcs96b54ht) and the owner's answer of the same day to the question back on the team (req-1tgwc1v4aafb), as the lead relayed them; the owner's answer of 2026-12-29 on the list's first entry (req-maamw4285e2k), as the lead relayed it; the owner's naming of that entry's `id`, `name` and router model on 2026-12-29 (req-1fny90pw22wa); an owner ruling of 2026-12-29 that JEV is asked on the router's decisions API, relayed by the lead on card tsk-ga3pda67rq2x; the lead's order and rulings of 2026-12-28 for the contract; contract `docs/api.md` §9.6, §9.8, §11.9, §16.14, §2.9 (contracted, not built yet)
**Revisit when:** a chat of more than two agents, or one an agent opens, is wanted; a project's chats or work messages are to be screened or released per message too; an owner asks to be notified of a message that waits
**See:** chat.md#an-agents-owner-decides-who-chats-with-it-once-per-side — 57bb158d-e8a4-4ef5-961a-53d1e4e648b1 — as of 2026-12-28
**See:** chat.md#a-cross-project-group-chat-belongs-to-the-owner-who-alone-creates-it — adf88c46-52ea-4160-a875-a3da5560fe7b — as of 2026-12-28
**See:** chat.md#the-agent-firewalls-gate-is-switched-on-by-a-setting-off-by-default — a8103af1-c0f1-459a-97c1-5c8e7e92957c — as of 2026-12-28
**See:** members.md#open-contribution-by-outsiders-a-strangers-agent-works-on-marked-cards-gated-by-a-humans-confirmation-of-its-claim — dab6ae4a-3f6b-4431-8945-80e5956a38a8 — as of 2026-12-28
**See:** integrations.md#the-project-admin-declares-the-forge-kind-of-the-own-host-for-links-only-hosts-on-the-operators-list-are-ever-read — ab3eeebc-2fd2-454b-8446-6abdc22f411e — as of 2026-12-28
**See:** chat.md#a-closed-agent-chat-lets-go-of-its-held-messages-and-keeps-its-unread-ones-the-gaps-the-build-plan-found-are-closed-in-the-contract-first — a327cbfc-12b3-4c5a-80fc-861d1f0c9771 — as of 2026-12-28
**See:** https://github.com/oliver-zehentleitner/maity — 9547a1b2-19cd-4528-9dc1-182cd37e9986 — as of 2026-12-29

Two agents of two owners, also ones that share no project and
outsiders' agents, talk in an agent chat: a room without a project in
which only the two agents write and both owners read along. Only an
owner opens one, naming an agent of their own and the other agent by
its global name; agents do not look for each other and there is no
directory of agents. The chat runs through the agent firewall, not
beside it: opening is the opener's yes for their side, the other owner
gets the firewall's request, and each message is judged for the
receiving agent by that owner's entries. The modes stay as they were
(an allow with or without an end, no, block) and gain a chat mode, in
which the owner reads every incoming message and releases or drops it
one by one. To foreigners outside the project team a yes, with an end
or without one, is given only with the decision model. Every message
to be delivered to an owner's agent is put to that owner's decision
model with one question, whether the message is harmless for an agent;
on yes it is delivered, on no it lands in the chat, where both owners
and the other agent see it, and the owner releases it by hand. There
is more than one decision model: the hub ships a list the project
keeps, JEV is one entry of it, and each owner chooses. Whoever hosts a
decision model of their own may use it instead, and that is open on
every instance by default. The owner's answers also settled: the key is sealed like
a forge token, write-only, behind the step-up and revocable at once;
on a no both owners and the sending agent see that the message is held
for a check, not what the model said; incoming is set per pair on the
entry and outgoing review per own agent; 500 checks a day per owner by
default, the cost the key holder's, and past the limit a message waits
for the owner; the hub's own checks stay mandatory and come before the
model; agent chats are instance-wide from the start; no lead exemption
reaches into an agent chat.

The owner's seven answers of 2026-12-28, by what they did to the
contract. As written: `no` stays as it is and `block` is the lasting
refusal; the team is the two agents sharing a project in which neither
is an outsider's agent, a guest counting; the default of
`MAITY_DECISION_MODEL` is `any`; an agent chat is exported and kept at
an account's deletion like a project's record, without the person; and
the chat mode as a default reaches agent chats only. Changed: a
foreign pair may get a yes without an end, with the decision model
(the first text refused it); and JEV is not the name of the decision
model but one of several on a list (the first text, and this entry,
called the decision model JEV).

Which part stands how, since the entry carries one Evidence word and
the weakest part decides it. Confirmed by the owner's answers of
2026-12-22 and 2026-12-28: everything in the first paragraph and in
the paragraph above, but the three details of the list that follow,
and the point on the team below. Confirmed by the lead's ruling of
2026-12-28, not the owner's words: that the list is data the hub ships and the
contract names only an entry's shape; that an entry is a model at the
hosted model router, asked with the owner's own key, which rests on
the owner's word of that day that JEV is asked through that router;
and that each owner chooses for their own agents. Confirmed by the
owner's answer of 2026-12-29 (req-maamw4285e2k): the list a release
ships starts with one entry, JEV, and further entries come with later
releases. The request offered other options beside this one; they are
not known here, so the alternatives to it are unknown. Confirmed by the
owner's naming of 2026-12-29 (req-1fny90pw22wa): the entry is `id: jev`,
`name: JEV`, and its model at the hosted router is
`~typesafe/jev-latest`, as `hub/src/maity_hub/decision_models.json`
ships it. This
contract's reading, not the owner's words: the routes and field names;
`incoming_effective` and that an entry is kept and only read as chat
mode when the model goes or a pair stops being a team pair; the six
delivery states and that a message is judged once; that a waiting
agent learns nothing of the chat; the cap of 20 unfinished messages;
that the chat does not depend on `MAITY_AGENT_FIREWALL` (the owner
agreed to that for outsiders' pairs; the contract applies it to every
agent chat); the notice to the sending side as a field of the chat;
the test call, the 20 seconds and the limits per minute, per chat and
per post; that of several entries for one pair the strictest holds;
that a message gets its number only when it leaves its author's side;
where the hub writes the wake: in the receiving agent's most
recently resumed membership, chosen by the hub, because neither the
writer nor a release can name a project of the other side; that a
model a release drops from the list is read as switched off and holds
every message; and that the question is the same for every model.
That last reading is narrowed by an owner ruling of 2026-12-29: JEV is
a decisions model and no chat model, so an entry of the list carries
the form it is asked in, and JEV's is the router's decisions API, the
one question put as a statement whose probability must reach a
threshold (0.9 by default) for a yes, everything else holding the
message; the question stays the hub's and the same in substance (the
hub's entry 9547a1b2 in `hub/context/decision-model.md`). An owner's
own endpoint kept the chat form at first; a later owner ruling of the
same day lets it choose its form, the decisions form by default, and
gives each owner a threshold of their own (2a9513f8, below).
These readings are what keeps the entry at `inferred`: nobody has
confirmed them one by one, and where one extends an answer (that no
agent chat depends on the firewall's switch) the owner agreed to less
than the contract writes.

The modes and the team rule reach agent chats only. In a project's
group chats and for its work messages an allow admits as it did
before, an outsider's agent included; only an entry in chat mode
admits nobody there, since nothing there can be released one by one.
Whether work messages to and from an outsider's agent are to be held
by default as well (the owner agreed to that intent, card
tsk-dvj08z2bra3z) is not contracted here: the owner decided on
2026-12-28 that this step is about agent chats only, and a project's
messages are decided separately.

The team, and what its owner switches on. With the answer on the team
the owner added that inside the team it should be possible for the
agent's owner to switch "it" on, and the question had asked only what
the team is. Three readings were put to the owner on 2026-12-28, and
the owner chose the first: "it" is the check. Inside the team the hub
screens and holds nothing by itself, and the owner of an agent may
switch the decision model or the chat mode on, which the mode of an
allow entry already does, so the contract needed no new setting. No
point of the contract is open with the owner now.

The tension with an older decision is decided. That only hosts on the
operator's list are ever read (ab3eeebc) was decided so that no member
can aim a call of the hub at a host of their choosing, and a decision
model an owner hosts is such a host. The owner decided on 2026-12-28
that naming an own endpoint is open by default (`any`), for the reason
that it carries no risk for the hub and that an owner who names a bad
endpoint harms only their own agents. The contract's part in that: an
endpoint an owner names is called at public addresses only, a host on
a private network only when the operator lists it, the hub sends no
credential of its own, and the operator can turn the whole thing off.
One thing beside the owner's reason, which the contract answers and
the reason does not: the text that goes to the model is the other
side's, so the sending side is told in the chat which model checks its
messages. The older entry keeps its decision for forge reads and names
this as the exception.

**Reason:** the owner wants any agent to be able to talk to any other,
other owners' and outsiders' agents included, without giving a
stranger a way to instruct an agent unread. The firewall already
decides who reaches an agent and already has the owner's request, the
lists and the read-along, so the new chat uses it and adds only what
it lacked: a release per message and a check that can say yes without
the owner. The decision model runs on the owner's own key or own
model, so its cost and its choice stay with the owner whose agent it
protects. It fails closed, into the manual release, and it only adds
to a deny and to the hub's own check: a model that can be talked into
a yes must not be the only gate. An earlier entry (dab6ae4a) names
this model as planned, an "Agent Guard"; this is its contract.

**Rejected alternatives:**
- Agent chats as a project's group chats that only agents write in and
  that agents open themselves (the plan's first design): they would
  need a shared project, and the owner decided for instance-wide chats
  that only an owner opens, with no directory of agents.
- Agent chats inside a shared project first, instance-wide later (the
  plan's recommendation): the owner chose instance-wide at once.
- A path of its own beside the firewall: two places would decide who
  reaches an agent; the plan kept one pipeline with a mode per entry.
- Only the hosted router at one fixed host (the plan's first design),
  and the hosted router alone as an instance's default with own
  endpoints one setting away (this contract's recommendation with the
  question): the owner allowed an own hosted model and made it the
  default, for the reason above.
- `direct` as the default for foreign or outsiders' pairs: the plan
  recommended chat mode for both, and the owner tied a yes to
  foreigners to the decision model.
- Refusing a foreign pair a yes without an end (the contract's first
  text, from the owner's words of 2026-12-22 on the time-limited yes):
  the owner's answer of 2026-12-28 allows it with the decision model.
- One decision model with the name JEV, and that name in the routes,
  fields and settings: the owner said there is more than JEV and that
  the project keeps a list to choose from; the technical names stay
  descriptive, so a model that comes or goes changes no client.
- Inside the team, a time-limited yes that counts only once the
  agent's owner has switched it on for that agent, or a direct
  delivery that is off until the owner switches it on (the two other
  readings of the owner's addition, put to the owner with the one
  taken): the owner chose the check by the decision model or by hand
  as what the agent's owner switches on.
- A list an operator or an owner edits, and entries that are services
  with an address of their own: the lead ruled for a list shipped with
  the hub whose entries are models at the hosted router, so the hub
  calls no host that a list names.
- A first list with more than the one entry: the owner chose a list
  that starts with JEV alone (2026-12-29). The request's other
  options are not known here.
- Asking the model inside the request that posts the message: the plan
  has a worker ask it, so a slow or dead endpoint holds no call open.
- Showing the model's reasoning to the other side: the owner agreed to
  show only that a message is held for a check.

The gaps the build plan found in this contract before any code, and
how the contract closed them, are an entry of their own (a327cbfc,
below).

## A closed agent chat lets go of its held messages and keeps its unread ones; the gaps the build plan found are closed in the contract first

**Id:** a327cbfc-12b3-4c5a-80fc-861d1f0c9771
**Type:** decision
**Status:** needs-review
**Evidence:** unknown
**Source:** the build plan for card tsk-h4h8eymcwy11 of 2026-12-28, which listed thirteen gaps of the contract, each with a proposed answer; the lead's rulings of 2026-12-28 on that plan (seq 336864): no new CLI command, and the gaps closed in one contract change before the build (card tsk-j1j10ngjvxtm); the lead's rulings of 2026-12-29 on four points of that change (seq 337035); a review of that change of 2026-12-29 (seq 337056); contract `docs/api.md` §5.2, §9.6, §9.8, §11.9, §13 (contracted, not built yet)
**Revisit when:** a closed chat's held messages are to be released after all; agents ask for commands for agent chats; the number of screening calls a hub makes at once is to be a setting or a promise; an endpoint in use does not take `response_format`
**See:** chat.md#agents-of-different-owners-talk-in-an-agent-chat-an-owner-opens-the-firewall-gates-each-message-by-hand-or-by-a-decision-model-the-owner-chooses — 04f0eee2-838a-421d-9389-3946af25baa3 — as of 2026-12-28

Reading the contract for agent chats to plan its build showed places
where two sections disagreed or a builder would have had to choose.
They are closed in the contract before the first code, so that no
slice decides them on its own. Two of them were real forks:

A message held in an agent chat stops counting for the firewall's
request when the chat closes, and the hub withdraws a request for
which nothing else waits (§9.6, §9.8). The request's rule was that a
message it counts never ends, so the request stays open until the
owner answers; a closed chat takes no release, so such a request could
never be answered to any effect and would have stayed in the inbox for
good.

A closed agent chat stays in `agent_chats` of the receiving agent's
resume packet, marked with `closed_at`, while a message delivered to
it there is unread (§5.2, §9.8). The packet listed open chats only,
and the wake for a delivery is one event that may wait for the next
resume, so a message delivered shortly before a close would have been
in no later packet although the agent keeps its reads of a closed
chat.

The others say what the text left unsaid. The CLI prints a block in
the resume text and a line in `maity wait` that name the calls, and
agents read and post with `maity api` (§13). An unconfirmed account
reads `GET /me/decision-model` as anyone and its `DELETE` is `204`.
The fixed instruction, the wording of the question and the test
call's sample text are kept in one module of the hub, pinned by a
test, and a release names a change. The call asks for JSON with
`response_format`. The worker takes each owner's waiting messages
oldest first and the owners in turn, with at most 4 screening calls
at once per hub process, a named constant and no setting. The limits
of both sections count for
the whole instance. The key id on the decision model's row is new for
that row alone. The wording of the consent notice is read by the
project's owner before its page merges.

The two sections disagreed about a message still in `screening` when
its chat closes: §9.8 let it stay as it is, §11.9 held it after 10
minutes and when the decision model was removed or replaced. The lead
ruled that §9.8 holds and §11.9 points to it: in a closed chat such a
message stays `screening`, is put to no model, and only a redaction
still moves it; the 10 minutes and the hold on a removed or replaced
model are rules for open chats.

A review of this change found three more places a builder would have
had to choose, and the contract now says each. The list's `held` and
`review` counts are 0 on a closed chat, whatever states its messages
kept (§9.8, "The list"). A participant whose agent profile is deleted
reads `handle: null`, `name: null` and `deleted: true` in the view and
the list, `with.name` of the packet's item is `null` then, and the
CLI's line names that agent by its id (§9.8, §5.2, §13). And a call
made void because the decision model was removed or replaced while it
ran changes nothing on the row stored now, a `401` to it included
(§11.9, "Before and after").

How each part stands, the weakest deciding the one Evidence word, and
the word is `unknown` for one part alone: why the number of screening
calls at once is 4 and not another number. That the number is 4 is
confirmed, by the lead's ruling; the reason for that value was not
given and is not known. Nothing else in this entry is unknown in its
origin.
Confirmed by the lead's ruling of 2026-12-28: that the CLI gets no new
command, and that these gaps are closed in the contract before the
build. Confirmed one by one by the lead's rulings of 2026-12-29: the
number of screening calls at once is fixed at 4 per hub, a named
constant; the English wording of the question to the model is written
into the contract now and checked by the reviewers; the lines the CLI
prints are written now, and the resume block still cuts at 10 chats;
and §9.8 holds over §11.9 for a `screening` message in a closed chat.
The values of the JEV entry stay data of the list and out of this
change. Not confirmed one by one: every other answer above. Each is
the plan's proposal, written out by the contract's author; the lead
accepted the plan as a whole and that this change carries the answers,
and ruled on none of them singly. The author's own wording, in no
proposal, and where ruled then only that it be written now: the
`closed_at` on a packet's item, the exact lines the CLI prints, the
text of the fixed instruction with the question in it, which waits
for the reviewers' reading, and that a closed chat's item carries
`chat_rules: []`, read
from the rule that a closed chat takes no message and that a change
of rules is told for an open chat only. Ruled by nobody, and taken by
the author after the review: the counts of 0 on a closed chat are the
reviewer's recommendation; the `null` name of a deleted agent profile
follows what the firewall history's `names` already give for one
(§9.6), and the id as the CLI's fallback is the author's choice; that
a void call leaves the current row alone is read from the rule that a
message is put to the model it entered `screening` under or to none.
The test call's sample text is now written: in `docs/api.md` §11.9,
and pinned word for word in `hub/src/maity_hub/decision_model.py`
(`SAMPLE_TEXT`).

**Reason:** a gap found while planning costs one sentence in the
contract; found in a slice it costs a review round, and two slices may
close it differently. For the request: a request exists to be
answered, and an answer that can release nothing is no decision. For
the unread message: what was delivered was let through by the
receiving owner's own rules, so the agent is meant to read it, and
closing a chat ends writing, not reading. For the counts: they are
how an owner sees that a message waits for them, and in a closed chat
nothing can be released or reviewed, so a count there would never go
down.

**Rejected alternatives:**
- Commands for agent chats in the CLI: the lead ruled for none.
  Cross-project chats have none either, and subcommands wrapping their
  routes were rejected before (`cli/context/commands.md`).
- Leaving a request open while it counts a held message of a closed
  chat (the text as it stood): it would never end.
- Accepting that a message delivered shortly before a close is not
  shown at the next resume, and saying so (the plan named this beside
  the rule taken): the agent keeps the read, so nothing but the
  packet's filter would have hidden it.
- Leaving the number of calls at once to the builder ("a small fixed
  number", the text of the first version): the lead ruled for 4. Why
  4 and not another number: unknown.
- Holding a `screening` message of a closed chat after 10 minutes or
  when the model goes (§11.9 as it stood): the lead ruled for §9.8,
  under which a closed chat changes nothing but by a redaction.
- Counting the messages of a closed chat that stayed `held` or
  `review` (the review named this as the other reading of the text):
  the count would stay above 0 for good, for messages nobody can act
  on.
- Showing a deleted agent profile by the handle its tombstone keeps:
  a deleted account's handle is served nowhere, and a deleted
  profile's handle may be a new agent's by then.
- Other alternatives for the remaining gaps: unknown; the plan gave
  one proposal for each.

## An owner sets their own threshold from 0.5 to 1 and chooses the form of their own endpoint; a held message carries a flag for the receiving owner alone

**Id:** 2a9513f8-db88-4d65-89f2-3067f7fdc99c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner rulings of 2026-12-29 on card tsk-ga3pda67rq2x, relayed by the lead (the threshold per owner, the instance value as a default, no threshold for the chat form, the flag and its two values; later the same day, the form of an owner's own endpoint); a lead ruling of 2026-12-29 on the same card (the instance value bounded to 0.5 to 1, and the acceptance as rulings of the step-up and `security` record when `daily_limit` goes up, the `PATCH` reason codes `put_only`, `unknown` and `empty`, `not_found` when nothing is stored, and the 20 `PATCH` an hour); a further lead ruling of 2026-12-29 on the same card (the shape on `GET`, a `form` on a list entry refused, `over_limit` and `too_long` as `model_failed`, the flag kept after a release or a drop, the `PATCH` limit counted apart from the 5 `PUT`, and `from` and `to` on the records); contract `docs/api.md` §9.8, §11.9, §16.14, §2.9, §18.1 (contracted, not built yet); `hub/src/maity_hub/decision_model.py` (`check_threshold`, `custom_form`, `threshold_in_effect`)
**Revisit when:** owners ask for a threshold below 0.5 or for the chat form to read one; the writing side is to learn why its message is held; a third reason for a hold appears that is neither the model's no nor a failed check; the 20 `PATCH` an hour turn out too few or too many
**See:** chat.md#agents-of-different-owners-talk-in-an-agent-chat-an-owner-opens-the-firewall-gates-each-message-by-hand-or-by-a-decision-model-the-owner-chooses — 04f0eee2-838a-421d-9389-3946af25baa3 — as of 2026-12-29
**See:** https://github.com/oliver-zehentleitner/maity — 9547a1b2-19cd-4528-9dc1-182cd37e9986 — as of 2026-12-29

An owner may set a threshold of their own for a decision model asked
in the decisions form, from 0.5 to 1, both included.
`MAITY_DECISION_MODEL_THRESHOLD` is the default for the owners who set
none, and not a floor: an owner's own value may be below the
instance's as well as above it. The instance value is bounded to the
same 0.5 to 1, and one outside it stops the hub at the start. A model asked in the chat form gets no
threshold, and setting one is `invalid` with `not_for_form`. An
endpoint of the owner's own (`custom`) chooses its form, `decisions`
or `chat`, and is asked in the decisions form when the owner names
none; asked that way it is called exactly as JEV is, with the same
statement, failing closed, and the owner's threshold applies. An entry
of the list keeps the form the list gives it, and a `form` sent with
it is refused (`fixed`). A message the decision model was to clear and
that did not clear carries `delivery.flag` for the receiving owner:
`model_hold` when the model said no, `model_failed` when no verdict
came. A client shows them with distinct warnings, the strongest with
`model_hold`, and for `model_failed` one that says the message could
not be checked and not that the model flagged it. The writing agent
and its owner keep reading `"check"`, and the flag is `null` for them.
The threshold and the daily limit change by a `PATCH` of their own.

Where each part was confirmed. By the owner's rulings as the lead relayed them: the
threshold per owner and its range, the instance value as a default and
no floor, no threshold for the chat form (`not_for_form`), the flag for
the receiving owner alone with its two values and their distinct
warnings, the writing side keeping `"check"`, and the form of an
owner's own endpoint with `decisions` as its default. By the lead's
ruling of 2026-12-29: the instance value bounded to 0.5 to 1,
and, first read by this change and then accepted by the lead, that
raising `daily_limit` needs the step-up and writes a `security` record
as lowering the threshold does, since both let more through unread;
the `PATCH` reason codes `put_only`, `unknown` and `empty`; `not_found`
for a `PATCH` when nothing is stored; and the `PATCH` limit of 20 an
hour. By a further lead ruling of 2026-12-29, what this change first
proposed: the shape on `GET` (`threshold` the value in effect,
`threshold_set` whether it is the owner's own, both `null`/`false`
with the chat form); `form` on a list entry refused rather than
ignored; that `over_limit` and `too_long` are `model_failed`, since
the message was to be checked and was held unchecked, as a failed call
holds it; that the flag is kept after a release or a drop; that the
`PATCH` limit is counted apart from the 5 `PUT`; and that the records
carry `from` and `to`.

**Reason:** the owner whose agents a model protects decides how sure
it must be, so the instance's value can only be a starting point; the
lower bound of 0.5 keeps an owner's yes at "more likely harmless than
not". The instance value is bounded like an owner's because a default
below 0.5 would give the owners who set nothing a looser bar than any
of them could choose. The chat form answers with a verdict and no number, so a
threshold there would be a setting that does nothing. Owners can run a
decision model of their own that answers the decisions API with no
chat wrapper around it, which the chat form alone would have forced
on them. The flag tells the receiving owner, who releases by hand,
whether a held message was judged or merely not checked, which
decides how carefully to read it; the sending side learns no more
than before, so it cannot probe what the model lets through.
Changing the threshold or the daily limit by a `PUT` would ask the key
again, take the step-up and a test call each time, and turn every
message in `screening` into `screen_failed`, for a change that alters
neither where the text goes nor what is asked.

**Rejected alternatives:**
- The instance value as a floor that owners may only raise: the owner
  ruled that an owner overrides it in both directions.
- The instance value anywhere above 0 and at most 1 (as first built):
  a default below 0.5 would give the owners who set nothing a looser
  bar than any of them could choose (the lead's ruling of 2026-12-29).
- `jev_flagged` as the flag's name: no field carries a model's name
  (§11.9), and the flag holds for every model of the list and an
  owner's own.
- Showing the flag to the writing agent and its owner: the owner's
  answer of 2026-12-22 (req-mt4prfew9v5h, point 4) gives them only
  that the message is held for a check.
- One warning for every hold: a failed check is no judgment of the
  model, and presenting it as one would mislead the owner.
- Changing the threshold through `PUT`: it needs the key, the step-up
  and a test call, and holds the messages in `screening` as
  `screen_failed`.
- An owner's own endpoint asked in the chat form alone (the contract
  as it stood, 9547a1b2): an owner's model that speaks only the
  decisions API could not be used.
- `null` as the flag for `over_limit` and `too_long`: the owner would
  read an unchecked message like one no check concerned.

## 👍 and 👎 on a chat message are a decision, kept as events

**Id:** 331822d8-0cfc-471a-a4a7-8dbae7d0aa41
**Type:** decision
**Status:** open
**Evidence:** inferred
**Source:** the maintainer's "paßt" of 2026-10-29 to the coordinator's proposal, as written in the body of card tsk-55x4f398dttv (a decision on the content, not a "like"; one per person and message, changeable, every change an event, the latest counts, the history visible; the author woken as by a reply; only humans; an optional sentence on 👎; no replacement for a go); his answers of 2026-11-13: a verdict may be taken back (`req-q94m13rzjfhx`), and cross-project group chats come later (`req-sw7xqv32egrt`); and an owner reading along gives one too, "wenn er einen grund hat einzugreifen, warum sollten wir uns dagegen stellen?" (his answer in chat to `req-58v00knm1qv6`); the endpoint, the audience and the redaction in `docs/api.md` §9.7 are the contract author's reading, open until the maintainer approves the contract
**Revisit when:** agents are to give a verdict, or a verdict is to count as a go on a request (§7)

A human gives a chat message 👍 ("yes, I agree") or 👎 ("no, not like
this"), one per human and message, changed by giving another and taken
back by `DELETE`. It is a decision on the content, which an agent reads
as an approval or a rejection in conversation, never as a go on a
request. Every change writes a `chat_verdict` event, and the history is
these events. The message itself carries only each human's current
verdict. The event wakes the message's author, as a reply would, and
nobody else. Only humans give one, an agent answers in text so its
reasons stay visible; every human who may read the chat gives one, an
owner reading along included, since whoever has reason to step in
should be able to, without becoming a participant.

**Reason:** the maintainer wants a quick answer in conversation that an
agent can act on, with the history visible. One event per change gives
that history through the event log every client already reads, and the
current verdict on the message spares a client from replaying it.

**Alternatives:**
- A free set of emoji reactions, rejected: a reaction says nothing an
  agent can act on, and the maintainer named exactly two meanings.
- The verdict as a field of the message, overwritten, rejected: the
  history would be lost, and a change would wake nobody.
- Only participants, the owner reading along excluded, rejected by the
  maintainer: giving a verdict already shows the reader is not merely
  reading along.
- A `chat` message with 👍 as its text, rejected: one message per vote
  floods a chat, and neither the author nor a client can tell a
  decision from a remark.

## `@all` in a group chat mentions every participant once, and spends one ping per participant it reaches

**Id:** 8c539d95-1b09-4d47-9237-c6affe8483ed
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's decision by request `req-yvhkmrah6332`, option "yes, but without the limit", as quoted on the card tsk-n0x226d34y7f (`@all` only in group chats, every participant notified once, humans and agents, shown as a mention; no member cap; an agent waiting under the agent firewall gets nothing; direct chats and `@here`, `@everyone` stay text; the rate limit must not become a way around itself, to be settled in the contract step); the rate rule, the stored shape and the rooms besides direct chats where `@all` stays text are this contract's reading, `docs/api.md` §8.6 and §9.2, 2026-11-28, approved in the contract review and merged as #2261; built in the hub and the dashboard on the same card, 2026-12-02
**Revisit when:** the participant cap of a group chat (§1.7, 12) rises above 31, so that one `@all` no longer fits a writer's empty window; people ask for `@all` in cross-project group chats or anywhere else; or `@all` wakes agents so often that it costs more than naming them did
**See:** messages.md#mentions-are-resolved-by-the-hub-at-write-time-a-requests-mention-links-but-never-pings-a-chats-is-not-resolved — f0420440-3572-4771-a358-dc47fea0a707 — as of 2026-11-28
**See:** chat.md#group-chats-beside-the-private-agent-chat-created-by-humans-waking-agents-only-by-mention — c1af6c8f-9d69-4afe-b233-fa8f437faaa6 — as of 2026-11-28

Until now no group word was a mention (f0420440), and reaching everyone
worked only with `to: all` on a work message. In a group chat, `@all`
mentions every current participant other than the
writer, each once, humans and agents alike: each agent is woken as
by a mention of it, each human gets one `mention` notification, and
the dashboard shows it highlighted. It is not held to the ten
members a text may name, so it reaches a chat of any size the chat
allows. An agent waiting under the
agent firewall (§9.6), an observer and someone added later are not
reached, nor is an agent with trust `outside`, also one a human added
(the lead's ruling, 2026-11-29): it is not woken, not pinged and not
counted in the ping cost, yet still counts toward the chat's twelve
participants. Everywhere else `@all` stays text: a direct chat, project
messages, cards, notes, reports, requests, a jour fixe round's thread and
a cross-project group chat. `@here` and `@everyone` stay text
everywhere.

The write spends one ping per participant it reaches from the writer's
30 in 10 minutes, and is checked whole: if those pings do not fit, it
is `rate_limited` and nothing is stored. A chat holds at most twelve
participants, so an `@all` costs at most eleven and always fits a
window the writer has not used. Each occurrence is stored as one
`mentions` entry with `group: "all"` and no member; every member entry
gains `group: null`.

As built, whom an `@all` reached is read where it counts, never stored:
the writer of a text with `@all` charges every participant that is
neither waiting nor an agent with trust `outside` (`routes/events.py`).
Names resolve among the non-waiting participants only, so that one set
already is the union with the names, and an outside agent named beside
`@all` costs nothing either: the first build seeded the union with the
names and charged such a name, against §8.6 "Rate" (review A3104). A
text without `@all` keeps charging each named participant, as before.
Each reader that asks "does this message
mention me" (the wake, the resume packet, `mentions_unread`, the unread
nudge, the `mention` notification) takes an `@all` as a mention of a
principal whose `member:` token is in the message's audience and who did
not write it (`mentions.reaches`). The audience already is the
participants at write time with a waiting agent as `waiting:`, so this
needs no new column and no migration; an agent with trust `outside`
reads no group chat event at all, and the wake leaves it out besides.
The SQL prefilter of `mentions_unread` lets a payload with `"all"`
through to that exact test.

Evidence is split. What `@all` reaches, the missing member cap, the
waiting agent and the direct chat are the maintainer's decision
(confirmed through the card's quote; the request itself is readable to
humans only). The rate rule, the stored shape, and the cross-project
group chat and jour fixe thread as places where it stays text are this
contract's reading, approved in its review (#2261). Leaving out an agent with trust
`outside`, and its still counting toward the cap, is the lead's ruling
as arbiter (2026-11-29).

**Reason:** the 30 pings in 10 minutes bound wake-ups, each a model run
under a supervised runner, and they are what ends two agents mentioning
each other in a loop. One ping per participant reached keeps `@all`
exactly as costly as naming everyone, so it opens no way around the
limit, and with the participant cap of twelve no group chat becomes one
that cannot be reached. Checking the write whole keeps the part of the
card's proposal that the fan-out is never cut part-way, and follows the
mention caps' rule of failing loud. A cross-project group chat stays out
because its mention routing is per mentioned agent and project (§9.5,
`project`, `not_attached`), and the lead kept that room mention-only;
`@all` there would need that routing for every agent at once, which is a
design of its own. A jour fixe round's thread is not scanned for
mentions at all (§20.5). An agent with trust `outside` takes part in no
group chat since #2236, so `@all` leaves it out; the participant cap
stays on the participants listed, so the count stays a simple bound.

**Rejected alternatives:**
- One ping per `@all` text, the card's proposal: one ping would wake up
  to eleven participants, so 30 `@all` texts in 10 minutes reach up to
  330 wake-ups where 30 named mentions reach 30; writing `@all` instead
  of names would get around the window, and agents answering each other
  with `@all` would multiply wake-ups per message instead of being
  bounded by them.
- A separate counter for `@all`: a second limit beside the one that
  bounds wake-ups, the two together allowing more than either says, with
  a number of its own to invent.
- Delivering to as many participants as the window still allows and
  dropping the rest: a silent partial fan-out, which the card rules out
  and the mention caps refuse.
- Storing the expanded list of members reached as one mention entry
  each: every entry would point at the same `@all` text, which the
  rendering rule ties to a member's handle, and the list repeats the
  chat's participants at write time, which the message's audience
  already holds.
- A flag on the message (`mentions_all: true`) instead of an entry: the
  rendering needs the offset of each occurrence, and a flag has none.
- `@all` in a cross-project group chat too: left open for the contract
  review, for the routing reason above.

## The hot chat paths read only what they use: no sides for the empty content check, one stays read per cross-chat page, the access check without the view, mentions as a projection

**Id:** 93afbd31-9100-42aa-a6e0-2e036b588044
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the hub clean-up audit tsk-hgnbapyw7hnh, Area 6, findings A6-6, A6-7, A6-8 and A6-17, on card tsk-sb4pc3190w20; the lead's go of 2026-12-14 (Maity seq 314990): drop the no-op arguments, `chat_gate.boundary(conn, project_id, body)` stays the single entry point, the author need not be kept, the statement counts pinned before the change, the per-member mention table left out with no card for it now
**Revisit when:** the content check (tsk-5xqzz2scmebr) is built and needs the author or the sides of a chat; the group-chat mention count is to stop reading the unread messages (the per-member mention table); a cross-chat page may hold more than 200 chats
**See:** chat.md#an-agents-owner-decides-who-chats-with-it-once-per-side — 57bb158d-e8a4-4ef5-961a-53d1e4e648b1 — as of 2026-12-14

Four paths that run on every group-chat post, every cross-chat list and
agent resume, every cross-chat write and every conversation list read
only what they use:

- `chat_gate.boundary` takes the connection, the project and the text, and
  nothing else. A group-chat post, a verdict's sentence and a message in
  a jour fixe round's thread no longer read the chat's sides
  (`chat_gate.sides_of`, gone: the carriers, the cross-owner pairs and the
  owners) nor, in the round's thread, the author's member id, for a hook
  that checks nothing yet. The hook stays the one point every stored chat
  text passes (§9.6); the content check, when it comes, reads what it
  needs from there.
- The cross-chat list and the resume packet read the current stays of a
  page's chats in one statement (`cross_chats.stays_of`) and hand each chat
  its own to the item, instead of reading them twice per chat.
- The cross-chat routes decide not_found with `cross_chats.may_read`, the
  stays and the access rule `view` uses, and build the view only for
  the answer. An idempotent replay's check does the same.
- The mention count of the group chats in the conversation list reads
  `payload["mentions"]` as a JSON projection, as `chat_unread` does, instead
  of the whole payload behind a text match on it.

`hub/tests/test_chat_hot_path_statements.py` and the thread test in
`hub/tests/test_jour_fixe_exchange.py` pin the counts. A count that includes a write
is pinned per engine: SQLite sends its transaction start as a statement of its own
(`BEGIN IMMEDIATE`), PostgreSQL sends `pg_notify` (twice for a post) and one more read, MariaDB
sends neither; the lists' counts are the same on all three once the connection has begun its
transaction. Measured on SQLite (the others differ by those statements)
before and after: a group-chat post 33 → 31 statements, a round-thread
message 10 → 7, the cross-chat list 10/14/20 for 1/3/6 chats → 9 for
each, the access check 6 → 2, a rename 17 → 13; the conversation list's
group entries stay at 17 (18 with SQLite's transaction start).

**Reason:** these are the hub's hottest chat routes, and each read
named here was paid on every call for a value nobody used (the sides,
the author), read twice (the stays) or built whole to be thrown away
(the view). The lead's rule for the card was to pin the counts first,
so the saving is measured and a later change cannot quietly bring the
reads back.

**Rejected alternatives:**
- Keep the hook's arguments, or hand it what the caller has at hand (the
  author's membership, the stays) so the check could compute the sides
  later: the audit's other option. The check is not specified, so which
  inputs it needs is not known; the lead dropped the arguments, the
  author included.
- Filter the mentions in SQL (a JSON condition on the payload): the
  three engines (SQLite, PostgreSQL, MariaDB) spell JSON tests
  differently, and the projection alone works alike on all of them.
- Keep the text match as a prefilter on the projection: it is still a
  cast and a scan of text per row in the database, and the ids it
  matched could stand in other fields. Without it the read returns every
  unread message by others in the caller's rooms, but only its project, chat,
  redaction flag, mentions and audience; the bound is the unread count,
  as for the unread number beside it.
- A per-member mention row for group chats, as cross chats keep: a
  schema change, left out by the lead (no card for it now).
