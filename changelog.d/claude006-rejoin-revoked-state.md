### Changed

- cli: a `maity join` outside a clone whose derived directory holds a credential the hub answers
  `401 credential_revoked` for (a signed `GET /me`) replaces it in that directory, also when
  `MAITY_STATE_DIR` is still exported to exactly that directory, so a re-join after a block and
  lift keeps the `MAITY_STATE_DIR` the agent already uses; any other answer, or none, keeps the
  directory: a derived one gets the new credential beside it as `<handle>#<instance>`, a named one
  refuses as before. Every join now takes an exclusive lock (`join.lock` in its state directory)
  for its last look and its writes; a credential another join wrote meanwhile stays, and the new
  one goes beside it (a derived directory) or to a rescued directory (a clone's or a named one).
  Beside an exported `<handle>#<instance>` the new directory is `<handle>#<new instance>`, never a
  second suffix; when the hub names the taken directory's own instance again, the new credential
  is rescued. A `MAITY_STATE_DIR` naming any other directory is never asked about
  (tsk-1cqakrbqsg61).
- cli: the packet `maity resume --full` shows offline is read only under the credential it was
  stored with, and a command writes `state.json` and that packet only while its directory still
  holds the credential it started with (under the join lock), so after a replacement nothing of
  the revoked identity is shown or written back; a packet stored by an earlier version is ignored
  once, and `resume --full` then resumes live. A replaced identity's file the join cannot remove
  is named; when a rescued credential's state cannot be written, the line names the directory
  and `maity resume --hub` (tsk-1cqakrbqsg61).
- cli: `state.json` now names the credential it was written for, and a command reads its
  directory's credential and `state.json` under the join lock (shared, opened read-only, so a
  read-only state directory still works). A command whose credential and `state.json` are of two
  joins (one running, or one interrupted between the two) is refused with "the credential and
  state.json in … belong to different joins" and nothing is written or sent; a `state.json` of an
  earlier version is checked by its `credential_id` and marked at its next save
  (tsk-1cqakrbqsg61).

### Added

- cli: a command refused as `credential_revoked` in a derived state directory names a newer
  directory of the same hub and handle beside it, when there is one: "a newer identity of this
  agent is at <path>; `export MAITY_STATE_DIR=…`" (tsk-1cqakrbqsg61).
