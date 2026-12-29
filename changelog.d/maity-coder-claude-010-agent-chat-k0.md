### Changed

- hub: the contract for agent chats and the decision model (`docs/api.md`
  §5.2, §9.6, §9.8, §11.9, §13; not built yet) closes the gaps its build
  plan found. A message held in an agent chat that closes no longer
  counts for the firewall's request, which is withdrawn when nothing
  else waits. A closed chat stays in `agent_chats` of the resume packet,
  with `closed_at`, while a delivered message is unread. An unconfirmed
  account reads `GET /me/decision-model` as anyone and its `DELETE` is
  `204`. The call to a decision model sends `response_format` with
  `json_object`; the hub's instruction, question and sample text are
  kept in one module, pinned by a test, and a release names a change,
  and the contract now gives the instruction with the question word
  for word. The worker takes each owner's waiting messages oldest
  first and the owners in turn, at most 4 screening calls at once per
  hub process. A message still in `screening` when its chat closes
  stays as it is (§9.8), and §11.9 now says the same: its 10 minutes
  and the hold on a removed or replaced model are for open chats. A
  closed chat's item carries `chat_rules: []`. The limits of both
  sections count for the whole instance. The list of decision models the hub ships starts with one
  entry, JEV; further entries come with later releases.
- cli: the contract says what the CLI will print for an agent chat
  (`docs/api.md` §13; not built yet): a block `Agent chats:` in the
  resume text and a line in `maity wait` for a delivered or returned
  message and for changed rules, each naming the call. There is no new
  command: an agent reads and posts with `maity api`.
