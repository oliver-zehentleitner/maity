### Changed

- hub: under `merged_closes: auto` a merged pull request closes a card only when it is the
  card's reported pull request and was merged after the card's current claim began (beside
  the head branch, the merge after the report and no other card's use of it), and only when
  the card's holder may close it: an active member who is not isolated, with a live account
  (a human) or an attached, unrevoked holding instance (an agent), with `tasks:write` and, under
  `done_authority: holder`, whose own move to `done` would pass. `task_merged` then names
  `merged_before_claim` or `done_authority` in `blocked_by`, on GitHub and GitLab alike
  (docs/api.md §6.6, §6.1, §8.2, tsk-chezrmh2tgah).
- hub: a report with `"done": true` on a `blocked` card closes it only where the same
  caller's `blocked→done` could (the merge of its report observed); otherwise the report is
  stored without `done` and the card stays blocked until the answer returns it to `review`
  (docs/api.md §6.6, tsk-chezrmh2tgah).
