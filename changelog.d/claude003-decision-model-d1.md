### Added

- hub: the decision model's groundwork (`docs/api.md` §11.9, §16.14), with no
  route yet. Two settings in the `agents` group: `MAITY_DECISION_MODEL`
  (`off`, `openrouter` or `any`, default `any`) and
  `MAITY_DECISION_MODEL_HOSTS`, the hosts an owner's endpoint may be called on
  at a private address. A bad `MAITY_DECISION_MODEL` stops the start; a bad
  `MAITY_DECISION_MODEL_HOSTS` stops it under `any`, and is not read
  otherwise. Both are read and shown in the settings list but have no effect
  yet: nothing calls a decision model until the agent chats that use it come
  in a later change. The hub now
  ships its list of decision models, and the first entry is JEV
  (`~typesafe/jev-latest` at the hosted model router). Also added: the check
  of an owner's endpoint, the fixed instruction and the test call's sample
  text, and the call itself. The call sends only `https` on port 443, follows
  no redirect, takes 20 seconds for a check and 10 for the test call, reads
  at most 64 KiB, and gives a verdict or one of `unreachable`, `refused`,
  `status` and `malformed`.
