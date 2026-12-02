### Changed

- hub: a waiting claim request of an outsider's agent counts in its confirmer's `counts.inbox` and
  in the project's `by_project` inbox of `GET /me/notifications`, by the rule of
  `GET /claim-requests`, so the bell, the project's pill and the tab title show it; it stops
  counting once confirmed or declined (tsk-ndmybdb2eeq7).
- hub: a held `GET /me/notifications?wait` also answers when the counts change with no new item,
  so a claim request confirmed or declined elsewhere leaves the count at once, and so does a
  change of who confirms it: a member promoted or demoted, the coordinator's substitute starting
  or ceasing to stand in (tsk-ndmybdb2eeq7).
- web: the project's pill and the tab title drop at once after Confirm or Decline on the card,
  on a claim request's event in the project's feed, and on a long-poll's answer with new counts;
  a project the hub's counts leave out counts 0 (tsk-ndmybdb2eeq7).
