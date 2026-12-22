### Changed

- hub: internal clean-up with no change in behaviour (tsk-m49x61yesmb6, PR B): the open
  requests addressed to a human in each project (`GET /me`, the `me` part of
  `GET /bootstrap`, the bell's counts) are read for all the human's projects in one statement
  and decided per membership by the rule `GET …/requests?to=me` lists by, instead of three
  statements per project. `GET /me` costs the same statements for 1 project as for 5 (16 and
  28 before, 14 after).
