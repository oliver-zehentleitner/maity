### Added

- hub: the decision model's groundwork (`docs/api.md` §11.9, §16.14), with no
  route yet. Three settings in the `agents` group: `MAITY_DECISION_MODEL`
  (`off`, `openrouter` or `any`, default `any`),
  `MAITY_DECISION_MODEL_HOSTS`, the hosts an owner's endpoint may be called on
  at a private address, and `MAITY_DECISION_MODEL_THRESHOLD`, the probability
  from which JEV's answer delivers a message (a decimal number from 0.5 to 1,
  the range of an owner's own threshold, default `0.9`). A bad `MAITY_DECISION_MODEL` or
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
  which a model of the chat form is asked through `chat/completions`, the test call's
  sample text, and the call itself. The call sends only `https` on port 443, follows
  no redirect, takes 20 seconds for a check and 10 for the test call, reads
  at most 64 KiB, and gives a verdict or one of `unreachable`, `refused`,
  `status` and `malformed`.
- hub: the owner's own threshold and the form of an owner's own endpoint, in
  the library, with no route yet (`docs/api.md` §11.9): an owner may set a
  threshold from 0.5 to 1 for a model of the decisions form, refused as
  `format`, `out_of_range` or, with the chat form, `not_for_form`;
  `MAITY_DECISION_MODEL_THRESHOLD` is the default for the owners who set
  none, not a floor. An endpoint of the owner's own is asked in the decisions
  form, as JEV is, unless its owner chooses the chat form, and the call no
  longer assumes a form: its caller names one and, for the decisions form,
  the threshold in effect; without one, or with one outside 0.5 to 1, the
  call sends nothing and reads no answer as a yes.
- docs: the contract for the owner's threshold and form (`docs/api.md`
  §11.9): `form` and `threshold` on `PUT` and `GET`
  (`threshold_set` says whether it is the owner's own), and
  `PATCH /me/decision-model` for the threshold and the daily limit, with no
  test call, its own 20 an hour, and the step-up and a `security` record
  when it lets more through unread; `decision_model_changed` gains
  `threshold` and `daily_limit` with `from` and `to`. A held agent-chat
  message carries `delivery.flag` for the receiving owner alone
  (§9.8): `model_hold` when the model said no, `model_failed` when it could
  not be checked (`screen_failed`, `over_limit`, `too_long`), shown with
  distinct warnings; the writing side keeps reading `"check"`.
