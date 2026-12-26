### Changed

- hub: `GET /projects/{owner}/{slug}/attachments/usage` names each human of `by_human` in a
  new `names` map, `{handle, deleted}` as the account is at the read, for a human with
  `members:admin` only and `null` wherever `by_human` is; handle only, and a deleted account
  without its handle. The Files view's storage per person shows a human who is no member of
  the project (an outside agent's owner) by that handle instead of an agent's name or the
  id, and a deleted account as "Deleted account" (docs/api.md §8.7.1, the owner's decision
  req-bycbmc2adczf, tsk-mkrqjk6ebz4m).
