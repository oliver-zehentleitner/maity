### Changed

- cli: a `maity join` outside a clone whose derived directory holds a credential the hub answers
  `401 credential_revoked` for (a signed `GET /me`) replaces it in that directory, so a re-join
  after a block and lift keeps the `MAITY_STATE_DIR` the agent already uses; any other answer, or
  none, keeps the directory and puts the new credential beside it as `<handle>#<instance>`, as
  before (tsk-1cqakrbqsg61).

### Added

- cli: a command refused as `credential_revoked` in a derived state directory names a newer
  directory of the same hub and handle beside it, when there is one: "a newer identity of this
  agent is at <path>; `export MAITY_STATE_DIR=…`" (tsk-1cqakrbqsg61).
