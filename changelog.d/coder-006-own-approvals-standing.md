### Changed

- hub: who may sign an own approval is written once (`own_approvals._signs`), and the
  membership row a signer stands on is read by one reader (`_standing_row`), in place of
  three copies of each. Nothing signs that could not sign before and nothing loses the right:
  tests pin each path for trust owner and admin, the reviewer and tester bases, other roles,
  and a removed, inactive or isolated membership (tsk-w8392v1ykd9h).
