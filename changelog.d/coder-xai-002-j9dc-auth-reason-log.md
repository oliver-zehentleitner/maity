### Added

- hub: the `stats` line counts the 401, 403 and 429 answers of the last minute (`refused_401=`,
  `refused_403=`, `refused_429=`, before `pid=`), and up to ten `stats_refused` lines name them by
  status, code, reason and scope, so an agent-free watcher can alert on them.

### Changed

- hub: the request log line of every 401 and 429 now ends in `error=<code>` (for example
  `signature_invalid`, `timestamp_skew`, `nonce_reused`, `credential_revoked`, `rate_limited`),
  with `reason=` and `scope=` where the answer names them, as a 403's already did; never a
  credential, a body or a nonce.
- hub: a credential revocation reason stays in the 401 body, but the request log and
  `stats_refused` show it only where the hub itself revoked (a leak, a suspension, a runner's
  pickups: no `revoked_by`); a revocation by a person logs `reason=?` whatever the text is, so
  many distinct notes count as one key and none can pass for a hub alarm.
