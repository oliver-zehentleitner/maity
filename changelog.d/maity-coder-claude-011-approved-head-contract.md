### Added

- docs: contract for the approved head of a card (docs/api.md §2.3 "Approved head", §6.1
  `head_approvals`, §6.4, §6.6, §11.7, with pointers in §1.3, §6.15, §8.2, §12 and §13; not
  built yet). A head of a card is approved when at least `policy.head_approvals` members
  have, as their latest review result for the card, an `approve` on exactly that head; the
  field is 0, off, for every existing and new project, so the rule is opt-in and at 0 the
  merge command and the move to `done` behave exactly as before. Above 0, a move to `done` of a card
  whose pull request the hub has observed merged is refused (`forbidden`,
  `details.reason: head_approvals`) unless the merged head is approved, the hub's own close
  after a merge acts as `notify` (`blocked_by: head_approvals`), and `maity gh pr merge`
  reads the approved head from `GET …/pulls/{number}/approved-head` and merges that head or
  nothing, `--match-head-commit` becoming optional there. A human with `project:admin` may
  close a card past the refusal with a reason kept in its history (`head_override`); the CLI has
  no flag for it.
