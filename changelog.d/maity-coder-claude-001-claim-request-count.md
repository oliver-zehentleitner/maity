### Changed

- hub: a waiting claim request of an outsider's agent counts in its confirmer's `counts.inbox` and
  in the project's `by_project` inbox of `GET /me/notifications`, by the rule of
  `GET /claim-requests`, so the bell, the project's pill and the tab title show it; it stops
  counting once confirmed or declined (tsk-ndmybdb2eeq7).
- hub: a held `GET /me/notifications?wait` also answers when the counts change with no new item,
  so a claim request confirmed or declined elsewhere leaves the count at once (tsk-ndmybdb2eeq7).
