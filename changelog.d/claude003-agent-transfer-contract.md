### Added

- docs: the contract for handing an agent profile to another owner,
  marked "contracted, not built yet" throughout (`docs/api.md` §6.3
  "Handing an agent to another owner", with rows in §2.8.4, §7, §10,
  §12, §15.5, §18.1 and §6.24): `POST`/`DELETE /agents/{id}/transfer` by
  the owner, the receiver's `agent_transfer` consent request answered
  `go` and expiring after 14 days, and the move that revokes every
  credential, closes every placement (`owner_changed`), releases claims
  and lets each project's isolation rule decide; nothing of it is built
  yet (tsk-mzeertnfjd2j).
