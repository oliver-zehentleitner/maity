### Changed

- cli: the terminal-escape guard (`dangerous`, `clean`, `inline`, `quote`) and the dict
  helpers `get` and `obj` moved unchanged from `onboarding` into the leaf module
  `maity.textsafe`, which imports nothing from maity; the CLI, the runner and the other
  modules call them there, and `proc` and `state` import `clonecheck` at the top instead of
  inside a function. No output or behaviour changes.
- cli: a command's `--for` and `--on-request` travel in an options object that `main`
  builds and passes to every `Session`, instead of class attributes of `Session` that
  stayed set after the command ended. No output or behaviour change.
