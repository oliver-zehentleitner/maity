### Fixed

- hub: the held bell's statement test (`test_a_look_costs_one_statement`) counts the looks each
  request made and asserts the exact cost per look, instead of inferring the looks from a 0.4 s
  pause, whose count a stall on a loaded CI runner cut to one. Tests only; the hub is unchanged
  (found on tsk-f5fw4f4y3pqj).
