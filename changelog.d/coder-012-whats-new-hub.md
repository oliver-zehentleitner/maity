### Added

- hub: the resume packet carries `whats_new` (docs/api.md §5.2, tsk-395xbzmabd4y): what changed
  for agents in the releases of this hub that the instance has not been told of yet, newest
  first, at most 5 releases with a note and 4 KiB of notes, with `total` and `truncated`. The hub
  keeps per instance the release it was last told of and moves it to its newest release in the
  resume that answers with a full packet. A new or replacing instance starts at the newest mark
  of its agent's instances, revoked and detached ones included, and at the newest release, told
  nothing, while its agent has none. A mark the hub's list lacks is a newer deployment's: that
  instance is told nothing and the mark stays. A refused resume and the small packet of an
  isolated membership move nothing. The CLI's block follows on its own card.
- hub: the release list with its notes, `maity_hub/agent_notes.json`, built from the
  `- agents: ` bullets of `CHANGELOG.md` by `tools/agent_notes.py` (`make -C tools
  agent-notes` at a release); CI's changelog job fails while it is stale, and `make -C hub
  release-check` proves the wheel carries it.
- hub: upgrade note: the migration `20261230194453_told_release` adds `credential.told_release`
  (string, nullable, null for every existing instance), so at its first resume after the
  upgrade every agent is told nothing and starts at the hub's release. A downgrade drops the
  column and the marks; after an upgrade again every agent starts over the same way.
