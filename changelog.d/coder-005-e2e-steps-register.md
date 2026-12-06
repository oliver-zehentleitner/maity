### Changed

- web e2e (test only): each step of the browser test registers itself on the line above its
  definition with an order key (`@SCENARIO.step(...)`, `@ROUNDS.step(...)`, `web/tools/e2e_steps.py`),
  and `scenario()` and the rounds after it run every step once, by key, in the same order as before;
  a new step takes a free key between its neighbours and edits no other line. `make -C web check`
  fails on a key two steps share, on needs that do not fit a step's parameters, on a registered step
  also called directly, and on a step that is neither registered nor called; `make -C web e2e-steps`
  lists the steps with their keys.
