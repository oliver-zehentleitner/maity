### Fixed

- hub: the quiet-heads bell tests count a held call's derivations only
  once its opening answer has derived, waited for as a state rather than
  a fixed sleep. On a loaded SQLite runner the opening answer could
  derive after the sleep and was counted as a held pass, failing the
  held-pair test with `assert 1 == 0` (tsk-kfhd7yrgbhaq).
