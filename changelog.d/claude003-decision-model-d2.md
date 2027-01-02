### Added

- hub: an owner stores a decision model (`docs/api.md` §11.9):
  `GET`, `PUT`, `PATCH` and `DELETE /me/decision-model`, for a human in a
  dashboard session. A `PUT` names an entry of the hub's list with its router
  key, or an endpoint of the owner's own with its form and maybe a key, checks
  every field, needs the step-up and `MAITY_SECRET_KEY`, and stores the model
  only after one test call ends in a verdict; one that does not is refused as
  `model_unreachable` with one of `unreachable`, `refused`, `status` and
  `malformed`, and nothing is stored or replaced. At most 5 `PUT` an hour and
  one test call at a time per human. A `PATCH` changes the threshold and the
  daily limit with no key and no test call, at most 20 an hour, with the
  step-up only when it lets more through unread. The key and the endpoint are
  sealed with the instance key, each on its own, and never shown, logged,
  recorded or exported; `maity-hub rekey` reseals both. `GET` shows the
  model's `status` (`unreadable`, `disabled`, `rejected` or `active`), and
  each change is an account record, a `security` item when it lets more
  through. The model is in the export without its key and endpoint and goes
  with the account. A stored model changes no delivery yet: no message is put
  to it, and `screened` stays refused, until the checks of messages come in a
  later change.
