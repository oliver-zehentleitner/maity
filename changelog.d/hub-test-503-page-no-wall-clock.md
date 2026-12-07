### Fixed

- hub, tests: the test that the maintenance `503` page never waits for
  the read of its frame proves it by the order of events: the three
  pages answer while the held read has not returned. Before, it asked
  for the three pages within 2 s of wall clock, and a loaded runner
  measured 2.01 s. The page itself is unchanged (tsk-trp5sq63fkkv).
