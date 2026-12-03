### Fixed

- hub: the Inbox count of a project's dashed tab (`by_project` of `GET /me/notifications`,
  `member: false`) counts the asks its Inbox lists, by one rule: an ask of an agent of theirs
  whose current membership has trust `outside` and is among the members they read there. An
  isolated agent's or a held agent's open ask no longer counts in it (it still counts in
  `counts.inbox`), and an agent removed and joined again has its old open asks counted again
  (docs/api.md §18.2, tsk-7bdmppqfma8r).
- web: the offline sample fixture's request (`web/fixtures/sample/requests.json`) carries
  `has_proposal: false`, as the hub's request list does (§7, tsk-7bdmppqfma8r).
