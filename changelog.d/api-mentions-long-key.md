### Changed

- hub: the contract (§8.6) names both keys of `details.mentions` in an
  `ambiguous_mention` refusal as the hub sends them: the short name as
  written, and `owner/handle` for a long form that found several members,
  a safeguard for a case the uniqueness rules leave out. The keys are
  ordered by the handle part and the names under one key are sorted. No
  behaviour changes; two tests pin the long key with hand-made rows.
