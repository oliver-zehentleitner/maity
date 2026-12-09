### Fixed

- hub, tests: the presence test of `test_members.py` freezes the clock
  before the agent resumes, so the last use the resume stores and the
  test's start are one instant; a second between them on a slow machine
  turned the 179 s step into away (tsk-y3jwc49858hj).
