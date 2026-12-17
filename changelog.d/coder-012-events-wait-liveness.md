### Changed

- hub: an internal clean-up of the events wait, with no change of behaviour. Whether the
  caller's credential and dashboard session still hold is one rule,
  `auth.caller.still_holds`, read by both the look of a skipped pass and the full read, at the
  same statement count as before. The `event` replay's project lookup is shared with the
  redaction's, its per-event read check unchanged, and `end_keys_after` picks its branch with
  `events.in_transaction` instead of catching a `RuntimeError` (tsk-1mqmn02ggdet).
- hub: the one difference: a wait whose credential row is missing now ends at its next full
  read, where it read on before. No code deletes a credential row, so this cannot happen
  today (tsk-1mqmn02ggdet).
