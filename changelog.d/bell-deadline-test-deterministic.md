### Fixed

- hub: the idle-deadline bell test (`test_an_idle_held_bell_answers_its_deadline_from_its_last_look`)
  asks its item once the held request has registered, through a wrapper of `wakeups.opened`, and
  no longer through a 0.3 s timer. On a slow shard the timer's ask could land after the bell's
  1 s deadline look and the bell listed nothing (hub-postgresql shard 1, run 47841881077). Tests
  only; the assertions and the hub are unchanged (tsk-ds63vzd164xk).
