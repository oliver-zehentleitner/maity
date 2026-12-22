### Changed

- hub: a `task_reported`, and a `task_merged` under `done_authority` `reviewer` or
  `reviewer_and_tester`, wake one reviewing agent in place of the whole reviewing role: the
  card's named reviewer (its assignee with a reviewing role), else the review lead. Whenever
  the hub cannot rely on that one at the write (none set, a human, a guest, an outside or
  isolated agent, the writer itself, not `available`, no instance online, or an open
  not-listening episode), the event wakes by the existing rules. Testers, human reviewers,
  the holder and the admins are woken as before, and every reviewer still reads the event
  (docs/api.md §8.2, §6.6, §6.1, §6.12, tsk-640bgvqgd5qy).
