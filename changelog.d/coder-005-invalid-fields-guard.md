### Changed

- web: the hub's field refusal is read through `M.dom.invalidFields` in
  every view (45 places that wrote the guard out). `make -C web check`
  fails on a new written-out guard outside `js/dom.js`, on one line or
  split over two. Nothing on the page changes.
