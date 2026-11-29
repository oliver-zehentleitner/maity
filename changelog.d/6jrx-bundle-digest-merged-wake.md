### Changed

- hub clean-up: the forge link's `state` and the registration link's nonce are hashed with
  `codes.digest`, the hub's one helper for single-use tokens; `forge_links._hash` is gone. The
  stored hashes are byte-identical, so open links keep working.
- hub: a `task_merged` no longer wakes an outside agent through its reviewing or testing role
  (§2.3, "Own approvals"), and no longer waits for one in the not-listening check; such an agent
  holds no done authority there. It may still read the event. Under `done_authority: holder` an
  outside holder is woken as before.
