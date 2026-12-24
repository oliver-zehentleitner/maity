### Changed

- hub: `GET /projects/{owner}/{slug}/pulls/{number}/approved-head` answers
  `report_head` only as 7 to 64 lowercase hex characters or `null`: a
  stored `report.head` of another form is answered as `null`, and nothing
  else of the answer changes. `maity gh pr merge` takes an answer only
  with a `report_head` of that form, so a card whose stored head has
  another form no longer costs the command the approved head.
