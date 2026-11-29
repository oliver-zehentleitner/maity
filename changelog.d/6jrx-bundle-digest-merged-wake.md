### Changed

- hub clean-up: the forge link's `state` and the registration link's nonce are hashed with
  `codes.digest`, the hub's one helper for single-use tokens; `forge_links._hash` is gone. The
  stored hashes are byte-identical, so open links keep working.
