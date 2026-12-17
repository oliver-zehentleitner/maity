### Changed

- hub: under `merged_closes: auto` a merged pull request closes a card only when it is the
  card's reported pull request: its head commit is the head the report delivered (`head` and
  `pr.head`), and it was merged after the card's current claim began (beside the head branch,
  the merge after the report and no other card's use of it). It closes only when the card's
  holder may close it: an active member who is not isolated, with a live account (a human),
  an attached, unrevoked holding instance whose revocation after a runner's stop is not due
  (an agent), or a live owner's account and a bridge that could act for it now (an agent
  holding through a bridge), with `tasks:write` and, under `done_authority: holder`,
  whose own move to `done` would pass; under `admin` the merge stands for the admin's step.
  `task_merged` then names `reported_head`, `merged_before_claim` or `done_authority` in
  `blocked_by`, on GitHub and GitLab alike (docs/api.md §6.6, §6.1, §8.2, tsk-chezrmh2tgah).
- hub: a holder's report with `"done": true` on a `blocked` card closes it only where the
  same caller's `blocked→done` could (done authority, the merge of its report observed);
  otherwise the report is kept without `done`, also from a holder without done authority, and
  the card stays blocked until the answer returns it to `review` (docs/api.md §6.6,
  tsk-chezrmh2tgah).
