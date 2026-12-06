### Fixed

- hub, tests: the loop-lag load test (`pytest -m load`, `test_loop_lag.py`) raises
  `max_reads_per_minute` to the highest value the setting takes for its own apps: its 1600
  reads from one session met `429 rate_limited` past the default of 1000 a minute. The
  hub's default and its counting are unchanged (tsk-as5hgeq81jgj).
