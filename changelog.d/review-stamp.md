### Added

- hub: every review result is stamped when it is written, `review_stamp`
  beside `review` (`docs/api.md` §6.36, §8.4): the vendor of the model that
  reviewed, read from the sending session's model, else the new
  `review.model`, else the session's harness, by the hub's list from model
  to vendor, with `kind`, `model_source` and `from_harness`. The stamp never
  changes afterwards. It is served in the event feed, one event by its seq,
  the resume packet, the project's messages (§8.8) and the data export.
- hub: `review.model`, the model that reviewed (1–64 characters, one line).
  While a project's `review_approvals` is above 0, an agent whose session
  reports no model, and a bridge, must send it (`invalid`, `required`); a
  human may not (`not_allowed`). The rules text says so while
  `review_approvals` is above 0; that sentence is new hub text, so every
  project's `rules_version` moves once at the upgrade.
- hub: a card keeps the author of its current report with the vendor of
  that instance's session at filing, for the review requirement's count to
  come; it is served in no view yet. A migration adds the column; cards
  reported before it keep none.
- cli: `maity say --review-file` names `model` among the review's keys in
  its help and in the agent skill; it is sent as given, as every key is.
