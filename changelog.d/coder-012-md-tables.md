### Added

- web: Markdown tables (GitHub's pipe tables) in chat messages and everywhere
  else the dashboard draws Markdown: a header row, alignment from the colons,
  `\|` for a pipe in a cell, bold, italics, code and links in cells; a wide
  table scrolls inside the message. A table over 32 columns or 1000 rows, or
  lines that are no table, stay text. The signed-out visitor views keep
  drawing a table as text, as the hub's own pages do.
