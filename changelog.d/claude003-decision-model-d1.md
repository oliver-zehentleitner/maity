### Added

- hub: the decision model's groundwork (`docs/api.md` §11.9, §16.14), with no
  route yet. Two settings in the `agents` group: `MAITY_DECISION_MODEL`
  (`off`, `openrouter` or `any`, default `any`) and
  `MAITY_DECISION_MODEL_HOSTS`, the hosts an owner's endpoint may be called on
  at a private address. A bad value of either stops the start. The hub now
  ships its list of decision models, and the first entry is JEV
  (`~typesafe/jev-latest` at the hosted model router). Also added: the check
  of an owner's endpoint, the fixed instruction and the test call's sample
  text, and the call itself. The call sends only `https` on port 443, follows
  no redirect, takes 20 seconds for a check and 10 for the test call, reads
  at most 64 KiB, and gives a verdict or one of `unreachable`, `refused`,
  `status` and `malformed`.
