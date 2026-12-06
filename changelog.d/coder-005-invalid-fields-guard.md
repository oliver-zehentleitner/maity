### Changed

- web: the hub's field refusal is read through `M.dom.invalidFields` in
  every view (45 places that wrote the guard out). `make -C web check`
  fails on a new written-out guard outside `js/dom.js`: one error's
  `code === "invalid"` and its `details.fields` in one statement, however
  many lines it takes, or its fields read into a name the next statement
  tests. Nothing on the page changes.
