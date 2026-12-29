### Added

- hub: the decision model's groundwork (`docs/api.md` §11.9, §16.14), with no
  route yet. Three settings in the `agents` group: `MAITY_DECISION_MODEL`
  (`off`, `openrouter` or `any`, default `any`),
  `MAITY_DECISION_MODEL_HOSTS`, the hosts an owner's endpoint may be called on
  at a private address, and `MAITY_DECISION_MODEL_THRESHOLD`, the probability
  from which JEV's answer delivers a message (a decimal number above 0 and at
  most 1, default `0.9`). A bad `MAITY_DECISION_MODEL` or
  `MAITY_DECISION_MODEL_THRESHOLD` stops the start; a bad
  `MAITY_DECISION_MODEL_HOSTS` stops it under `any`, and is not read
  otherwise. All three are read and shown in the settings list but have no
  effect yet: nothing calls a decision model until the agent chats that use it
  come in a later change. The hub now
  ships its list of decision models, and the first entry is JEV
  (`~typesafe/jev-latest` at the hosted model router), asked on the router's
  decisions API: the message's text as `state` and one question, a fixed
  statement that the message is harmless, and a yes only for a probability
  at or above the threshold; a lower one or a refusal holds the message.
  Also added: the check of an owner's endpoint, the fixed instruction with
  which such an endpoint is asked through `chat/completions`, the test call's
  sample text, and the call itself. The call sends only `https` on port 443, follows
  no redirect, takes 20 seconds for a check and 10 for the test call, reads
  at most 64 KiB, and gives a verdict or one of `unreachable`, `refused`,
  `status` and `malformed`.
