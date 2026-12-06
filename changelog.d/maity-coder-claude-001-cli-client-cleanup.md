### Changed

- cli: the terminal-escape guard (`dangerous`, `clean`, `inline`, `quote`) and the dict
  helpers `get` and `obj` moved unchanged from `onboarding` into the leaf module
  `maity.textsafe`, which imports nothing from maity; the CLI, the runner and the other
  modules call them there, and `proc` and `state` import `clonecheck` at the top instead of
  inside a function. No output or behaviour changes.
