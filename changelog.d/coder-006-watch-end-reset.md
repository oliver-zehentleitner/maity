### Changed

- cli: a runner placement whose new generation targets a target the runner does not know now
  starts from a clean record, as any new generation does, and is reported `failed` /
  `harness_refused` / `target_unknown` from it. Its failed report no longer carries the
  previous generation's exit code, and a watch end left over from the previous generation
  no longer restarts it in the new one: it stays `failed` until the next generation. A wait
  reason the runner logged in the previous generation, such as a tmux session collision, is
  logged again once in the new one (tsk-kfya5xadmn3p).
