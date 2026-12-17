### Changed

- hub: the caps on what one owner holds (§16.5) are checked in one place,
  `limits.refuse_over`: the agent profiles (`agent_limit`), the organisations (`org_limit`, now
  defined beside the other two in `limits.py`) and the projects of a namespace
  (`project_limit`). Each cap's count query is defined once and used by both the gate and the
  admin's `humans_at_limit`, `humans_at_org_limit` and `owners_at_project_limit`, and the admin
  view reads the stored limits once. Every limit, source, count, lock order and answer stays as
  it was (tsk-5sfts81hr516, part 2 of 2).
