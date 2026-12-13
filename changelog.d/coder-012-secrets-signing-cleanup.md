### Changed

- hub: a chat-access request's id derived from its history comes from `ids.derived_id`, the
  same mapping as before (the first 12 bytes of the seed's SHA-256, each a Crockford character);
  the hub has one instance-id pattern, `ids.INSTANCE_RE` and `ids.INSTANCE_PATTERN`, which the
  instance checks and mentions use; the consent view of a change to another owner's agent reads
  the canonical strings and hashes stored with the request, no longer computing them again
  for a request stored without them, which the hub has not written since that view exists.
  Behaviour unchanged (tsk-53swp51q57tg).
- hub and cli: `on_request` and `for_member` are keyword-only, in that order, in the hub's and
  the CLI's `canonical_string` and in the CLI's `sign_headers`; every string signed stays byte
  for byte as it was, pinned by fixed vectors on both sides (tsk-53swp51q57tg).
- cli: `safe_url` moved from `maity.hub` into `maity.redact`, beside `without_userinfo`,
  unchanged; the runner reads it from there (tsk-53swp51q57tg).
