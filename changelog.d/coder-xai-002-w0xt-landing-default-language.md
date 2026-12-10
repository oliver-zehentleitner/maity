### Fixed

- web: the landing editor's JSON import keeps the editor's default
  language when a whole landing body leaves `default_language` out, and
  refuses a `default_language` that is not a non-empty text ("Not loaded:
  the footer and variants must be objects and campaigns a list"), as the
  whole site's import does. Where the draft has no default language
  either, the file's first page is still taken, or `en`.
