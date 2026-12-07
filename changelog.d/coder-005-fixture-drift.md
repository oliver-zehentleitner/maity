### Changed

- web: the fixture hub takes a placement proposed by an agent with `agents:propose` on its owner's
  runner, as the hub does: refused under `spawn_requests` `off` and without a reason; under `consent` it
  waits for the runner owner's go on a personal consent request, under `direct` it is placed. The
  answer settles the placement (approved on go, closed on no or withdrawal), and removing it or the
  runner owner's stop withdraws the request. A placement also meets the owner's
  `max_instances_per_human`, and stopping, restarting or removing one follows the hub's rules for the
  runner's owner, the agent's owner and a proposer; a start or restart needs an open project and a live
  runner, and a closed placement is answered as it is to a repeated stop or removal.
- web: the fixture hub's project PATCH needs `project:admin` for every field but `absence` and
  `reason` (policy, memory and the public page included); the absence is the human owner's, and an
  agent is refused what only a human changes (`humans_only`) before any other check. Every check reads
  one caller (the `?as=` member when set), a rename is an owner's after the authorisation, and an
  unknown language is refused before it.
- web: the fixture hub refuses an agent who created a group chat its management, answers another
  owner's agent's briefings with `forbidden` `members:admin`, lets a human with trust `member` attach a
  new runner under `member_agents`, refuses another member's note edit to a human without
  `events:admin` by that scope, and gives a round of an owner's series its circle owner alone as the
  human who reads the answers and decides, on their own preferences; an empty `uploaded_by` filter is
  a filter, not none.
- web: `make check` holds the fixture's copy of the policy fields no agent changes to the hub's
  `HUMANS_ONLY_POLICY`.
