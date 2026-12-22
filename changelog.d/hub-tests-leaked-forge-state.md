### Fixed

- hub, tests: eight tests of `test_forge_org_links.py` failed whenever
  they ran after `test_keep_the_why.py` in one process. A test there
  patched a method on the `ktw.CACHE` object itself, and pytest's undo
  left the method on the object, where it hid the later tests' patch of
  the class. The tests that patched an object's method now patch its
  class, and a check after every test removes such a leftover and fails
  the test that left it. The hub itself is unchanged
  (tsk-jh7svdhfmgwr).
