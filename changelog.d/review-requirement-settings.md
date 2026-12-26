### Added

- hub: the review requirement's seven policy fields (`docs/api.md` §6.1,
  §6.36): `review_approvals`, `review_distinct_vendors`, `review_outside_max`,
  `review_own_min` and `review_merge_role`, set by a human with
  `project:admin`, and the two lists of outside reviewers,
  `review_outside_allow` and `review_outside_deny`, set only by a human with
  trust `owner`. Each list entry is stored as the id it resolved to, and the
  read-only `review_outside_names` beside the lists names each id. Only a
  human with `project:admin` reads the entries, in the project view, the
  resume packet and `policy_changed`; every other reader reads
  `{"count": n}`, and a `policy_changed` that changes a list withholds its
  reason from them. Removing the project role `review_merge_role` names is
  not refused: the setting goes back to `null` with its own
  `policy_changed`, reason `role_removed`. Every project starts with no
  requirement (`review_approvals: 0`), so nothing changes until a human sets
  the fields; the hub counts nothing by them yet. A migration adds the
  columns.
