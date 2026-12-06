### Changed

- web: internal clean-up with no change in behaviour (tsk-a0qgqqghf3m3, part 1): every SVG the
  dashboard draws is built by one `M.dom.svg(tag, attrs, ...children)` instead of eleven copies of
  the namespace and five of the helper; the icons (`M.icons`) and their 24×24 root (`M.icon`) move
  from `js/menu.js` into a new `js/icons.js`, which the board's Place arrows use too.
