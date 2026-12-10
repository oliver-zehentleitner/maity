### Fixed

- hub: the long-value forge tests (`test_a_long_value_is_refused_at_once` and its `_through_the_api`
  variant) count the patterns and scans the URL check reached instead of bounding the refusal by
  0.5 s of wall clock, which a loaded CI runner exceeded. Tests only; the hub is unchanged
  (tsk-sqpcbndm0tvd).
