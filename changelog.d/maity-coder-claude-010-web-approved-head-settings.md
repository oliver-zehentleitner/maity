### Added

- web: Settings → Way of working has a section **Approved head** for a human
  admin: how many approvals a merged head needs (`policy.head_approvals`, 0 is
  off), saved with a reason. A number above the project's own reviewers and
  testers is warned of and still saved; a number out of range is said at the
  field.
- web: a move to Done that the hub refuses because the pull request was merged
  on a head that is not approved is said in words on the board: the merged
  head and the approved one, short, and the approvals counted of those needed.
  Every language has words for this refusal.
